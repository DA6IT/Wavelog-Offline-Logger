import os
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock
from xml.dom import minidom

import notifications


class ToastXmlTests(unittest.TestCase):
    def test_text_is_escaped_and_xml_stays_valid(self):
        xml = notifications.toast_xml('Neues QSO geloggt', 'DL1<A>&"B" · 20m · FT8', None)
        doc = minidom.parseString(xml)
        texts = [node.firstChild.nodeValue for node in doc.getElementsByTagName("text")]
        self.assertEqual(texts, ["Neues QSO geloggt", 'DL1<A>&"B" · 20m · FT8'])
        self.assertEqual(doc.getElementsByTagName("image"), [])

    def test_control_characters_are_removed(self):
        title, message = notifications.qso_notification_text({"call": "dl1\x00ab\x1b", "band": "20m\x07", "mode": "ft8"})
        self.assertEqual(message, "DL1AB · 20m · FT8")
        doc = minidom.parseString(notifications.toast_xml(title, "A\x00B\x0bC", None))
        self.assertEqual(doc.getElementsByTagName("text")[1].firstChild.nodeValue, "ABC")

    def test_logo_uses_file_uri(self):
        with tempfile.TemporaryDirectory() as tmp:
            icon = Path(tmp) / "a b&c.png"
            icon.write_bytes(b"png")
            doc = minidom.parseString(notifications.toast_xml("T", "M", icon))
            image = doc.getElementsByTagName("image")[0]
            self.assertEqual(image.getAttribute("placement"), "appLogoOverride")
            self.assertTrue(image.getAttribute("src").startswith("file:///"))
            self.assertIn("a%20b%26c.png", image.getAttribute("src"))


