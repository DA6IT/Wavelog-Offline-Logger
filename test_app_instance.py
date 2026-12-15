"""Single-instance guard and taskbar relaunch properties (v0.25)."""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

import feature_app_instance as fai
import notifications

ROOT = Path(__file__).resolve().parent


def _child_env(data_root: Path, **extra: str) -> dict[str, str]:
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    # app_data_dir() of every platform points into the scratch folder.
    env.update({
        "HOME": str(data_root), "USERPROFILE": str(data_root),
        "XDG_DATA_HOME": str(data_root), "LOCALAPPDATA": str(data_root),
        "PYTHONDONTWRITEBYTECODE": "1",
    })
    env.pop("WAVELOG_LAUNCHER_PID", None)
    env.update(extra)
    return env


def _app_data(data_root: Path) -> Path:
    if sys.platform == "darwin":
        return data_root / "Library" / "Application Support" / "AFU-Tools" / "WavelogOfflineLogger"
    return data_root / "AFU-Tools" / "WavelogOfflineLogger"


# First instance: claims, reports, then waits for one activation request.
_OWNER_SCRIPT = textwrap.dedent("""
    import sys, time
    sys.path.insert(0, sys.argv[1])
    import feature_app_instance as fai
    from logger_core import app_data_dir
    claim = fai.claim_single_instance(app_data_dir(), wait_for_owner=0)
    print("STATUS", claim.status, flush=True)
    mode = sys.argv[2]
    if mode == "closing":
        claim.guard.mark_closing()
        print("CLOSING", flush=True)
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if mode == "hold":
            time.sleep(0.1)
            continue
        if claim.guard.take_activation_request():
            print("ACTIVATED", flush=True)
            break
        time.sleep(0.05)
    claim.guard.release()
""")


