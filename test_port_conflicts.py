"""Busy local ports: shared detection and the one startup notice (v0.25)."""
from __future__ import annotations

import errno
import os
import socket
import tkinter as tk
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest import mock

import feature_port_conflicts as fpc
import feature_udp
import feature_wavelog_gate
from cat_control import CatConfig, CatError, HamlibManager
from external_logging import ExternalLogError, UdpLogConfig, UdpLogReceiver
from feature_port_conflicts import (
    PortConflictCollector, PortConflictNoticeFeatureMixin, port_conflict_notice_text,
)
from feature_udp import UdpFeatureMixin
from feature_wavelog_gate import WavelogGateFeatureMixin
from local_ports import PortConflict, busy_ports_of, is_address_in_use, local_tcp_port_answers
from rotor_control import RotatorManager, RotorConfig, RotorError
from wavelog_gate import GateConfig, GateError, WavelogGate

ORIGIN = "https://wavelog.example"


def _display_available() -> bool:
    if os.name != "nt" and not os.environ.get("DISPLAY"):
        return False
    try:
        root = tk.Tk()
        root.destroy()
        return True
    except tk.TclError:
        return False


_HAS_DISPLAY = _display_available()


def _busy_udp() -> tuple[socket.socket, int]:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    return sock, int(sock.getsockname()[1])


def _busy_tcp() -> tuple[socket.socket, int]:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    return sock, int(sock.getsockname()[1])


def _free_udp_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    return port


def _free_tcp_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    return port


class _WinError(OSError):
    def __init__(self, winerror: int):
        super().__init__(winerror, "windows socket error")
        self.winerror = winerror


class AddressInUseHelperTests(unittest.TestCase):
    def test_errno_values_of_every_platform(self):
        for code in (errno.EADDRINUSE, 48, 98, 10048):
            self.assertTrue(is_address_in_use(OSError(code, "in use")), code)

    def test_windows_winerror_in_use_and_exclusive_access(self):
        self.assertTrue(is_address_in_use(_WinError(10048)))
        # WSAEACCES: another process holds the port exclusively.
        self.assertTrue(is_address_in_use(_WinError(10013)))

    def test_other_errors_are_not_busy(self):
        self.assertFalse(is_address_in_use(None))
        self.assertFalse(is_address_in_use(ValueError("x")))
        self.assertFalse(is_address_in_use(OSError(errno.EADDRNOTAVAIL, "no such address")))
        self.assertFalse(is_address_in_use(ConnectionRefusedError(errno.ECONNREFUSED, "refused")))
        # POSIX EACCES = privileged port, not a port used by someone else.
        self.assertFalse(is_address_in_use(PermissionError(errno.EACCES, "denied")))

    def test_wrapped_cause_is_followed(self):
        try:
            try:
                raise OSError(98, "in use")
            except OSError as exc:
                raise ExternalLogError("wrapped") from exc
        except ExternalLogError as wrapped:
            self.assertTrue(is_address_in_use(wrapped))

    def test_real_bind_conflict_is_detected(self):
        holder, port = _busy_udp()
        try:
            second = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                with self.assertRaises(OSError) as caught:
                    second.bind(("127.0.0.1", port))
            finally:
                second.close()
            self.assertTrue(is_address_in_use(caught.exception))
        finally:
            holder.close()

    def test_tcp_probe(self):
        holder, port = _busy_tcp()
        try:
            self.assertTrue(local_tcp_port_answers(port))
        finally:
            holder.close()
        self.assertFalse(local_tcp_port_answers(_free_tcp_port()))


