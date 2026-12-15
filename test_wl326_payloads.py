"""Wavelog 3.2.6: PATCH/create payloads.

- station_profile_id in a PATCH moves the QSO and, since 3.2.6, rewrites its
  MY_* / station fields from the location's current values, even for the
  same id; it must only be sent for a real move.
- gridsquare (PATCH), PROP_MODE and SAT_MODE are validated strictly; an
  invalid value rejects the whole request with HTTP 400.
"""
from __future__ import annotations

import re
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main

from logger_core import (
    LogStore, MetadataDB, SyncEngine, WavelogError, local_patch_payload, local_to_wavelog, qso_hash,
    wavelog_prop_mode, wavelog_sat_mode_ok, wavelog_single_grid_ok,
)

PROP_MODES = {"AS", "AUE", "AUR", "BS", "ECH", "EME", "ES", "F2", "FAI", "GWAVE", "INTERNET", "ION", "IRL",
              "LOS", "MS", "RPT", "RS", "SAT", "TEP", "TR"}


def remote(wid=7, station_id=1, **extra):
    row = {"id": wid, "station_id": station_id, "call": "DL1AB", "band": "20m", "mode": "SSB", "submode": "USB",
           "freq": "14250000", "qso_date": "2026-12-01 12:00:00", "qso_date_off": "2026-12-01 12:05:00",
           "rst_sent": "59", "rst_rcvd": "59", "gridsquare": "JO31", "name": None, "comment": None}
    row.update(extra)
    return row


def local(**extra):
    q = {"local_id": "x", "call": "DL1AB", "band": "20m", "mode": "USB", "freq": "14.25",
         "qso_date": "2026-12-01", "time_on": "120000", "rst_sent": "59", "rst_rcvd": "59",
         "gridsquare": "JO31", "comment": "edit"}
    q.update(extra)
    return q


class ValidatorTests(TestCase):
    def test_grid(self):
        for ok in ("JO", "jo31", "JO31AB", "JO31ab12", "JO31AB12CD", " JO31 "):
            self.assertTrue(wavelog_single_grid_ok(ok), ok)
        for bad in ("", "JO3", "JO31A", "JO31,JO32", "ZZ99", "JO31AB1", "JO31YZ"):
            self.assertFalse(wavelog_single_grid_ok(bad), bad)

    def test_sat_mode_and_prop_mode(self):
        for ok in ("U/V", "v/u", "VU", "B", " L/S "):
            self.assertTrue(wavelog_sat_mode_ok(ok), ok)
        for bad in ("Mode B", "U/V FM", "LEO", "U//V", ""):
            self.assertFalse(wavelog_sat_mode_ok(bad), bad)
        self.assertEqual(wavelog_prop_mode(" es "), "ES")
        self.assertEqual(wavelog_prop_mode("TROPO"), "")
        self.assertEqual({wavelog_prop_mode(m) for m in PROP_MODES}, PROP_MODES)


class PayloadTests(TestCase):
    def test_patch_without_station_id_for_same_location(self):
        self.assertNotIn("station_profile_id", local_patch_payload(local(), 1, remote(station_id=1)))
        self.assertNotIn("station_profile_id", local_patch_payload(local(), 1, None))

    def test_patch_keeps_a_real_move(self):
        self.assertEqual(local_patch_payload(local(), 2, remote(station_id=1))["station_profile_id"], 2)

    def test_create_still_names_the_location(self):
        self.assertEqual(local_to_wavelog(local(), 3, include_operator=True)["station_profile_id"], 3)

    def test_invalid_grid_left_out_of_patch(self):
        for bad in ("JO31,JO32", "JO31A"):
            self.assertNotIn("gridsquare", local_patch_payload(local(gridsquare=bad), 1, remote()))
        self.assertEqual(local_patch_payload(local(gridsquare="JO31AB"), 1, remote())["gridsquare"], "JO31AB")
        self.assertEqual(local_patch_payload(local(gridsquare="jo31ab12"), 1, remote())["gridsquare"], "jo31ab12")
        self.assertEqual(local_patch_payload(local(gridsquare=""), 1, remote())["gridsquare"], "")

    def test_invalid_prop_and_sat_mode_not_sent(self):
        q = local(prop_mode="TROPO", adif_extra={"SAT_MODE": "Mode B", "SAT_NAME": "QO-100"})
        for payload in (local_to_wavelog(q, 1, include_operator=True), local_patch_payload(q, 1, remote())):
            self.assertNotIn("prop_mode", payload)
            self.assertNotIn("sat_mode", payload)
            self.assertEqual(payload["sat_name"], "QO-100")
        q = local(prop_mode="sat", adif_extra={"SAT_MODE": "U/V"})
        payload = local_to_wavelog(q, 1)
        self.assertEqual((payload["prop_mode"], payload["sat_mode"]), ("SAT", "U/V"))


