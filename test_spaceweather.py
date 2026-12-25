"""Funkwetter (HamQSL / N0NBH, v0.26): parser, day/night, QSO fields, offline, timer, header."""
from __future__ import annotations

import ast
import gc
import io
import json
import os
import tempfile
import time
import tkinter as tk
import unittest
from contextlib import ExitStack, redirect_stderr
from datetime import datetime, timezone
from pathlib import Path
from tkinter import messagebox, ttk
from types import SimpleNamespace
from unittest import mock

import feature_spaceweather as fs
import notifications
from feature_spaceweather import (
    SpaceWeatherFeatureMixin, data_is_fresh, fill_qso_indices, is_daytime, load_spaceweather_cache,
    parse_hamqsl, parse_hamqsl_time, qso_index_fields, store_spaceweather_cache, tooltip_model,
)
from logger_core import local_patch_payload, local_to_wavelog, qso_hash, remote_hash
from ui_preferences import UiPreferences, load_ui_preferences, save_ui_preferences

# Live sample of https://www.hamqsl.com/solarxml.php, fetched 25 Dec 2026 00:12 GMT.
SAMPLE_XML = (
    '<?xml version="1.0" encoding="UTF-8" ?>\r\n<solar>\r\n\t<solardata>\r\n'
    '\t\t<source url="http://www.hamqsl.com/solar.html">N0NBH</source>\r\n'
    '\t\t<updated> 25 Dec 2026 0012 GMT</updated>\r\n\t\t<solarflux>92</solarflux>\r\n'
    '\t\t<aindex> 44</aindex>\r\n\t\t<kindex> 5</kindex>\r\n\t\t<kindexnt>No Report</kindexnt>\r\n'
    '\t\t<xray>B2.2</xray>\r\n\t\t<sunspots>25</sunspots>\r\n\t\t<heliumline>100.5</heliumline>\r\n'
    '\t\t<protonflux>421</protonflux>\r\n\t\t<electonflux>3530</electonflux>\r\n\t\t<aurora> 2</aurora>\r\n'
    '\t\t<normalization>1.99</normalization>\r\n\t\t<latdegree>66.5</latdegree>\r\n'
    '\t\t<solarwind>633.9</solarwind>\r\n\t\t<magneticfield>  4.4</magneticfield>\r\n'
    '\t\t<calculatedconditions>\r\n'
    '\t\t\t<band name="80m-40m" time="day">Poor</band>\r\n'
    '\t\t\t<band name="30m-20m" time="day">Poor</band>\r\n'
    '\t\t\t<band name="17m-15m" time="day">Fair</band>\r\n'
    '\t\t\t<band name="12m-10m" time="day">Poor</band>\r\n'
    '\t\t\t<band name="80m-40m" time="night">Poor</band>\r\n'
    '\t\t\t<band name="30m-20m" time="night">Poor</band>\r\n'
    '\t\t\t<band name="17m-15m" time="night">Fair</band>\r\n'
    '\t\t\t<band name="12m-10m" time="night">Poor</band>\r\n'
    '\t\t</calculatedconditions>\r\n\t\t<calculatedvhfconditions>\r\n'
    '\t\t\t<phenomenon name="vhf-aurora" location="northern_hemi">Band Closed</phenomenon>\r\n'
    '\t\t\t<phenomenon name="E-Skip" location="europe">Band Closed</phenomenon>\r\n'
    '\t\t</calculatedvhfconditions>\r\n\t\t<geomagfield>MIN STRM</geomagfield>\r\n'
    '\t\t<signalnoise>S4-S6</signalnoise>\r\n\t\t<fof2></fof2>\r\n\t\t<muffactor></muffactor>\r\n'
    '\t\t<muf>NoRpt</muf>\r\n\t</solardata>\r\n</solar>'
)
SAMPLE_UPDATED = datetime(2026, 12, 25, 0, 12, tzinfo=timezone.utc).timestamp()


def _sample(**replace) -> str:
    text = SAMPLE_XML
    for tag, value in replace.items():
        start, end = text.index(f"<{tag}>"), text.index(f"</{tag}>")
        text = text[:start] + f"<{tag}>{value}" + text[end:]
    return text


def _qso_at(ts: float, **extra) -> dict:
    moment = datetime.fromtimestamp(ts, timezone.utc)
    return {"call": "DL1ABC", "band": "20m", "mode": "SSB", "qso_date": moment.strftime("%Y-%m-%d"),
            "time_on": moment.strftime("%H%M%S"), **extra}


