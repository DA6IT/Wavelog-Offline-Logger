from __future__ import annotations

import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import feature_dxpeditions
from dx_cluster import DxSpot, ft_window_mode, infer_spot_mode
from feature_dxalarm import (
    ALARM_BATCH_MS,
    ALARM_NEW_BAND,
    ALARM_NEW_DXCC,
    ALARM_NEW_MODE,
    ALARM_BANDS,
    CLOCK_HINT_TEXT,
    AlarmCandidate,
    AlarmRateLimiter,
    DxAlarmConfig,
    DxAlarmFeatureMixin,
    SOURCE_CLUSTER,
    SOURCE_DXPED,
    alarm_mode,
    alarm_text,
    build_alarm_index,
    classify_alarm,
    cluster_alarm_mode,
    decide_alarm,
    mode_group,
    own_call_set,
    rate_key,
)
from feature_dxpeditions import DxpeditionsFeatureMixin
from logger_core import CountryDB

ROOT = Path(__file__).resolve().parent
NOW = 1_795_267_137.0

ON = DxAlarmConfig(enabled=True)
# Logbook fixture: Germany 20m CW + 40m SSB(LSB), Tanzania 20m FT8, Canary Islands 15m USB.
INDEX = build_alarm_index({
    ("Fed. Rep. of Germany", "20m", "CW"),
    ("Fed. Rep. of Germany", "40m", "LSB"),
    ("Tanzania", "20m", "FT8"),
    ("Canary Islands", "15m", "USB"),
})


def cand(call="5H1LM", entity="Tanzania", band="20m", mode="CW", khz=14025, age=60, source=SOURCE_CLUSTER, **kw):
    return AlarmCandidate(call=call, entity=entity, band=band, mode=mode, frequency_hz=int(khz * 1000),
                          spotted_ts=NOW - age, source=source, **kw)


def classify(candidate, config=ON, index=INDEX, own=frozenset()):
    return classify_alarm(candidate, config, index, now=NOW, own_calls=own)


