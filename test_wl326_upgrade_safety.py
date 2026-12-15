"""Wavelog 3.2.6 upgrade safety (third review round).

- QSOs linked by logger <= v0.22 kept their local TX power while Wavelog holds
  another one (e.g. its station default): the first sync against 3.2.6 must
  not overwrite the local value, the user decides (conflict).
- A server older than 3.2.6 again (downgrade/switch) must not make marked
  baselines look changed in Wavelog.
- "Force local version" on a baseline from before 3.2.6 keeps it unmarked, so
  the one-time adoption of operator/contest ID still runs.
- The one-time adoption is counted separately and does not look up every QSO
  in the logbook again.
"""
from __future__ import annotations

import types
from unittest import TestCase, main, mock

import feature_qso_sync
from feature_qso_sync import QsoSyncFeatureMixin
from logger_core import (
    qso_hash, remote_hash, remote_hash_core, remote_hash_matches, split_remote_hash,
)
from test_wl326_json_fields import Wavelog326Fixture, wavelog_row


class _ResolveStub:
    """Just enough of the app for QsoSyncFeatureMixin.resolve_conflict()."""

    resolve_conflict = QsoSyncFeatureMixin.resolve_conflict

    def __init__(self, fixture: Wavelog326Fixture, local_id: str):
        self.db, self.store, self.server, self.local_id = fixture.db, fixture.store, fixture.server, local_id

    def selected_id(self):
        return self.local_id

    def _cached_qso(self, local_id):
        return self.store.find(local_id)

    def _client_from_settings(self):
        setattr(self.server, "stations", lambda: [{"id": 1, "callsign": "DA6IT"}])
        return self.server

    def refresh_qsos(self):
        pass


def _resolve(fixture: Wavelog326Fixture, local_id: str, force_local: bool) -> None:
    errors = []
    box = types.SimpleNamespace(showerror=lambda *a, **k: errors.append(a), showinfo=lambda *a, **k: errors.append(a))
    with mock.patch.object(feature_qso_sync, "messagebox", box):
        _ResolveStub(fixture, local_id).resolve_conflict(force_local)
    fixture.assertEqual(errors, [])


class _Fixture(Wavelog326Fixture):
    def find(self, local_id: str) -> dict:
        found = self.store.find(local_id)
        assert found is not None
        return found

    def meta(self, local_id: str) -> dict:
        found = self.db.get_meta(local_id)
        assert found is not None
        return found

    def old_link(self) -> tuple[dict, int]:
        """A QSO linked like logger <= v0.22 did: local 5 W kept, Wavelog has 100 W, no PATCH."""
        self.server.rows[50] = {"call": "DL5AB", "band": "20m", "station_id": 1,
                                "qso_date": "2026-12-01 12:05:00", "_tx_pwr": 100.0, "_operator": "DL9OP"}
        q = self.add_local("DL5AB", 5, tx_pwr="5")
        self.db.set_status(q["local_id"], "synced", wavelog_id=50,
                           last_synced_hash=qso_hash(self.find(q["local_id"])),
                           remote_hash=remote_hash(self.server.render(50)))
        summary = self.engine.sync(1, self.smap)
        self.assertEqual((summary.remote_updated, summary.patched, summary.conflicts), (0, 0, 0))
        self.assertEqual(self.find(q["local_id"])["tx_pwr"], "5")
        return q, 50


