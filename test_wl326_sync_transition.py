"""Wavelog 3.2.6: tx_pwr/operator/contest_id across the server upgrade and in
steady state.

Remote baselines stored against 3.2.5 never saw these values (tolerant
comparison), baselines stored against 3.2.6 carry a schema marker and are
compared strictly.  Covered here:
- a value added in Wavelog after a 3.2.6 baseline is pulled (empty -> value),
- QSOs pulled under 3.2.5 get Wavelog's TX power after the upgrade,
- a TX power edit in Wavelog between the last 3.2.5 and the first 3.2.6 sync
  is taken over and not PATCHed back by the next local edit,
- a deliberate clear in Wavelog clears locally (3.2.6 baseline only), a null
  on a baseline from before 3.2.6 never clears local data.
"""
from __future__ import annotations

import re
from unittest import TestCase, main

from logger_core import remote_hash, remote_hash_matches, remote_to_local, qso_hash, split_remote_hash
from test_wl326_json_fields import Wavelog326Fixture, wavelog_row


class MarkedRemoteHashTests(TestCase):
    def test_325_objects_keep_the_plain_hash(self):
        old = wavelog_row(7, "DL1AB", 5, version="3.2.5")
        self.assertEqual(remote_hash(old), qso_hash(remote_to_local(old, {})))
        self.assertFalse(split_remote_hash(remote_hash(old))[0])

    def test_326_baseline_is_strict_for_the_new_fields(self):
        empty = wavelog_row(7, "DL1AB", 5)
        stored = remote_hash(empty)
        self.assertEqual(split_remote_hash(stored)[:2], (True, False))
        self.assertTrue(remote_hash_matches(stored, empty))
        for key, value in (("tx_pwr", 50.0), ("operator", "DL9OP"), ("contest_id", "CQ-WW-SSB")):
            self.assertFalse(remote_hash_matches(stored, dict(empty, **{key: value})), key)
        powered = wavelog_row(7, "DL1AB", 5, tx_pwr=100.0)
        self.assertEqual(split_remote_hash(remote_hash(powered))[:2], (True, True))
        self.assertFalse(remote_hash_matches(remote_hash(powered), dict(powered, tx_pwr=None)))

    def test_unmarked_baseline_keeps_the_upgrade_tolerance(self):
        old = wavelog_row(7, "DL1AB", 5, version="3.2.5")
        self.assertTrue(remote_hash_matches(remote_hash(old), wavelog_row(7, "DL1AB", 5, tx_pwr=100.0)))


class _Fixture(Wavelog326Fixture):
    def _find(self, local_id: str) -> dict:
        found = self.store.find(local_id)
        assert found is not None
        return found


class SteadyState326Tests(_Fixture):
    def test_power_added_in_wavelog_is_pulled(self):
        self.server.version = "3.2.6"
        q = self.add_local("DL1AB", 1)  # no TX_PWR
        self.engine.sync(1, self.smap)
        self.engine.sync(1, self.smap)
        wid = next(iter(self.server.rows))
        self.server.rows[wid]["_tx_pwr"] = 50.0  # web UI edit
        summary = self.engine.sync(1, self.smap)
        self.assertEqual(summary.remote_updated, 1)
        self.assertEqual(self._find(q["local_id"]).get("tx_pwr"), "50")
        summary = self.engine.sync(1, self.smap)
        self.assertEqual((summary.remote_updated, summary.patched, summary.conflicts), (0, 0, 0))

    def test_operator_and_contest_added_in_wavelog_are_pulled(self):
        self.server.version = "3.2.6"
        q = self.add_local("DL2AB", 2)
        self.engine.sync(1, self.smap)
        wid = next(iter(self.server.rows))
        self.server.rows[wid]["_operator"] = "DL9OP"
        self.server.rows[wid]["_contest_id"] = "CQ-WW-SSB"
        summary = self.engine.sync(1, self.smap)
        self.assertEqual(summary.remote_updated, 1)
        local = self._find(q["local_id"])
        self.assertEqual((local.get("operator_call"), local.get("contest_id")), ("DL9OP", "CQ-WW-SSB"))
        self.assertEqual(self.engine.sync(1, self.smap).remote_updated, 0)

    def test_deliberate_power_clear_in_wavelog_is_not_written_back(self):
        self.server.version = "3.2.6"
        q = self.add_local("DL4AB", 4, tx_pwr="100")
        self.engine.sync(1, self.smap)
        wid = next(iter(self.server.rows))
        self.assertEqual(self.server.rows[wid]["_tx_pwr"], 100.0)
        self.server.rows[wid]["_tx_pwr"] = None  # cleared in Wavelog (possible since 3.2.6)
        summary = self.engine.sync(1, self.smap)
        self.assertEqual(summary.remote_updated, 1)
        self.assertEqual(self._find(q["local_id"]).get("tx_pwr") or "", "")
        self.assertNotIn("<TX_PWR:", self.store.canonical_path.read_text(encoding="utf-8"))
        local = dict(self._find(q["local_id"]), comment="later local edit")
        self.store.update(local["local_id"], local)
        summary = self.engine.sync(1, self.smap)
        self.assertEqual(summary.patched, 1)
        self.assertNotIn("tx_pwr", self.server.patched[-1][1])
        self.assertIsNone(self.server.rows[wid]["_tx_pwr"])

    def test_local_power_edit_still_reaches_wavelog(self):
        self.server.version = "3.2.6"
        q = self.add_local("DL6AB", 6, tx_pwr="100")
        self.engine.sync(1, self.smap)
        wid = next(iter(self.server.rows))
        self.store.update(q["local_id"], dict(self._find(q["local_id"]), tx_pwr="10"))
        summary = self.engine.sync(1, self.smap)
        self.assertEqual((summary.patched, summary.conflicts), (1, 0))
        self.assertEqual(float(self.server.rows[wid]["_tx_pwr"]), 10.0)
        self.assertEqual(self.engine.sync(1, self.smap).remote_updated, 0)