class DecisionTests(unittest.TestCase):
    def test_priority_new_dxcc_then_band_then_mode(self):
        cfg = DxAlarmConfig(enabled=True, new_mode=True)
        self.assertEqual(classify(cand(call="3X4U", entity="Guinea"), cfg), ALARM_NEW_DXCC)
        self.assertEqual(classify(cand(band="40m", khz=7025), cfg), ALARM_NEW_BAND)
        self.assertEqual(classify(cand(band="20m", mode="CW"), cfg), ALARM_NEW_MODE)
        self.assertIsNone(classify(cand(band="20m", mode="FT8", khz=14074), cfg))

    def test_new_mode_is_off_by_default(self):
        self.assertFalse(DxAlarmConfig().new_mode)
        self.assertIsNone(classify(cand(band="20m", mode="CW")))

    def test_ssb_usb_lsb_are_one_mode_ft8_ft4_are_not(self):
        cfg = DxAlarmConfig(enabled=True, new_mode=True)
        germany = "Fed. Rep. of Germany"
        for mode in ("SSB", "LSB", "USB"):
            self.assertIsNone(classify(cand("DL1ABC", germany, "40m", mode, 7150), cfg), mode)
        self.assertIsNone(classify(cand("EA8ABC", "Canary Islands", "15m", "SSB", 21250), cfg))
        self.assertEqual(classify(cand("5H1LM", "Tanzania", "20m", "FT4", 14080), cfg), ALARM_NEW_MODE)
        self.assertEqual(alarm_mode("LSB"), "SSB")
        self.assertEqual(alarm_mode("PKTUSB"), "SSB")
        self.assertEqual(alarm_mode("FT4"), "FT4")
        self.assertEqual(alarm_mode("?"), "")

    def test_mode_groups(self):
        self.assertEqual([mode_group(m) for m in ("CW", "USB", "AM", "FT8", "FT4", "RTTY", "PSK31", "", "?")],
                         ["cw", "ssb", "ssb", "ft", "ft", "digi", "digi", "", ""])

    def test_filters(self):
        no_20m = DxAlarmConfig(enabled=True, bands=frozenset(ALARM_BANDS) - {"20m"})
        self.assertIsNone(classify(cand(call="3X4U", entity="Guinea"), no_20m))
        self.assertIsNone(classify(cand(call="3X4U", entity="Guinea", band="2m", khz=144300)))
        no_cw = DxAlarmConfig(enabled=True, mode_groups=frozenset({"ssb", "ft", "digi"}))
        self.assertIsNone(classify(cand(call="3X4U", entity="Guinea"), no_cw))
        self.assertEqual(classify(cand(call="3X4U", entity="Guinea", mode="FT8"), no_cw), ALARM_NEW_DXCC)
        # Unknown mode: only without a mode restriction.
        self.assertIsNone(classify(cand(call="3X4U", entity="Guinea", mode=""), no_cw))
        self.assertEqual(classify(cand(call="3X4U", entity="Guinea", mode="")), ALARM_NEW_DXCC)
        # Unknown entity -> no decision possible.
        self.assertIsNone(classify(cand(call="XX0XX", entity="—")))

    def test_toggles_off_give_nothing(self):
        spot = cand(call="3X4U", entity="Guinea")
        self.assertIsNone(classify(spot, DxAlarmConfig()))  # master off (default)
        self.assertIsNone(classify(spot, DxAlarmConfig(enabled=True, new_dxcc=False)))
        self.assertIsNone(classify(cand(band="40m", khz=7025), DxAlarmConfig(enabled=True, new_band=False)))
        self.assertIsNone(classify(spot, DxAlarmConfig(enabled=True, source_cluster=False)))
        self.assertIsNone(classify(cand(call="3X4U", entity="Guinea", source=SOURCE_DXPED),
                                   DxAlarmConfig(enabled=True, source_dxped=False)))
        self.assertIsNone(classify(spot, index=None))  # worked cache not ready yet

    def test_old_future_and_own_spots_are_ignored(self):
        self.assertIsNone(classify(cand(call="3X4U", entity="Guinea", age=11 * 60)))
        self.assertEqual(classify(cand(call="3X4U", entity="Guinea", age=9 * 60)), ALARM_NEW_DXCC)
        self.assertIsNone(classify(cand(call="3X4U", entity="Guinea", age=-10 * 60)))
        # DXpedition source: "active" = spotted within 30 minutes.
        self.assertEqual(classify(cand(call="3X4U", entity="Guinea", age=25 * 60, source=SOURCE_DXPED)), ALARM_NEW_DXCC)
        self.assertIsNone(classify(cand(call="3X4U", entity="Guinea", age=31 * 60, source=SOURCE_DXPED)))
        own = own_call_set("DA6IT", "EA8/DA6IT")
        self.assertIsNone(classify(cand(call="DA6IT/P", entity="Guinea"), own=own))
        self.assertIsNone(classify(cand(call="EA8/DA6IT", entity="Guinea"), own=own))
        # Only the own call, not every station of the same DXCC prefix.
        self.assertEqual(classify(cand(call="EA8/DL1XYZ", entity="Guinea"), own=own), ALARM_NEW_DXCC)

    def test_rate_limit_and_bounded_memory(self):
        limiter = AlarmRateLimiter()
        spot = cand(call="3X4U", entity="Guinea")
        self.assertEqual(decide_alarm(spot, ON, INDEX, limiter, now=NOW), ALARM_NEW_DXCC)
        self.assertIsNone(decide_alarm(spot, ON, INDEX, limiter, now=NOW + 60))
        # Same call/band/mode from the DXpedition source: still limited.
        same = cand(call="3X4U", entity="Guinea", source=SOURCE_DXPED, age=0)
        self.assertIsNone(decide_alarm(same, ON, INDEX, limiter, now=NOW + 120))
        other_band = cand(call="3X4U", entity="Guinea", band="17m", khz=18080)
        self.assertEqual(decide_alarm(other_band, ON, INDEX, limiter, now=NOW), ALARM_NEW_DXCC)
        later = cand(call="3X4U", entity="Guinea", age=-30 * 60 + 60)
        self.assertEqual(decide_alarm(later, ON, INDEX, limiter, now=NOW + 30 * 60), ALARM_NEW_DXCC)
        # USB and SSB are the same key.
        lim2 = AlarmRateLimiter()
        self.assertTrue(decide_alarm(cand("3X4U", "Guinea", "20m", "USB", 14200), ON, INDEX, lim2, now=NOW))
        self.assertIsNone(decide_alarm(cand("3X4U", "Guinea", "20m", "SSB", 14200), ON, INDEX, lim2, now=NOW))
        small = AlarmRateLimiter(max_keys=50)
        for number in range(500):
            small.record((f"K{number}AA", "20m", "CW"), NOW + number)
        self.assertLessEqual(len(small.last), 50)

    def test_config_roundtrip_and_defaults(self):
        self.assertEqual(DxAlarmConfig.from_getter(lambda key, default: default), DxAlarmConfig())
        cfg = DxAlarmConfig(enabled=True, new_mode=True, source_dxped=False,
                            bands=frozenset({"20m", "6m"}), mode_groups=frozenset({"cw"}))
        stored = cfg.settings()
        self.assertEqual(stored["dx_alarm_bands"], "20m,6m")
        self.assertEqual(DxAlarmConfig.from_getter(lambda key, default: stored.get(key, default)), cfg)
        empty = DxAlarmConfig(bands=frozenset()).settings()
        self.assertEqual(DxAlarmConfig.from_getter(lambda key, default: empty.get(key, default)).bands, frozenset())

    def test_unknown_or_guessed_mode_is_never_a_new_mode(self):
        cfg = DxAlarmConfig(enabled=True, new_mode=True)
        # Tanzania 20m is worked (FT8); an unknown mode must not count as "new mode".
        for mode in ("", "?"):
            self.assertIsNone(classify(cand(mode=mode, khz=14025), cfg), mode)
        self.assertIsNone(classify(cand(mode="MFSK", khz=14090, mode_estimated=True), cfg))
        self.assertEqual(classify(cand(mode="RTTY", khz=14085), cfg), ALARM_NEW_MODE)
        # A guessed mode still passes the mode filter as "andere Digi" and can be a new DXCC.
        digi_only = DxAlarmConfig(enabled=True, mode_groups=frozenset({"digi"}))
        self.assertEqual(classify(cand("3X4U", "Guinea", mode="MFSK", khz=14090, mode_estimated=True), digi_only),
                         ALARM_NEW_DXCC)

    def test_cluster_mode_inside_ft_windows_matches_da6it_estimate(self):
        # 14075.3 kHz without comment: the table keeps its band-plan estimate ...
        self.assertEqual(infer_spot_mode("", 14_075_300), "MFSK")
        # ... the alarm counts it as FT8 like da6it.de.
        self.assertEqual(cluster_alarm_mode("MFSK", "", 14_075_300), ("FT8", False))
        self.assertEqual(cluster_alarm_mode("LSB", "", 7_075_300), ("FT8", False))
        self.assertEqual(cluster_alarm_mode("MFSK", "", 14_081_200), ("FT4", False))
        self.assertEqual(cluster_alarm_mode("MFSK", "", 14_090_000), ("MFSK", True))
        self.assertEqual(cluster_alarm_mode("RTTY", "RTTY 45 bd", 14_075_300), ("RTTY", False))  # comment wins
        self.assertEqual(cluster_alarm_mode("CW", "", 14_025_000), ("CW", False))
        self.assertEqual([ft_window_mode(hz) for hz in (14_073_500, 14_076_900, 14_077_100, 3_574_000, 3_576_000, 0)],
                         ["FT8", "FT8", "", "FT8", "FT4", ""])
        # "andere Digi" off: the FT8 cluster spot still alarms (group FT8/FT4).
        no_digi = DxAlarmConfig(enabled=True, mode_groups=frozenset({"cw", "ssb", "ft"}))
        mode, estimated = cluster_alarm_mode("MFSK", "", 14_075_300)
        cluster_spot = cand("3X4U", "Guinea", mode=mode, khz=14075.3, mode_estimated=estimated)
        self.assertEqual(classify(cluster_spot, no_digi), ALARM_NEW_DXCC)
        # Worked FT8 on 20m: no false "neuer Mode MFSK".
        cfg = DxAlarmConfig(enabled=True, new_mode=True)
        self.assertIsNone(classify(cand(mode=mode, khz=14075.3, mode_estimated=estimated), cfg))

    def test_rate_limit_key_is_call_band_and_mode_group(self):
        limiter = AlarmRateLimiter()
        mode, _estimated = cluster_alarm_mode("MFSK", "", 14_075_300)
        cluster_spot = cand("3X4U", "Guinea", mode=mode, khz=14075.3)
        dxped_spot = cand("3X4U", "Guinea", mode="FT8", khz=14074, source=SOURCE_DXPED)
        self.assertEqual(rate_key(cluster_spot), ("3X4U", "20m", "ft"))
        self.assertEqual(decide_alarm(dxped_spot, ON, INDEX, limiter, now=NOW), ALARM_NEW_DXCC)
        self.assertIsNone(decide_alarm(cluster_spot, ON, INDEX, limiter, now=NOW + 60))  # no duplicate alarm
        self.assertEqual(decide_alarm(cand("3X4U", "Guinea", mode="CW"), ON, INDEX, limiter, now=NOW), ALARM_NEW_DXCC)

    def test_notification_text(self):
        title, line = alarm_text(ALARM_NEW_DXCC, cand())
        self.assertEqual((title, line), ("DX-Alarm: neues DXCC", "5H1LM · 20m CW · 14.025 MHz · Tanzania"))
        title, line = alarm_text(ALARM_NEW_BAND, cand(mode="USB", source=SOURCE_DXPED), "en")
        self.assertEqual((title, line), ("DX alert: new band", "5H1LM · 20m SSB · 14.025 MHz · Tanzania · DXpedition"))
        self.assertEqual(alarm_text(ALARM_NEW_MODE, cand(), "en")[0], "DX alert: new mode")