class OldLinkPowerTests(_Fixture):
    def test_local_power_of_an_old_link_is_not_overwritten(self):
        q, wid = self.old_link()
        self.server.version = "3.2.6"
        for _ in range(2):
            summary = self.engine.sync(1, self.smap)
            self.assertEqual((summary.conflicts, summary.remote_updated, summary.fields_adopted), (1, 0, 0))
            self.assertEqual(self.find(q["local_id"])["tx_pwr"], "5")
        meta = self.meta(q["local_id"])
        self.assertEqual((meta["status"], meta["last_error"]), ("conflict", "both_changed"))
        self.assertEqual(self.server.patched, [])
        self.assertEqual(self.server.rows[wid]["_tx_pwr"], 100.0)

    def test_wavelog_edit_on_an_old_link_does_not_take_its_power(self):
        q, wid = self.old_link()
        self.server.version = "3.2.6"
        self.server.rows[wid]["name"] = "Hans"  # visible edit in Wavelog
        summary = self.engine.sync(1, self.smap)
        self.assertEqual((summary.conflicts, summary.remote_updated), (1, 0))
        self.assertEqual(self.find(q["local_id"])["tx_pwr"], "5")

    def test_force_local_sends_the_local_power_and_adopts_the_operator(self):
        q, wid = self.old_link()
        self.server.version = "3.2.6"
        self.engine.sync(1, self.smap)
        _resolve(self, q["local_id"], force_local=True)
        self.assertEqual(float(self.server.rows[wid]["_tx_pwr"]), 5.0)
        self.assertFalse(split_remote_hash(self.meta(q["local_id"])["remote_hash"])[0])
        summary = self.engine.sync(1, self.smap)
        self.assertEqual((summary.fields_adopted, summary.conflicts, summary.patched), (1, 0, 0))
        local = self.find(q["local_id"])
        self.assertEqual((local["tx_pwr"], local.get("operator_call")), ("5", "DL9OP"))
        self.assertTrue(split_remote_hash(self.meta(q["local_id"])["remote_hash"])[0])
        summary = self.engine.sync(1, self.smap)
        self.assertEqual((summary.fields_adopted, summary.remote_updated, summary.conflicts), (0, 0, 0))

    def test_take_wavelog_version_takes_its_power(self):
        q, wid = self.old_link()
        self.server.version = "3.2.6"
        self.engine.sync(1, self.smap)
        _resolve(self, q["local_id"], force_local=False)
        self.assertEqual(self.find(q["local_id"])["tx_pwr"], "100")
        summary = self.engine.sync(1, self.smap)
        self.assertEqual((summary.conflicts, summary.remote_updated, summary.patched), (0, 0, 0))

    def test_empty_local_power_is_still_filled(self):
        self.server.rows[51] = {"call": "DL6AB", "band": "20m", "station_id": 1,
                                "qso_date": "2026-12-01 12:06:00", "_tx_pwr": 50.0}
        q = self.add_local("DL6AB", 6)
        self.db.set_status(q["local_id"], "synced", wavelog_id=51,
                           last_synced_hash=qso_hash(self.find(q["local_id"])),
                           remote_hash=remote_hash(self.server.render(51)))
        self.server.version = "3.2.6"
        summary = self.engine.sync(1, self.smap)
        self.assertEqual((summary.fields_adopted, summary.conflicts), (1, 0))
        self.assertEqual(self.find(q["local_id"])["tx_pwr"], "50")


class ServerDowngradeTests(_Fixture):
    def test_marked_baseline_matches_an_older_server_object(self):
        new = wavelog_row(7, "DL1AB", 5, tx_pwr=100.0, operator="DA6IT")
        old = dict(wavelog_row(7, "DL1AB", 5, version="3.2.5"), operator="DA6IT")  # ADIF enrichment
        stored = remote_hash(new)
        self.assertTrue(remote_hash_core(stored))
        self.assertTrue(remote_hash_matches(stored, old))
        self.assertFalse(remote_hash_matches(stored, dict(old, name="Hans")))  # real edits still count
        self.assertFalse(remote_hash_matches(stored, dict(new, tx_pwr=5.0)))  # strict against 3.2.6
        self.assertEqual(split_remote_hash(stored)[:2], (True, True))

    def test_two_part_baseline_of_test_builds_is_still_understood(self):
        new = wavelog_row(7, "DL1AB", 5, tx_pwr=100.0)
        marked, had_power, body = split_remote_hash(remote_hash(new))
        legacy = f"wl326p:{body}"
        self.assertEqual(split_remote_hash(legacy), (True, True, body))
        self.assertEqual(remote_hash_core(legacy), "")
        self.assertTrue(remote_hash_matches(legacy, new))
        self.assertFalse(remote_hash_matches(legacy, dict(new, tx_pwr=5.0)))
        self.assertEqual(remote_hash_core(body), "")

    def test_two_part_baseline_is_rewritten_by_the_next_sync(self):
        q = self.add_local("DL1AA", 1, tx_pwr="100")
        self.server.version = "3.2.6"
        self.engine.sync(1, self.smap)
        meta = self.meta(q["local_id"])
        _m, _p, body = split_remote_hash(meta["remote_hash"])
        self.db.set_status(q["local_id"], "synced", wavelog_id=meta["wavelog_id"],
                           last_synced_hash=meta["last_synced_hash"], remote_hash=f"wl326p:{body}")
        summary = self.engine.sync(1, self.smap)
        self.assertEqual((summary.remote_updated, summary.conflicts, summary.fields_adopted), (0, 0, 0))
        self.assertTrue(remote_hash_core(self.meta(q["local_id"])["remote_hash"]))

    def test_downgrade_with_pending_edit_patches_instead_of_conflict(self):
        self.add_local("DL1AA", 1, tx_pwr="100")
        b = self.add_local("DL1AB", 2, tx_pwr="100")
        self.server.version = "3.2.6"
        self.engine.sync(1, self.smap)
        self.engine.sync(1, self.smap)
        self.store.update(b["local_id"], dict(self.find(b["local_id"]), comment="edit"))
        before = self.store.canonical_path.read_bytes()
        self.server.version = "3.2.5"
        summary = self.engine.sync(1, self.smap)
        self.assertEqual((summary.remote_updated, summary.conflicts, summary.patched), (0, 0, 1))
        self.assertEqual(self.meta(b["local_id"])["status"], "synced")
        self.assertEqual(before, self.store.canonical_path.read_bytes())
        summary = self.engine.sync(1, self.smap)
        self.assertEqual((summary.remote_updated, summary.conflicts, summary.patched), (0, 0, 0))
        self.server.version = "3.2.6"
        for _ in range(2):
            summary = self.engine.sync(1, self.smap)
            self.assertEqual((summary.remote_updated, summary.conflicts, summary.patched, summary.fields_adopted),
                             (0, 0, 0, 0))
        self.assertEqual({q.get("tx_pwr") for q in self.store.scan()}, {"100"})