class ParserTests(unittest.TestCase):
    def test_live_sample(self):
        data = parse_hamqsl(SAMPLE_XML)
        self.assertEqual(data["sfi"], 92)
        self.assertEqual(data["a_index"], 44)  # leading space
        self.assertEqual(data["k_index"], 5)
        self.assertEqual(data["sunspots"], 25)
        self.assertEqual(data["xray"], "B2.2")
        self.assertEqual(data["aurora"], 2)
        self.assertEqual(data["solarwind"], 633.9)
        self.assertEqual(data["geomagfield"], "MIN STRM")
        self.assertEqual(data["signalnoise"], "S4-S6")
        self.assertEqual(data["updated"], "25 Dec 2026 0012 GMT")
        self.assertEqual(data["updated_ts"], SAMPLE_UPDATED)
        self.assertEqual(data["bands"]["17m-15m"], {"day": "Fair", "night": "Fair"})
        self.assertEqual(data["bands"]["80m-40m"], {"day": "Poor", "night": "Poor"})
        self.assertEqual(len(data["bands"]), 4)
        json.dumps(data)  # cacheable as-is

    def test_bytes_input(self):
        self.assertEqual(parse_hamqsl(SAMPLE_XML.encode("utf-8"))["sfi"], 92)

    def test_no_report_variants(self):
        data = parse_hamqsl(_sample(kindex="No Report", xray="NoRpt", solarwind="..", geomagfield="No Report",
                                    signalnoise="", aurora="NoRpt"))
        self.assertIsNone(data["k_index"])
        self.assertEqual(data["sfi"], 92)
        self.assertEqual(data["xray"], "")
        self.assertIsNone(data["solarwind"])
        self.assertEqual(data["geomagfield"], "")
        self.assertEqual(data["signalnoise"], "")
        self.assertIsNone(data["aurora"])

    def test_all_core_values_missing_is_no_data(self):
        self.assertIsNone(parse_hamqsl(_sample(solarflux="No Report", aindex="NoRpt", kindex=" ")))

    def test_garbage(self):
        for garbage in ("", "<html><body>503 Service Unavailable</body></html>", "<solardata></solardata>",
                        "<solar><solardata><solarflux>abc</solarflux></solardata></solar>", None, 42,
                        "<solardata><solarflux>92"):
            self.assertIsNone(parse_hamqsl(garbage), garbage)

    def test_strict_fields(self):
        # aindex "-3" and solarflux "92.5" fail the integer pattern; K still valid.
        data = parse_hamqsl(_sample(aindex="-3", solarflux="92.5"))
        self.assertEqual((data["sfi"], data["a_index"], data["k_index"]), (None, None, 5))
        data = parse_hamqsl(_sample(kindex="15", xray="javascript:alert(1)", geomagfield="&lt;b&gt;"))
        self.assertIsNone(data["k_index"])  # K is 0-9
        self.assertEqual(data["xray"], "")
        self.assertEqual(data["geomagfield"], "")
        data = parse_hamqsl(_sample(updated="yesterday", sunspots="12345"))
        self.assertEqual(data["updated"], "")
        self.assertIsNone(data["updated_ts"])
        self.assertIsNone(data["sunspots"])

    def test_band_values_strict(self):
        text = SAMPLE_XML.replace('time="day">Fair', 'time="day">Excellent')
        self.assertNotIn("day", parse_hamqsl(text)["bands"]["17m-15m"])

    def test_hamqsl_time_locale_independent(self):
        self.assertEqual(parse_hamqsl_time(" 25 Dec 2026 0012 GMT"), SAMPLE_UPDATED)
        self.assertIsNone(parse_hamqsl_time("25 Dez 2026 0012 GMT"))
        self.assertIsNone(parse_hamqsl_time("31 Feb 2026 0012 GMT"))