class ListenerBusyPortTests(unittest.TestCase):
    def test_udp_receiver_attaches_busy_port(self):
        holder, port = _busy_udp()
        receiver = UdpLogReceiver()
        try:
            with self.assertRaises(ExternalLogError) as caught:
                receiver.start(UdpLogConfig("127.0.0.1", port), lambda event: None)
        finally:
            receiver.stop()
            holder.close()
        self.assertIn(str(port), str(caught.exception))
        self.assertEqual(busy_ports_of(caught.exception), (PortConflict(port, "UDP", "UDP Logging", "udp"),))

    def test_gate_attaches_both_busy_ports(self):
        qsy_holder, qsy_port = _busy_tcp()
        ws_holder, ws_port = _busy_tcp()
        gate = WavelogGate(on_qsy=lambda *a: None)
        try:
            with self.assertRaises(GateError) as caught:
                gate.start(GateConfig(qsy=True, qsy_port=qsy_port, websocket=True, ws_port=ws_port,
                                      allowed_origins=(ORIGIN,)))
        finally:
            gate.stop()
            qsy_holder.close()
            ws_holder.close()
        self.assertEqual(
            [(c.port, c.function) for c in busy_ports_of(caught.exception)],
            [(qsy_port, "Wavelog-Verbindung QSY"), (ws_port, "Wavelog-Verbindung WebSocket")],
        )

    def test_rigctld_not_spawned_when_local_port_answers(self):
        holder, port = _busy_tcp()
        manager = HamlibManager()
        try:
            with mock.patch("cat_control.subprocess.Popen") as popen, \
                    mock.patch("cat_control.find_rigctld", return_value=mock.MagicMock()):
                with self.assertRaises(CatError) as caught:
                    manager.start(CatConfig(model_id=1, port=port), timeout=0.5)
            popen.assert_not_called()
        finally:
            holder.close()
        self.assertIn(f"rigctld-Port {port} ist bereits belegt", str(caught.exception))

    def test_rotctld_not_spawned_when_local_port_answers(self):
        holder, port = _busy_tcp()
        manager = RotatorManager()
        try:
            with mock.patch("rotor_control.subprocess.Popen") as popen, \
                    mock.patch("rotor_control.find_rotctld", return_value=mock.MagicMock()):
                with self.assertRaises(RotorError) as caught:
                    manager.start(RotorConfig(model_id=1, port=port), timeout=0.5)
            popen.assert_not_called()
        finally:
            holder.close()
        self.assertIn(f"rotctld-Port {port} ist bereits belegt", str(caught.exception))


class NoticeTextTests(unittest.TestCase):
    UDP = PortConflict(2237, "UDP", "UDP Logging", "udp")
    QSY = PortConflict(54321, "TCP", "Wavelog-Verbindung QSY", "gate")

    def test_single_conflict_names_port_function_and_cause(self):
        headline, details = port_conflict_notice_text([self.UDP], "de")
        self.assertEqual(headline, "Port 2237 (UDP Logging) ist bereits belegt.")
        self.assertIn("anderer Logger", details)
        self.assertIn("JTAlert/GridTracker", details)
        self.assertIn("deaktiviert", details)

    def test_two_conflicts_one_text_english(self):
        headline, details = port_conflict_notice_text([self.UDP, self.QSY], "en", unguarded=True)
        self.assertIn("2237 (UDP Logging)", headline)
        self.assertIn("54321 (Wavelog connection QSY)", headline)
        self.assertIn("JTAlert/GridTracker/WaveLogGate", details)
        self.assertIn("UDP Logging / CAT Setup", details)
        self.assertIn("open twice", details)
        self.assertNotIn("ist", headline + details)

    def test_collector_deduplicates(self):
        collector = PortConflictCollector()
        collector.add([self.UDP, self.QSY])
        collector.add([self.UDP])
        self.assertEqual(collector.take(), [self.UDP, self.QSY])
        self.assertEqual(collector.take(), [])


class _Var:
    def __init__(self, value=""):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class _Widget:
    def configure(self, **_kwargs):
        pass


class _Db:
    def __init__(self, values):
        self.values = dict(values)

    def get_setting(self, key, default=""):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value


class FakeApp(PortConflictNoticeFeatureMixin, UdpFeatureMixin, WavelogGateFeatureMixin):
    """Autostart paths of UDP + gate with the notice mixin, without Tk."""

    def __init__(self, settings):
        self.closing = False
        self.language = "de"
        self.jobs: list[list] = []
        self.rendered: list[tuple[str, str]] = []
        self.db = _Db(settings)
        self.status_var = _Var()
        self.udp_log_receiver = UdpLogReceiver()
        self.udp_log_generation = 0
        self.udp_log_host_var = _Var("127.0.0.1")
        self.udp_log_port_var = _Var(settings.get("udp_log_port", "2237"))
        self.udp_log_autostart_var = _Var(settings.get("udp_log_autostart") == "1")
        self.udp_log_status_label = self.udp_log_start_button = self.udp_log_stop_button = _Widget()
        self.wavelog_gate = WavelogGate(on_qsy=lambda *a: None)
        self.cat_manager = SimpleNamespace(running=False)
        self._init_port_conflict_feature()

    # Tk stand-ins
    def after(self, delay, callback):
        self.jobs.append([delay, callback])
        return f"job{len(self.jobs)}"

    def after_cancel(self, job):
        pass

    def _tr(self, value):
        return "" if value is None else str(value)

    def _wavelog_online_settings(self):
        return SimpleNamespace(base_url=ORIGIN, token="")

    def _render_port_conflict_notice(self, headline, details):
        self.rendered.append((headline, details))
        self.port_conflict_banner = object()

    def _remove_port_conflict_banner(self):
        self.port_conflict_banner = None

    def run_jobs(self):
        jobs, self.jobs = self.jobs, []
        for _delay, callback in jobs:
            callback()

    def shutdown(self):
        self.udp_log_receiver.stop()
        self.wavelog_gate.stop()


class StartupNoticeTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.log = []
        for module in (fpc, feature_udp, feature_wavelog_gate):
            self.stack.enter_context(mock.patch.object(module, "write_startup_log", self.log.append))
        self.boxes = []
        for module in (feature_udp, feature_wavelog_gate):
            for name in ("showerror", "showwarning", "showinfo"):
                self.stack.enter_context(mock.patch.object(
                    module.messagebox, name, lambda *a, **k: self.boxes.append(a)))

    def tearDown(self):
        self.stack.close()

    def _app(self, udp_port: int, qsy_port: int, ws_port: int) -> FakeApp:
        settings = {"udp_log_autostart": "1", "udp_log_port": str(udp_port), "udp_log_bind_host": "127.0.0.1"}
        settings.update(GateConfig(qsy=True, qsy_port=qsy_port, websocket=True, ws_port=ws_port).settings())
        app = FakeApp(settings)
        self.addCleanup(app.shutdown)
        return app

    def _startup(self, app: FakeApp):
        # Same order as LoggerApp._schedule_startup_tasks: both autostarts, then the notice timer.
        app._autostart_udp_log()
        app._autostart_wavelog_gate()
        self.assertEqual([delay for delay, _ in app.jobs], [fpc.STARTUP_PORT_NOTICE_DELAY_MS])
        app.run_jobs()

    def test_two_conflicts_give_one_notice_listing_both(self):
        udp_holder, udp_port = _busy_udp()
        qsy_holder, qsy_port = _busy_tcp()
        self.addCleanup(udp_holder.close)
        self.addCleanup(qsy_holder.close)
        app = self._app(udp_port, qsy_port, _free_tcp_port())
        self._startup(app)
        self.assertEqual(len(app.rendered), 1)
        headline, details = app.rendered[0]
        self.assertIn(f"{udp_port} (UDP Logging)", headline)
        self.assertIn(f"{qsy_port} (Wavelog-Verbindung QSY)", headline)
        self.assertIn("auf diesen Ports", details)
        self.assertEqual(self.boxes, [], "autostart must not open dialogs")
        notice_lines = [line for line in self.log if line.startswith("Hinweis angezeigt")]
        self.assertEqual(len(notice_lines), 1)
        # Shown once: nothing pending, no second notice.
        app.run_jobs()
        self.assertEqual(len(app.rendered), 1)
        # The free WebSocket port still started.
        self.assertTrue(app.wavelog_gate.running)

    def test_no_notice_without_conflicts(self):
        app = self._app(_free_udp_port(), _free_tcp_port(), _free_tcp_port())
        self._startup(app)
        self.assertEqual(app.rendered, [])
        self.assertTrue(app.udp_log_receiver.running)
        self.assertFalse(any(line.startswith("Hinweis angezeigt") for line in self.log))

    def test_manual_start_conflicts_keep_their_dialog_and_are_not_routed(self):
        udp_holder, udp_port = _busy_udp()
        qsy_holder, qsy_port = _busy_tcp()
        self.addCleanup(udp_holder.close)
        self.addCleanup(qsy_holder.close)
        app = self._app(udp_port, qsy_port, _free_tcp_port())
        app.db.values["udp_log_autostart"] = "0"
        app.db.values["gate_qsy"] = app.db.values["gate_websocket"] = "0"
        app.gate_radio_push_var, app.gate_qsy_var = _Var(False), _Var(True)
        app.gate_qsy_mode_var, app.gate_ws_var, app.gate_rotor_var = _Var(True), _Var(False), _Var(False)
        app.gate_radio_name_var, app.gate_qsy_port_var = _Var("Logger"), _Var(str(qsy_port))
        app.gate_ws_port_var, app.gate_origins_var = _Var(str(_free_tcp_port())), _Var("")
        self._startup(app)  # autostart off: nothing to report
        app.start_udp_log()
        app.save_and_start_wavelog_gate()
        self.assertEqual(len(self.boxes), 2, "each manual start shows its own error")
        self.assertEqual(len(app.port_conflicts), 0)
        app.run_jobs()
        self.assertEqual(app.rendered, [])

    def test_later_autostart_conflict_gets_its_own_notice(self):
        app = self._app(_free_udp_port(), _free_tcp_port(), _free_tcp_port())
        self._startup(app)
        self.assertEqual(app.rendered, [])
        # Profile switch: the new profile's UDP port is busy.
        app._stop_udp_log_runtime(update_ui=False)
        holder, port = _busy_udp()
        self.addCleanup(holder.close)
        app.udp_log_port_var.set(str(port))
        app._autostart_udp_log()
        self.assertEqual([delay for delay, _ in app.jobs], [fpc.LATER_PORT_NOTICE_DELAY_MS])
        app.run_jobs()
        self.assertEqual(len(app.rendered), 1)
        self.assertIn(f"Port {port} (UDP Logging)", app.rendered[0][0])

    def test_retry_after_port_freed_clears_notice(self):
        holder, port = _busy_udp()
        app = self._app(port, _free_tcp_port(), _free_tcp_port())
        app.db.values["gate_qsy"] = app.db.values["gate_websocket"] = "0"
        self._startup(app)
        self.assertEqual(len(app.rendered), 1)
        holder.close()
        app._retry_port_conflicts()
        self.assertTrue(app.udp_log_receiver.running)
        self.assertEqual(len(app.rendered), 1)
        self.assertIsNone(app.port_conflict_banner)
        self.assertIn("wieder frei", app.status_var.get())

    def test_unguarded_start_adds_hint(self):
        holder, port = _busy_udp()
        self.addCleanup(holder.close)
        app = self._app(port, _free_tcp_port(), _free_tcp_port())
        app.db.values["gate_qsy"] = app.db.values["gate_websocket"] = "0"
        with mock.patch("feature_app_instance._unguarded_detail", "PermissionError()"):
            self._startup(app)
        self.assertIn("zweimal geöffnet", app.rendered[0][1])


