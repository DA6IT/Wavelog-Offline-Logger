from __future__ import annotations

import ast
import gc
import re
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import feature_online_services as fos
import online_services as osv
from logger_core import LogStore, MetadataDB, ProfileManager


def qso(lid, **extra):
    return {"local_id": lid, "call": "DL1ABC", "qso_date": "2026-12-20", "time_on": "120000", "band": "20m",
            "mode": "FT8", "station_call": "DA6IT", "adif_extra": {}, **extra}


class FakeApp(fos.OnlineServicesFeatureMixin):
    """The mixin without Tk; ``after`` runs callbacks in ``pump``."""

    language = "de"
    active_profile_id = "p"

    def __init__(self, store, db):
        self.store, self.db = store, db
        self.closing = self.close_requested = self.sync_busy = self.sync_is_automatic = False
        self.sync_operation = ""
        self.status_var = SimpleNamespace(set=lambda text: None)
        self.jobs, self.refreshed, self.closed = [], 0, 0
        self.external_enrichment_pending = {}
        self._init_online_services_feature()

    def after(self, _ms, callback):
        self.jobs.append(callback)

    def pump(self, until, seconds=5):
        end = time.time() + seconds
        while time.time() < end and not until():
            while self.jobs:
                self.jobs.pop(0)()
            time.sleep(0.005)
        if not until():
            raise AssertionError("timeout")

    def refresh_qsos(self):
        self.refreshed += 1

    def _wait_profile_index(self):
        pass

    def _begin_close_sequence(self):
        self.closed += 1

    def configure_online_services(self):
        self.configured = True


class RunTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = LogStore(Path(tmp.name) / "log", "p")
        self.db = MetadataDB(Path(tmp.name) / "m.db")
        self.addCleanup(self.db.close)
        self.db.set_setting("station_call", "DA6IT")
        self.store.add_many([qso("a")])
        self.db.reconcile_index(self.store.scan())
        self.app = FakeApp(self.store, self.db)
        self.calls = []
        self.reply = lambda url: (200, b"RESULT=OK&COUNT=1") if len(self.calls) == 1 else (200, b"RESULT=FAIL&COUNT=0")

        def http(_self, url, **_kwargs):
            self.calls.append(url)
            return self.reply(url)

        self.boxes = mock.Mock()
        self.boxes.askyesno.return_value = True
        for patcher in (mock.patch.object(osv.Http, "__call__", http), mock.patch.object(fos, "messagebox", self.boxes),
                        mock.patch.object(fos, "write_startup_log")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def enable(self, service=osv.QRZ, **kwargs):
        osv.save_config(self.db, osv.ServiceConfig(service, True, username="u", secret="s", **kwargs))

    def test_manual_run_asks_uploads_and_reports(self):
        self.enable()
        self.app.sync_online_services_now()
        self.assertTrue(self.app.sync_busy)
        self.app.pump(lambda: self.boxes.showinfo.called)
        self.assertIn("QRZ.com: 1", self.boxes.askyesno.call_args[0][1])
        self.assertIn("1 hochgeladen", self.boxes.showinfo.call_args[0][1])
        self.assertEqual((self.app.refreshed, self.app.sync_busy, self.app.sync_operation), (1, False, ""))

    def test_no_only_fetches_confirmations(self):
        self.boxes.askyesno.return_value = False
        self.reply = lambda url: (200, b"RESULT=FAIL&COUNT=0")
        self.enable()
        self.app.sync_online_services_now()
        self.app.pump(lambda: self.boxes.showinfo.called)
        self.assertEqual(osv.ServiceStateStore(self.db).rows(osv.QRZ), {})
        self.assertEqual(len(self.calls), 1)

    def test_wavelog_profile_never_uploads(self):
        self.enable()
        self.db.set_setting("wavelog_url", "https://log.example")
        self.db.set_token("t")
        self.reply = lambda url: (200, b"RESULT=FAIL&COUNT=0")
        self.app.sync_online_services_now()
        self.app.pump(lambda: self.boxes.showinfo.called)
        self.assertFalse(self.boxes.askyesno.called)
        self.assertIn("Upload übernimmt Wavelog", self.boxes.showinfo.call_args[0][1])
        self.assertEqual(osv.ServiceStateStore(self.db).rows(osv.QRZ), {})

    def test_automatic_run_is_quiet_and_pauses_on_bad_credentials(self):
        self.enable()
        self.app._maybe_online_auto_run()
        self.assertFalse(self.app.sync_busy)  # off by default
        self.db.set_setting("online_auto", "1")
        self.reply = lambda url: (200, b"RESULT=AUTH&REASON=invalid api key")
        self.app._maybe_online_auto_run()
        self.app.pump(lambda: not self.app.sync_busy)
        self.assertTrue(osv.service_paused(self.db, osv.QRZ, "up") and osv.service_paused(self.db, osv.QRZ, "down"))
        self.assertFalse(self.boxes.showwarning.called or self.boxes.showinfo.called or self.boxes.askyesno.called)
        count = len(self.calls)
        self.app.online_auto_last_upload = 0.0
        self.app._maybe_online_auto_run()
        self.assertFalse(self.app.sync_busy)
        self.assertEqual(len(self.calls), count)

    def test_close_during_run_continues_shutdown(self):
        self.enable()
        self.app._start_online_run([osv.QRZ], [osv.QRZ], [], manual=False)
        self.app.close_requested = True
        self.app.pump(lambda: self.app.closed == 1)
        self.assertEqual(osv.ServiceStateStore(self.db).rows(osv.QRZ)["a"]["upload"], "sent")

    def test_wavelog_push_is_requested_again_after_the_run(self):
        self.enable()
        self.app._request_auto_sync = mock.Mock()
        self.app._start_online_run([osv.QRZ], [osv.QRZ], [], manual=False)
        self.app.pump(lambda: not self.app.sync_busy)
        self.app._request_auto_sync.assert_called_once_with()

    def test_failed_download_is_tried_again_soon(self):
        self.enable()
        self.reply = lambda url: (500, b"")
        self.app._start_online_run([osv.QRZ], [], [osv.QRZ], manual=False)
        self.app.pump(lambda: not self.app.sync_busy)
        self.assertEqual(self.db.get_setting("online_last_download", ""), "")
        self.reply = lambda url: (200, b"RESULT=FAIL&COUNT=0")
        self.app._start_online_run([osv.QRZ], [], [osv.QRZ], manual=False)
        self.app.pump(lambda: not self.app.sync_busy)
        self.assertNotEqual(self.db.get_setting("online_last_download", ""), "")

    def test_nothing_enabled_opens_settings(self):
        self.app.sync_online_services_now()
        self.assertTrue(self.app.configured)
        self.assertEqual(self.calls, [])


class PanelTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        self.root.withdraw()
        self.addCleanup(self._drop_root)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = MetadataDB(Path(tmp.name) / "m.db")
        self.addCleanup(self.db.close)

    def _drop_root(self):
        # Free every Tk variable here in the main thread.  Otherwise the
        # garbage collector may do it inside a later test's worker thread.
        self.root.destroy()
        self.root = None
        gc.collect()

    def test_defaults_roundtrip_and_validation(self):
        panel = fos.OnlineServicesPanel(self.root, self.db)
        for service in osv.SERVICES:
            self.assertFalse(panel.vars[service]["enabled"].get())
            self.assertEqual(panel.vars[service]["since"].get(), osv.today_utc())
        panel.save_to_db(self.db)
        self.assertEqual(self.db.get_setting("online_qrz_enabled", ""), "")  # untouched stays unconfigured
        panel.vars[osv.EQSL]["enabled"].set(True)
        panel.vars[osv.EQSL]["username"].set(" DA6IT ")
        panel.vars[osv.EQSL]["secret"].set(" mit leer ")
        panel.vars[osv.EQSL]["since"].set("")
        panel.save_to_db(self.db)
        panel.reload(self.db)
        cfg = osv.load_config(self.db, osv.EQSL)
        self.assertEqual((cfg.enabled, cfg.username, cfg.secret, cfg.since), (True, "DA6IT", " mit leer ", ""))
        self.assertEqual(panel.vars[osv.EQSL]["since"].get(), "")
        panel.vars[osv.QRZ]["since"].set("31.12.2026")
        with self.assertRaises(ValueError):
            panel.save_to_db(self.db)

    def test_new_callsign_asks_before_reusing_an_account(self):
        self.db.set_setting("station_call", "DA6IT")
        panel = fos.OnlineServicesPanel(self.root, self.db)
        panel.vars[osv.EQSL]["enabled"].set(True)
        panel.save_to_db(self.db)
        self.db.set_setting("station_call", "DK0GN")
        with mock.patch.object(fos, "messagebox") as boxes:
            boxes.askyesno.return_value = False
            panel.save_to_db(self.db)
        self.assertFalse(osv.load_config(self.db, osv.EQSL).enabled)

    def test_wavelog_note_follows_profile(self):
        panel = fos.OnlineServicesPanel(self.root, self.db)
        self.assertEqual(panel.wavelog_note.grid_info(), {})
        self.db.set_setting("wavelog_url", "https://log.example")
        self.db.set_token("t")
        panel.reload(self.db)
        self.assertNotEqual(panel.wavelog_note.grid_info(), {})


class IntegrationTests(unittest.TestCase):
    def test_every_german_panel_text_has_a_translation(self):
        texts = set(fos._HELP.values()) | {label for fields in fos._FIELDS.values() for _n, label, _h in fields}
        self.assertEqual({t for t in texts if t not in fos.ONLINE_ENGLISH}, set())

    def test_service_messages_are_translated(self):
        """Every message constant of the core module gets an English text."""
        tree = ast.parse((Path(__file__).resolve().parent / "online_services.py").read_text(encoding="utf-8"))
        texts = list(osv._TQSL_ERRORS.values())
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "").endswith("Error") and node.args:
                for part in ast.walk(node.args[0]):
                    if isinstance(part, ast.JoinedStr):
                        texts.append("".join(v.value if isinstance(v, ast.Constant) else "X" for v in part.values))
                    elif isinstance(part, ast.Constant) and isinstance(part.value, str) and " " in part.value.strip():
                        texts.append(part.value)
        german = re.compile(r"[äöüÄÖÜß]|\b(nicht|hat|wurde|konnte|fehlt|bitte|ist|und|keine?|mit|zu|von|der|das|die)\b")
        left = {t: fos.online_text(t, "en") for t in texts if german.search(fos.online_text(t, "en"))}
        # Fragments of f-strings are covered by the joined text above.
        whole = {t for t in left if not any(t != other and t in other for other in texts)}
        self.assertEqual({t: left[t] for t in whole}, {})

    def test_windows_bootstrap_ships_the_modules(self):
        source = (Path(__file__).resolve().parent / "bootstrap_windows.go").read_text(encoding="utf-8")
        for name in ("online_services.py", "clublog_key.py"):
            self.assertIn(f"//go:embed {name}", source)
            self.assertEqual(source.count(f'"{name}"'), 3, name)

    def test_profile_copy_leaves_marks_and_automation_behind(self):
        with tempfile.TemporaryDirectory() as folder:
            manager = ProfileManager(Path(folder))
            first = manager.create("A")
            db = MetadataDB(manager.metadata_path(first["id"]))
            for key, value in (("online_auto", "1"), ("online_last_download", "5"), ("online_lotw_since_mark:DA6IT:X:", "2026"),
                               ("online_lotw_enabled", "1"), ("online_lotw_paused_up", "1"),
                               ("online_lotw_username", "u")):
                db.set_setting(key, value)
            db.close()
            copy = MetadataDB(manager.metadata_path(manager.create("B", duplicate_from=first["id"])["id"]))
            try:
                self.assertEqual(copy.get_setting("online_lotw_username", ""), "u")
                for key in ("online_auto", "online_last_download", "online_lotw_since_mark:DA6IT:X:",
                            "online_lotw_enabled", "online_lotw_paused_up"):
                    self.assertEqual(copy.get_setting(key, ""), "", key)
            finally:
                copy.close()

    def test_statistics_count_direct_confirmations(self):
        from feature_stats_data import compute_extended_stats
        q = qso("a", gridsquare="JN58TD", my_gridsquare="JO31EJ")
        for direct, expected in (({}, False), ({"a": {"lotw": "confirmed"}}, True), ({"a": {"lotw": "sent"}}, False)):
            points = compute_extended_stats([q], direct_qsl=direct)["map"]["points"]
            self.assertEqual(bool(points[0]["confirmed"]), expected)


if __name__ == "__main__":
    unittest.main()
