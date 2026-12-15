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
        self.assertIn("-EncodedCommand", cmd)
        self.assertIn("Remove-Item", kwargs["env"]["DA6IT_TOAST_XML"])
        self.assertEqual(kwargs["env"]["DA6IT_TOAST_AUMID"], "DA6IT.WavelogOfflineLogger")
        self.assertTrue(kwargs["creationflags"])

    def test_failure_reports_false(self):
        with mock.patch.object(notifications.subprocess, "run",
                               return_value=subprocess.CompletedProcess([], 1)):
            self.assertFalse(notifications._notify_windows_toast("T", "M", None))
        with mock.patch.object(notifications.subprocess, "run", side_effect=OSError("blocked")):
            self.assertFalse(notifications._notify_windows_toast("T", "M", None))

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
        shown: list[str] = []
        running = []
        max_parallel = [0]

        def slow(title, message, window_id):
            running.append(1)
            max_parallel[0] = max(max_parallel[0], len(running))
            gate.wait(5)
            shown.append(message)
            running.pop()

        with mock.patch.object(notifications, "_notify_worker", slow):
            for n in range(10):
                notifications.notify_qso_logged({"call": f"DL{n}AA"})
            gate.set()
            deadline = threading.Event()
            for _ in range(100):
                if notifications._queue.empty() and not running:
                    break
                deadline.wait(0.05)
        self.assertEqual(max_parallel[0], 1)
        self.assertLessEqual(len(shown), 4)
        self.assertEqual(shown[-1], "DL9AA")

    def test_disabled_does_nothing(self):
        with mock.patch.object(notifications, "_enqueue") as enqueue:
            notifications.notify_qso_logged({"call": "DL1AA"}, enabled=False)
        enqueue.assert_not_called()


if __name__ == "__main__":
    unittest.main()