class UpgradeWindowTests(_Fixture):
    def test_qsos_pulled_under_325_get_power_after_upgrade(self):
        self.server.rows[50] = {"call": "DL5AB", "band": "20m", "station_id": 1,
                                "qso_date": "2026-12-01 12:05:00", "_tx_pwr": 100.0,
                                "_operator": "DA6IT", "_contest_id": "DARC-10M"}
        self.assertEqual(self.engine.sync(1, self.smap).pulled, 1)
        self.assertEqual(self.store.scan()[0].get("tx_pwr") or "", "")
        self.server.version = "3.2.6"
        summary = self.engine.sync(1, self.smap)
        self.assertEqual((summary.remote_updated, summary.conflicts, summary.patched), (1, 0, 0))
        local = self.store.scan()[0]
        self.assertEqual((local.get("tx_pwr"), local.get("operator_call"), local.get("contest_id")),
                         ("100", "DA6IT", "DARC-10M"))
        self.assertEqual(self.engine.sync(1, self.smap).remote_updated, 0)

    def test_power_edit_in_upgrade_window_survives_next_local_edit(self):
        q = self.add_local("DL3AB", 3, tx_pwr="100")
        self.engine.sync(1, self.smap)
        self.server.version = "3.2.6"
        wid = next(iter(self.server.rows))
        self.server.rows[wid]["_tx_pwr"] = 5.0  # edited in Wavelog right around the upgrade
        summary = self.engine.sync(1, self.smap)
        self.assertEqual((summary.remote_updated, summary.conflicts), (1, 0))
        self.assertEqual(self._find(q["local_id"]).get("tx_pwr"), "5")
        self.assertEqual(self.engine.sync(1, self.smap).remote_updated, 0)
        local = dict(self._find(q["local_id"]), comment="x")
        self.store.update(local["local_id"], local)
        self.engine.sync(1, self.smap)
        self.assertEqual(float(self.server.patched[-1][1]["tx_pwr"]), 5.0)
        self.assertEqual(float(self.server.rows[wid]["_tx_pwr"]), 5.0)

    def test_pending_local_edit_and_power_edit_in_wavelog_is_a_conflict(self):
        q = self.add_local("DL7AB", 7, tx_pwr="100")
        self.engine.sync(1, self.smap)
        local = dict(self._find(q["local_id"]), comment="edited offline")
        self.store.update(local["local_id"], local)
        self.server.version = "3.2.6"
        wid = next(iter(self.server.rows))
        self.server.rows[wid]["_tx_pwr"] = 5.0
        summary = self.engine.sync(1, self.smap)
        self.assertEqual((summary.conflicts, summary.patched), (1, 0))
        self.assertEqual(self.server.patched, [])
        self.assertEqual(self.server.rows[wid]["_tx_pwr"], 5.0)
        self.assertEqual((self.db.get_meta(q["local_id"]) or {}).get("status"), "conflict")

    def test_pending_local_power_edit_is_patched(self):
        q = self.add_local("DL8AB", 8, tx_pwr="100")
        self.engine.sync(1, self.smap)
        self.store.update(q["local_id"], dict(self._find(q["local_id"]), tx_pwr="50"))
        self.server.version = "3.2.6"
        wid = next(iter(self.server.rows))
        summary = self.engine.sync(1, self.smap)
        self.assertEqual((summary.patched, summary.conflicts), (1, 0))
        self.assertEqual(float(self.server.rows[wid]["_tx_pwr"]), 50.0)
        summary = self.engine.sync(1, self.smap)
        self.assertEqual((summary.remote_updated, summary.patched, summary.conflicts), (0, 0, 0))
        self.assertEqual(self._find(q["local_id"]).get("tx_pwr"), "50")

    def test_pending_local_edit_on_pulled_qso_gets_power_next_sync(self):
        self.server.rows[60] = {"call": "DL6XY", "band": "20m", "station_id": 1,
                                "qso_date": "2026-12-01 12:06:00", "_tx_pwr": 25.0}
        self.engine.sync(1, self.smap)
        local = dict(self.store.scan()[0], comment="edited offline")
        self.store.update(local["local_id"], local)
        self.server.version = "3.2.6"
        summary = self.engine.sync(1, self.smap)
        self.assertEqual((summary.patched, summary.conflicts), (1, 0))
        self.assertNotIn("tx_pwr", self.server.patched[-1][1])
        self.assertEqual(self.server.rows[60]["_tx_pwr"], 25.0)
        summary = self.engine.sync(1, self.smap)
        self.assertEqual(summary.remote_updated, 1)
        self.assertEqual(self._find(local["local_id"]).get("tx_pwr"), "25")
        self.assertEqual(self.engine.sync(1, self.smap).remote_updated, 0)

    def test_null_power_on_baseline_before_326_never_clears(self):
        q = self.add_local("DL9AB", 9, tx_pwr="100")
        self.engine.sync(1, self.smap)
        wid = next(iter(self.server.rows))
        self.server.rows[wid]["_tx_pwr"] = None
        self.server.version = "3.2.6"
        for _ in range(2):
            summary = self.engine.sync(1, self.smap)
            self.assertEqual((summary.remote_updated, summary.conflicts), (0, 0))
            self.assertEqual(self._find(q["local_id"]).get("tx_pwr"), "100")
        # A Wavelog edit of another field must not clear it either.
        self.server.rows[wid]["name"] = "Hans"
        summary = self.engine.sync(1, self.smap)
        self.assertEqual(summary.remote_updated, 1)
        local = self._find(q["local_id"])
        self.assertEqual((local.get("name"), local.get("tx_pwr")), ("Hans", "100"))

    def test_upgrade_without_changes_rewrites_nothing(self):
        for minute in range(3):
            self.add_local(f"DL{minute}ZZ", 20 + minute, tx_pwr="100", operator_call="DA6IT")
        self.engine.sync(1, self.smap)
        before = self.store.canonical_path.read_text(encoding="utf-8")
        self.server.version = "3.2.6"
        for _ in range(2):
            summary = self.engine.sync(1, self.smap)
            self.assertEqual((summary.remote_updated, summary.conflicts, summary.patched), (0, 0, 0))
        self.assertEqual(before, self.store.canonical_path.read_text(encoding="utf-8"))
        hashes = {split_remote_hash(m["remote_hash"])[:2] for m in self.db.list_meta()}
        self.assertEqual(hashes, {(True, True)})
        self.assertEqual(sorted(set(re.findall(r"<TX_PWR:\d+>[^<]*", before))), ["<TX_PWR:3>100"])


class WavelogPowerClearedTests(TestCase):
    def test_only_326_payloads_with_empty_power_count_as_cleared(self):
        from logger_core import wavelog_power_cleared
        self.assertTrue(wavelog_power_cleared({"id": 1, "tx_pwr": None}))
        self.assertTrue(wavelog_power_cleared({"id": 1, "tx_pwr": " "}))
        self.assertFalse(wavelog_power_cleared({"id": 1, "tx_pwr": 5}))
        self.assertFalse(wavelog_power_cleared({"id": 1, "tx_pwr": "0.5"}))
        self.assertFalse(wavelog_power_cleared({"id": 1}))  # Wavelog <= 3.2.5
        self.assertFalse(wavelog_power_cleared(None))


if __name__ == "__main__":
    main()