class IdentityTests(unittest.TestCase):
    def test_icon_copied_to_stable_data_dir_and_refreshed(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = notifications._stable_icon_copy(Path(tmp))
            self.assertEqual(target, Path(tmp) / "notification-icon.png")
            self.assertEqual(target.read_bytes(), notifications._resource_icon_png().read_bytes())
            target.write_bytes(b"old")
            notifications._stable_icon_copy(Path(tmp))
            self.assertEqual(target.read_bytes(), notifications._resource_icon_png().read_bytes())

    def test_registry_values_written_once(self):
        store: dict[str, str] = {}
        writes: list[str] = []

        class Key:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        fake = types.SimpleNamespace(
            HKEY_CURRENT_USER=1, KEY_READ=1, KEY_WRITE=2, REG_SZ=1,
            CreateKeyEx=lambda root, path, reserved, access: (
                self.assertEqual(path, "Software\\Classes\\AppUserModelId\\DA6IT.WavelogOfflineLogger") or Key()
            ),
            QueryValueEx=lambda key, name: (store[name], 1) if name in store else (_ for _ in ()).throw(OSError()),
            SetValueEx=lambda key, name, reserved, kind, value: (store.__setitem__(name, value), writes.append(name)),
        )
        with mock.patch.object(sys, "platform", "win32"), mock.patch.dict(sys.modules, {"winreg": fake}):
            self.assertTrue(notifications.register_windows_app_identity(Path("C:/x/icon.png")))
            self.assertTrue(notifications.register_windows_app_identity(Path("C:/x/icon.png")))
        self.assertEqual(store["DisplayName"], "DA6IT.de Wavelog Offline Logger")
        self.assertEqual(store["IconUri"], str(Path("C:/x/icon.png")))
        self.assertEqual(sorted(writes), ["DisplayName", "IconBackgroundColor", "IconUri"])

    def test_not_windows_registers_nothing(self):
        with mock.patch.object(sys, "platform", "linux"):
            self.assertFalse(notifications.register_windows_app_identity(None))


class WindowsToastTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        ps = Path(self.tmp.name) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        ps.parent.mkdir(parents=True)
        ps.write_bytes(b"")
        self.env = mock.patch.dict(os.environ, {"SystemRoot": self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_data_goes_through_environment_not_command_line(self):
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append((cmd, kwargs))
            return subprocess.CompletedProcess(cmd, 0)

        with mock.patch.object(notifications.subprocess, "run", fake_run):
            ok = notifications._notify_windows_toast("Neues QSO geloggt", "'; Remove-Item x; '", None)
        self.assertTrue(ok)
        cmd, kwargs = calls[0]
        self.assertNotIn("Remove-Item", " ".join(cmd))
        self.assertNotIn("-EncodedCommand", cmd)
        self.assertNotIn("Hidden", cmd)
        self.assertEqual(cmd[-2:], ["-Command", notifications._TOAST_COMMAND])
        self.assertTrue(cmd[0].endswith("powershell.exe"))
        self.assertIn("Remove-Item", kwargs["env"]["DA6IT_TOAST_XML"])
        self.assertEqual(kwargs["env"]["DA6IT_TOAST_AUMID"], "DA6IT.WavelogOfflineLogger")
        self.assertTrue(kwargs["creationflags"])

    def test_failure_reports_false(self):
        with mock.patch.object(notifications, "_toast_failures", 0):
            with mock.patch.object(notifications.subprocess, "run",
                                   return_value=subprocess.CompletedProcess([], 1)):
                self.assertFalse(notifications._notify_windows_toast("T", "M", None))
            for error in (OSError("blocked"), ValueError("embedded null character")):
                with mock.patch.object(notifications.subprocess, "run", side_effect=error):
                    self.assertFalse(notifications._notify_windows_toast("T", "M", None))

    def test_session_stops_trying_toasts_after_repeated_failures(self):
        with mock.patch.object(notifications, "_toast_failures", 0):
            with mock.patch.object(notifications.subprocess, "run",
                                   return_value=subprocess.CompletedProcess([], 1)):
                notifications._notify_windows_toast("T", "M", None)
                self.assertTrue(notifications._toast_usable())
                notifications._notify_windows_toast("T", "M", None)
            self.assertFalse(notifications._toast_usable())
            with mock.patch.object(notifications.sys, "platform", "win32"), \
                 mock.patch.object(notifications, "_identity_ready", True), \
                 mock.patch.object(notifications, "_notify_windows_toast") as toast, \
                 mock.patch.object(notifications, "_notify_windows_balloon") as balloon:
                notifications._notify_worker("T", "M", 1)
            toast.assert_not_called()
            balloon.assert_called_once()

    def test_success_resets_failure_count(self):
        with mock.patch.object(notifications, "_toast_failures", 1):
            with mock.patch.object(notifications.subprocess, "run",
                                   return_value=subprocess.CompletedProcess([], 0)):
                self.assertTrue(notifications._notify_windows_toast("T", "M", None))
            self.assertEqual(notifications._toast_failures, 0)

    def test_prefers_sysnative_for_32_bit_python(self):
        native = Path(self.tmp.name) / "Sysnative" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        native.parent.mkdir(parents=True)
        native.write_bytes(b"")
        self.assertEqual(notifications._powershell_exe(), str(native))

    def test_toast_command_is_constant_plain_script(self):
        command = notifications._TOAST_COMMAND
        self.assertNotIn("\n", command)
        self.assertNotIn('"', command)
        self.assertIn("CreateToastNotifier($env:DA6IT_TOAST_AUMID)", command)

    def test_worker_falls_back_to_balloon(self):
        with mock.patch.object(notifications.sys, "platform", "win32"), \
             mock.patch.object(notifications, "_identity_ready", True), \
             mock.patch.object(notifications, "_notify_windows_toast", return_value=False) as toast, \
             mock.patch.object(notifications, "_notify_windows_balloon") as balloon:
            notifications._notify_worker("T", "M", 42)
        toast.assert_called_once()
        balloon.assert_called_once()
        self.assertEqual(balloon.call_args.args[:3], ("T", "M", 42))

    def test_worker_uses_toast_when_it_works(self):
        with mock.patch.object(notifications.sys, "platform", "win32"), \
             mock.patch.object(notifications, "_identity_ready", True), \
             mock.patch.object(notifications, "_notify_windows_toast", return_value=True), \
             mock.patch.object(notifications, "_notify_windows_balloon") as balloon:
            notifications._notify_worker("T", "M", 42)
        balloon.assert_not_called()


class QueueTests(unittest.TestCase):
    def test_burst_is_bounded_and_serialised(self):
        gate = threading.Event()
        done = threading.Event()
        lock = threading.Lock()
        shown: list[str] = []
        active = [0, 0]  # current, max

        def slow(title, message, window_id):
            with lock:
                active[0] += 1
                active[1] = max(active[1], active[0])
            gate.wait(5)
            with lock:
                shown.append(message)
                active[0] -= 1
                if message == "DL9AA":
                    done.set()

        with mock.patch.object(notifications, "_notify_worker", slow), \
             mock.patch.object(notifications, "_queue", notifications.queue.Queue(maxsize=3)), \
             mock.patch.object(notifications, "_worker", None):
            for n in range(10):
                notifications.notify_qso_logged({"call": f"DL{n}AA"})
            gate.set()
            self.assertTrue(done.wait(5))
        self.assertEqual(active[1], 1)
        self.assertLessEqual(len(shown), 4)
        self.assertEqual(shown[-1], "DL9AA")

    def test_worker_exit_does_not_strand_new_item(self):
        """An item enqueued while the idle worker decides to stop is still shown."""
        shown = threading.Event()
        real_get = notifications.queue.Queue.get
        calls = [0]

        def get(self_q, timeout=None):
            calls[0] += 1
            if calls[0] == 1:
                # Simulate: timeout fired, then an item arrives before the
                # worker takes the lock.
                self_q.put_nowait(("T", "late", 0))
                raise notifications.queue.Empty
            return real_get(self_q, timeout=0.2)

        with mock.patch.object(notifications, "_notify_worker", lambda *a: shown.set()), \
             mock.patch.object(notifications, "_queue", notifications.queue.Queue(maxsize=3)), \
             mock.patch.object(notifications, "_worker", None), \
             mock.patch.object(notifications.queue.Queue, "get", get):
            worker = threading.Thread(target=notifications._notify_loop, daemon=True)
            notifications._worker = worker
            worker.start()
            self.assertTrue(shown.wait(3))
            worker.join(3)
            self.assertFalse(worker.is_alive())
            self.assertIsNone(notifications._worker)

    def test_disabled_does_nothing(self):
        with mock.patch.object(notifications, "_enqueue") as enqueue:
            notifications.notify_qso_logged({"call": "DL1AA"}, enabled=False)
        enqueue.assert_not_called()


class NonWindowsIdentityTests(unittest.TestCase):
    def test_prepare_identity_off_windows_only_copies_icon(self):
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(notifications.sys, "platform", "linux"), \
             mock.patch.object(notifications, "register_windows_app_identity") as register:
            notifications.prepare_app_identity(Path(tmp))
            self.assertTrue((Path(tmp) / "notification-icon.png").is_file())
            self.assertEqual(notifications._identity_icon, Path(tmp) / "notification-icon.png")
        register.assert_not_called()

    def test_balloon_icons_without_pillow_or_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            png = Path(tmp) / "notification-icon.png"
            png.write_bytes(notifications._resource_icon_png().read_bytes())
            with mock.patch.dict(sys.modules, {"PIL": None}):
                self.assertEqual(notifications._balloon_icons(png), (None, None))
            self.assertFalse((Path(tmp) / "notification-icon.ico.tmp").exists())
        self.assertEqual(notifications._balloon_icons(None), (None, None))

    def test_ico_written_atomically(self):
        with tempfile.TemporaryDirectory() as tmp:
            png = Path(tmp) / "notification-icon.png"
            png.write_bytes(notifications._resource_icon_png().read_bytes())
            ico = notifications._ensure_ico(png)
            self.assertEqual(ico.read_bytes()[:4], b"\x00\x00\x01\x00")
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()),
                             ["notification-icon.ico", "notification-icon.png"])


if __name__ == "__main__":
    unittest.main()
