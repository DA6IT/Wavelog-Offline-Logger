from __future__ import annotations

import http.client
import io
import json
import re
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest import mock

import online_services as osv
from logger_core import LogStore, MetadataDB, parse_adif, qso_hash

SECRET = "ge&heim+1"  # pragma: allowlist secret

TOKEN = "cl_testtoken"  # pragma: allowlist secret


def club(*states, status=200):
    return status, json.dumps({"results": [s if isinstance(s, dict) else {"status": s, "qsoid": 1} for s in states]})


def qso(lid, call="DL1ABC", *, date="2026-12-20", time="120000", band="20m", mode="FT8", **extra):
    return {"local_id": lid, "call": call, "qso_date": date, "time_on": time, "band": band, "mode": mode,
            "freq": "14.074", "rst_sent": "-05", "rst_rcvd": "-10", "station_call": "DA6IT",
            "comment": "privat", "notes": "geheim", "name": "Otto", "adif_extra": {}, **extra}


class FakeHttp:
    """Records requests; ``replies`` is a list or a callable(url, body)."""

    def __init__(self, replies):
        self.replies = replies
        self.calls: list[tuple[str, bytes | None]] = []

    def __call__(self, url, *, data=None, content_type="", secrets=(), limit=0, extra_headers=None):
        self.calls.append((url, data))
        self.headers = extra_headers or {}
        reply = self.replies(url, data) if callable(self.replies) else self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        status, body = reply
        return status, body if isinstance(body, bytes) else body.encode("utf-8")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.store = LogStore(root / "log", "p")
        self.db = MetadataDB(root / "meta.db")
        self.addCleanup(self.db.close)
        self.db.set_setting("station_call", "DA6IT")
        osv._qrzcq_last_post = 0.0
        pause = mock.patch.object(osv, "CLUBLOG_PAUSE", 0)
        pause.start()
        self.addCleanup(pause.stop)

    def add(self, *qsos):
        self.store.add_many(qsos)
        self.db.reconcile_index(self.store.scan())

    def config(self, service, **values):
        cfg = osv.ServiceConfig(service, enabled=True, username="DA6IT", secret=TOKEN if service == osv.CLUBLOG else SECRET)
        for key, value in values.items():
            setattr(cfg, key, value)
        osv.save_config(self.db, cfg)
        return cfg

    def engine(self, replies, **kwargs):
        self.http = FakeHttp(replies)
        return osv.OnlineServiceEngine(self.store, self.db, http=self.http, **kwargs)

    def upload_state(self, service):
        return {lid: row["upload"] for lid, row in osv.ServiceStateStore(self.db).rows(service).items()}