class WorkedCacheTests(unittest.TestCase):
    """The index comes from the logbook refresh worker (CTY.DAT entity first)."""

    @classmethod
    def setUpClass(cls):
        cls.country_db = CountryDB(ROOT / "cty.dat")

    def test_worker_builds_index_from_cty_entity_incl_slash_calls(self):
        from feature_dxcluster import DxClusterFeatureMixin

        fake = SimpleNamespace(country_db=self.country_db)
        qsos = [
            # Stored country is a DXCC spelling; the CTY entity (Canary Islands) wins.
            {"call": "EA8/DL1ABC", "band": "20M", "mode": "SSB", "country": "FEDERAL REPUBLIC OF GERMANY"},
            {"call": "5H1LM", "band": "", "mode": "", "freq": ""},  # no band/mode: entity still worked
            {"call": "", "band": "40m", "mode": "CW", "country": "Japan"},  # no call: stored country fallback
        ]
        data = DxClusterFeatureMixin._compute_dx_cluster_worked_cache(fake, qsos)
        index = data["alarm_index"]
        self.assertEqual(index.entities, {"Canary Islands", "Tanzania", "Japan"})
        self.assertIn(("Canary Islands", "20m", "SSB"), index.entity_band_modes)
        lookup = self.country_db.lookup
        cfg = DxAlarmConfig(enabled=True, new_mode=True)
        spot = cand("EA8/DK9XX", lookup("EA8/DK9XX").country, "20m", "USB", 14200)
        self.assertIsNone(classify(spot, cfg, index))
        spot = cand("DL2XYZ/P", lookup("DL2XYZ/P").country, "20m", "CW", 14025)
        self.assertEqual(classify(spot, cfg, index), ALARM_NEW_DXCC)
        self.assertEqual(classify(cand("5H1LM", "Tanzania", "17m", "CW", 18080), cfg, index), ALARM_NEW_BAND)
        self.assertEqual(classify(cand("K6VHF/HR9", lookup("K6VHF/HR9").country), cfg, index), ALARM_NEW_DXCC)


