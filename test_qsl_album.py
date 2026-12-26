from __future__ import annotations

import gc
import re
import tempfile
import threading
import time
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import feature_qsl_album as album
import online_services as osv
from logger_core import MetadataDB
from ui_preferences import ENGLISH

WIDTHS = {"date": 88, "time": 62, "call": 88, "operator": 82, "contest": 100, "band": 52, "mode": 60, "freq": 80, "rst": 62,
          "status": 88, "email_qsl": 78, "qrz": 52, "lotw": 52, "eqsl": 52, "clublog": 62, "dcl": 52}


class App(album.QslAlbumFeatureMixin):
    """The loader without widgets; ``after`` callbacks run in ``pump``."""

    language = "de"
    active_profile_id = "p"
    closing = False

    def __init__(self, folder, db):
        self.db, self.jobs, self.messages = db, [], []
        self.profile_manager = SimpleNamespace(profile_dir=lambda _pid: folder)
        self.status_var = SimpleNamespace(set=self.messages.append)
        self._init_qsl_album_feature()

    _tr = _online_t = staticmethod(lambda text: text)

    def _card_views_changed(self):
        pass

    def _cached_qso(self, local_id):
        return {"local_id": local_id, "call": "DL1ABC"}

    def after(self, _ms, callback):
        self.jobs.append(callback)
        return callback

    def pump(self, until, seconds=5):
        end = time.time() + seconds
        while time.time() < end and not until():
            while self.jobs:
                self.jobs.pop(0)()
            time.sleep(0.002)
        if not until():
            raise AssertionError("timeout")


class LoaderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.db = MetadataDB(self.folder / "m.db")
        self.addCleanup(self.db.close)
        osv.save_config(self.db, osv.ServiceConfig(osv.EQSL, True, username="DA6IT", secret="x"))
        self.app, self.loaded, self.wait, self.error = App(self.folder, self.db), [], 0.0, None
        self.parallel = threading.Semaphore(1)

        def fetch(_cfg, qso, folder, _http):
            self.assertTrue(self.parallel.acquire(blocking=False), "zwei Abrufe gleichzeitig")
            try:
                self.loaded.append(qso["local_id"])
                if self.error:
                    raise self.error
                folder.mkdir(exist_ok=True)
                (folder / f"{qso['local_id']}.png").write_bytes(b"x")
            finally:
                self.parallel.release()

        for patcher in (mock.patch.object(album, "fetch_eqsl_card", fetch),
                        mock.patch.object(album, "card_wait_seconds", lambda: self.wait)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def idle(self):
        return not self.app._card_busy_id and not self.app._card_next()

    def test_only_the_last_selected_card_is_requested(self):
        self.wait = 5.0
        for local_id in ("a", "b", "c"):
            self.app._card_request(local_id)
        self.assertEqual(self.loaded, [])
        self.assertEqual(self.app._card_state_text("c"), "Öffnet in 5 s")
        self.wait = 0.0
        self.app.pump(self.idle)
        self.assertEqual(self.loaded, ["c"])
        self.app._card_request("c")  # on disk now: never again
        self.assertEqual((self.app.jobs, self.loaded), ([], ["c"]))

    def test_album_queue_is_limited_and_one_by_one(self):
        self.wait = 5.0
        for index in range(album.QUEUE_LIMIT + 3):
            self.app._card_request(f"q{index}", queued=True)
        self.assertEqual(len(self.app._card_queue), album.QUEUE_LIMIT)
        self.assertTrue(self.app.messages)
        self.wait = 0.0
        self.app.pump(self.idle)
        self.assertEqual(self.loaded, [f"q{i}" for i in range(album.QUEUE_LIMIT)])

    def test_failed_card_is_not_requested_again_by_itself(self):
        self.error = osv.OnlineServiceError("Für dieses QSO liegt bei eQSL.cc keine Karte vor.")
        self.app._card_request("a")
        self.app.pump(self.idle)
        self.app._card_request("a")
        self.assertEqual(self.loaded, ["a"])
        self.assertIn("keine Karte", self.app._card_error("a"))
        self.error = None
        self.app._card_request("a", explicit=True)
        self.app.pump(self.idle)
        self.assertEqual((self.loaded, self.app._card_error("a")), (["a", "a"], ""))

    def test_refused_password_stops_everything(self):
        self.error = osv.OnlineAuthError("eQSL.cc: No match on Username/Password")
        self.wait = 5.0
        for local_id in ("a", "b", "c"):
            self.app._card_request(local_id, queued=True)
        self.wait = 0.0
        self.app.pump(self.idle)
        self.app._card_request("d")
        self.assertEqual(self.loaded, ["a"])

    def test_no_request_without_credentials_or_after_profile_change(self):
        self.wait = 5.0
        self.app._card_request("a")
        self.app._qsl_album_profile_changed()
        self.wait = 0.0
        while self.app.jobs:
            self.app.jobs.pop(0)()
        osv.save_config(self.db, osv.ServiceConfig(osv.EQSL, True))
        self.app._card_request("b", explicit=True)
        self.assertEqual(self.loaded, [])


class LayoutTests(unittest.TestCase):
    def test_columns_give_way_step_by_step(self):
        total = sum(WIDTHS.values())
        self.assertEqual(album.preview_layout(total + 500, WIDTHS), (album.PANEL_MAX, ()))
        width, hidden = album.preview_layout(1070, WIDTHS)
        self.assertGreaterEqual(width, album.PANEL_MIN)
        self.assertEqual(hidden, album.SPARE_COLUMNS[:len(hidden)])
        self.assertEqual(album.preview_layout(600, WIDTHS), (0, ()))

    def test_confirmed_rows(self):
        row = lambda lid, state: (lid, "", tuple("" for _ in range(album.ROW_EQSL)) + (state, "", ""))  # noqa: E731
        self.assertEqual(album.confirmed_ids([row("a", "✓"), row("b", "↑"), row("", "✓"), row("c", "✓")]), ["a", "c"])
        self.assertEqual(list(WIDTHS)[album.ROW_EQSL], "eqsl")

    def test_texts_are_translated(self):
        source = Path(album.__file__).read_text(encoding="utf-8")
        for text in re.findall(r'self\._tr\(\s*"([^"]+)"', source):
            self.assertIn(text, ENGLISH)

    def test_envelope_draws(self):
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("no display")
        try:
            canvas = tk.Canvas(root)
            album.draw_envelope(canvas, 0, 0, 200, 130, "DL1ABC", "Wartet")
            texts = [canvas.itemcget(i, "text") for i in canvas.find_all() if canvas.type(i) == "text"]
            self.assertEqual(texts, ["DL1ABC", "Wartet"])
        finally:
            root.destroy()
            gc.collect()


if __name__ == "__main__":
    unittest.main()