class DuplicateProtectionTests(Base):
    def test_wavelog_owns_its_services(self):
        self.add(qso("a"))
        self.db.set_setting("wavelog_url", "https://log.example")
        self.db.set_token("t")
        for service in osv.SERVICES:
            osv._qrzcq_last_post = 0.0
            self.config(service, extra="Home")
            engine = self.engine(lambda url, body: (200, '{"status":"OK","message":"DATA_QUEUED"}'),
                                 run=lambda *a, **k: self.fail("TQSL darf nicht starten"))
            result = engine.upload(service)
            if service == osv.QRZCQ:
                self.assertEqual((result.blocked, result.uploaded), ("", 1))
            else:
                self.assertEqual((result.blocked, self.http.calls), ("wavelog", []), service)

    def test_qso_once_linked_to_wavelog_stays_excluded(self):
        self.add(qso("a"), qso("b", "DL2XYZ"))
        self.db.set_status("a", "synced", wavelog_id=77)
        self.config(osv.QRZ)
        result = self.engine(lambda url, body: (200, "RESULT=OK&LOGID=1&COUNT=1")).upload(osv.QRZ)
        self.assertEqual((result.uploaded, result.via_wavelog, len(self.http.calls)), (1, 1, 1))
        self.assertEqual(self.upload_state(osv.QRZ), {"b": "sent"})

    def test_second_run_sends_nothing(self):
        self.add(qso("a"))
        self.config(osv.EQSL)
        ok = (200, "Result: 1 out of 1 records added<BR>")
        self.assertEqual(self.engine([ok]).upload(osv.EQSL).uploaded, 1)
        self.assertEqual(self.engine([]).upload(osv.EQSL).uploaded, 0)

    def test_status_from_adif_counts_as_sent(self):
        for service, name in ((osv.LOTW, "LOTW_QSL_SENT"), (osv.EQSL, "EQSL_QSL_SENT"),
                              (osv.QRZ, "QRZCOM_QSO_UPLOAD_STATUS"), (osv.CLUBLOG, "CLUBLOG_QSO_UPLOAD_STATUS")):
            picked = osv.select_uploads([qso("a", adif_extra={name: "Y"}), qso("b")], service=service,
                                        callsign="DA6IT", since="", states={}, meta_by_id={}, wavelog_active=False)
            self.assertEqual([q["local_id"] for q in picked.qsos], ["b"], service)

    def test_other_callsign_date_limit_and_pending_delete(self):
        picked = osv.select_uploads(
            [qso("a", station_call="DK0GN"), qso("b", date="2026-01-01"), qso("c"), qso("d", station_call=""), qso("e")],
            service=osv.EQSL, callsign="DA6IT", since="2026-12-01", states={},
            meta_by_id={"e": {"status": "pending_delete"}}, wavelog_active=False)
        self.assertEqual([q["local_id"] for q in picked.qsos], ["c", "d"])
        self.assertEqual(picked.other_call, 1)

    def test_unknown_outcome(self):
        self.add(qso("a"))
        broken = osv.OutcomeUnknownError("Verbindung abgebrochen")
        self.config(osv.QRZCQ)
        result = self.engine([broken]).upload(osv.QRZCQ)
        self.assertEqual((result.unsure, self.upload_state(osv.QRZCQ)), (1, {"a": "unsure"}))
        self.db.set_setting("online_qrzcq_last_post", "0")
        osv._qrzcq_last_post = 0.0
        self.assertEqual(self.engine([]).upload(osv.QRZCQ).uploaded, 0)  # never repeated blindly
        states = osv.ServiceStateStore(self.db)
        self.assertEqual(states.reset_problems(osv.QRZCQ), 0)  # not by "retry rejected" either
        self.assertEqual(states.problem("a"), [("qrzcq", "unsure", "Verbindung abgebrochen")])
        # QRZ.com detects duplicates: stays queued and is repeated.
        self.config(osv.QRZ)
        self.assertTrue(self.engine([broken]).upload(osv.QRZ).error)
        again = self.engine([(200, "RESULT=FAIL&REASON=Unable to add QSO to database: duplicate")]).upload(osv.QRZ)
        self.assertEqual((again.uploaded, again.rejected), (1, 0))

    def test_rejected_only_repeated_after_edit_or_reset(self):
        self.add(qso("a"))
        self.config(osv.QRZ)
        fail = (200, "RESULT=FAIL&REASON=wrong station_callsign for this logbook")
        self.assertEqual(self.engine([fail]).upload(osv.QRZ).rejected, 1)
        self.engine([]).upload(osv.QRZ)
        self.assertEqual(self.http.calls, [])
        q = self.store.find("a")
        q["rst_sent"] = "-01"
        self.store.update("a", q)
        self.assertEqual(self.engine([fail]).upload(osv.QRZ).rejected, 1)
        self.assertEqual(osv.ServiceStateStore(self.db).reset_problems(osv.QRZ), 1)
        self.assertEqual(self.engine([(200, "RESULT=OK&COUNT=1&LOGID=5")]).upload(osv.QRZ).uploaded, 1)