# --------------------------------------------------------------------------
# Feature wiring with a Tk-free fake app (network always mocked)
# --------------------------------------------------------------------------
CALENDAR = {"count": 2, "items": [
    {"id": "dx-3x", "callsign": "3X4U", "aliases": ["3X4U"], "dxcc": "Guinea", "start": "2026-12-01", "end": "2026-12-30"},
    {"id": "dx-5h", "callsign": "5H1LM", "aliases": [], "dxcc": "Tanzania", "start": "2026-12-01", "end": "2026-12-30"},
]}


def spots_payload(server_time):
    return {"available": True, "server_time": server_time, "collector_stale": False, "items": {
        "dx-3x": {"call": "3X4U", "last_ts": server_time - 120, "frequency_khz": 14025, "band": "20m", "mode": "CW",
                  "spotter": "OK2LI", "bands_60m": []},
        "dx-5h": {"call": "5H1LM", "last_ts": server_time - 60, "frequency_khz": 14074, "band": "20m", "mode": "FT8",
                  "spotter": "DL1AAA", "bands_60m": [
                      {"call": "5H1LM", "last_ts": server_time - 300, "frequency_khz": 7025, "band": "40m",
                       "mode": "CW", "spotter": "DL1AAA"}]},
    }}


class _Db:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=""):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = str(value)


class _CountryDb:
    def lookup(self, call):
        names = {"3X": "Guinea", "5H": "Tanzania", "DL": "Fed. Rep. of Germany", "DA": "Fed. Rep. of Germany"}
        return SimpleNamespace(country=names.get(call[:2], ""), cont="AF", lat=0.0, lon=0.0) if names.get(call[:2]) else None


class _SyncThread:
    """Runs a worker thread's target synchronously (deterministic tests)."""

    def __init__(self, target=None, name=None, daemon=None):
        self.target = target

    def start(self):
        self.target()


class FakeApp(DxAlarmFeatureMixin, DxpeditionsFeatureMixin):
    def __init__(self, data_dir, settings=None):
        self.data_dir = data_dir
        self.closing = False
        self.language = "de"
        self.current_page = "log"
        self.db = _Db(settings)
        self.country_db = _CountryDb()
        self.dx_cluster = SimpleNamespace(connected=False)
        self.jobs = []
        self.status_var = SimpleNamespace(set=lambda value: None)
        self._init_dxpeditions_feature()
        self._init_dxalarm_feature()
        self.dxped_auto_var = SimpleNamespace(get=lambda: True)
        self.dxped_only_new_var = SimpleNamespace(get=lambda: False)

    # Tk stand-ins
    def after(self, ms, callback):
        self.jobs.append((ms, callback))
        return f"job{len(self.jobs)}"

    def after_cancel(self, job):
        pass

    def winfo_id(self):
        return 0

    def _tr(self, value):
        return value

    def _active_station_callsign(self):
        return self.db.get_setting("station_call", "")

    def _update_qso_worked_status(self):
        pass

    def run_after_zero(self):
        self.run_jobs(0)

    def run_jobs(self, delay_ms):
        pending = [job for job in self.jobs if job[0] == delay_ms]
        self.jobs = [job for job in self.jobs if job[0] != delay_ms]
        for _ms, callback in pending:
            callback()

    def flush_alarms(self):
        """The 1.5 s batch timer fires."""
        self.run_jobs(ALARM_BATCH_MS)

    # minimal tk-variable shim for the settings loader
    def _dx_alarm_vars(self):
        if hasattr(self, "dx_alarm_enabled_var"):
            return
        mk = lambda value: _Var(value)  # noqa: E731
        cfg = self.dx_alarm_config
        self.dx_alarm_enabled_var = mk(cfg.enabled)
        self.dx_alarm_flag_vars = {name: mk(getattr(cfg, name)) for name in
                                   ("new_dxcc", "new_band", "new_mode", "source_cluster", "source_dxped")}
        self.dx_alarm_band_vars = {band: mk(True) for band in ALARM_BANDS}
        self.dx_alarm_mode_vars = {key: mk(True) for key in ("cw", "ssb", "ft", "digi")}