class DayNightTests(unittest.TestCase):
    def test_sun_at_own_locator(self):
        self.assertEqual(is_daytime("JO31EJ", datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)), (True, True))
        self.assertEqual(is_daytime("JO31EJ", datetime(2026, 12, 25, 22, 0, tzinfo=timezone.utc)), (False, True))
        # Sydney (QF56): local noon is about 02 UTC.
        self.assertEqual(is_daytime("QF56", datetime(2026, 12, 25, 2, 0, tzinfo=timezone.utc)), (True, True))
        self.assertEqual(is_daytime("QF56", datetime(2026, 12, 25, 14, 0, tzinfo=timezone.utc)), (False, True))

    def test_civil_twilight_counts_as_day(self):
        # JO31 on 21 June: sunrise ~03:20 UTC, sun above -6° from ~02:35 UTC.
        self.assertTrue(is_daytime("JO31", datetime(2026, 6, 21, 2, 50, tzinfo=timezone.utc))[0])
        self.assertFalse(is_daytime("JO31", datetime(2026, 6, 21, 0, 30, tzinfo=timezone.utc))[0])

    def test_noon_elevation(self):
        self.assertAlmostEqual(fs.solar_elevation(51.4, 6.4, datetime(2026, 6, 21, 11, 35, tzinfo=timezone.utc)), 62.0, delta=0.5)

    def test_fallback_without_locator(self):
        self.assertEqual(is_daytime("", datetime(2026, 1, 1, 5, 59, tzinfo=timezone.utc)), (False, False))
        self.assertEqual(is_daytime("", datetime(2026, 1, 1, 6, 0, tzinfo=timezone.utc)), (True, False))
        self.assertEqual(is_daytime("XX99", datetime(2026, 1, 1, 18, 0, tzinfo=timezone.utc)), (False, False))