class ReviewTests(Base):
    """Findings of the independent review before v1.0.0."""

    def test_qrzcq_never_repeats_after_server_error_or_crash(self):
        self.add(qso("a"))
        self.config(osv.QRZCQ)
        for reply in ((502, "Bad gateway"), RuntimeError("Absturz")):
            osv._qrzcq_last_post = 0.0
            self.db.set_setting("online_qrzcq_last_post", "0")
            osv.ServiceStateStore(self.db).reset_problems(osv.QRZCQ, include_unsure=True)
            self.assertTrue(self.engine([reply]).upload(osv.QRZCQ).error)
            self.assertEqual(self.upload_state(osv.QRZCQ), {"a": "unsure"})
        osv.ServiceStateStore(self.db).reset_problems(osv.QRZCQ, include_unsure=True)
        self.db.set_setting("online_qrzcq_last_post", "0")
        osv._qrzcq_last_post = 0.0
        self.engine([(403, "nein")]).upload(osv.QRZCQ)  # clear "no": may be sent later
        self.assertEqual(self.upload_state(osv.QRZCQ), {"a": ""})

    def test_broken_http_reply_is_an_unknown_outcome(self):
        def opener(_request, timeout):
            raise http.client.IncompleteRead(b"x")
        with self.assertRaises(osv.OutcomeUnknownError):
            osv.Http(opener)("https://a.example/", data=b"x")

    def test_echoed_secrets_are_masked_everywhere(self):
        self.add(qso("a"))
        encoded = SECRET.replace("&", "&amp;")
        cases = ((osv.QRZ, f"RESULT=AUTH&REASON=invalid api key {urllib.parse.quote(SECRET)}"),
                 (osv.QRZ, f"RESULT=FAIL&REASON=wrong {urllib.parse.quote(encoded)}"),
                 (osv.EQSL, f"Error: No match on eQSL_User {encoded}<BR>"),
                 (osv.CLUBLOG, json.dumps({"error": {"code": "forbidden", "message": f"<b>{TOKEN}</b>"}})))
        for service, text in cases:
            self.config(service, extra="")
            result = self.engine([(403 if service == osv.CLUBLOG else 200, text)]).upload(service)
            shown = result.error + result.first_reason + str(osv.ServiceStateStore(self.db).rows(service))
            self.assertIn("***", shown, (service, text))
            self.assertNotIn(SECRET, shown)
            self.assertNotIn(TOKEN, shown)
            self.assertNotIn(encoded, shown)

    def test_clublog_pause_survives_restart_and_unchanged_save(self):
        self.add(qso("a"))
        cfg = self.config(osv.CLUBLOG)
        self.assertTrue(self.engine([(401, "{}")]).upload(osv.CLUBLOG).auth_error)
        osv.save_config(self.db, cfg)
        result = self.engine([]).upload(osv.CLUBLOG)  # manual run, no request
        self.assertTrue(result.paused and result.error)
        cfg.secret = "cl_neu"  # pragma: allowlist secret
        osv.save_config(self.db, cfg)
        self.assertEqual(self.engine([club("created")]).upload(osv.CLUBLOG).uploaded, 1)

    def test_clublog_rate_limit_is_respected(self):
        self.add(qso("a"))
        self.config(osv.CLUBLOG)
        limited = (429, json.dumps({"error": {"code": "rate_limited", "message": "x", "details": {"retry_after": 7200}}}))
        self.assertIn("Anfragelimit", self.engine([limited]).upload(osv.CLUBLOG).error)
        for run in (self.engine([]).upload, self.engine([]).download):  # no request in both directions
            self.assertTrue(run(osv.CLUBLOG).paused)
        self.db.set_setting("online_clublog_wait_until", "1")
        self.assertEqual(self.engine([club("created")]).upload(osv.CLUBLOG).uploaded, 1)

    def test_data_of_the_first_test_build_is_removed(self):
        self.db.set_secret("online_clublog_password", "alt")
        self.config(osv.CLUBLOG)
        self.assertEqual(self.db.get_setting("online_clublog_password", ""), "")

    def test_qrzcq_also_gets_qsos_that_are_in_wavelog(self):
        self.add(qso("a"), qso("b", "DL2XYZ"))
        self.db.set_setting("wavelog_url", "https://log.example")
        self.db.set_token("t")
        self.db.set_status("a", "synced", wavelog_id=77)
        self.config(osv.QRZCQ)
        self.assertEqual(self.engine([(200, '{"status":"OK"}')]).upload(osv.QRZCQ).uploaded, 2)

    def test_wrong_web_password_does_not_stop_lotw_uploads(self):
        self.config(osv.LOTW, extra="Home")
        self.engine([(200, "Username/password incorrect")]).download(osv.LOTW)
        self.assertTrue(osv.service_paused(self.db, osv.LOTW, "down"))
        self.assertFalse(osv.service_paused(self.db, osv.LOTW, "up"))

    def test_wavelog_configured_or_qso_deleted_during_the_run(self):
        self.config(osv.QRZ)
        self.add(qso("a"), qso("b", "DL2XYZ"), qso("c", "DL3XYZ"))

        def delete_next(_url, _body):
            self.db.delete_meta("b")
            return 200, "RESULT=OK&COUNT=1"

        self.assertEqual(self.engine(delete_next).upload(osv.QRZ).uploaded, 2)
        self.assertNotIn("b", self.upload_state(osv.QRZ))
        self.add(qso("d", "DL4XYZ"), qso("e", "DL5XYZ"))

        def configure(_url, _body):
            self.db.set_setting("wavelog_url", "https://log.example")
            self.db.set_token("t")
            return 200, "RESULT=OK&COUNT=1"

        result = self.engine(configure).upload(osv.QRZ)
        self.assertEqual((result.uploaded, result.blocked), (1, "wavelog"))

    def test_unreadable_wavelog_token_still_blocks(self):
        self.db.set_setting("wavelog_url", "https://log.example")
        self.db.set_setting("wavelog_token", "kaputt")
        with mock.patch.object(self.db, "get_secret", return_value=""):
            self.assertTrue(osv.wavelog_configured(self.db))

    def test_changed_callsign_stops_uploads(self):
        self.add(qso("a", station_call="DK0GN"))
        self.config(osv.EQSL)
        self.db.set_setting("online_eqsl_call", "DA6IT")
        self.db.set_setting("station_call", "DK0GN")
        result = self.engine([]).upload(osv.EQSL)
        self.assertIn("Stationsrufzeichen", result.error)

    def test_qrzcq_limit_is_shared_between_profiles(self):
        self.add(qso("a"))
        self.config(osv.QRZCQ)
        self.engine([(200, '{"status":"OK"}')]).upload(osv.QRZCQ)
        self.db.set_setting("online_qrzcq_last_post", "0")  # like another profile
        self.add(qso("b", "DL2XYZ"))
        self.engine([]).upload(osv.QRZCQ)
        self.assertEqual(self.http.calls, [])

    def test_qrz_error_is_not_an_empty_result(self):
        self.config(osv.QRZ)
        self.assertTrue(self.engine([(200, "RESULT=FAIL&REASON=database down")]).download(osv.QRZ).error)
        self.assertEqual(self.engine([(200, "RESULT=FAIL&COUNT=0")]).download(osv.QRZ).error, "")

    def test_umlauts(self):
        self.add(qso("a"))
        self.config(osv.EQSL, extra="Köln")
        self.assertIn("Umlaute", self.engine([]).upload(osv.EQSL).error)
        self.config(osv.EQSL)
        adif = ("x<EOH><CALL:6>DL1ABC<NAME:5>Jörg<QSO_DATE:8>20261220<TIME_ON:4>1200<BAND:3>20M<MODE:3>FT8<EOR>\n")
        result = self.engine([(200, '<a href="/d/x.adi">'), (200, adif)]).download(osv.EQSL)
        self.assertEqual(result.confirmed_new, 1)

    def test_matching_ignores_other_station_and_other_digital_modes(self):
        find = lambda c, *q: osv.match_confirmations(  # noqa: E731
            [osv.Confirmation(x, "2026-12-21") for x in c], q, callsign="DA6IT", tolerance_minutes=30)
        self.assertEqual(find([qso("x", station_call="DK0GN")], qso("a")), ({}, 1))
        for mode in ("RTTY", "FT4", ""):
            self.assertEqual(find([qso("x", mode=mode)], qso("a")), ({}, 1), mode)
        for local, remote in (("PSK31", "PSK"), ("FT4", "MFSK"), ("FT8", "DATA"), ("USB", "SSB")):
            self.assertEqual(find([qso("x", mode=remote)], qso("a", mode=local))[1], 0, (local, remote))
        self.assertEqual(find([qso("x")], qso("a", band="SAT"))[1], 0)
        two = (qso("a"), qso("b", time="121000"))
        self.assertEqual(set(find([qso("x"), qso("y", time="121000")], *two)[0]), {"a", "b"})
        self.assertEqual(find([qso("x"), qso("y")], *two), ({"a": "2026-12-21"}, 0))  # confirmed twice

    def test_tqsl_is_stopped_when_the_app_closes(self):
        cancel = threading.Event()
        cancel.set()
        clock = iter(range(0, 1000, 10))
        with mock.patch.object(osv.time, "monotonic", lambda: next(clock)), self.assertRaises(subprocess.TimeoutExpired):
            osv.cancellable_run(cancel)([sys.executable, "-c", "import time; time.sleep(60)"], timeout=300)


