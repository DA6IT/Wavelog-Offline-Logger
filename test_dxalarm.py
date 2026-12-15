from __future__ import annotations

import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import feature_dxpeditions
from dx_cluster import DxSpot
from feature_dxalarm import (
    ALARM_NEW_BAND,
    ALARM_NEW_DXCC,
    ALARM_NEW_MODE,
    ALARM_BANDS,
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
    decide_alarm,
    mode_group,
    own_call_set,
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
        pending = [job for job in self.jobs if job[0] == 0]
        self.jobs = [job for job in self.jobs if job[0] != 0]
        for _ms, callback in pending:
            callback()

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
        lines = [(c.args[0], c.args[1]) for c in self.notify.call_args_list]
        self.assertEqual(lines, [
            ("DX-Alarm: neues DXCC", "3X4U · 20m CW · 14.025 MHz · Guinea"),
            ("DX-Alarm: neues Band", "5H1LM · 17m CW · 18.080 MHz · Tanzania"),
        ])
        self.assertEqual(len(app.dx_cluster_spots), 7)  # every spot still reaches the list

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
