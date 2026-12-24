"""WS/WSJT-X repeat logs of one contact must not become extra QSOs.

Cases taken from a real WS log (DA6IT, 2026-11/12): WS logged RK3AW twice
and the DXpedition 3X4U seven times; the logbook already held one QSO per
contact with a time a few minutes off, so the 90-second window alone
imported three duplicates and uploaded them to Wavelog.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from logger_core import LogStore, MetadataDB, qso_hash, qso_to_adif_record
from qso_duplicates import QsoMatcher, group_repeated_logs, group_representative
from wsjtx_sync import WsjtxSyncSettings, sync_wsjtx_with_local


def ws(call, time_on, time_off, sent="", rcvd="", *, date="2026-11-22", freq="21.093104",
       band="15m", mode="FT8", station="DA6IT"):
    return {
        "call": call, "qso_date": date, "time_on": time_on, "qso_date_off": date,
        "time_off": time_off, "freq": freq, "band": band, "mode": mode,
        "rst_sent": sent, "rst_rcvd": rcvd, "station_call": station,
    }


# Exactly as WS logged them (TIME_ON, TIME_OFF, reports).
WS_3X4U = [
    ws("3X4U", "135545", "135644", "-23", "-03"),
    ws("3X4U", "135545", "135647", "", "-06"),
    ws("3X4U", "135645", "135749"),
    ws("3X4U", "141115", "141215", "-10", "-07", freq="21.092245"),
    ws("3X4U", "141130", "141232", "-10", "-07", freq="21.092245"),
    ws("3X4U", "141245", "141356", "-10", "-07", freq="21.092245"),
    ws("3X4U", "141400", "141503", "-10", "-07", freq="21.092245"),
]
WS_RK3AW = [
    ws("RK3AW", "111130", "111245", "-13", "-07", date="2026-11-12", freq="21.074896"),
    ws("RK3AW", "111330", "111350", "-13", "-07", date="2026-11-12", freq="21.074896"),
]
# What the logbook (from Wavelog) already had: one QSO per contact.
LOCAL = [
    ws("3X4U", "135824", "135824", "-23", "-03", freq="21.0932"),
    ws("3X4U", "141200", "141200", "-10", "-07", freq="21.0932"),
    ws("RK3AW", "111330", "111350", "-13", "-07", date="2026-11-12", freq="21.074896"),
]


class RepeatLogGroupingTests(unittest.TestCase):
    def test_ws_repeat_logs_form_one_group_per_contact(self):
        groups = group_repeated_logs(WS_3X4U + WS_RK3AW)
        self.assertEqual([len(g) for g in groups], [3, 4, 2])
        self.assertEqual(group_representative(groups[0])["rst_sent"], "-23")

    def test_genuine_second_contact_stays_separate(self):
        # 3X4U worked again 14 min later with different reports: two QSOs.
        groups = group_repeated_logs([LOCAL[0], LOCAL[1]])
        self.assertEqual(len(groups), 2)
        matcher = QsoMatcher([LOCAL[0]], same_report_window_seconds=600)
        self.assertIsNone(matcher.find(LOCAL[1]))

    def test_same_reports_within_window_match_only_when_enabled(self):
        self.assertIsNone(QsoMatcher([LOCAL[0]]).find(WS_3X4U[0]))
        self.assertIsNotNone(QsoMatcher([LOCAL[0]], same_report_window_seconds=600).find(WS_3X4U[0]))

    def test_missing_reports_do_not_use_the_wide_window(self):
        matcher = QsoMatcher([LOCAL[0]], same_report_window_seconds=600)
        self.assertIsNone(matcher.find(WS_3X4U[1]))  # only RST_RCVD, 159 s away

    def test_non_digital_records_are_never_grouped(self):
        a = ws("DL1AAA", "100000", "100100", "59", "59", mode="SSB")
        b = ws("DL1AAA", "100130", "100200", "59", "59", mode="SSB")
        self.assertEqual(len(group_repeated_logs([a, b])), 2)

    def test_midnight_wrap_and_implausible_time_off(self):
        a = ws("DL1AAA", "235930", "000030", "-01", "-02", date="2026-11-22")
        b = ws("DL1AAA", "000100", "000130", "-01", "-02", date="2026-11-23")
        self.assertEqual(len(group_repeated_logs([a, b])), 1)
        c = ws("DL2BBB", "100000", "120000", "-01", "-02")  # 2 h TIME_OFF ignored
        d = ws("DL2BBB", "103000", "103100", "-03", "-04")
        self.assertEqual(len(group_repeated_logs([c, d])), 2)


    def test_report_format_is_normalised(self):
        a = ws("DL1AAA", "100000", "100100", "-3", "5")
        b = ws("DL1AAA", "100400", "100500", "-03", "+05")
        self.assertIsNotNone(QsoMatcher([a], same_report_window_seconds=600).find(b))

    def test_window_never_applies_to_non_digital_modes(self):
        a = ws("DL1AAA", "100000", "100100", "59", "59", mode="SSB")
        b = ws("DL1AAA", "100400", "100500", "59", "59", mode="SSB")
        self.assertIsNone(QsoMatcher([a], same_report_window_seconds=600).find(b))

    def test_chain_breaks_on_other_station_or_frequency(self):
        a = ws("DL1AAA", "100000", "100100", "-1", "-2")
        b = ws("DL1AAA", "100130", "100230", "-1", "-2", station="DK0GN")
        c = ws("DL1AAA", "100130", "100230", "-1", "-2", freq="21.120000")
        self.assertEqual(len(group_repeated_logs([a, b])), 2)
        self.assertEqual(len(group_repeated_logs([a, c])), 2)

    def test_four_digit_time_without_time_off(self):
        a = ws("DL1AAA", "1000", "", "-1", "-2")
        b = ws("DL1AAA", "1001", "", "-1", "-2")
        self.assertEqual(len(group_repeated_logs([a, b])), 1)

    def test_default_matcher_unchanged_for_import_and_udp(self):
        # Without the file-sync window two FT8 QSOs 5 min apart stay separate,
        # even with identical reports (LogStore.import_adif, UDP logging).
        a = ws("DL1AAA", "100000", "100100", "-10", "-10")
        b = ws("DL1AAA", "100500", "100600", "-10", "-10")
        self.assertIsNone(QsoMatcher([a]).find(b))

    def test_chained_entries_count_as_one_contact_even_with_other_reports(self):
        # Intended trade-off: WS repeats often differ by 1-2 dB, so a chain
        # (each start <= 90 s after the previous end) is one contact.
        a = ws("3X4U", "100000", "100100", "-23", "-03")
        b = ws("3X4U", "100200", "100300", "-10", "-07")
        self.assertEqual(len(group_repeated_logs([a, b])), 1)

class RepeatLogSyncTests(unittest.TestCase):
    def _run(self, local_rows, ws_rows):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        store = LogStore(root / "logs", "test")
        db = MetadataDB(root / "metadata.db")
        self.addCleanup(db.close)
        db.set_setting("station_call", "DA6IT")
        db.set_setting("operator_call", "DA6IT")
        for row in local_rows:
            saved = store.add(dict(row))
            db.ensure_local(saved["local_id"], qso_hash(saved))
        path = root / "WS - DA6IT" / "wsjtx_log.adi"
        path.parent.mkdir(parents=True)
        path.write_text("".join(qso_to_adif_record(dict(r)) for r in ws_rows), encoding="utf-8")
        settings = WsjtxSyncSettings(enabled=True, log_path=path, profile_name="DA6IT", sync_on_manual=True)
        return store, settings, db

    def test_real_case_imports_and_appends_nothing(self):
        store, settings, db = self._run(LOCAL, WS_3X4U + WS_RK3AW)
        result = sync_wsjtx_with_local(store, db, settings)
        self.assertEqual(result.imported_to_local, 0)
        self.assertEqual(result.appended_to_wsjtx, 0)
        self.assertEqual(result.duplicates_from_wsjtx, 9)
        self.assertEqual(len(store.scan()), 3)

    def test_unknown_repeat_group_is_imported_once_and_sync_is_idempotent(self):
        store, settings, db = self._run([], WS_3X4U + WS_RK3AW)
        first = sync_wsjtx_with_local(store, db, settings)
        self.assertEqual(first.imported_to_local, 3)  # 3X4U twice (two contacts) + RK3AW once
        self.assertEqual(first.duplicates_from_wsjtx, 6)
        self.assertEqual(first.appended_to_wsjtx, 0)
        times = sorted((q["call"], q["time_on"]) for q in store.scan())
        self.assertEqual(times, [("3X4U", "135545"), ("3X4U", "141115"), ("RK3AW", "111130")])
        second = sync_wsjtx_with_local(store, db, settings)
        self.assertEqual((second.imported_to_local, second.appended_to_wsjtx), (0, 0))


    def test_matcher_knows_all_members_of_an_imported_group(self):
        # Third entry matches only the non-representative member (same reports).
        rows = [
            ws("3X4U", "100000", "100100", "-23", "-03"),
            ws("3X4U", "100130", "100200", "-10", "-07"),
            ws("3X4U", "100900", "101000", "-10", "-07"),
        ]
        store, settings, db = self._run([], rows)
        result = sync_wsjtx_with_local(store, db, settings)
        self.assertEqual(result.imported_to_local, 1)
        self.assertEqual(result.duplicates_from_wsjtx, 2)
        for _ in range(2):  # later runs must not import 10:09 either
            again = sync_wsjtx_with_local(store, db, settings)
            self.assertEqual((again.imported_to_local, again.appended_to_wsjtx), (0, 0))
        self.assertEqual([q["time_on"] for q in store.scan()], ["100000"])

    def test_known_group_members_cover_later_entries(self):
        # Logbook already has 10:00:30 (from Wavelog): 10:09 matches only the
        # second repeat and must not be imported.
        rows = [
            ws("3X4U", "100000", "100100", "-23", "-03"),
            ws("3X4U", "100130", "100200", "-10", "-07"),
            ws("3X4U", "100900", "101000", "-10", "-07"),
        ]
        store, settings, db = self._run([ws("3X4U", "100030", "100030", "-23", "-03")], rows)
        result = sync_wsjtx_with_local(store, db, settings)
        self.assertEqual(result.imported_to_local, 0)

    def test_reverse_direction_uses_the_report_window(self):
        # Logbook QSO 13:58:24 is the WS entry 13:55:45 (same reports): not appended.
        store, settings, db = self._run([LOCAL[0]], [WS_3X4U[0]])
        result = sync_wsjtx_with_local(store, db, settings)
        self.assertEqual((result.imported_to_local, result.appended_to_wsjtx), (0, 0))

    def test_genuine_second_contact_is_appended_to_ws(self):
        store, settings, db = self._run([LOCAL[0], LOCAL[1]], [WS_3X4U[0]])
        result = sync_wsjtx_with_local(store, db, settings)
        self.assertEqual((result.imported_to_local, result.appended_to_wsjtx), (0, 1))

if __name__ == "__main__":
    unittest.main()