class UploadTests(Base):
    def test_private_fields_never_leave(self):
        for service in osv.SERVICES:
            fields = osv.upload_fields(qso("a", qth="Zuhause"), service, "DA6IT")
            text = " ".join(fields.values())
            for word in ("privat", "geheim", "Otto", "Zuhause"):
                self.assertNotIn(word, text)
            self.assertEqual((fields["MODE"], fields.get("SUBMODE"), fields["STATION_CALLSIGN"]), ("FT8", None, "DA6IT"))
            ft4 = osv.upload_fields(qso("a", mode="FT4"), service, "DA6IT")
            self.assertEqual((ft4["MODE"], ft4["SUBMODE"]), ("MFSK", "FT4"))

    def test_band_from_frequency_and_invalid(self):
        self.assertEqual(osv.upload_fields(qso("a", band="SAT"), osv.EQSL, "DA6IT")["BAND"], "20m")
        self.assertIn("Band", osv.invalid_reason(osv.upload_fields(qso("a", band="", freq=""), osv.EQSL, "DA6IT")))

    def test_eqsl_request_and_partial_result(self):
        self.add(qso("a"), qso("b", "DL2XYZ"), qso("c", "DL3BAD"))
        self.config(osv.EQSL, extra="Home")

        def reply(_url, body):
            text = body.decode()
            records = parse_adif(text)
            if len(records) == 3:
                return 200, ("Warning: Y=2026 M=12 D=20 Bad record: Duplicate<BR>"
                             "Warning: Y=2026 M=12 D=20 Bad Mode: X<BR>Result: 1 out of 3 records added<BR>")
            if records[0]["CALL"] == "DL3BAD":
                return 200, "Warning: Y=2026 M=12 D=20 Bad Mode: X<BR>Result: 0 out of 1 records added<BR>"
            return 200, "Warning: Y=2026 M=12 D=20 Bad record: Duplicate<BR>Result: 0 out of 1 records added<BR>"

        result = self.engine(reply).upload(osv.EQSL)
        self.assertEqual((result.uploaded, result.rejected, len(self.http.calls)), (2, 1, 4))
        self.assertIn("Bad Mode", result.first_reason)
        body = self.http.calls[0][1].decode()
        self.assertIn('name="EQSL_PSWD"\r\n\r\n' + SECRET, body)
        self.assertIn("<APP_EQSL_QTH_NICKNAME:4>Home", body)
        self.assertNotIn(SECRET, self.http.calls[0][0])

    def test_eqsl_wrong_password_stops(self):
        self.add(qso("a"))
        self.config(osv.EQSL)
        result = self.engine([(200, "Error: No match on eQSL_User/eQSL_Pswd<BR>")]).upload(osv.EQSL)
        self.assertTrue(result.auth_error)
        self.assertEqual(self.upload_state(osv.EQSL), {})

    def test_clublog_batch(self):
        self.config(osv.CLUBLOG)
        self.add(*[qso(f"n{i}", f"DL{i}AA") for i in range(5)])
        result = self.engine([club("created", "duplicate", "updated", {"status": "rejected", "message": "Unknown band"},
                                   {"status": "duplicate", "message": "QSO dropped"})]).upload(osv.CLUBLOG)
        self.assertEqual((result.uploaded, result.rejected, result.first_reason), (3, 2, "Unknown band"))
        url, body = self.http.calls[0]
        self.assertEqual(url, "https://clublog.org/api/v1/qso/batch")
        self.assertEqual(self.http.headers["Authorization"], f"Bearer {TOKEN}")
        self.assertTrue(self.http.headers["User-Agent"].endswith(" (DA6IT)"))
        sent = json.loads(body)["qsos"]
        self.assertEqual((len(sent), sent[0]["call"], parse_adif(sent[0]["adif"])[0]["MODE"]), (5, "DA6IT", "FT8"))
        self.assertNotIn("clear", body.decode())
        self.assertNotIn(TOKEN, url + body.decode())

    def test_clublog_splits_into_hundreds(self):
        self.config(osv.CLUBLOG)
        self.add(*[qso(f"n{i}", f"DL{i}AA") for i in range(150)])
        result = self.engine(lambda _u, body: club(*["created"] * len(json.loads(body)["qsos"]))).upload(osv.CLUBLOG)
        self.assertEqual((result.uploaded, len(self.http.calls)), (150, 2))

    def test_clublog_test_token_marks_nothing_as_sent(self):
        self.config(osv.CLUBLOG)
        self.add(qso("a"))
        result = self.engine([club({"status": "created", "qsoid": None, "test_mode": True})]).upload(osv.CLUBLOG)
        self.assertIn("Test-Token", result.error)
        self.assertEqual(self.upload_state(osv.CLUBLOG), {})

    def test_clublog_refusals_stop_at_once(self):
        self.add(*[qso(f"n{i}", f"DL{i}AA") for i in range(150)])
        for status in (401, 403, 404):
            self.config(osv.CLUBLOG)
            osv.save_config(self.db, osv.ServiceConfig(osv.CLUBLOG, True, secret=f"cl_{status}"))
            result = self.engine([(status, "{}")]).upload(osv.CLUBLOG)
            self.assertEqual((result.auth_error, len(self.http.calls)), (True, 1), status)

    def test_qrz_never_replaces(self):
        self.add(qso("a"))
        self.config(osv.QRZ)
        self.engine([(200, "RESULT=OK&LOGID=1&COUNT=1")]).upload(osv.QRZ)
        form = urllib.parse.parse_qs(self.http.calls[0][1].decode())
        self.assertEqual((form["ACTION"], form["KEY"]), (["INSERT"], [SECRET]))
        self.assertNotIn("OPTION", form)

    def test_qrzcq_queue_and_one_post_per_minute(self):
        self.add(*[qso(f"n{i}", f"DL{i}AA") for i in range(3)])
        self.config(osv.QRZCQ)
        with mock.patch.object(osv, "QRZCQ_BATCH", 2):
            result = self.engine([(200, '{"status":"OK","message":"DATA_QUEUED"}')]).upload(osv.QRZCQ)
        self.assertEqual((result.uploaded, result.waiting, len(self.http.calls)), (2, 1, 1))
        payload = json.loads(self.http.calls[0][1])
        self.assertEqual(payload["auth"], {"call": "DA6IT", "key": SECRET})
        self.assertEqual(len(parse_adif(payload["data"]["adif"])), 2)

    def test_lotw_tqsl_codes(self):
        tqsl = Path(self.tmp.name) / "tqsl"
        tqsl.write_text("")
        seen = []

        def runner(code, output):
            def run(args, **kwargs):
                seen.append((args, Path(args[-1]).read_text()))
                self.assertNotIn("shell", kwargs)
                return subprocess.CompletedProcess(args, code, stdout=output.encode())
            return run

        items = [osv.Item("a", osv.upload_fields(qso("a"), osv.LOTW, "DA6IT"))]
        cfg = osv.ServiceConfig(osv.LOTW, extra="Mein QTH", tqsl_path=str(tqsl))
        self.assertEqual(osv.upload_lotw(cfg, items, runner(0, "Final Status: Success (0)")).sent, ["a"])
        args, adif = seen[0]
        self.assertEqual(args[1:-1], ["-q", "-d", "-a", "compliant", "-u", "-l", "Mein QTH"])
        self.assertEqual(parse_adif(adif)[0]["CALL"], "DL1ABC")
        dup = "x: 1 QSO records were duplicates\nFinal Status: Some QSOs were duplicates or out of date range (9)"
        self.assertIn("a", osv.upload_lotw(cfg, items, runner(9, dup)).unsure)
        out = "x: 1 QSO records were outside the QSO date range\nFinal Status: No QSOs (8)"
        self.assertIn("a", osv.upload_lotw(cfg, items, runner(8, out)).unsure)
        with self.assertRaises(osv.OnlineAuthError):
            osv.upload_lotw(cfg, items, runner(2, "rejected"))
        with self.assertRaises(osv.OnlineServiceError):
            osv.upload_lotw(cfg, items, runner(11, "no network"))
        with mock.patch.object(osv, "tqsl_locations", return_value=[("Mein QTH", "DK0GN")]), self.assertRaises(osv.ConfigError):
            osv.upload_lotw(cfg, items, runner(0, ""))
        cfg.tqsl_path = "/gibt/es/nicht"
        with self.assertRaises(osv.ConfigError):
            osv.upload_lotw(cfg, items, runner(0, ""))

    def test_cancel_stops_before_next_request(self):
        self.add(qso("a"), qso("b", "DL2XYZ"))
        self.config(osv.QRZ)
        cancel = threading.Event()

        def reply(_url, _body):
            cancel.set()
            return 200, "RESULT=OK&LOGID=1&COUNT=1"

        result = self.engine(reply, cancel=cancel).upload(osv.QRZ)
        self.assertEqual((result.uploaded, len(self.http.calls), result.error), (1, 1, "Abgebrochen"))


