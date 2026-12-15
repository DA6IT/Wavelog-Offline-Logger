"""Wavelog 3.2.6: new fields in the JSON QSO object (tx_pwr, operator,
contest_id, qso_date_off, station/MY_* fields) must neither flip every linked
QSO to "changed in Wavelog" nor corrupt or clear local data."""
from __future__ import annotations

import re
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main

from logger_core import (
    LogStore, MetadataDB, SyncEngine, WavelogError, qso_hash, remote_hash, remote_hash_matches,
    remote_to_local,
)


def wavelog_row(wid: int, call: str, minute: int, *, version: str = "3.2.6", **hidden) -> dict:
    """A QSO as GET /api/v2/qso returns it; ``hidden`` holds the 3.2.6-only values."""
    row = {
        "id": wid, "station_id": 1, "call": call, "band": "20m", "mode": "SSB", "submode": "USB",
        "freq": "14250000", "freq_rx": None, "qso_date": f"2026-12-01 12:{minute:02d}:00", "qslsdate": None,
        "rst_sent": "59", "rst_rcvd": "59", "gridsquare": "JO31", "name": None, "comment": None, "notes": None,
        "qth": None, "prop_mode": None, "sat_name": None, "sat_mode": None, "sota_ref": None, "pota_ref": None,
        "wwff_ref": None, "iota": None, "sig": None, "sig_info": None, "darc_dok": None, "state": None,
        "cnty": None, "cqz": 14, "ituz": 28, "qsl_via": None, "qsl_sent": "N", "qsl_sent_via": None,
        "email": None, "srx": None, "stx": None, "srx_string": None, "stx_string": None, "band_rx": None,
    }
    if version == "3.2.6":
        row.update({
            "qslrdate": None, "qso_date_off": hidden.get("time_off", f"2026-12-01 12:{minute:02d}:00"),
            "operator": hidden.get("operator"), "owner_callsign": None, "tx_pwr": hidden.get("tx_pwr"),
            "contest_id": hidden.get("contest_id"), "station_callsign": "DA6IT", "my_sota_ref": None,
            "my_pota_ref": None, "my_wwff_ref": None, "my_sig": None, "my_sig_info": None,
            "my_gridsquare": "JO31AB", "my_vucc_grids": "", "qsl_rcvd": "N", "qsl_rcvd_via": None,
        })
    return row


class FakeWavelog:
    """Keeps server-side rows and renders them as Wavelog 3.2.5 or 3.2.6 would."""

    def __init__(self):
        self.version = "3.2.5"
        self.rows: dict[int, dict] = {}
        self.next_id = 100
        self.patched: list[tuple[int, dict]] = []

    def render(self, wid: int) -> dict:
        data = self.rows[wid]
        visible = {k: v for k, v in data.items() if not k.startswith("_")}
        hidden = {k[1:]: v for k, v in data.items() if k.startswith("_")}
        minute = int(visible["qso_date"][14:16])
        row = wavelog_row(wid, visible["call"], minute, version=self.version, **hidden)
        row.update(visible)
        return row

    def token_info(self):
        return {"scopes": []}

    def list_qsos(self, **_kwargs):
        return [self.render(wid) for wid in sorted(self.rows)]

    def export_qsos_adif(self, **_kwargs):
        return []

    def list_confirmations(self, **_kwargs):
        return []

    def get_qso(self, wid):
        if int(wid) not in self.rows:
            raise WavelogError("HTTP 404: not_found: QSO not found", status=404)
        return self.render(int(wid))

    def create_qso(self, payload):
        self.next_id += 1
        t = payload["time_on"]
        self.rows[self.next_id] = {
            "call": payload["call"], "band": payload["band"], "station_id": payload["station_profile_id"],
            "qso_date": f"{payload['qso_date']} {t[:2]}:{t[2:4]}:00", "comment": payload.get("comment"),
            "_tx_pwr": payload.get("tx_pwr"), "_operator": payload.get("operator"),
            "_contest_id": payload.get("contest_id"),
        }
        return self.render(self.next_id)

    def patch_qso(self, wid, payload):
        self.patched.append((wid, dict(payload)))
        row = self.rows[wid]
        for key, value in payload.items():
            if key == "tx_pwr":
                row["_tx_pwr"] = value
            elif key not in ("station_profile_id", "qso_date", "time_on", "time_off", "mode", "freq"):
                row[key] = value
        return self.render(wid)

    def delete_qso(self, wid):
        self.rows.pop(int(wid), None)