class _Owner:
    def __init__(self, data_root: Path, mode: str = "wait"):
        self.proc = subprocess.Popen(
            [sys.executable, "-c", _OWNER_SCRIPT, str(ROOT), mode],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            env=_child_env(data_root), cwd=str(ROOT),
        )
        line = self.proc.stdout.readline().strip()
        if line != "STATUS primary":
            self.proc.kill()
            raise AssertionError(f"owner did not start: {line!r} {self.proc.stderr.read()}")
        if mode == "closing":
            assert self.proc.stdout.readline().strip() == "CLOSING"

    def finish(self, timeout: float = 30) -> str:
        out, _err = self.proc.communicate(timeout=timeout)
        return out

    def kill(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.communicate(timeout=10)


class InstanceLockTests(unittest.TestCase):
    def test_second_acquire_fails_until_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = fai.InstanceLock(Path(tmp) / fai.LOCK_FILE_NAME)
            second = fai.InstanceLock(Path(tmp) / fai.LOCK_FILE_NAME)
            self.assertTrue(first.acquire())
            self.assertTrue(first.held)
            self.assertFalse(second.acquire())
            self.assertFalse(second.held)
            first.release()
            self.assertTrue(second.acquire())
            second.release()

    def test_guard_release_frees_lock_and_removes_own_info(self):
        with tempfile.TemporaryDirectory() as tmp:
            claim = fai.claim_single_instance(Path(tmp), wait_for_owner=0)
            self.assertEqual(claim.status, "primary")
            info_path = Path(tmp) / fai.INFO_FILE_NAME
            self.assertTrue(info_path.is_file())
            claim.guard.release()
            claim.guard.release()  # idempotent (atexit + explicit)
            self.assertFalse(info_path.exists())
            again = fai.claim_single_instance(Path(tmp), wait_for_owner=0)
            self.assertEqual(again.status, "primary")
            again.guard.release()

    def test_unexpected_lock_error_starts_unguarded(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "does-not-exist"
            claim = fai.claim_single_instance(missing, wait_for_owner=0)
            self.assertEqual(claim.status, "unguarded")
            self.assertFalse(claim.should_exit)

    def test_killed_owner_leaves_no_stale_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            owner = _Owner(Path(tmp), mode="hold")
            data_dir = _app_data(Path(tmp))
            blocked = fai.InstanceLock(data_dir / fai.LOCK_FILE_NAME)
            self.assertFalse(blocked.acquire())
            owner.kill()  # crash: no release(), info file stays behind
            self.assertTrue((data_dir / fai.INFO_FILE_NAME).is_file())
            claim = fai.claim_single_instance(data_dir, wait_for_owner=5)
            self.assertEqual(claim.status, "primary")
            claim.guard.release()


class InstanceIpcTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.guard = fai.InstanceGuard(Path(self.tmp.name))

    def tearDown(self):
        self.guard.release()
        self.tmp.cleanup()

    def _request(self, **overrides) -> bytes:
        payload = {"protocol": "wol-instance-1", "command": "activate", "token": self.guard.token}
        payload.update(overrides)
        return json.dumps(payload).encode("utf-8")

    def test_valid_token_registers_one_activation(self):
        self.assertEqual(self.guard.answer_for(self._request()), "ok")
        self.assertTrue(self.guard.take_activation_request())
        self.assertFalse(self.guard.take_activation_request())

    def test_wrong_or_missing_token_is_denied(self):
        for raw in (
            self._request(token="0" * 32),
            self._request(token=None),
            self._request(protocol="other"),
            self._request(command="quit"),
            b"not json",
            b"\xff\xfe",
            b"[]",
        ):
            self.assertEqual(self.guard.answer_for(raw), "denied", raw)
        self.assertFalse(self.guard.take_activation_request())

    def test_closing_instance_answers_closing(self):
        self.guard.mark_closing()
        self.assertEqual(self.guard.answer_for(self._request()), "closing")
        self.assertFalse(self.guard.take_activation_request())

    def test_socket_round_trip_binds_loopback_only(self):
        self.assertTrue(self.guard.lock.acquire())
        self.guard.start_server()
        self.assertEqual(self.guard._server.getsockname()[0], "127.0.0.1")
        info = fai.read_instance_info(self.guard.info_path)
        self.assertEqual(info["port"], self.guard.port)
        self.assertEqual(fai.request_activation(info), "ok")
        self.assertEqual(fai.request_activation(dict(info, token="bad")), "denied")
        deadline = time.monotonic() + 2
        while not self.guard.take_activation_request():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)

    def test_trickling_client_cannot_block_the_server(self):
        """One byte per interval must hit the overall deadline, not hold the server."""
        import socket
        self.assertTrue(self.guard.lock.acquire())
        self.guard.start_server()
        info = fai.read_instance_info(self.guard.info_path)
        slow = socket.create_connection(("127.0.0.1", info["port"]), timeout=5)
        try:
            started = time.monotonic()
            # Keep trickling; the server must drop us after ~2 s overall.
            closed = False
            for _ in range(12):
                try:
                    slow.sendall(b"{")
                except OSError:
                    closed = True
                    break
                time.sleep(0.5)
                slow.settimeout(0.01)
                try:
                    if slow.recv(16) == b"":
                        closed = True
                        break
                except socket.timeout:
                    pass
                except OSError:
                    closed = True
                    break
            self.assertTrue(closed, "server kept a trickling client open")
            self.assertLess(time.monotonic() - started, 5)
        finally:
            slow.close()
        self.assertEqual(fai.request_activation(info), "ok")

    def test_read_line_has_an_overall_deadline(self):
        class Trickle:
            def __init__(self):
                self.timeouts = []

            def settimeout(self, value):
                self.timeouts.append(value)

            def recv(self, _size):
                time.sleep(0.05)
                return b"x"

        conn = Trickle()
        import socket
        with self.assertRaises(socket.timeout):
            fai._read_line(conn, total_timeout=0.2)
        self.assertTrue(all(value <= 0.2 for value in conn.timeouts))

    def test_info_replace_retries_on_sharing_violation(self):
        self.assertTrue(self.guard.lock.acquire())
        real_replace = os.replace
        calls = []

        def flaky(src, dst):
            calls.append(1)
            if len(calls) < 3:
                raise PermissionError(32, "sharing violation")
            return real_replace(src, dst)

        from unittest import mock
        with mock.patch.object(fai.os, "replace", flaky):
            self.guard.start_server()
        self.assertEqual(len(calls), 3)
        self.assertEqual(fai.read_instance_info(self.guard.info_path)["port"], self.guard.port)
        leftovers = [p.name for p in Path(self.tmp.name).iterdir() if p.name.endswith(".tmp")]
        self.assertEqual(leftovers, [])

    def test_info_file_validation(self):
        path = Path(self.tmp.name) / "info.json"
        good = {"protocol": "wol-instance-1", "pid": 12, "port": 4000, "token": "abc"}
        path.write_text(json.dumps(good), encoding="utf-8")
        self.assertEqual(fai.read_instance_info(path), good)
        for bad in (dict(good, port=0), dict(good, port="1"), dict(good, pid=-1), dict(good, token=""),
                    dict(good, protocol="x")):
            path.write_text(json.dumps(bad), encoding="utf-8")
            self.assertIsNone(fai.read_instance_info(path))
        path.write_text("{", encoding="utf-8")
        self.assertIsNone(fai.read_instance_info(path))

    def test_lock_held_without_answer_gives_up(self):
        holder = fai.InstanceLock(Path(self.tmp.name) / fai.LOCK_FILE_NAME)
        self.assertTrue(holder.acquire())
        try:
            claim = fai.claim_single_instance(Path(self.tmp.name), wait_for_owner=0.3, poll_interval=0.05)
        finally:
            holder.release()
        self.assertEqual(claim.status, "no_answer")
        self.assertTrue(claim.should_exit)
        self.assertIsNone(claim.guard)


class TwoProcessTests(unittest.TestCase):
    def test_second_app_start_activates_first_and_exits_before_opening_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            owner = _Owner(Path(tmp))
            try:
                second = subprocess.run(
                    [sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import app; "
                     "app._claim_or_hand_over(); print('STARTED')", str(ROOT)],
                    capture_output=True, text=True, timeout=60, cwd=str(ROOT),
                    env=_child_env(Path(tmp), WAVELOG_LAUNCHER_PID="4242"),
                )
                out = owner.finish()
            finally:
                owner.kill()
            self.assertEqual(second.returncode, fai.ALREADY_RUNNING_EXIT_CODE, second.stderr)
            self.assertNotIn("STARTED", second.stdout)
            self.assertIn("ACTIVATED", out)
            data_dir = _app_data(Path(tmp))
            created = sorted(p.name for p in data_dir.iterdir())
            # Nothing but the guard files and the startup log: no profile,
            # no metadata.db, no logbook, no app identity icon.
            self.assertTrue(set(created) <= {fai.LOCK_FILE_NAME, fai.INFO_FILE_NAME, "startup.log"}, created)

    def test_second_start_without_launcher_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            owner = _Owner(Path(tmp))
            try:
                second = subprocess.run(
                    [sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import app; "
                     "app._claim_or_hand_over(); print('STARTED')", str(ROOT)],
                    capture_output=True, text=True, timeout=60, cwd=str(ROOT), env=_child_env(Path(tmp)),
                )
                owner.finish()
            finally:
                owner.kill()
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertNotIn("STARTED", second.stdout)

    def test_second_start_while_first_closes_reports_closing(self):
        with tempfile.TemporaryDirectory() as tmp:
            owner = _Owner(Path(tmp), mode="closing")
            try:
                claim = fai.claim_single_instance(_app_data(Path(tmp)), wait_for_owner=5)
            finally:
                owner.kill()
            self.assertEqual(claim.status, "closing")
            self.assertTrue(claim.should_exit)

    def test_exit_code_only_under_launcher(self):
        self.assertEqual(fai.already_running_exit_code({}), 0)
        self.assertEqual(fai.already_running_exit_code({"WAVELOG_LAUNCHER_PID": "17"}), 75)
        go = (ROOT / "bootstrap_windows.go").read_text(encoding="utf-8")
        self.assertIn(f"alreadyRunningExitCode = {fai.ALREADY_RUNNING_EXIT_CODE}", go)

    def test_message_texts_are_translated(self):
        self.assertIn("läuft bereits", fai.second_start_message("no_answer", "de"))
        self.assertIn("already running", fai.second_start_message("no_answer", "en"))
        self.assertIn("closing", fai.second_start_message("closing", "en"))


class MixinTests(unittest.TestCase):
    def test_poll_brings_window_front_once_per_request(self):
        guard = fai.InstanceGuard(Path(tempfile.gettempdir()))
        calls, scheduled = [], []
        fake = SimpleNamespace(
            _instance_guard=guard, closing=False, _interface_built=True,
            _bring_main_window_to_front=lambda: calls.append("front"),
            after=lambda ms, fn: scheduled.append(ms), _poll_instance_activation=None,
        )
        guard._activation_requests = 2
        fai.AppInstanceFeatureMixin._poll_instance_activation(fake)
        fai.AppInstanceFeatureMixin._poll_instance_activation(fake)
        self.assertEqual(calls, ["front"])
        self.assertEqual(scheduled, [300, 300])
        fake.closing = True
        fai.AppInstanceFeatureMixin._poll_instance_activation(fake)
        self.assertEqual(scheduled, [300, 300])

    def test_close_sequence_marks_instance_closing(self):
        from feature_lifecycle import LifecycleFeatureMixin

        guard = fai.InstanceGuard(Path(tempfile.gettempdir()))
        fake = SimpleNamespace(
            closing=False, _qso_write_running=True, status_var=SimpleNamespace(set=lambda text: None),
            after=lambda ms, fn: None, _instance_guard=guard, _begin_close_sequence=None,
        )
        fake._mark_instance_closing = lambda: fai.AppInstanceFeatureMixin._mark_instance_closing(fake)
        LifecycleFeatureMixin._begin_close_sequence(fake)
        self.assertTrue(guard.closing)

    def test_bring_to_front_restores_hidden_or_minimised_window(self):
        import tkinter as tk

        class Window(fai.AppInstanceFeatureMixin, tk.Tk):
            closing = False

        try:
            window = Window()
        except tk.TclError as exc:  # pragma: no cover - no display
            self.skipTest(str(exc))
        try:
            window.geometry("200x120")
            window.update()
            window.withdraw()
            window.update()
            window.deiconify()
            window.update()
            if window.state() != "normal":  # e.g. Windows over SSH: no interactive desktop
                self.skipTest("this session cannot map windows")
            window.withdraw()
            window.update()
            window._bring_main_window_to_front()
            window.update()
            self.assertEqual(window.state(), "normal")
            window.iconify()
            window.update()
            if window.state() == "iconic":  # X servers without a window manager ignore iconify
                window._bring_main_window_to_front()
                window.update()
                self.assertEqual(window.state(), "normal")
        finally:
            window.destroy()


class TaskbarRelaunchTests(unittest.TestCase):
    def test_property_values_and_order(self):
        launcher = Path(r"C:\Users\Test User\Downloads\Wavelog Logger.exe")
        values = notifications.window_relaunch_properties(launcher)
        self.assertEqual([pid for pid, _ in values], [2, 4, 3, 5])
        self.assertEqual(dict(values), {
            2: f'"{launcher}"',
            3: f"{launcher},0",
            4: "DA6IT.de Wavelog Offline Logger",
            5: notifications.APP_USER_MODEL_ID,
        })

    def test_com_structures_match_windows_layout(self):
        pointer = ctypes.sizeof(ctypes.c_void_p)
        self.assertEqual(ctypes.sizeof(notifications._PropVariant), 24 if pointer == 8 else 16)
        self.assertEqual(notifications._PropVariant.data.offset, 8)
        self.assertEqual(ctypes.sizeof(notifications._PropertyKey), 20)
        guid = notifications._ComGuid.parse(notifications._PKEY_APPUSERMODEL_FMTID)
        self.assertEqual((guid.Data1, guid.Data2, guid.Data3), (0x9F4C2855, 0x9F79, 0x4B39))
        self.assertEqual(bytes(guid.Data4), bytes.fromhex("A8D0E1D42DE1D5F3"))  # pragma: allowlist secret (public PKEY_AppUserModel GUID)

    def test_skips_without_launcher(self):
        self.assertFalse(notifications.set_window_relaunch_properties(1234, None))
        self.assertFalse(notifications.set_window_relaunch_properties(1234, Path("/nonexistent/x.exe")))
        self.assertFalse(notifications.set_window_relaunch_properties(0, Path(sys.executable)))

    @unittest.skipUnless(sys.platform == "win32", "Windows shell property store")
    def test_window_properties_round_trip_on_windows(self):
        import tkinter as tk

        root = tk.Tk()
        try:
            root.geometry("120x80+-4000+-4000")
            root.update()
            hwnd = int(root.wm_frame(), 16)
            launcher = Path(sys.executable)
            self.assertTrue(notifications.set_window_relaunch_properties(hwnd, launcher))
            self.assertEqual(notifications.read_window_app_properties(hwnd), {
                2: f'"{launcher}"', 3: f"{launcher},0",
                4: notifications.APP_DISPLAY_NAME, 5: notifications.APP_USER_MODEL_ID,
            })
            self.assertTrue(notifications.clear_window_relaunch_properties(hwnd))
            self.assertEqual(notifications.read_window_app_properties(hwnd), {2: None, 3: None, 4: None, 5: None})
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