class DownloadTests(Base):
    LOTW_HEAD = "ARRL Logbook\n<APP_LoTW_LASTQSL:19>2026-12-25 10:00:00\n<APP_LoTW_NUMREC:1>1\n<eoh>\n"
    LOTW_QSL = ("<CALL:6>DL1ABC<BAND:3>20M<MODE:3>FT8<QSO_DATE:8>20261220<TIME_ON:6>120000"
                "<QSL_RCVD:1>Y<QSLRDATE:8>20261221<eor>\n")

    def test_lotw_confirmation_and_watermark(self):
        self.add(qso("a"), qso("b", "DL2XYZ"))
        self.config(osv.LOTW, extra="Home")
        text = self.LOTW_HEAD + self.LOTW_QSL + "<APP_LoTW_EOF>"
        result = self.engine([(200, text)]).download(osv.LOTW)
        self.assertEqual((result.confirmed_new, result.unmatched, result.error), (1, 0, ""))
        self.assertEqual(osv.ServiceStateStore(self.db).status_map(), {"a": {"lotw": "confirmed"}})
        self.engine([(200, self.LOTW_HEAD + "<APP_LoTW_EOF>")]).download(osv.LOTW)
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.http.calls[0][0]).query)
        self.assertEqual(query["qso_qslsince"], ["2026-12-25 10:00:00"])

    def test_lotw_truncated_or_login_page(self):
        self.config(osv.LOTW, extra="Home")
        cut = self.engine([(200, self.LOTW_HEAD + self.LOTW_QSL)]).download(osv.LOTW)
        self.assertIn("unvollständig", cut.error)
        login = self.engine([(200, "<html>Username/password incorrect</html>")]).download(osv.LOTW)
        self.assertTrue(login.auth_error)

    def test_unsure_lotw_upload_is_verified(self):
        self.add(qso("a"))
        self.config(osv.LOTW, extra="Home")
        states = osv.ServiceStateStore(self.db)
        states.set_upload(osv.LOTW, ["a"], osv.UNSURE)
        accepted = self.LOTW_QSL.replace("<QSL_RCVD:1>Y", "<QSL_RCVD:1>N")
        self.engine([(200, self.LOTW_HEAD + "<APP_LoTW_EOF>"),
                     (200, self.LOTW_HEAD + accepted + "<APP_LoTW_EOF>")]).download(osv.LOTW)
        self.assertEqual(self.upload_state(osv.LOTW), {"a": "sent"})
        self.assertEqual(states.status_map(), {"a": {"lotw": "sent"}})

    def test_eqsl_inbox(self):
        self.add(qso("a"))
        self.config(osv.EQSL)
        adif = ("x<EOH>\n<CALL:6>DL1ABC<QSO_DATE:8>20261220<TIME_ON:4>1207<BAND:3>20M<MODE:4>MFSK<SUBMODE:3>FT8"
                "<EQSL_QSL_RCVD:1>Y<EQSL_QSLRDATE:8>20261222<EOR>\n"
                "<CALL:6>DE0SWL<QSO_DATE:8>20261220<TIME_ON:4>1200<BAND:3>20M<MODE:3>FT8<APP_EQSL_SWL:1>Y<EOR>\n")
        page = 'Your ADIF log file has been built<A HREF="/downloadedfiles/x1.adi">.ADI file</A>'
        result = self.engine([(200, page), (200, adif)]).download(osv.EQSL)
        self.assertEqual((result.confirmed_new, result.confirmed_total, result.unmatched), (1, 1, 0))
        self.assertEqual(self.http.calls[1][0], "https://www.eqsl.cc/downloadedfiles/x1.adi")
        self.assertNotIn("Password", self.http.calls[0][0])

    def test_clublog_matches(self):
        self.add(qso("a"), qso("b", "DL2XYZ", band="70cm", mode="USB"))
        self.config(osv.CLUBLOG)
        self.engine([
            (200, json.dumps({"matches": [{"dxcall": "DL1ABC", "qsodate": "2026-12-20T12:10:00Z", "band": "20", "mode": "FT8"}],
                              "next_cursor": "abc"})),
            (200, json.dumps({"matches": [{"callsign": "DL2XYZ", "datetime": "2026-12-20 12:00", "band": 70, "mode": 2}]})),
        ])
        result = osv.OnlineServiceEngine(self.store, self.db, http=self.http).download(osv.CLUBLOG)
        self.assertEqual((result.confirmed_new, result.unmatched, result.error), (2, 0, ""))
        self.assertIn("/logs/DA6IT/matches?limit=5000", self.http.calls[0][0])
        self.assertIn("cursor=abc", self.http.calls[1][0])
        self.engine([(200, '{"matches": []}')]).download(osv.CLUBLOG)
        self.assertRegex(self.http.calls[0][0], r"since=20\d\d-\d\d-\d\dT00%3A00%3A00Z")

    def test_clublog_unknown_fields_are_reported_not_ignored(self):
        self.config(osv.CLUBLOG)
        result = self.engine([(200, '{"matches": [{"neu": 1, "feld": 2}]}')]).download(osv.CLUBLOG)
        self.assertIn("feld, neu", result.error)

    def test_clublog_portable_call_keeps_its_slash(self):
        self.db.set_setting("station_call", "DA6IT/P")
        self.config(osv.CLUBLOG)
        self.engine([(200, '{"matches": []}')]).download(osv.CLUBLOG)
        self.assertIn("/logs/DA6IT/P/matches?", self.http.calls[0][0])

    def test_eqsl_foreign_link_refused(self):
        self.config(osv.EQSL)
        result = self.engine([(200, '<a href="https://evil.example/x.adi">')]).download(osv.EQSL)
        self.assertTrue(result.error)
        self.assertEqual(len(self.http.calls), 1)

    def test_qrz_paging_and_entities(self):
        self.add(qso("a"))
        self.config(osv.QRZ)

        def record(call, logid, status):
            text = (f"<call:6>{call}<band:3>20m<mode:3>FT8<qso_date:8>20261220<time_on:4>1200"
                    f"<app_qrzlog_logid:{len(str(logid))}>{logid}<app_qrzlog_status:1>{status}"
                    "<app_qrzlog_qsldate:8>20261221<eor>")
            return text.replace("<", "&lt;").replace(">", "&gt;")

        with mock.patch.object(osv, "QRZ_PAGE", 1):
            result = self.engine([
                (200, "RESULT=OK&COUNT=1&LOGIDS=7&ADIF=" + record("DL1ABC", 7, "C")),
                (200, "RESULT=OK&COUNT=1&LOGIDS=9&ADIF=" + record("DL9ZZZ", 9, "N")),
                (200, "RESULT=FAIL&COUNT=0"),
            ]).download(osv.QRZ)
        self.assertEqual((result.confirmed_new, result.confirmed_total, result.error), (1, 1, ""))
        self.assertIn("AFTERLOGID%3A8", self.http.calls[1][1].decode())

    def test_matching_rules(self):
        local = [qso("near", time="120500"), qso("far", time="121500"), qso("cw", mode="CW"), qso("p", station_call="DK0GN")]
        conf = lambda **k: osv.Confirmation(qso("x", **k), "2026-12-21")  # noqa: E731
        find = lambda c: osv.match_confirmations([c], local, callsign="DA6IT", tolerance_minutes=30)  # noqa: E731
        self.assertEqual(find(conf(time="120400"))[0], {"near": "2026-12-21"})
        self.assertEqual(find(conf(mode="CW"))[0], {"cw": "2026-12-21"})
        self.assertEqual(find(conf(mode="SSB")), ({}, 1))
        self.assertEqual(find(conf(band="40m")), ({}, 1))
        self.assertEqual(find(conf(date="2026-12-21")), ({}, 1))

    def test_complete_list_is_matched_again_after_two_weeks(self):
        self.config(osv.LOTW, extra="Home")
        text = self.LOTW_HEAD + self.LOTW_QSL + "<APP_LoTW_EOF>"
        self.assertEqual(self.engine([(200, text)]).download(osv.LOTW).unmatched, 1)
        self.engine([(200, text)]).download(osv.LOTW)
        self.assertIn("2026-12-25", self.http.calls[0][0])
        self.db.conn.execute("UPDATE settings SET value='2026-01-01' WHERE key LIKE '%:full'")
        self.add(qso("late"))
        self.assertEqual(self.engine([(200, text)]).download(osv.LOTW).confirmed_new, 1)
        self.assertIn("1945-01-01", self.http.calls[0][0])