class Wavelog326Fixture(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.temp = Path(directory.name)
        self.store = LogStore(self.temp / "logs")
        self.db = MetadataDB(self.temp / "meta.sqlite")
        self.addCleanup(self.db.close)
        self.server = FakeWavelog()
        self.engine = SyncEngine(self.store, self.db, self.server)
        self.smap = {1: {"id": 1, "callsign": "DA6IT"}}

    def add_local(self, call: str, minute: int, **fields) -> dict:
        q = {"call": call, "band": "20m", "mode": "USB", "freq": "14.25", "qso_date": "2026-12-01",
             "time_on": f"12{minute:02d}00", "rst_sent": "59", "rst_rcvd": "59", **fields}
        q = self.store.add(q)
        self.db.ensure_local(q["local_id"], qso_hash(q))
        return q


class RemoteToLocalTests(TestCase):
    def test_json_end_time_is_split_into_adif_date_and_time(self):
        rq = remote_to_local(wavelog_row(1, "DL1AB", 5, time_off="2026-12-02 00:10:30"))
        self.assertEqual(rq["qso_date_off"], "2026-12-02")
        self.assertEqual(rq["time_off"], "001030")

    def test_end_time_from_adif_export_still_wins(self):
        row = wavelog_row(1, "DL1AB", 5, time_off="2026-12-01 12:05:00")
        row.update({"time_off": "123000", "qso_date_off": "2026-12-01"})  # enriched from ADIF
        rq = remote_to_local(row)
        self.assertEqual((rq["qso_date_off"], rq["time_off"]), ("2026-12-01", "123000"))

    def test_invalid_or_empty_end_time_is_ignored(self):
        for value in (None, "", "0000-00-00 00:00:00", "garbage"):
            rq = remote_to_local(wavelog_row(1, "DL1AB", 5, time_off=value))
            self.assertNotIn("qso_date_off", rq, value)
            self.assertNotIn("time_off", rq, value)

    def test_tx_power_float_is_stored_compact(self):
        self.assertEqual(remote_to_local(wavelog_row(1, "DL1AB", 5, tx_pwr=100.0))["tx_pwr"], "100")
        self.assertEqual(remote_to_local(wavelog_row(1, "DL1AB", 5, tx_pwr=2.5))["tx_pwr"], "2.5")

    def test_empty_read_only_fields_do_not_clear(self):
        rq = remote_to_local(wavelog_row(1, "DL1AB", 5, tx_pwr=None, operator=None, contest_id=""))
        for key in ("tx_pwr", "operator_call", "contest_id"):
            self.assertNotIn(key, rq)
        rq = remote_to_local(wavelog_row(1, "DL1AB", 5, operator="da6it", contest_id="cq-ww-ssb"))
        self.assertEqual((rq["operator_call"], rq["contest_id"]), ("DA6IT", "CQ-WW-SSB"))

    def test_station_side_json_fields_are_not_taken_as_qso_values(self):
        rq = remote_to_local(wavelog_row(1, "DL1AB", 5))
        self.assertNotIn("my_gridsquare", rq)
        self.assertEqual(rq["station_call"], "DA6IT")


class RemoteHashTests(TestCase):
    def test_baseline_from_325_matches_326_object(self):
        old = wavelog_row(7, "DL1AB", 5, version="3.2.5")
        new = wavelog_row(7, "DL1AB", 5, tx_pwr=100.0, operator="DA6IT")
        self.assertNotEqual(remote_hash(old), remote_hash(new))
        self.assertTrue(remote_hash_matches(remote_hash(old), new))
        # ADIF enrichment of 3.2.5 already supplied the operator
        enriched = dict(old, operator="DA6IT")
        self.assertTrue(remote_hash_matches(remote_hash(enriched), new))

    def test_real_remote_edits_are_still_detected(self):
        old = wavelog_row(7, "DL1AB", 5, version="3.2.5")
        edited = wavelog_row(7, "DL1AB", 5, tx_pwr=100.0)
        edited["name"] = "Hans"
        self.assertFalse(remote_hash_matches(remote_hash(old), edited))
        current = wavelog_row(7, "DL1AB", 5, tx_pwr=100.0)
        self.assertFalse(remote_hash_matches(remote_hash(current), dict(current, tx_pwr=5.0)))


class SyncAcrossServerUpgradeTests(Wavelog326Fixture):
    def test_upgrade_causes_no_mass_update_or_conflict(self):
        for minute in range(4):
            self.add_local(f"DL{minute}AB", minute, tx_pwr="100", operator_call="DA6IT")
        self.engine.sync(1, self.smap)
        summary = self.engine.sync(1, self.smap)
        self.assertEqual((summary.remote_updated, summary.conflicts), (0, 0))
        edited = self.store.scan()[0]
        edited = dict(edited, comment="local edit")
        self.store.update(edited["local_id"], edited)
        before = self.store.canonical_path.read_text(encoding="utf-8")

        self.server.version = "3.2.6"
        summary = self.engine.sync(1, self.smap)
        self.assertEqual(summary.remote_updated, 0)
        self.assertEqual(summary.conflicts, 0)
        self.assertEqual(summary.patched, 1)
        after = self.store.canonical_path.read_text(encoding="utf-8")
        self.assertEqual(sorted(set(re.findall(r"<TX_PWR:\d+>[^<]*", after))), ["<TX_PWR:3>100"])
        self.assertNotIn("QSO_DATE_OFF", after)
        self.assertEqual(before.count("<CALL:"), after.count("<CALL:"))
        # The baseline is current now: a later power edit in Wavelog is pulled.
        wid = next(iter(self.server.rows))
        self.server.rows[wid]["_tx_pwr"] = 5
        summary = self.engine.sync(1, self.smap)
        self.assertEqual(summary.remote_updated, 1)
        powers = {q["tx_pwr"] for q in self.store.scan()}
        self.assertEqual(powers, {"100", "5"})

    def test_remote_edit_keeps_local_contest_and_operator_wavelog_lacks(self):
        self.server.version = "3.2.6"
        self.server.next_id = 76
        self.server.create_qso({"call": "DL9XYZ", "band": "20m", "station_profile_id": 1,
                                "qso_date": "2026-12-01", "time_on": "120900"})
        q = self.add_local("DL9XYZ", 9, contest_id="DARC-10M", operator_call="DA6IT", stx="12", srx="34")
        summary = self.engine.sync(1, self.smap)
        self.assertEqual(summary.linked, 1)
        self.server.rows[77]["name"] = "Hans"  # edited in the Wavelog web UI
        summary = self.engine.sync(1, self.smap)
        self.assertEqual(summary.remote_updated, 1)
        local = self.store.find(q["local_id"])
        self.assertEqual(local["name"], "Hans")
        self.assertEqual(local["contest_id"], "DARC-10M")
        self.assertEqual(local["operator_call"], "DA6IT")


if __name__ == "__main__":
    main()