class StrictWavelog:
    """Fake Wavelog 3.2.6 PATCH: strict validation and station-move side effects."""

    def __init__(self):
        self.rows: dict[int, dict] = {}
        self.next_id = 40

    def token_info(self):
        return {"scopes": []}

    def list_qsos(self, **_kwargs):
        return [dict(r) for r in self.rows.values()]

    def export_qsos_adif(self, **_kwargs):
        return []

    def list_confirmations(self, **_kwargs):
        return []

    def get_qso(self, wid):
        if wid not in self.rows:
            raise WavelogError("HTTP 404: not_found: QSO not found", status=404)
        return dict(self.rows[wid])

    @staticmethod
    def _validate(payload):
        grid = payload.get("gridsquare")
        if grid and not re.fullmatch(r"[A-R]{2}([0-9]{2}([A-X]{2}([0-9]{2}([A-X]{2})?)?)?)?", grid.upper()):
            raise WavelogError("HTTP 400: validation_error: Invalid gridsquare", status=400)
        if payload.get("prop_mode") and payload["prop_mode"].upper() not in PROP_MODES:
            raise WavelogError("HTTP 400: validation_error: Invalid prop_mode", status=400)
        if payload.get("sat_mode") and not re.fullmatch(r"[A-Z](/?[A-Z])?", payload["sat_mode"].upper()):
            raise WavelogError("HTTP 400: validation_error: Invalid sat_mode", status=400)

    def create_qso(self, payload):
        self._validate({k: v for k, v in payload.items() if k != "gridsquare"})  # create drops a bad grid
        self.next_id += 1
        t = payload["time_on"]
        self.rows[self.next_id] = {
            "id": self.next_id, "station_id": payload["station_profile_id"], "call": payload["call"],
            "band": payload["band"], "mode": "SSB", "submode": "USB", "freq": "14250000",
            "qso_date": f"{payload['qso_date']} {t[:2]}:{t[2:4]}:00", "comment": payload.get("comment"),
            "gridsquare": None, "my_pota_ref": "DE-0001",  # recorded at the activation
        }
        return dict(self.rows[self.next_id])

    def patch_qso(self, wid, payload):
        self._validate(payload)
        row = self.rows[wid]
        if "station_profile_id" in payload:
            row["station_id"] = payload["station_profile_id"]
            row["my_pota_ref"] = "DE-9999"  # the location's current reference
        row.update({k: v for k, v in payload.items()
                    if k in ("comment", "name", "gridsquare", "prop_mode", "sat_mode", "sat_name")})
        return dict(row)

    def delete_qso(self, wid):
        self.rows.pop(wid, None)


class SyncTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        temp = Path(directory.name)
        self.store = LogStore(temp / "logs")
        self.db = MetadataDB(temp / "meta.sqlite")
        self.addCleanup(self.db.close)
        self.server = StrictWavelog()
        self.engine = SyncEngine(self.store, self.db, self.server)
        self.smap = {1: {"id": 1, "callsign": "DA6IT"}}

    def test_local_edit_reaches_wavelog_without_moving_or_400(self):
        q = self.store.add({"call": "DL1AB", "band": "20m", "mode": "USB", "freq": "14.25",
                            "qso_date": "2026-12-01", "time_on": "120000", "gridsquare": "JO31A",
                            "prop_mode": "TROPO", "adif_extra": {"SAT_MODE": "Mode B"}})
        self.db.ensure_local(q["local_id"], qso_hash(q))
        summary = self.engine.sync(1, self.smap)
        self.assertEqual((summary.pushed, summary.errors), (1, 0))
        edited = dict(self.store.find(q["local_id"]), comment="nachgetragen")
        self.store.update(q["local_id"], edited)
        summary = self.engine.sync(1, self.smap)
        self.assertEqual((summary.patched, summary.errors), (1, 0))
        row = next(iter(self.server.rows.values()))
        self.assertEqual(row["comment"], "nachgetragen")
        self.assertEqual(row["my_pota_ref"], "DE-0001")
        self.assertEqual(row["station_id"], 1)
        kept = self.store.find(q["local_id"])
        self.assertEqual((kept["gridsquare"], kept["prop_mode"], kept["adif_extra"]["SAT_MODE"]),
                         ("JO31A", "TROPO", "Mode B"))


if __name__ == "__main__":
    main()