class CardTests(unittest.TestCase):
    def test_card_is_cached_and_throttled(self):
        cfg = osv.ServiceConfig(osv.EQSL, username="DA6IT", secret=SECRET)
        page = '<!-- parse for tag <IMG SRC= and the path --><IMG SRC="/CFFileServlet/_cf_image/a b.jpg" alt="" />'
        naps, now = [], [100.0]
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(osv, "_card_last", 0.0):
            http = FakeHttp(lambda url, body: (200, page) if "GeteQSL" in url else (200, b"\xff\xd8bild"))
            get = lambda lid, **k: osv.fetch_eqsl_card(cfg, qso(lid, **k), Path(folder), http, naps.append, lambda: now[0])  # noqa: E731
            path = get("a")
            self.assertEqual(path.read_bytes(), b"\xff\xd8bild")
            self.assertEqual(http.calls[1][0], "https://www.eqsl.cc/CFFileServlet/_cf_image/a%20b.jpg")
            self.assertEqual(get("a"), path)
            self.assertEqual((len(http.calls), naps), (2, []))
            now[0] += 3
            get("b", mode="USB")
            self.assertEqual(naps, [8.0])
            form = urllib.parse.parse_qs(http.calls[2][1].decode())
            self.assertEqual((form["QSOMode"], form["QSOHour"], form["QSOBand"]), (["SSB"], ["12"], ["20m"]))

    def test_card_errors(self):
        cfg = osv.ServiceConfig(osv.EQSL, username="DA6IT", secret=SECRET)
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(osv, "_card_last", 0.0):
            for page, kind in (("Error: I cannot find that log entry<br>", osv.OnlineServiceError),
                               ("Error: No match on Username/Password for that QSO Date/Time", osv.OnlineAuthError)):
                with self.assertRaises(kind):
                    osv.fetch_eqsl_card(cfg, qso("a"), Path(folder), FakeHttp([(200, page)]), lambda _s: None)
            http = FakeHttp([(200, '<img src="/x.jpg">'), (200, "<html>kein Bild")])
            with self.assertRaises(osv.OnlineServiceError):
                osv.fetch_eqsl_card(cfg, qso("a"), Path(folder), http, lambda _s: None)
            self.assertEqual(list(Path(folder).iterdir()), [])