class QsoFieldTests(unittest.TestCase):
    def setUp(self):
        self.data = parse_hamqsl(SAMPLE_XML)
        self.fetched = SAMPLE_UPDATED + 60
        self.now = SAMPLE_UPDATED + 600

    def test_fresh_data_and_live_qso(self):
        fields = qso_index_fields(self.data, self.fetched, _qso_at(self.now - 30), self.now)
        self.assertEqual(fields, {"SFI": "92", "A_INDEX": "44", "K_INDEX": "5"})

    def test_freshness_rules(self):
        qso = _qso_at(self.now)
        self.assertTrue(data_is_fresh(self.data, self.fetched, self.now))
        self.assertEqual(qso_index_fields(None, self.fetched, qso, self.now), {})
        late = self.fetched + 3 * 3600 + 1  # fetched more than 3 h ago
        self.assertEqual(qso_index_fields(self.data, self.fetched, _qso_at(late), late), {})
        old = dict(self.data, updated_ts=self.now - 60 - 3 * 3600 - 1)  # page rendered > 3 h before our fetch
        self.assertEqual(qso_index_fields(old, self.now - 60, qso, self.now), {})
        no_stamp = dict(self.data, updated_ts=None)
        self.assertEqual(qso_index_fields(no_stamp, self.fetched, qso, self.now), {})

    def test_backdated_or_future_qso_gets_nothing(self):
        self.assertEqual(qso_index_fields(self.data, self.fetched, _qso_at(self.now - 3 * 3600 - 60), self.now), {})
        self.assertEqual(qso_index_fields(self.data, self.fetched, _qso_at(self.now + 3 * 3600 + 60), self.now), {})
        self.assertEqual(qso_index_fields(self.data, self.fetched, {"qso_date": "", "time_on": ""}, self.now), {})

    def test_adif_ranges(self):
        data = dict(self.data, sfi=301, a_index=400, k_index=None)
        self.assertEqual(qso_index_fields(data, self.fetched, _qso_at(self.now), self.now), {"A_INDEX": "400"})

    def test_never_overwrite(self):
        qso = _qso_at(self.now, adif_extra={"SFI": "120", "k_index": "2", "IOTA": "EU-001"})
        added = fill_qso_indices(qso, {"SFI": "92", "A_INDEX": "44", "K_INDEX": "5"})
        self.assertEqual(added, ["A_INDEX"])
        self.assertEqual(qso["adif_extra"], {"SFI": "120", "k_index": "2", "IOTA": "EU-001", "A_INDEX": "44"})
        empty_variant = _qso_at(self.now, adif_extra={"sfi": ""})
        fill_qso_indices(empty_variant, {"SFI": "92"})
        self.assertEqual(empty_variant["adif_extra"], {"SFI": "92"})

    def _app(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return FakeApp(tmp.name)

    def test_mixin_hook_respects_switches(self):
        app = self._app()
        app.spacewx_data = dict(self.data, updated_ts=time.time() - 60)
        app.spacewx_fetched = time.time()
        qso = _qso_at(time.time())
        app._spacewx_fill_new_qso(qso)
        self.assertEqual(qso["adif_extra"]["K_INDEX"], "5")
        for prefs in (UiPreferences(spaceweather_qso_fields=False), UiPreferences(spaceweather_enabled=False)):
            app.ui_preferences = prefs
            other = _qso_at(time.time())
            app._spacewx_fill_new_qso(other)
            self.assertNotIn("adif_extra", other)

    def test_hook_never_raises(self):
        app = self._app()
        app.spacewx_data, app.spacewx_fetched = {"updated_ts": "garbage"}, "x"
        app._spacewx_fill_new_qso({"qso_date": object()})


class SyncFieldTests(unittest.TestCase):
    """SFI/A/K never enter the hashes; sent on create only, never in PATCH."""

    BASE = {"local_id": "x", "call": "DL1ABC", "band": "20m", "mode": "SSB", "freq": "14.2",
            "qso_date": "2026-12-25", "time_on": "001500", "rst_sent": "59", "rst_rcvd": "59"}

    def test_qso_hash_unchanged(self):
        with_fields = dict(self.BASE, adif_extra={"SFI": "92", "A_INDEX": "44", "K_INDEX": "5"})
        self.assertEqual(qso_hash(with_fields), qso_hash(self.BASE))

    def test_remote_hash_unchanged(self):
        remote = {"id": 7, "call": "DL1ABC", "band": "20m", "mode": "SSB", "freq": 14200000,
                  "qso_date": "2026-12-25 00:15:00", "rst_sent": "59", "rst_rcvd": "59", "tx_pwr": None}
        future = dict(remote, sfi=92, a_index=44, k_index=5)  # should Wavelog ever return them
        self.assertEqual(remote_hash(future), remote_hash(remote))
        legacy = {k: v for k, v in remote.items() if k != "tx_pwr"}
        self.assertEqual(remote_hash(dict(legacy, sfi=92)), remote_hash(legacy))

    def test_create_payload_and_patch(self):
        qso = dict(self.BASE, adif_extra={"SFI": "92", "A_INDEX": "44", "K_INDEX": "5"})
        create = local_to_wavelog(qso, 3, include_operator=True)
        self.assertEqual((create["sfi"], create["a_index"], create["k_index"]), (92, 44, 5))
        patch = local_patch_payload(qso, 3)
        for key in ("sfi", "a_index", "k_index"):
            self.assertNotIn(key, patch)
        self.assertNotIn("sfi", local_to_wavelog(qso, 3))

    def test_invalid_values_stay_local(self):
        qso = dict(self.BASE, adif_extra={"SFI": "450", "A_INDEX": "4.5", "K_INDEX": "10"})
        create = local_to_wavelog(qso, 3, include_operator=True)
        for key in ("sfi", "a_index", "k_index"):
            self.assertNotIn(key, create)
        qso = dict(self.BASE, adif_extra={"K_INDEX": "\u00b2"})
        self.assertNotIn("k_index", local_to_wavelog(qso, 3, include_operator=True))


class SavePathTests(unittest.TestCase):
    """The hook runs in exactly the four live save paths, before store.add()."""

    PATHS = {
        "feature_logbook.py": "save_qso",
        "feature_fastlog.py": "save_fast_log_qso",
        "feature_udp.py": "_accept_udp_log_event",
        "feature_contest.py": None,  # the contest save method (name looked up below)
    }

    def test_four_paths_fill_before_store(self):
        root = Path(__file__).resolve().parent
        found = {}
        for filename in self.PATHS:
            tree = ast.parse((root / filename).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.FunctionDef):
                    continue
                hook_lines = [c.lineno for c in ast.walk(node) if isinstance(c, ast.Call)
                              and getattr(c.func, "attr", "") == "_spacewx_fill_new_qso"]
                add_lines = [c.lineno for c in ast.walk(node) if isinstance(c, ast.Call)
                             and getattr(c.func, "attr", "") == "add"
                             and getattr(getattr(c.func, "value", None), "attr", "") == "store"]
                if hook_lines:
                    self.assertTrue(add_lines and min(hook_lines) < min(add_lines), f"{filename}:{node.name}")
                    found[filename] = node.name
        self.assertEqual(set(found), set(self.PATHS))
        for filename, name in self.PATHS.items():
            if name:
                self.assertEqual(found[filename], name)

    def test_no_import_or_sync_path_uses_the_hook(self):
        root = Path(__file__).resolve().parent
        users = sorted(
            path.name for path in root.glob("*.py")
            if not path.name.startswith("test_") and "_spacewx_fill_new_qso(" in path.read_text(encoding="utf-8")
        )
        self.assertEqual(users, ["feature_contest.py", "feature_fastlog.py", "feature_logbook.py",
                                 "feature_spaceweather.py", "feature_udp.py"])


class FakeApp(SpaceWeatherFeatureMixin):
    def __init__(self, data_dir, prefs: UiPreferences | None = None):
        self.data_dir = Path(data_dir)
        self.closing = False
        self.language = "de"
        self.ui_preferences = prefs or UiPreferences()
        self.db = SimpleNamespace(get_setting=lambda key, default="": "JO31EJ" if key == "locator" else default)
        self.jobs: list[tuple[int, object, str]] = []
        self.cancelled: list[str] = []
        self.status_var = SimpleNamespace(set=lambda value: None)
        self._init_spaceweather_feature()

    def after(self, ms, callback):
        job = f"job{len(self.jobs) + 1}"
        self.jobs.append((ms, callback, job))
        return job

    def after_cancel(self, job):
        self.cancelled.append(job)
        self.jobs = [entry for entry in self.jobs if entry[2] != job]

    def _tr(self, value):
        return value

    def run(self, delay_ms):
        due = [entry for entry in self.jobs if entry[0] == delay_ms]
        self.jobs = [entry for entry in self.jobs if entry[0] != delay_ms]
        for _ms, callback, _job in due:
            callback()


class _SyncThread:
    def __init__(self, target=None, **_kwargs):
        self.target = target

    def start(self):
        self.target()


class BackgroundTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.log: list[str] = []
        self.stack.enter_context(mock.patch.object(fs, "write_startup_log", self.log.append))
        self.stack.enter_context(mock.patch.object(fs.threading, "Thread", _SyncThread))
        self.alarms: list[str] = []

        def forbidden(name):
            return lambda *a, **k: self.alarms.append(name)

        for name in ("showinfo", "showwarning", "showerror", "askyesno", "askokcancel"):
            self.stack.enter_context(mock.patch.object(messagebox, name, forbidden(name)))
        self.stack.enter_context(mock.patch.object(notifications, "notify", forbidden("notify")))
        self.stack.enter_context(mock.patch.object(notifications, "notify_qso_logged", forbidden("notify_qso_logged")))
        self.fetches = 0

    def _offline(self, *_a, **_k):
        self.fetches += 1
        raise OSError("[Errno -3] Temporary failure in name resolution")

    def _online(self, *_a, **_k):
        self.fetches += 1
        return SAMPLE_XML

    def test_offline_is_silent(self):
        """Acceptance: network mocked to fail -> no dialog, no notification, no traceback."""
        self.stack.enter_context(mock.patch.object(fs, "fetch_hamqsl", self._offline))
        app = FakeApp(self.tmp.name)
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            app._spacewx_startup()
            app.run(0)  # tick -> fetch (sync thread) -> after(0, done)
            app.run(0)
        self.assertEqual(self.fetches, 1)
        self.assertTrue(app.spacewx_offline)
        self.assertEqual(self.alarms, [])
        self.assertEqual(stderr.getvalue(), "")
        self.assertEqual(len(self.log), 1)
        self.assertIn("Funkwetter (hamqsl.com) nicht erreichbar", self.log[0])
        model = app._spacewx_tooltip_model()
        self.assertIn("Noch keine Daten · offline", model["status"])
        self.assertEqual(model["credit"], "Daten: N0NBH · hamqsl.com (NOAA SWPC, Space WX Canada, LGDC)")
        # The same error again (next hour) is not logged twice.
        app.spacewx_last_attempt -= 3601
        app._spacewx_tick()
        app.run(0)
        self.assertEqual(self.fetches, 2)
        self.assertEqual(len(self.log), 1)
        self.assertEqual(self.alarms, [])

    def test_offline_start_shows_cached_values_with_age(self):
        data = parse_hamqsl(SAMPLE_XML)
        store_spaceweather_cache(Path(self.tmp.name), data, time.time() - 2 * 3600)
        self.stack.enter_context(mock.patch.object(fs, "fetch_hamqsl", self._offline))
        app = FakeApp(self.tmp.name)
        self.assertEqual(app.spacewx_data["sfi"], 92)
        app._spacewx_startup()
        app.run(0)
        app.run(0)
        self.assertEqual(self.fetches, 1)  # cache older than 55 min -> one attempt
        status = app._spacewx_tooltip_model()["status"]
        self.assertTrue(any(line.startswith("zuletzt aktualisiert vor 2 h · offline") for line in status), status)
        self.assertEqual(app.spacewx_data["sfi"], 92)  # last good result kept
        self.assertEqual(self.alarms, [])

    def test_recovery_logged_and_cached(self):
        self.stack.enter_context(mock.patch.object(fs, "fetch_hamqsl", self._offline))
        app = FakeApp(self.tmp.name)
        app._spacewx_fetch()
        app.run(0)
        with mock.patch.object(fs, "fetch_hamqsl", self._online):
            app.spacewx_last_attempt = 0
            app._spacewx_fetch()
            app.run(0)
        self.assertFalse(app.spacewx_offline)
        self.assertEqual(self.log[-1], "Funkwetter (hamqsl.com) wieder erreichbar")
        cached, fetched = load_spaceweather_cache(Path(self.tmp.name))
        self.assertEqual(cached["k_index"], 5)
        self.assertGreater(fetched, 0)

    def test_unreadable_answer_is_offline(self):
        self.stack.enter_context(mock.patch.object(fs, "fetch_hamqsl", lambda *a, **k: "<html>Bad gateway</html>"))
        app = FakeApp(self.tmp.name)
        app._spacewx_fetch()
        app.run(0)
        self.assertTrue(app.spacewx_offline)
        self.assertIn("nicht lesbar", self.log[0])

    def test_timer_only_while_on(self):
        self.stack.enter_context(mock.patch.object(fs, "fetch_hamqsl", self._online))
        off = FakeApp(self.tmp.name, UiPreferences(spaceweather_enabled=False))
        off._spacewx_startup()
        off._spacewx_schedule(0)
        self.assertEqual(off.jobs, [])
        off._spacewx_tick()
        off._spacewx_refresh_now()
        self.assertEqual((off.jobs, self.fetches), ([], 0))

        app = FakeApp(self.tmp.name)
        app._spacewx_startup()
        self.assertEqual(len(app.jobs), 1)
        app.run(0)  # tick: fetch + reschedule
        app.run(0)  # fetch done
        self.assertEqual(self.fetches, 1)
        self.assertEqual([entry[0] for entry in app.jobs], [fs.SPACEWX_TICK_MS])
        # Ticks within the hour re-render only, no new download.
        for _ in range(3):
            app.run(fs.SPACEWX_TICK_MS)
        self.assertEqual(self.fetches, 1)
        # Switching off removes the timer; a stale tick does not reschedule.
        app._spacewx_set_enabled(False)
        self.assertEqual(app.jobs, [])
        self.assertIsNone(app.spacewx_job)
        app._spacewx_tick()
        self.assertEqual(app.jobs, [])
        self.assertFalse(load_ui_preferences(Path(self.tmp.name)).spaceweather_enabled)
        app._spacewx_set_enabled(True)
        self.assertEqual(len(app.jobs), 1)

    def test_fetch_interval(self):
        app = FakeApp(self.tmp.name)
        now = time.time()
        self.assertTrue(app._spacewx_fetch_due(now))
        app.spacewx_last_attempt = now - 3599
        self.assertFalse(app._spacewx_fetch_due(now))
        app.spacewx_last_attempt = now - 3600
        self.assertTrue(app._spacewx_fetch_due(now))
        app.spacewx_last_attempt = now + 7200  # clock moved back: do not stall forever
        self.assertTrue(app._spacewx_fetch_due(now))
        app.spacewx_last_attempt = 0
        app.spacewx_data, app.spacewx_fetched = parse_hamqsl(SAMPLE_XML), now - 600  # fresh cache after restart
        self.assertFalse(app._spacewx_fetch_due(now))

    def test_manual_refresh_throttled(self):
        self.stack.enter_context(mock.patch.object(fs, "fetch_hamqsl", self._online))
        app = FakeApp(self.tmp.name)
        app._spacewx_refresh_now()
        app.run(0)
        app._spacewx_refresh_now()
        self.assertEqual(self.fetches, 1)


class CacheAndPreferenceTests(unittest.TestCase):
    def test_cache_roundtrip_and_corrupt(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = parse_hamqsl(SAMPLE_XML)
            store_spaceweather_cache(Path(tmp), data, 1234.5)
            self.assertEqual(load_spaceweather_cache(Path(tmp)), (data, 1234.5))
            (Path(tmp) / fs.SPACEWX_CACHE_FILE).write_text('{"fetched": 1, "data": {"sfi": "<x>"}}', encoding="utf-8")
            self.assertEqual(load_spaceweather_cache(Path(tmp)), (None, 0.0))
            (Path(tmp) / fs.SPACEWX_CACHE_FILE).write_text("not json", encoding="utf-8")
            self.assertEqual(load_spaceweather_cache(Path(tmp)), (None, 0.0))

    def test_on_by_default_for_new_and_existing_installs(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(load_ui_preferences(Path(tmp)).spaceweather_enabled)
            # ui_preferences.json of v0.25 (keys missing) -> on after the update
            (Path(tmp) / "ui_preferences.json").write_text(
                '{"language": "de", "theme": "dark", "qso_notifications": true}', encoding="utf-8")
            prefs = load_ui_preferences(Path(tmp))
            self.assertTrue(prefs.spaceweather_enabled and prefs.spaceweather_qso_fields)
            save_ui_preferences(Path(tmp), UiPreferences(spaceweather_enabled=False, spaceweather_qso_fields=False))
            prefs = load_ui_preferences(Path(tmp))
            self.assertFalse(prefs.spaceweather_enabled or prefs.spaceweather_qso_fields)

    def test_settings_and_whats_new_keep_the_switches(self):
        root = Path(__file__).resolve().parent
        for name in ("feature_settings.py", "feature_update.py"):
            self.assertNotIn("UiPreferences(", (root / name).read_text(encoding="utf-8"), name)

    def test_tooltip_model_values(self):
        data = parse_hamqsl(SAMPLE_XML)
        model = tooltip_model(data, SAMPLE_UPDATED, SAMPLE_UPDATED + 1200, offline=False, loading=False,
                              is_day=False, day_from_locator=True, language="de", tr=lambda s: s)
        text = "\n".join(model["lines"] + model["status"] + [model["period"], model["credit"]])
        for expected in ("SFI 92 · Sonnenflecken 25", "A-Index 44 · K-Index 5", "Röntgen B2.2 · Sonnenwind 634 km/s",
                         "Erdmagnetfeld: MIN STRM", "Rauschen: S4-S6 · Polarlicht: 2", "Jetzt: Nacht",
                         "HamQSL-Stand: 25 Dec 2026 0012 GMT", "Abgerufen vor 20 min", "Daten: N0NBH · hamqsl.com (NOAA SWPC, Space WX Canada, LGDC)"):
            self.assertIn(expected, text)
        self.assertEqual(model["bands"][2][:3], ("17m-15m", "mittel", "mittel"))
        english = tooltip_model(data, SAMPLE_UPDATED, SAMPLE_UPDATED + 60, offline=False, loading=False,
                                is_day=True, day_from_locator=False, language="en", tr=lambda s: s)
        self.assertEqual(english["bands"][0][1], "Poor")

    def test_english_strings_present(self):
        from ui_preferences import ENGLISH
        source = (Path(__file__).resolve().parent / "feature_spaceweather.py").read_text(encoding="utf-8")
        for key in ("Funkwetter (HamQSL)", "Daten: N0NBH · hamqsl.com (NOAA SWPC, Space WX Canada, LGDC)", "Jetzt: Tag",
                    "SFI, A- und K-Index\nin neue QSOs eintragen", "Funkwetter anzeigen\n(lädt stündlich von hamqsl.com)",
                    "zuletzt aktualisiert vor {age} · offline", "Funkwetter ausblenden"):
            self.assertIn(key, ENGLISH)
        self.assertNotRegex(source, r"(?m)^\s*(import|from)\s+xml\b")  # bandit B314/B318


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


def _find_button(widget, text):
    for child in widget.winfo_children():
        if isinstance(child, ttk.Button) and str(child.cget("text")) == text:
            return child
        found = _find_button(child, text)
        if found is not None:
            return found
    return None


@unittest.skipIf(not _HAS_DISPLAY, "no display for Tk")
class RealLoggerAppHeaderTests(unittest.TestCase):
    """The strip at 900x580 and 1400x900: nothing pushed off, QSO speichern visible."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = self.tmp.name
        env = {"HOME": root, "USERPROFILE": root, "LOCALAPPDATA": os.path.join(root, "local"),
               "XDG_DATA_HOME": os.path.join(root, "share"), "XDG_CONFIG_HOME": os.path.join(root, "config")}
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(mock.patch.dict(os.environ, env))
        import app as app_module
        self.stack.enter_context(mock.patch.object(app_module.LoggerApp, "_schedule_startup_tasks", lambda self: None))
        for name in ("_load_cat_runtime_info", "_load_rotor_runtime_info"):
            self.stack.enter_context(mock.patch.object(app_module.LoggerApp, name, lambda self: None))
        self.stack.enter_context(mock.patch.object(tk, "_default_root", None))
        # No network in tests, even if a timer slipped through.
        self.stack.enter_context(mock.patch.object(fs, "fetch_hamqsl", mock.Mock(side_effect=OSError("offline"))))
        self.stack.enter_context(mock.patch.object(fs, "write_startup_log", lambda text: None))
        # Cached values so the strip shows real content.
        data_dir = app_module.app_data_dir()
        store_spaceweather_cache(data_dir, parse_hamqsl(SAMPLE_XML), time.time() - 300)
        gc.collect()
        gc.disable()
        self.addCleanup(gc.enable)
        self.app = app_module.LoggerApp()
        self.addCleanup(self._close)

    def _close(self):
        app, self.app = self.app, None
        app._spacewx_hide_tip()
        app.country_db._ready.wait(10)
        try:
            app._finalize_close()
        except tk.TclError:
            pass
        del app
        gc.collect()

    def _settle(self):
        for _ in range(8):
            self.app.update()

    def _inside_window(self, widget) -> bool:
        app = self.app
        left, top = widget.winfo_rootx(), widget.winfo_rooty()
        return (bool(widget.winfo_viewable()) and widget.winfo_width() > 5
                and left >= app.winfo_rootx() and top >= app.winfo_rooty()
                and left + widget.winfo_width() <= app.winfo_rootx() + app.winfo_width()
                and top + widget.winfo_height() <= app.winfo_rooty() + app.winfo_height())

    def _resize(self, geometry):
        app = self.app
        app.deiconify()
        app.geometry(geometry + "+0+0")
        self._settle()
        app._apply_responsive_scale(force=True)
        app._show_page("log")
        self._settle()

    def test_strip_fits_header_at_minimum_size(self):
        app = self.app
        self.assertIsNone(app.spacewx_job)  # startup tasks patched: no timer, no download
        self._resize("900x580")
        self.assertEqual((app.winfo_width(), app.winfo_height()), (900, 580))
        strip = app.spacewx_strip
        self.assertTrue(self._inside_window(strip))
        self.assertEqual(app.spacewx_value_labels[0].cget("text"), "SFI 92 ·")
        self.assertIn(app.spacewx_layout_mode, {"full", "dots", "values"})
        self.assertLessEqual(strip.winfo_width(), app.header_profile_card.winfo_width())
        for widget in (app.header_profile_card, app.clock_card, app.profile_combo):
            self.assertTrue(self._inside_window(widget), widget)
        save = _find_button(app, "QSO speichern")
        self.assertTrue(self._inside_window(save), "QSO speichern visible at 900x580 with the strip")
        header_with = app.shell_header.winfo_height()
        app._spacewx_set_enabled(False)
        self._settle()
        self.assertFalse(strip.winfo_ismapped())
        header_without = app.shell_header.winfo_height()
        self.assertLessEqual(header_with - header_without, 10, (header_with, header_without))
        self.assertTrue(self._inside_window(save))

    def test_large_window_shows_labels_and_tooltip(self):
        app = self.app
        self._resize("1400x900")
        self.assertEqual(app.spacewx_layout_mode, "full")
        app._spacewx_show_tip()
        self._settle()
        self.assertIsNotNone(app.spacewx_tip)
        texts = []

        def collect(widget):
            for child in widget.winfo_children():
                if isinstance(child, tk.Label):
                    texts.append(child.cget("text"))
                collect(child)

        collect(app.spacewx_tip)
        self.assertIn("Daten: N0NBH · hamqsl.com (NOAA SWPC, Space WX Canada, LGDC)", texts)
        self.assertTrue(any(text.startswith("SFI 92") for text in texts))
        app._spacewx_hide_tip()
        self.assertIsNone(app.spacewx_tip)


if __name__ == "__main__":
    unittest.main()


class ReviewFixTests(unittest.TestCase):
    """Review round 1 (P3): hostile feed, clock skew, corrupt cache, persisted attempt."""

    def test_unclosed_solardata_is_rejected_fast(self):
        hostile = "<solardata>" * 5957
        started = time.perf_counter()
        self.assertIsNone(parse_hamqsl(hostile))
        self.assertLess(time.perf_counter() - started, 0.5)

    def test_pc_clock_behind_server_still_fresh(self):
        data = parse_hamqsl(SAMPLE_XML)
        now = data["updated_ts"] - 20 * 60  # PC clock 20 min behind
        self.assertTrue(data_is_fresh(data, now, now))
        self.assertFalse(data_is_fresh(data, now - 4 * 3600, now))

    def test_deeply_nested_cache_does_not_raise(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / fs.SPACEWX_CACHE_FILE).write_text("[" * 200000, encoding="utf-8")
            self.assertEqual(load_spaceweather_cache(Path(tmp)), (None, 0.0))
            self.assertEqual(fs.load_spaceweather_attempt(Path(tmp)), 0.0)

    def test_failed_attempt_is_persisted_and_keeps_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = parse_hamqsl(SAMPLE_XML)
            store_spaceweather_cache(Path(tmp), data, 1000.0)
            fs.store_spaceweather_attempt(Path(tmp), 5000.0)
            self.assertEqual(fs.load_spaceweather_attempt(Path(tmp)), 5000.0)
            cached, fetched = load_spaceweather_cache(Path(tmp))
            self.assertEqual(fetched, 1000.0)
            self.assertEqual(cached["sfi"], data["sfi"])