class ForceLocalBaselineTests(_Fixture):
    def test_force_local_on_a_pre_326_baseline_keeps_the_adoption(self):
        q = self.add_local("DL1AD", 4, tx_pwr="100")
        self.engine.sync(1, self.smap)  # 3.2.5 baseline (unmarked)
        wid = next(iter(self.server.rows))
        self.server.rows[wid].update({"_operator": "DL9OP", "name": "Hans"})
        self.store.update(q["local_id"], dict(self.find(q["local_id"]), comment="edit"))
        self.assertEqual(self.engine.sync(1, self.smap).conflicts, 1)
        self.server.version = "3.2.6"
        _resolve(self, q["local_id"], force_local=True)
        self.assertFalse(split_remote_hash(self.meta(q["local_id"])["remote_hash"])[0])
        summary = self.engine.sync(1, self.smap)
        self.assertEqual((summary.fields_adopted, summary.conflicts), (1, 0))
        self.assertEqual(self.find(q["local_id"]).get("operator_call"), "DL9OP")

    def test_force_local_on_a_marked_baseline_stays_marked(self):
        self.server.version = "3.2.6"
        q = self.add_local("DL1AE", 4, tx_pwr="100")
        self.engine.sync(1, self.smap)
        wid = next(iter(self.server.rows))
        self.server.rows[wid]["name"] = "Hans"
        self.store.update(q["local_id"], dict(self.find(q["local_id"]), comment="edit"))
        self.assertEqual(self.engine.sync(1, self.smap).conflicts, 1)
        _resolve(self, q["local_id"], force_local=True)
        self.assertEqual(split_remote_hash(self.meta(q["local_id"])["remote_hash"])[:2], (True, True))
        summary = self.engine.sync(1, self.smap)
        self.assertEqual((summary.remote_updated, summary.conflicts, summary.patched), (0, 0, 0))


class AdoptionWriteTests(_Fixture):
    def test_adoption_is_counted_apart_and_does_not_re_read_the_logbook(self):
        for minute in range(6):
            self.server.rows[200 + minute] = {"call": f"DL{minute}PU", "band": "20m", "station_id": 1,
                                              "qso_date": f"2026-12-01 13:{minute:02d}:00", "_tx_pwr": 100.0}
        self.assertEqual(self.engine.sync(1, self.smap).pulled, 6)
        self.server.version = "3.2.6"
        with mock.patch.object(self.store, "find", wraps=self.store.find) as find:
            summary = self.engine.sync(1, self.smap)
        self.assertEqual((summary.fields_adopted, summary.remote_updated, summary.conflicts), (6, 0, 0))
        self.assertEqual(find.call_count, 0)
        self.assertEqual({q.get("tx_pwr") for q in self.store.scan()}, {"100"})
        self.assertEqual(len(self.store.scan()), 6)


class SummaryFieldTests(TestCase):
    def test_summary_has_a_separate_adoption_counter(self):
        from logger_core import SyncSummary
        self.assertEqual(SyncSummary().fields_adopted, 0)


if __name__ == "__main__":
    main()