@unittest.skipIf(not _HAS_DISPLAY, "no display for Tk")
class BannerTests(unittest.TestCase):
    def test_banner_follows_window_height(self):
        class Harness(PortConflictNoticeFeatureMixin, tk.Tk):
            def __init__(self):
                tk.Tk.__init__(self)
                self.closing = False
                self.language = "de"
                self.status_var = tk.StringVar(self)
                self.shell_header = tk.Frame(self)
                self.shell_header.pack(fill="x")

            def _tr(self, value):
                return str(value)

        app = Harness()
        try:
            app.geometry("900x580+0+0")
            app.update()
            with mock.patch.object(fpc, "write_startup_log"):
                app._init_port_conflict_feature()
                app._report_autostart_port_conflicts([NoticeTextTests.UDP])
                app._show_port_conflict_notice()
            self.assertFalse(app._port_notice_expanded)
            app.geometry("1280x800+0+0")
            for _ in range(5):
                app.update()
            self.assertTrue(app._port_notice_expanded)
            self.assertIsNotNone(app.port_conflict_banner)
        finally:
            app.destroy()

    def test_banner_in_header_and_dismiss(self):
        class Harness(PortConflictNoticeFeatureMixin, tk.Tk):
            def __init__(self):
                tk.Tk.__init__(self)
                self.closing = False
                self.language = "en"
                self.status_var = tk.StringVar(self)
                self.shell_header = tk.Frame(self)
                self.shell_header.pack(fill="x")

            def _tr(self, value):
                from ui_preferences import translate_text
                return translate_text(value, self.language)

        app = Harness()
        try:
            with mock.patch.object(fpc, "write_startup_log"):
                app._init_port_conflict_feature()
                app._report_autostart_port_conflicts([NoticeTextTests.UDP, NoticeTextTests.QSY])
                app._show_port_conflict_notice()
            banner = app.port_conflict_banner
            self.assertIsNotNone(banner)
            self.assertEqual(banner.grid_info()["row"], 1)
            texts = []

            def collect(widget):
                for child in widget.winfo_children():
                    try:
                        texts.append(str(child.cget("text")))
                    except tk.TclError:
                        pass
                    collect(child)

            collect(banner)
            self.assertTrue(any("2237 (UDP Logging)" in text for text in texts))
            self.assertIn("Dismiss", texts)
            # Unmapped/small window: compact (headline only) with "Details".
            self.assertIn("Details", texts)
            self.assertNotIn("Try again", texts)
            details = next(child for child in banner.winfo_children()[-1].winfo_children()
                           if child.cget("text") == "Details")
            details.invoke()
            banner = app.port_conflict_banner
            texts.clear()
            collect(banner)
            self.assertIn("Try again", texts)
            self.assertTrue(any("JTAlert/GridTracker/WaveLogGate" in text for text in texts))
            app._dismiss_port_conflict_notice()
            self.assertIsNone(app.port_conflict_banner)
            self.assertFalse(banner.winfo_exists())
        finally:
            app.destroy()


if __name__ == "__main__":
    unittest.main()