class MiscTests(Base):
    def test_errors_never_contain_secrets(self):
        def opener(request, timeout):
            raise urllib.error.URLError(f"kaputt {request.full_url}")
        with self.assertRaises(osv.OnlineServiceError) as caught:
            osv.Http(opener)("https://lotw.arrl.org/x?" + urllib.parse.urlencode({"password": SECRET}), secrets=(SECRET,))
        for form in (SECRET, urllib.parse.quote_plus(SECRET), urllib.parse.quote(SECRET, safe="")):
            self.assertNotIn(form, str(caught.exception))

    def test_http_outcome_classes(self):
        def failing(error):
            def opener(_request, timeout):
                raise error
            return osv.Http(opener)
        refused = urllib.error.URLError(ConnectionRefusedError("refused"))
        with self.assertRaises(osv.OnlineServiceError) as caught:
            failing(refused)("https://a.example/", data=b"x")
        self.assertNotIsInstance(caught.exception, osv.OutcomeUnknownError)
        for error in (TimeoutError("timed out"), ConnectionResetError("reset"), urllib.error.URLError(TimeoutError("timed out"))):
            with self.assertRaises(osv.OutcomeUnknownError):
                failing(error)("https://a.example/", data=b"x")
        status, body = failing(urllib.error.HTTPError("u", 403, "x", {}, io.BytesIO(b"nein")))("https://a.example/")
        self.assertEqual((status, body), (403, b"nein"))

    def test_secrets_are_not_stored_in_plain_text(self):
        self.config(osv.QRZ)
        rows = [str(r[0]) for r in self.db.conn.execute("SELECT value FROM settings")]
        self.assertFalse([value for value in rows if SECRET in value])
        self.assertEqual(osv.load_config(self.db, osv.QRZ).secret, SECRET)

    def test_merge_statuses(self):
        merged = osv.merge_statuses({"lotw": "sent", "eqsl": "confirmed", "qrz": "unknown", "wavelog_id": 3},
                                    {"lotw": "confirmed", "eqsl": "sent", "qrz": "sent"})
        self.assertEqual(merged, {"lotw": "confirmed", "eqsl": "confirmed", "qrz": "sent"})

    def test_tqsl_locations(self):
        path = Path(self.tmp.name) / "station_data"
        path.write_text('<StationDataFile><StationData name="Mein QTH"><CALL>DA6IT</CALL></StationData></StationDataFile>')
        self.assertEqual(osv.tqsl_locations(path), [("Mein QTH", "DA6IT")])
        path.write_text('<!DOCTYPE x [<!ENTITY a "b">]><StationDataFile/>')
        self.assertEqual(osv.tqsl_locations(path), [])

    def test_confirmation_does_not_change_the_log(self):
        self.add(qso("a"))
        before = qso_hash(self.store.find("a"))
        osv.ServiceStateStore(self.db).set_confirmed(osv.LOTW, {"a": "2026-12-21"})
        self.assertEqual(qso_hash(self.store.find("a")), before)


if __name__ == "__main__":
    unittest.main()