class _Var:
    def __init__(self, value):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


def no_error_ui():
    """Patch every messagebox so a test fails if an error dialog would appear."""
    from tkinter import messagebox

    def fail(*args, **kwargs):
        raise AssertionError(f"unexpected dialog: {args}")

    return mock.patch.multiple(messagebox, showerror=fail, showwarning=fail, showinfo=fail)


class FeatureWiringTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.thread_patch = mock.patch.object(feature_dxpeditions.threading, "Thread", _SyncThread)
        self.thread_patch.start()
        self.addCleanup(self.thread_patch.stop)
        self.notify = mock.patch("notifications.notify").start()
        self.addCleanup(mock.patch.stopall)
        self.log = mock.patch.object(feature_dxpeditions, "write_startup_log").start()

    def make_app(self, enabled=True, **settings):
        values = {"dx_alarm_enabled": "1" if enabled else "0", "station_call": "DA6IT"}
        values.update(settings)
        app = FakeApp(Path(self.tmp.name), values)
        app._load_dx_alarm_settings_to_ui()
        return app

    def test_dxpedition_background_fetch_raises_alarms(self):
        app = self.make_app()
        app._dx_alarm_worked_ready(build_alarm_index({("Tanzania", "40m", "CW")}))
        calls = []

        def fake_fetch(url, timeout=12):
            calls.append(url)
            return spots_payload(time.time()) if url.endswith("/spots") else CALENDAR

        with no_error_ui(), mock.patch.object(feature_dxpeditions, "fetch_json", fake_fetch):
            app._dx_alarm_tick()  # page not visible, alarm on -> background download
            app.run_after_zero()
        self.assertEqual(len(calls), 2)  # calendar + spots, nothing else
        app.flush_alarms()
        lines = sorted((c.args[0], c.args[1]) for c in self.notify.call_args_list)
        self.assertEqual(lines, [
            ("DX-Alarm: neues Band", "5H1LM · 20m FT8 · 14.074 MHz · Tanzania · DXpedition"),
            ("DX-Alarm: neues DXCC", "3X4U · 20m CW · 14.025 MHz · Guinea · DXpedition"),
        ])
        # 40m CW is worked -> no alarm; a second check within 30 min -> nothing new.
        self.notify.reset_mock()
        app._dx_alarm_check_dxpeditions()
        self.notify.assert_not_called()
        # The next background tick within 5 minutes does not download again.
        with mock.patch.object(feature_dxpeditions, "fetch_json", fake_fetch):
            app._dx_alarm_tick()
        self.assertEqual(len(calls), 2)
        text, _color = app._dx_alarm_status_text()
        self.assertIn("DXpeditionen: ok", text)
        self.assertIn("3X4U", text)

    def test_offline_fetch_gives_no_error_ui_and_no_notification(self):
        app = self.make_app()
        app._dx_alarm_worked_ready(build_alarm_index(set()))

        def offline(url, timeout=12):
            raise OSError("getaddrinfo failed")

        with no_error_ui(), mock.patch.object(feature_dxpeditions, "fetch_json", offline):
            app._dx_alarm_tick()
            app.run_after_zero()
            app.dx_alarm_dxped_checked = app.dx_alarm_dxped_requested = 0.0  # 5 minutes later
            app._dx_alarm_tick()
            app.run_after_zero()
        self.notify.assert_not_called()
        self.assertEqual(self.log.call_count, 1)  # the repeated offline error is logged once
        text, _color = app._dx_alarm_status_text()
        self.assertIn("DXpeditionen: offline", text)
        self.assertIn("zuletzt geprüft", text)
        # The timer keeps running for the next try.
        self.assertTrue(any(ms > 0 for ms, _cb in app.jobs))

    def test_alarm_off_keeps_fetch_only_while_page_visible(self):
        app = self.make_app(enabled=False)
        app._dx_alarm_worked_ready(build_alarm_index(set()))
        fetch = mock.Mock(side_effect=AssertionError("no download while the page is hidden"))
        with mock.patch.object(feature_dxpeditions, "fetch_json", fetch):
            app._dx_alarm_schedule(immediate=True)
            self.assertIsNone(app.dx_alarm_job)
            app._dx_alarm_tick()
            app._dxped_schedule()  # page hidden: the page's own timers stay off
            self.assertEqual(app.jobs, [])
        fetch.assert_not_called()
        # Data fetched by the visible page does not alarm while the alarm is off.
        app.dxped_calendar = feature_dxpeditions.parse_calendar(CALENDAR)
        app._dxped_fetch_done(None, spots_payload(time.time()), time.time(), "")
        self.notify.assert_not_called()
        # Visible page: the old one-minute refresh is unchanged.
        app.current_page = "dxpeditions"
        app._dxped_schedule()
        self.assertIn(feature_dxpeditions.DXPED_SPOTS_REFRESH_MS, [ms for ms, _cb in app.jobs])

    def test_switching_on_starts_background_and_off_stops_it(self):
        app = self.make_app(enabled=False)
        self.assertIsNone(app.dx_alarm_job)
        app.dx_alarm_enabled_var.set(True)
        app._dx_alarm_changed()
        self.assertEqual(app.db.values["dx_alarm_enabled"], "1")
        self.assertIsNotNone(app.dx_alarm_job)
        app.dx_alarm_enabled_var.set(False)
        app._dx_alarm_changed()
        self.assertIsNone(app.dx_alarm_job)
        self.assertEqual(app.db.values["dx_alarm_enabled"], "0")

    def load_dxpedition_data(self, app):
        """DXpedition data as the visible page would have downloaded it."""
        app.dxped_calendar = feature_dxpeditions.parse_calendar(CALENDAR)
        app.dxped_spots_payload = spots_payload(time.time())
        app.dxped_spots_skew = 0.0

    def test_switching_on_checks_existing_dxpedition_data_at_once(self):
        fetch = mock.Mock(side_effect=AssertionError("no download needed"))
        for setting in ("enabled", "source_dxped"):
            self.notify.reset_mock()
            if setting == "enabled":
                app = self.make_app(enabled=False)
            else:
                app = self.make_app(dx_alarm_source_dxped="0")
            app._dx_alarm_worked_ready(build_alarm_index({("Tanzania", "40m", "CW")}))
            self.load_dxpedition_data(app)
            with mock.patch.object(feature_dxpeditions, "fetch_json", fetch):
                if setting == "enabled":
                    app.dx_alarm_enabled_var.set(True)
                else:
                    app.dx_alarm_flag_vars["source_dxped"].set(True)
                app._dx_alarm_changed()
                app.flush_alarms()  # no tick / 5-minute download in between
            titles = sorted(c.args[0] for c in self.notify.call_args_list)
            self.assertEqual(titles, ["DX-Alarm: neues Band", "DX-Alarm: neues DXCC"], setting)
        fetch.assert_not_called()

    def test_burst_is_batched_two_alarms_plus_summary(self):
        app = self.make_app()
        hits = [(ALARM_NEW_MODE, cand(f"5H{n}AA", mode="RTTY", khz=14085)) for n in range(3)]
        hits.append((ALARM_NEW_BAND, cand("5H1LM", band="17m", khz=18080)))
        hits.append((ALARM_NEW_DXCC, cand("3X4U", "Guinea")))  # arrives last, shown first
        for hit in hits:
            app._dx_alarm_queue([hit])
        self.notify.assert_not_called()  # collected for 1.5 s
        self.assertEqual([ms for ms, _cb in app.jobs].count(ALARM_BATCH_MS), 1)  # one flush timer
        app.flush_alarms()
        lines = [(c.args[0], c.args[1]) for c in self.notify.call_args_list]
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0][0], "DX-Alarm: neues DXCC")
        self.assertEqual(lines[1][0], "DX-Alarm: neues Band")
        self.assertEqual(lines[2], ("DX-Alarm: 3 weitere", "5H0AA 20m, 5H1AA 20m, 5H2AA 20m"))
        self.assertEqual(app.dx_alarm_count, 5)
        # Three hits: still two alarms + "1 weitere".
        self.notify.reset_mock()
        app._dx_alarm_queue(hits[:3])
        app.flush_alarms()
        self.assertEqual([c.args[0] for c in self.notify.call_args_list][-1], "DX-Alarm: 1 weitere")
        self.assertEqual(self.notify.call_count, 3)

    def test_alarm_off_drops_waiting_batch(self):
        app = self.make_app()
        app._dx_alarm_queue([(ALARM_NEW_DXCC, cand("3X4U", "Guinea"))])
        app.dx_alarm_enabled_var.set(False)
        app._dx_alarm_changed()
        app.flush_alarms()
        self.notify.assert_not_called()

    def test_profile_switch_keeps_the_rate_limiter(self):
        app = self.make_app()
        app._dx_alarm_worked_ready(build_alarm_index({("Tanzania", "40m", "CW")}))
        self.load_dxpedition_data(app)
        app._dx_alarm_check_dxpeditions()
        app.flush_alarms()
        self.assertEqual(self.notify.call_count, 2)
        self.notify.reset_mock()
        app._load_dx_alarm_settings_to_ui()  # profile switch
        app._dx_alarm_worked_ready(build_alarm_index({("Tanzania", "40m", "CW")}))  # checks the DXpeditions again
        app.flush_alarms()
        self.notify.assert_not_called()

    def test_profile_reload_waits_for_new_worked_cache(self):
        app = self.make_app()
        app._dx_alarm_worked_ready(build_alarm_index(set()))
        app._load_dx_alarm_settings_to_ui()  # profile switch
        self.assertIsNone(app.dx_alarm_index)
        text, _color = app._dx_alarm_status_text()
        self.assertIn("Logbuch wird geladen", text)


class ClusterHookTests(unittest.TestCase):
    def setUp(self):
        self.notify = mock.patch("notifications.notify").start()
        self.addCleanup(mock.patch.stopall)

    def make_app(self):
        from feature_dxcluster import DxClusterFeatureMixin

        class App(DxClusterFeatureMixin, FakeApp):
            pass

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        app = App(Path(tmp.name), {"dx_alarm_enabled": "1", "station_call": "DA6IT"})
        app._init_dxcluster_feature()
        self.addCleanup(app.dx_cluster.stop)
        self.addCleanup(app.dx_spotter.stop)
        app._load_dx_alarm_settings_to_ui()
        app._dx_alarm_refresh_own_calls()
        return app

    @staticmethod
    def spot(call, khz=14025.0, mode="CW", minutes_ago=1, comment="", spotter="DL1AAA"):
        when = datetime.fromtimestamp(time.time() - minutes_ago * 60, timezone.utc)
        return DxSpot(spotter=spotter, call=call, frequency_hz=int(khz * 1000), band="20m" if 14000 <= khz <= 14350 else "17m",
                      mode=mode, comment=comment, time_utc=when.strftime("%H%M"), spotted_at_utc=when)

    def test_spots_before_worked_cache_and_backlog_are_ignored(self):
        app = self.make_app()
        app._accept_dx_cluster_spot(app.dx_cluster_generation, self.spot("3X4U"))
        self.notify.assert_not_called()  # logbook not loaded yet: no alarm storm
        app._apply_dx_cluster_worked_cache({
            "calls": set(), "countries": {("Tanzania", "20m", "FT8")}, "worked_counts": {}, "call_totals": {},
            "worked_history": None, "alarm_index": build_alarm_index({("Tanzania", "20m", "FT8")}),
        })
        app._accept_dx_cluster_spot(app.dx_cluster_generation, self.spot("3X4U", minutes_ago=20, comment="old"))
        app._accept_dx_cluster_spot(app.dx_cluster_generation, self.spot("DA6IT/P", comment="own"))
        self.notify.assert_not_called()
        app._accept_dx_cluster_spot(app.dx_cluster_generation, self.spot("3X4U", comment="new"))
        app._accept_dx_cluster_spot(app.dx_cluster_generation, self.spot("3X4U", comment="again", spotter="OK2LI"))
        app._accept_dx_cluster_spot(app.dx_cluster_generation, self.spot("5H1LM", khz=18080.0))
        app._accept_dx_cluster_spot(app.dx_cluster_generation, self.spot("5H1LM", khz=14074.0, mode="FT8"))
        app.flush_alarms()
        lines = [(c.args[0], c.args[1]) for c in self.notify.call_args_list]
        self.assertEqual(lines, [
            ("DX-Alarm: neues DXCC", "3X4U · 20m CW · 14.025 MHz · Guinea"),
            ("DX-Alarm: neues Band", "5H1LM · 17m CW · 18.080 MHz · Tanzania"),
        ])
        self.assertEqual(len(app.dx_cluster_spots), 7)  # every spot still reaches the list

    def apply_index(self, app, worked):
        app._apply_dx_cluster_worked_cache({
            "calls": set(), "countries": set(worked), "worked_counts": {}, "call_totals": {},
            "worked_history": None, "alarm_index": build_alarm_index(worked),
        })

    def accept(self, app, *args, **kwargs):
        app._accept_dx_cluster_spot(app.dx_cluster_generation, self.spot(*args, **kwargs))

    def test_cluster_hits_are_batched_by_priority(self):
        app = self.make_app()
        self.apply_index(app, {("Tanzania", "20m", "FT8")})
        app.dx_alarm_config = DxAlarmConfig(enabled=True, new_mode=True)
        self.accept(app, "5H1LM", khz=14025.0, mode="CW", comment="CW 20 dB")  # new mode
        self.accept(app, "5H1LM", khz=18080.0, comment="b")  # new band
        self.accept(app, "3X4U", khz=14026.0, comment="c")  # new DXCC
        self.notify.assert_not_called()
        app.flush_alarms()
        self.assertEqual([c.args[0] for c in self.notify.call_args_list],
                         ["DX-Alarm: neues DXCC", "DX-Alarm: neues Band", "DX-Alarm: 1 weitere"])

    def test_reconnect_backlog_is_ignored(self):
        app = self.make_app()
        self.apply_index(app, {("Tanzania", "20m", "FT8")})
        app._dx_alarm_cluster_connected()
        self.accept(app, "3X4U", minutes_ago=3, comment="backlog")  # < 10 min, but before the login
        app.flush_alarms()
        self.notify.assert_not_called()
        self.accept(app, "3X4U", minutes_ago=0, comment="live")
        app.flush_alarms()
        self.assertEqual(self.notify.call_count, 1)

    def test_cluster_ft8_spot_without_comment_counts_as_ft8(self):
        app = self.make_app()
        self.apply_index(app, {("Tanzania", "20m", "FT8")})
        app.dx_alarm_config = DxAlarmConfig(enabled=True, new_mode=True,
                                            mode_groups=frozenset({"cw", "ssb", "ft"}))  # "andere Digi" off
        self.accept(app, "5H1LM", khz=14075.3, mode=infer_spot_mode("", 14_075_300))  # worked FT8: nothing
        self.accept(app, "3X4U", khz=14075.3, mode=infer_spot_mode("", 14_075_300))
        app.flush_alarms()
        self.assertEqual([(c.args[0], c.args[1]) for c in self.notify.call_args_list],
                         [("DX-Alarm: neues DXCC", "3X4U · 20m FT8 · 14.075 MHz · Guinea")])
        self.assertEqual(app.dx_cluster_spots[0][1].mode, "MFSK")  # the table keeps its estimate

    def test_just_logged_qso_counts_as_worked_until_next_index(self):
        from feature_logbook import LogbookFeatureMixin

        app = self.make_app()
        app.ui_preferences = SimpleNamespace(qso_notifications=False)
        self.apply_index(app, {("Tanzania", "20m", "FT8")})
        with mock.patch("feature_logbook.notify_qso_logged"):
            LogbookFeatureMixin._notify_qso_saved(app, {"call": "3X4U", "band": "20M", "mode": "CW"})
            LogbookFeatureMixin._notify_qso_saved(app, {"call": "5H1LM", "band": "", "freq": "18.080", "mode": "CW"})
        self.accept(app, "3X4U", comment="just worked")
        self.accept(app, "5H1LM", khz=18080.0, comment="just worked")
        app.flush_alarms()
        self.notify.assert_not_called()
        self.accept(app, "3X4U", khz=18081.0, comment="other band")
        app.flush_alarms()
        self.assertEqual([c.args[0] for c in self.notify.call_args_list], ["DX-Alarm: neues Band"])
        # An index built before the save does not contain the QSO: still pending.
        self.apply_index(app, {("Tanzania", "20m", "FT8")})
        self.assertEqual(len(app.dx_alarm_pending_worked), 2)
        # The index with the new QSOs replaces the pending entries.
        self.apply_index(app, {("Tanzania", "20m", "FT8"), ("Guinea", "20m", "CW"), ("Tanzania", "17m", "CW")})
        self.assertEqual(app.dx_alarm_pending_worked, {})

    def test_wrong_pc_clock_gives_a_quiet_status_hint(self):
        app = self.make_app()
        self.apply_index(app, {("Tanzania", "20m", "FT8")})
        with mock.patch("feature_dxalarm.write_startup_log"), no_error_ui():
            # Login backlog (inside the grace period) never counts.
            app._dx_alarm_cluster_connected()
            for number in range(6):
                self.accept(app, f"3X{number}AA", minutes_ago=20, comment="backlog")
            self.assertFalse(app.dx_alarm_clock_hint)
            app.dx_alarm_cluster_connected_ts -= 120  # two minutes after the login
            # Old spots with different ages (a late backlog) do not count either.
            for number, minutes in enumerate((15, 40, 25, 90, 12, 33)):
                self.accept(app, f"3X{number}BB", minutes_ago=minutes, comment="old")
            self.assertFalse(app.dx_alarm_clock_hint)
            # Live spots that all look 20 minutes old: the PC clock is ahead.
            for number in range(5):
                self.accept(app, f"3X{number}CC", minutes_ago=20, comment="live")
            self.assertTrue(app.dx_alarm_clock_hint)
            text, _color = app._dx_alarm_status_text()
            self.assertIn(CLOCK_HINT_TEXT, text)
            # Day rollback (PC clock behind): ages of ~1 day, also consistent.
            app.dx_alarm_clock_hint, app.dx_alarm_clock_drops = False, []
            for number in range(5):
                self.accept(app, f"3X{number}DD", minutes_ago=24 * 60 - 12, comment="live")
            self.assertTrue(app.dx_alarm_clock_hint)
            # A fresh spot clears the hint.
            self.accept(app, "3X4U", minutes_ago=0, comment="fresh")
            self.assertFalse(app.dx_alarm_clock_hint)
            self.assertNotIn(CLOCK_HINT_TEXT, app._dx_alarm_status_text()[0])
        self.assertEqual(len(app.dx_cluster_spots), 23)  # every spot still reaches the list

    def test_alarm_exception_never_breaks_the_spot_list(self):
        app = self.make_app()
        app.dx_alarm_index = build_alarm_index(set())
        with mock.patch.object(app, "_dx_cluster_country", side_effect=RuntimeError("boom")), \
                mock.patch("feature_dxalarm.write_startup_log"):
            app._accept_dx_cluster_spot(app.dx_cluster_generation, self.spot("3X4U"))
        self.assertEqual(len(app.dx_cluster_spots), 1)
        self.notify.assert_not_called()


class NotifyHelperTests(unittest.TestCase):
    def test_notify_uses_the_shared_queue_and_cleans_text(self):
        import notifications

        with mock.patch.object(notifications, "_enqueue") as enqueue:
            notifications.notify("DX-Alarm: neues DXCC", "3X4U\x07 · 20m", window_id=5)
            notifications.notify("x", "y", enabled=False)
        enqueue.assert_called_once_with(("DX-Alarm: neues DXCC", "3X4U · 20m", 5))


if __name__ == "__main__":
    unittest.main()
