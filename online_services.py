"""Direct connection to online logbooks (v1.0.0), Tk-free.

Uploads QSOs to LoTW (via TQSL), eQSL.cc, Club Log, QRZ.com and QRZCQ and
fetches confirmations from LoTW, eQSL.cc, Club Log and QRZ.com.  This is deliberately
not a full sync: nothing is ever changed or deleted at a service and nothing
is imported into the local logbook.

Duplicate protection ("one uploader per service"):

* While Wavelog is configured in the profile, Wavelog feeds LoTW, eQSL, Club
  Log and QRZ.com.  ``select_uploads`` then refuses those services.
* QSOs that were ever linked to Wavelog stay excluded for these services.
* QSOs whose ADIF/Wavelog status already says "sent" are skipped.
* A request with an unknown outcome is only repeated where the service itself
  detects duplicates (``REPEAT_SAFE``); otherwise the QSO becomes ``unsure``.

The ADIF logbook stays the only source of QSO data; the metadata database
stores the per-service status (table ``online_service_state``).
"""
from __future__ import annotations

import html
import http.client
import json
import os
import re
import shutil
import subprocess  # nosec B404 - runs the user's own TQSL without a shell
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
# Local TQSL file, size-bounded and DTD/entity declarations are rejected.
import xml.etree.ElementTree as ET  # nosec B405
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from logger_core import (
    USER_AGENT, VERSION, adif_field, adif_fields_to_qso, band_from_mhz, parse_adif, qso_hash,
    qso_to_adif_fields, secure_urlopen, service_statuses_from_adif, utc_now_iso,
)

LOTW, EQSL, CLUBLOG, QRZ, QRZCQ = "lotw", "eqsl", "clublog", "qrz", "qrzcq"
SERVICES = (LOTW, EQSL, CLUBLOG, QRZ, QRZCQ)
SERVICE_LABELS = {LOTW: "LoTW", EQSL: "eQSL.cc", CLUBLOG: "Club Log", QRZ: "QRZ.com", QRZCQ: "QRZCQ"}
# Services Wavelog uploads to itself; the logger must stay out of the way.
WAVELOG_SERVICES = frozenset({LOTW, EQSL, CLUBLOG, QRZ})
DOWNLOAD_SERVICES = (LOTW, EQSL, CLUBLOG, QRZ)
# These services recognise a repeated QSO as a duplicate (documented).
REPEAT_SAFE = frozenset({LOTW, EQSL, CLUBLOG, QRZ})

SENT, REJECTED, UNSURE = "sent", "rejected", "unsure"

LOTW_REPORT_URL = "https://lotw.arrl.org/lotwuser/lotwreport.adi"
EQSL_UPLOAD_URL = "https://www.eqsl.cc/qslcard/ImportADIF.cfm"
EQSL_INBOX_URL = "https://www.eqsl.cc/qslcard/DownloadInBox.cfm"
EQSL_CARD_URL = "https://www.eqsl.cc/qslcard/GeteQSL.cfm"
CLUBLOG_API_URL = "https://clublog.org/api/v1"
QRZ_API_URL = "https://logbook.qrz.com/api"
QRZCQ_UPLOAD_URL = "https://ssl.qrzcq.com/api/logupload"

MAX_RESPONSE_BYTES = 64 * 1024 * 1024
MAX_CARD_BYTES = 12 * 1024 * 1024
EQSL_BATCH = 100
LOTW_BATCH = 500
CLUBLOG_BATCH = 100      # documented maximum of POST /qso/batch
CLUBLOG_PAUSE = 1.2      # seconds between requests: 60 per minute and account
CLUBLOG_PAGE = 5000
QRZCQ_BATCH = 1000
QRZCQ_MIN_INTERVAL = 60
EQSL_CARD_MIN_INTERVAL = 11  # eQSL: "slower than 6 per minute"
QRZ_PAGE = 250
FULL_DOWNLOAD_DAYS = 14
# Club Log asks clients not to walk the whole list again.
CLUBLOG_FULL_DOWNLOAD_DAYS = 180

# Only what a service needs to match a contact.  Comments, notes, names and
# QTH are private and never leave the logger through this module.
_BASE_FIELDS = (
    "CALL", "QSO_DATE", "TIME_ON", "BAND", "FREQ", "MODE", "SUBMODE", "PROP_MODE", "SAT_NAME",
    "STATION_CALLSIGN",
)
_REPORT_FIELDS = _BASE_FIELDS + ("RST_SENT", "RST_RCVD", "GRIDSQUARE", "OPERATOR")
UPLOAD_FIELDS = {
    LOTW: _BASE_FIELDS + ("BAND_RX", "FREQ_RX"),
    EQSL: _BASE_FIELDS + ("RST_SENT",),
    CLUBLOG: _REPORT_FIELDS,
    QRZ: _REPORT_FIELDS + ("QSO_DATE_OFF", "TIME_OFF", "TX_PWR", "MY_GRIDSQUARE"),
    QRZCQ: _REPORT_FIELDS,
}


class OnlineServiceError(RuntimeError):
    """Temporary or unexpected problem; the QSOs stay queued."""


class OnlineAuthError(OnlineServiceError):
    """Wrong credentials: stop, never retry automatically."""


class ConfigError(OnlineServiceError):
    """Local setup problem; nothing was sent."""


class RateLimitedError(OnlineServiceError):
    """The service asked to wait; no request before that time is over."""

    def __init__(self, message: str, seconds: float):
        super().__init__(message)
        self.seconds = min(max(float(seconds), 60.0), 86400.0)


class OutcomeUnknownError(OnlineServiceError):
    """The request may have reached the service before the connection broke."""


class Cancelled(OnlineServiceError):
    pass


# ---------------------------------------------------------------- status store

class ServiceStateStore:
    """Per QSO and service: upload state and confirmation."""

    def __init__(self, db):
        self.db = db
        with db.lock:
            db.conn.execute(
                """CREATE TABLE IF NOT EXISTS online_service_state (
                       local_id TEXT NOT NULL,
                       service TEXT NOT NULL,
                       upload TEXT NOT NULL DEFAULT '',
                       upload_hash TEXT NOT NULL DEFAULT '',
                       uploaded_at TEXT NOT NULL DEFAULT '',
                       confirmed_at TEXT NOT NULL DEFAULT '',
                       error TEXT NOT NULL DEFAULT '',
                       updated_at TEXT NOT NULL,
                       PRIMARY KEY(local_id, service)
                   )"""
            )
            db._commit()

    def rows(self, service: str) -> dict[str, dict[str, Any]]:
        with self.db.lock:
            return {
                str(r["local_id"]): dict(r) for r in self.db.conn.execute(
                    "SELECT * FROM online_service_state WHERE service=?", (service,))
            }

    def status_map(self) -> dict[str, dict[str, str]]:
        """``{local_id: {service: confirmed|sent|pending}}`` for the logbook."""
        out: dict[str, dict[str, str]] = {}
        with self.db.lock:
            for r in self.db.conn.execute(
                "SELECT local_id, service, upload, confirmed_at FROM online_service_state"
            ):
                if r["confirmed_at"]:
                    value = "confirmed"
                elif r["upload"] == SENT:
                    value = "sent"
                elif r["upload"] == UNSURE:
                    value = "pending"
                else:
                    continue
                out.setdefault(str(r["local_id"]), {})[str(r["service"])] = value
        return out

    def set_upload(self, service: str, local_ids: Iterable[str], state: str, *,
                   hashes: dict[str, str] | None = None, error: str = "") -> None:
        now = utc_now_iso()
        uploaded = now if state == SENT else ""
        with self.db.lock:
            self.db.conn.executemany(
                """INSERT INTO online_service_state(local_id,service,upload,upload_hash,uploaded_at,error,updated_at)
                   VALUES(?,?,?,?,?,?,?)
                   ON CONFLICT(local_id,service) DO UPDATE SET upload=excluded.upload,
                   upload_hash=excluded.upload_hash,uploaded_at=excluded.uploaded_at,
                   error=excluded.error,updated_at=excluded.updated_at""",
                [(lid, service, state, (hashes or {}).get(lid, ""), uploaded, error[:300], now) for lid in local_ids],
            )
            self.db._commit()

    def set_confirmed(self, service: str, dates: dict[str, str]) -> int:
        """Mark QSOs confirmed; a confirmation also proves the upload."""
        now = utc_now_iso()
        known = {lid for lid, row in self.rows(service).items() if row["confirmed_at"]}
        with self.db.lock:
            self.db.conn.executemany(
                """INSERT INTO online_service_state(local_id,service,upload,confirmed_at,updated_at)
                   VALUES(?,?,?,?,?)
                   ON CONFLICT(local_id,service) DO UPDATE SET confirmed_at=excluded.confirmed_at,
                   updated_at=excluded.updated_at""",
                [(lid, service, "", value or now[:10], now) for lid, value in dates.items()],
            )
            self.db._commit()
        return len(set(dates) - known)

    def count(self, service: str, state: str) -> int:
        with self.db.lock:
            return int(self.db.conn.execute(
                "SELECT COUNT(*) FROM online_service_state WHERE service=? AND upload=?", (service, state)).fetchone()[0])

    def problem(self, local_id: str) -> list[tuple[str, str, str]]:
        """``[(service, state, reason)]`` of open problems of one QSO."""
        with self.db.lock:
            return [(str(r["service"]), str(r["upload"]), str(r["error"])) for r in self.db.conn.execute(
                "SELECT service,upload,error FROM online_service_state WHERE local_id=? AND upload IN (?,?) ORDER BY service",
                (local_id, REJECTED, UNSURE))]

    def reset_problems(self, service: str, *, include_unsure: bool | None = None) -> int:
        """Let refused QSOs be uploaded again (explicit user action).

        ``unsure`` QSOs may already be at the service, so by default they are
        only released where the service detects duplicates.
        """
        if include_unsure is None:
            include_unsure = service in REPEAT_SAFE
        with self.db.lock:
            cursor = self.db.conn.execute(
                "UPDATE online_service_state SET upload='',error='' WHERE service=? AND upload IN (?,?)",
                (service, REJECTED, UNSURE if include_unsure else REJECTED))
            self.db._commit()
            return int(cursor.rowcount or 0)


_RANK = {"confirmed": 4, "sent": 3, "pending": 2, "none": 1, "unknown": 0}


def merge_statuses(wavelog: dict[str, Any] | None, direct: dict[str, str] | None) -> dict[str, str]:
    """Best known status per service from Wavelog and the direct connection."""
    out = {key: str(value) for key, value in (wavelog or {}).items() if isinstance(value, str)}
    for service, value in (direct or {}).items():
        if _RANK.get(value, 0) > _RANK.get(out.get(service, "unknown"), 0):
            out[service] = value
    return out


# -------------------------------------------------------------------- settings

@dataclass(slots=True)
class ServiceConfig:
    service: str
    enabled: bool = False
    since: str = ""          # YYYY-MM-DD, "" = whole log
    username: str = ""
    secret: str = ""         # password, logbook/API key or Club Log token
    extra: str = ""          # eQSL QTH nickname, TQSL station location
    tqsl_path: str = ""

    def missing(self) -> str:
        if self.service == LOTW:
            return "" if self.extra else "TQSL-Stationsstandort fehlt"
        if self.service == EQSL and not self.username:
            return "Benutzername fehlt"
        if self.service == CLUBLOG:
            if not self.secret:
                return "Token fehlt"
            return "" if self.secret.startswith("cl_") else "Das Token muss mit cl_ beginnen"
        if not self.secret:
            return "API-Schlüssel fehlt" if self.service in (QRZ, QRZCQ) else "Passwort fehlt"
        return ""


def load_config(db, service: str) -> ServiceConfig:
    get, secret = db.get_setting, db.get_secret
    cfg = ServiceConfig(
        service,
        enabled=get(f"online_{service}_enabled", "0") == "1",
        since=get(f"online_{service}_since", ""),
    )
    if service == EQSL:  # keys exist since the "coming soon" card
        cfg.username, cfg.secret = get("eqsl_username", ""), secret("eqsl_password")
        cfg.extra = get("online_eqsl_nickname", "")
    elif service == LOTW:
        cfg.username, cfg.secret = get("online_lotw_username", ""), secret("online_lotw_password")
        cfg.extra = get("online_lotw_location", "")
        cfg.tqsl_path = get("online_lotw_tqsl", "")
    elif service == CLUBLOG:
        cfg.secret = secret("online_clublog_token")
    else:
        cfg.secret = secret(f"online_{service}_key")
    return cfg


def save_config(db, cfg: ServiceConfig) -> None:
    if cfg.since:
        datetime.strptime(cfg.since, "%Y-%m-%d")
    s = cfg.service
    old = load_config(db, s)
    db.set_setting(f"online_{s}_enabled", "1" if cfg.enabled else "0")
    db.set_setting(f"online_{s}_since", cfg.since)
    if s == EQSL:
        db.set_setting("eqsl_username", cfg.username)
        db.set_secret("eqsl_password", cfg.secret)
        db.set_setting("online_eqsl_nickname", cfg.extra)
    elif s == LOTW:
        db.set_setting("online_lotw_username", cfg.username)
        db.set_secret("online_lotw_password", cfg.secret)
        db.set_setting("online_lotw_location", cfg.extra)
        db.set_setting("online_lotw_tqsl", cfg.tqsl_path)
    elif s == CLUBLOG:
        db.set_secret("online_clublog_token", cfg.secret)
        for obsolete in ("email", "password", "api_key"):  # first test build of v1.0.0
            if db.get_setting(f"online_clublog_{obsolete}", ""):
                db.set_setting(f"online_clublog_{obsolete}", "")
    else:
        db.set_secret(f"online_{s}_key", cfg.secret)
    new = load_config(db, s)  # compare what is stored, not fields the service does not use
    if any(getattr(old, name) != getattr(new, name)
           for name in ("enabled", "username", "secret", "extra", "tqsl_path")):
        # Only changed access data lift a pause after "access denied".
        for direction in ("up", "down"):
            db.set_setting(f"online_{s}_paused_{direction}", "0")


def wavelog_configured(db) -> bool:
    # The stored value counts, not the decrypted one: an unreadable token must
    # not turn the direct upload on.
    return bool(db.get_setting("wavelog_url", "").strip() and db.get_setting("wavelog_token", "").strip())


def service_paused(db, service: str, direction: str) -> bool:
    return db.get_setting(f"online_{service}_paused_{direction}", "0") == "1"


def callsign_changed(db, service: str) -> bool:
    """True when the service was set up for another station callsign."""
    known = db.get_setting(f"online_{service}_call", "")
    return bool(known and known != profile_callsign(db))


def profile_callsign(db) -> str:
    return (db.get_setting("station_call", "") or db.get_setting("operator_call", "")).strip().upper()


# ------------------------------------------------------------------- selection

@dataclass(slots=True)
class Selection:
    qsos: list[dict[str, Any]] = field(default_factory=list)
    blocked: str = ""          # "wavelog" when the service belongs to Wavelog
    already: int = 0
    via_wavelog: int = 0
    other_call: int = 0
    rejected: int = 0
    unsure: int = 0


def upload_fields(qso: dict[str, Any], service: str, callsign: str) -> dict[str, str]:
    raw = qso_to_adif_fields(qso)
    raw["STATION_CALLSIGN"] = raw.get("STATION_CALLSIGN") or callsign
    out: dict[str, str] = {}
    for name in UPLOAD_FIELDS[service]:
        value = str(raw.get(name) or "").strip()
        # Lengths are counted in characters locally but bytes remotely.
        if value and value.isascii():
            out[name] = value
    if (out.get("MODE"), out.get("SUBMODE")) == ("MFSK", "FT8"):
        # ADIF: FT8 is a mode of its own (FT4 is a MFSK submode).  QRZ.com
        # would store the local spelling as plain "MFSK".
        out["MODE"] = out.pop("SUBMODE")
    if out.get("BAND", "").upper() == "SAT":
        del out["BAND"]
    if "BAND" not in out and out.get("FREQ"):
        try:
            band = band_from_mhz(float(out["FREQ"].replace(",", ".")))
        except ValueError:
            band = None
        if band:
            out["BAND"] = band
    return out


def invalid_reason(fields: dict[str, str]) -> str:
    for name, label in (("CALL", "Rufzeichen"), ("QSO_DATE", "Datum"), ("TIME_ON", "Uhrzeit"),
                        ("BAND", "Band"), ("MODE", "Mode")):
        if not fields.get(name):
            return f"{label} fehlt oder ist ungültig"
    return ""


def select_uploads(qsos: Iterable[dict[str, Any]], *, service: str, callsign: str, since: str,
                   states: dict[str, dict[str, Any]], meta_by_id: dict[str, dict[str, Any]],
                   wavelog_active: bool) -> Selection:
    """Decide which QSOs may be uploaded.  Every duplicate rule lives here."""
    result = Selection()
    shared = service in WAVELOG_SERVICES
    if shared and wavelog_active:
        result.blocked = "wavelog"
        return result
    callsign = callsign.upper()
    for q in qsos:
        lid = str(q.get("local_id") or "")
        if not lid or (since and str(q.get("qso_date") or "") < since):
            continue
        meta = meta_by_id.get(lid) or {}
        if meta.get("status") == "pending_delete":
            continue
        if shared and meta.get("wavelog_id") is not None:
            result.via_wavelog += 1
            continue
        if (str(q.get("station_call") or "").strip().upper() or callsign) != callsign:
            result.other_call += 1
            continue
        row = states.get(lid) or {}
        if row.get("upload") == SENT or row.get("confirmed_at"):
            result.already += 1
            continue
        if row.get("upload") == UNSURE:
            result.unsure += 1
            continue
        if row.get("upload") == REJECTED and row.get("upload_hash") == qso_hash(q):
            result.rejected += 1  # unchanged since the service refused it
            continue
        extra = q.get("adif_extra")
        if isinstance(extra, dict) and extra and service != QRZCQ:
            if service_statuses_from_adif(extra).get(service) in ("sent", "confirmed"):
                result.already += 1
                continue
        result.qsos.append(q)
    result.qsos.sort(key=lambda q: (str(q.get("qso_date") or ""), str(q.get("time_on") or "")))
    return result


# ------------------------------------------------------------------------ HTTP

def _scrub(text: str, secrets: Iterable[str]) -> str:
    for value in secrets:
        if value:
            for form in (value, urllib.parse.quote(value, safe=""), urllib.parse.quote_plus(value)):
                text = text.replace(form, "***")
    return text


def _plain(text: str, limit: int = 200, secrets: Iterable[str] = ()) -> str:
    """Readable service text: decode first, then mask, shorten last."""
    secrets = tuple(secrets)
    text = _scrub(text, secrets)
    text = html.unescape(re.sub(r"<!--.*?-->|<[^>]+>", " ", text, flags=re.S))
    text = _scrub(html.unescape(text), secrets)
    return _scrub(re.sub(r"\s+", " ", text).strip(), secrets)[:limit]


class Http:
    """Small HTTPS client; errors never contain URLs or credentials."""

    def __init__(self, opener: Callable[..., Any] = secure_urlopen, timeout: int = 60):
        self.opener = opener
        self.timeout = timeout

    def __call__(self, url: str, *, data: bytes | None = None, content_type: str = "",
                 secrets: Iterable[str] = (), limit: int = MAX_RESPONSE_BYTES,
                 extra_headers: dict[str, str] | None = None) -> tuple[int, bytes]:
        headers = {"User-Agent": USER_AGENT, **(extra_headers or {})}
        if content_type:
            headers["Content-Type"] = content_type
        request = urllib.request.Request(url, data=data, headers=headers)
        host = urllib.parse.urlsplit(url).hostname or ""
        try:
            with self.opener(request, timeout=self.timeout) as response:
                body = response.read(limit + 1)
                status = int(getattr(response, "status", 200) or 200)
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read(65536)
            except Exception:
                body = b""
            finally:
                exc.close()
            return int(exc.code), body
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            message = _scrub(f"{host} nicht erreichbar: {reason}", secrets)
            # DNS/refused/TLS errors happen before the request was sent.
            sent = isinstance(reason, TimeoutError) or "timed out" in str(reason).lower()
            raise (OutcomeUnknownError if data is not None and sent else OnlineServiceError)(message) from None
        except (OSError, ValueError, http.client.HTTPException) as exc:
            message = _scrub(f"Verbindung zu {host} abgebrochen: {exc}", secrets)
            raise (OutcomeUnknownError if data is not None else OnlineServiceError)(message) from None
        if len(body) > limit:
            raise OnlineServiceError(f"Antwort von {host} ist unerwartet groß")
        return status, body


def _text(body: bytes) -> str:
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError:
        return body.decode("latin-1")


def _multipart(fields: dict[str, str], file_field: str, filename: str, payload: bytes) -> tuple[bytes, str]:
    boundary = "----WavelogOfflineLogger" + uuid.uuid4().hex
    parts = []
    for name, value in fields.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode("utf-8"))
    parts.append(
        (f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
         "Content-Type: application/octet-stream\r\n\r\n").encode("utf-8") + payload + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode("ascii"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _record(fields: dict[str, str]) -> str:
    return "".join(adif_field(k, v) for k, v in fields.items()) + "<EOR>\n"


def _document(records: Iterable[dict[str, str]]) -> bytes:
    head = (f"Wavelog Offline Logger {VERSION}\n" + adif_field("ADIF_VER", "3.1.4")
            + adif_field("PROGRAMID", "WavelogOfflineLogger") + adif_field("PROGRAMVERSION", VERSION) + "<EOH>\n")
    return (head + "".join(_record(r) for r in records)).encode("ascii")


# --------------------------------------------------------------------- uploads

@dataclass(slots=True)
class Item:
    local_id: str
    fields: dict[str, str]


@dataclass(slots=True)
class Outcome:
    sent: list[str] = field(default_factory=list)
    rejected: dict[str, str] = field(default_factory=dict)
    unsure: dict[str, str] = field(default_factory=dict)


def _server_problem(label: str, status: int, text: str, secrets: Iterable[str]) -> OnlineServiceError:
    return OnlineServiceError(f"{label} antwortet mit HTTP {status}: {_plain(text, 120, secrets)}")


def _eqsl_post(cfg: ServiceConfig, items: list[Item], http: Http) -> str:
    records = []
    for item in items:
        record = dict(item.fields)
        if cfg.extra:
            record["APP_EQSL_QTH_NICKNAME"] = cfg.extra
        records.append(record)
    body, content_type = _multipart(
        {"EQSL_USER": cfg.username, "EQSL_PSWD": cfg.secret}, "Filename", "upload.adi", _document(records))
    status, raw = http(EQSL_UPLOAD_URL, data=body, content_type=content_type, secrets=(cfg.secret,))
    text = _text(raw)
    if status != 200:
        raise _server_problem("eQSL.cc", status, text, (cfg.secret,))
    return text


_EQSL_RESULT = re.compile(r"Result:\s*(\d+)\s+out of\s+(\d+)\s+records added", re.I)


def upload_eqsl(cfg: ServiceConfig, items: list[Item], http: Http, check: Callable[[], None] = lambda: None) -> Outcome:
    if not cfg.extra.isascii():
        raise ConfigError("eQSL.cc: Der QTH-Nickname darf keine Umlaute oder Sonderzeichen enthalten")
    text = _eqsl_post(cfg, items, http)
    error = re.search(r"Error:\s*([^<\r\n]+)", text, re.I)
    result = _EQSL_RESULT.search(text)
    if error:
        message = _plain(error.group(1), 200, (cfg.secret,))
        if re.search(r"No match on eQSL_User|Missing eQSL|Multiple accounts", message, re.I):
            raise OnlineAuthError(f"eQSL.cc: {message}")
        raise OnlineServiceError(f"eQSL.cc: {message}")
    if not result:
        raise OnlineServiceError("eQSL.cc hat kein auswertbares Ergebnis geliefert")
    added, total = int(result.group(1)), int(result.group(2))
    warnings = [_plain(w, 200, (cfg.secret,)) for w in re.findall(r"Warning:\s*([^<\r\n]+)", text, re.I)]
    duplicates = [w for w in warnings if "duplicate" in w.lower()]
    if total == len(items) and added + len(duplicates) >= total:
        return Outcome(sent=[i.local_id for i in items])
    if len(items) == 1:
        return Outcome(rejected={items[0].local_id: warnings[0] if warnings else "Von eQSL.cc nicht angenommen"})
    # Warnings do not name the QSO reliably: ask once per QSO.  Records that
    # were accepted above simply come back as duplicates.
    outcome = Outcome()
    for item in items:
        check()
        single = upload_eqsl(cfg, [item], http)
        outcome.sent += single.sent
        outcome.rejected.update(single.rejected)
    return outcome


def _clublog_call(cfg: ServiceConfig, http: Http, callsign: str, path: str, payload: dict[str, Any] | None = None) -> Any:
    """One request to the Club Log REST API (personal token of the log owner)."""
    status, raw = http(
        CLUBLOG_API_URL + path, data=None if payload is None else json.dumps(payload).encode("utf-8"),
        content_type="" if payload is None else "application/json", secrets=(cfg.secret,),
        # Club Log requires the operator's own callsign in the User-Agent.
        extra_headers={"Authorization": f"Bearer {cfg.secret}", "User-Agent": f"{USER_AGENT} ({callsign})"})
    text = _text(raw)
    try:
        reply = json.loads(text)
    except ValueError:
        reply = None
    if status in (200, 201):
        if not isinstance(reply, dict):
            raise OnlineServiceError("Club Log hat kein auswertbares Ergebnis geliefert")
        return reply
    error = reply.get("error") if isinstance(reply, dict) else None
    error = error if isinstance(error, dict) else {}
    message = _plain(str(error.get("message") or "") or text, 200, (cfg.secret,))
    if status == 429:
        details = error.get("details")
        wait = details.get("retry_after") if isinstance(details, dict) else None
        raise RateLimitedError("Club Log: Anfragelimit erreicht", wait if isinstance(wait, (int, float)) else 3600)
    if status == 401:
        raise OnlineAuthError("Club Log lehnt das Token ab")
    if status in (403, 404):
        # Club Log blocks clients that repeat refused requests.
        raise OnlineAuthError(f"Club Log lehnt den Zugang ab: {message}")
    if status >= 500:
        raise OutcomeUnknownError(f"Club Log antwortet mit HTTP {status}")
    raise OnlineServiceError(f"Club Log antwortet mit HTTP {status}: {message}")


def upload_clublog(cfg: ServiceConfig, items: list[Item], http: Http, callsign: str) -> Outcome:
    reply = _clublog_call(cfg, http, callsign, "/qso/batch", {
        "qsos": [{"call": callsign, "adif": _record(item.fields).strip()} for item in items]})
    results = reply.get("results")
    if not isinstance(results, list) or len(results) != len(items) or not all(isinstance(r, dict) for r in results):
        raise OnlineServiceError("Club Log hat kein auswertbares Ergebnis geliefert")
    if any(r.get("test_mode") for r in results):
        raise ConfigError("Club Log: Das ist ein Test-Token, die QSOs wurden nur geprüft und nicht gespeichert")
    outcome = Outcome()
    for item, result in zip(items, results):
        state = str(result.get("status") or "").lower()
        error = result.get("error")
        message = str(result.get("message") or (error.get("message") if isinstance(error, dict) else error) or "")
        if state in ("created", "updated", "duplicate") and "dropped" not in message.lower():
            outcome.sent.append(item.local_id)
        else:
            outcome.rejected[item.local_id] = _plain(message, 200, (cfg.secret,)) or "Von Club Log abgelehnt"
    return outcome


_CLUBLOG_MODES = {"0": "", "1": "CW", "2": "SSB", "3": "DATA", "PHONE": "SSB", "P": "SSB", "D": "DATA", "C": "CW"}


def fetch_clublog(cfg: ServiceConfig, http: Http, *, callsign: str, since: str,
                  wait: Callable[[], None] = lambda: None) -> list[Confirmation]:
    """QSOs that Club Log also found in the log of the other station."""
    out: list[Confirmation] = []
    cursor = ""
    for _page in range(400):
        params = {"limit": str(CLUBLOG_PAGE)}
        if since:
            params["since"] = f"{since[:10]}T00:00:00Z"
        if cursor:
            params["cursor"] = cursor
        # The slash of a portable callsign must stay as it is.
        reply = _clublog_call(
            cfg, http, callsign, f"/logs/{urllib.parse.quote(callsign, safe='/')}/matches?" + urllib.parse.urlencode(params))
        rows = reply.get("matches")
        if not isinstance(rows, list):
            raise OnlineServiceError("Club Log hat kein auswertbares Ergebnis geliefert")
        for row in rows:
            row = row if isinstance(row, dict) else {}
            first = lambda *names: next((str(row[n]) for n in names if row.get(n) not in (None, "")), "")  # noqa: E731
            call, moment, band = first("dxcall", "callsign", "call"), first("qsodate", "datetime", "qso_date"), first("band")
            digits = re.sub(r"\D", "", moment)
            if not call or len(digits) < 12 or not band:
                raise OnlineServiceError("Club Log liefert unbekannte Felder: " + ", ".join(sorted(map(str, row)))[:150])
            mode = first("submode", "mode").upper()
            band = band.lower()
            if band.isdigit():
                band += "cm" if band in ("70", "23", "13") else "m"
            out.append(Confirmation({
                "call": call.upper(), "qso_date": f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}",
                "time_on": (digits[8:] + "00")[:6], "band": band, "mode": _CLUBLOG_MODES.get(mode, mode)}, ""))
        cursor = str(reply.get("next_cursor") or "")
        if not cursor:
            return out
        wait()
    raise OnlineServiceError("Club Log liefert unerwartet viele Seiten")


def _qrz_reply(text: str) -> dict[str, str]:
    """``RESULT=OK&COUNT=1&ADIF=...``; ADIF comes last and may contain '&'."""
    out: dict[str, str] = {}
    match = re.search(r"(?:^|&)ADIF=", text)
    head = text
    if match:
        head = text[:match.start()]
        adif = text[match.end():]
        # Parameters after the ADIF block (order is not documented).
        tail = re.search(r"&(?:RESULT|COUNT|LOGIDS|REASON)=[^<>]*$", adif)
        if tail:
            head += adif[tail.start():]
            adif = adif[:tail.start()]
        out["ADIF"] = html.unescape(urllib.parse.unquote(adif) if "%3C" in adif[:200].upper() else adif)
    for part in head.strip().split("&"):
        key, _, value = part.partition("=")
        if key.strip():
            out[key.strip().upper()] = urllib.parse.unquote_plus(value).strip()
    return out


def _qrz_call(cfg: ServiceConfig, params: dict[str, str], http: Http) -> dict[str, str]:
    data = urllib.parse.urlencode({"KEY": cfg.secret, **params}).encode("utf-8")
    status, raw = http(QRZ_API_URL, data=data, content_type="application/x-www-form-urlencoded",
                       secrets=(cfg.secret,))
    text = raw.decode("latin-1")
    if status != 200:
        raise _server_problem("QRZ.com", status, text, (cfg.secret,))
    reply = _qrz_reply(text)
    reason = reply["REASON"] = _plain(reply.get("REASON", ""), 200, (cfg.secret,))
    if reply.get("RESULT") == "AUTH" or re.search(r"invalid api key|api key|subscription|privilege", reason, re.I):
        raise OnlineAuthError(f"QRZ.com: {reason or 'Zugriff verweigert (Schlüssel oder Abo prüfen)'}")
    return reply


def upload_qrz(cfg: ServiceConfig, items: list[Item], http: Http) -> Outcome:
    """One INSERT per QSO.  Never OPTION=REPLACE: it overwrites confirmed QSOs."""
    outcome = Outcome()
    for item in items:
        reply = _qrz_call(cfg, {"ACTION": "INSERT", "ADIF": _record(item.fields).strip()}, http)
        reason = reply.get("REASON", "")
        if reply.get("RESULT") in ("OK", "REPLACE") or "duplicate" in reason.lower():
            outcome.sent.append(item.local_id)
        elif reply.get("RESULT") == "FAIL" and reason and not re.search(r"temporar|internal|timeout|try again|busy", reason, re.I):
            outcome.rejected[item.local_id] = reason
        else:
            raise OnlineServiceError("QRZ.com hat kein auswertbares Ergebnis geliefert")
    return outcome


def upload_qrzcq(cfg: ServiceConfig, items: list[Item], http: Http, callsign: str) -> Outcome:
    """Alpha interface of QRZCQ: the log is only queued, no result per QSO."""
    payload = {"auth": {"call": callsign, "key": cfg.secret},
               "data": {"adif": _document(i.fields for i in items).decode("ascii")}}
    status, raw = http(QRZCQ_UPLOAD_URL, data=json.dumps(payload).encode("utf-8"),
                       content_type="application/json", secrets=(cfg.secret,))
    text = _text(raw)
    if status in (401, 403):
        raise OnlineAuthError("QRZCQ lehnt Rufzeichen oder API-Schlüssel ab")
    if status >= 500:
        raise OutcomeUnknownError(f"QRZCQ antwortet mit HTTP {status}")
    if status != 200:
        raise _server_problem("QRZCQ", status, text, (cfg.secret,))
    try:
        reply = json.loads(text)
        result, message = str(reply.get("status") or ""), str(reply.get("message") or "")
    except (ValueError, AttributeError):
        raise OutcomeUnknownError("QRZCQ hat kein auswertbares Ergebnis geliefert") from None
    if result.upper() == "OK":
        return Outcome(sent=[i.local_id for i in items])
    message = _plain(message, 200, (cfg.secret,)) or result or "unbekannter Fehler"
    if re.search(r"auth|key|call", message, re.I):
        raise OnlineAuthError(f"QRZCQ: {message}")
    raise OnlineServiceError(f"QRZCQ: {message}")


# ------------------------------------------------------------------ LoTW / TQSL

def find_tqsl(configured: str = "") -> str:
    if configured:
        return configured if Path(configured).is_file() else ""
    home = Path.home()
    if sys.platform == "win32":
        candidates = [
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "TrustedQSL" / "tqsl.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "TrustedQSL" / "tqsl.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "ARRL" / "TQSL" / "tqsl.exe",
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "ARRL" / "TQSL" / "tqsl.exe",
            home / "AppData" / "Local" / "Programs" / "TQSL" / "tqsl.exe",
        ]
    elif sys.platform == "darwin":
        candidates = [
            root / sub / "Contents" / "MacOS" / "tqsl"
            for root in (Path("/Applications"), Path("/Applications/TrustedQSL"), home / "Applications")
            for sub in ("tqsl.app", "TQSL.app")
        ]
    else:
        candidates = [Path("/usr/bin/tqsl"), Path("/usr/local/bin/tqsl")]
    for path in candidates:
        if path.is_file():
            return str(path)
    return shutil.which("tqsl") or ""


def tqsl_locations(data_file: Path | None = None) -> list[tuple[str, str]]:
    """``[(station location, callsign)]`` from TQSL's own station_data file."""
    if data_file is None:
        home = Path.home()
        if sys.platform == "win32":
            candidates = [Path(os.environ.get("APPDATA", home / "AppData" / "Roaming")) / "TrustedQSL" / "station_data"]
        else:
            candidates = [home / ".tqsl" / "station_data",
                          Path(os.environ.get("XDG_DATA_HOME", home / ".local" / "share")) / "tqsl" / "station_data"]
        data_file = next((p for p in candidates if p.is_file()), None)
        if data_file is None:
            return []
    try:
        if data_file.stat().st_size > 4 * 1024 * 1024:
            return []
        raw = data_file.read_bytes()
        if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
            return []
        root = ET.fromstring(raw)  # nosec B314 - bounded local file, DTDs rejected
    except (OSError, ET.ParseError):
        return []
    out = []
    for node in root.iter():
        if node.tag.lower() == "stationdata" and node.get("name"):
            call = next((c.text or "" for c in node if c.tag.upper() == "CALL"), "")
            out.append((str(node.get("name")), call.strip().upper()))
    return sorted(out)


def _child_env() -> dict[str, str]:
    """PyInstaller points LD_LIBRARY_PATH at its bundle; TQSL needs its own libs."""
    env = dict(os.environ)
    for name in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
        original = env.pop(name + "_ORIG", None)
        if original is not None:
            env[name] = original
        elif getattr(sys, "frozen", False):
            env.pop(name, None)
    return env


_TQSL_ERRORS = {
    1: "in TQSL abgebrochen", 2: "von LoTW abgelehnt", 3: "unerwartete Antwort des LoTW-Servers",
    4: "TQSL-Fehler", 5: "TQSL-Bibliotheksfehler", 6: "Logdatei nicht lesbar", 7: "Ausgabedatei nicht schreibbar",
    10: "TQSL kennt den Stationsstandort nicht", 11: "keine Verbindung zu LoTW",
    13: "TQSL ist gerade belegt", 14: "Zertifikat braucht ein Passwort",
}


def cancellable_run(cancel: threading.Event) -> Callable[..., Any]:
    """``subprocess.run`` that gives up soon after the user closes the app."""
    def run(args, *, timeout: float, check: bool = False, **options):
        deadline, shortened = time.monotonic() + timeout, False
        process = subprocess.Popen(args, **options)  # nosec B603 - fixed argument list, no shell
        while True:
            try:
                output, _none = process.communicate(timeout=1)
                return subprocess.CompletedProcess(args, process.returncode, output)
            except subprocess.TimeoutExpired:
                if cancel.is_set() and not shortened:
                    deadline, shortened = min(deadline, time.monotonic() + 15), True
                if time.monotonic() >= deadline:
                    process.kill()
                    process.communicate()
                    raise
    return run


def upload_lotw(cfg: ServiceConfig, items: list[Item], run: Callable[..., Any] = subprocess.run) -> Outcome:
    """Sign and upload with TQSL.  TQSL skips duplicates on its own."""
    tqsl = find_tqsl(cfg.tqsl_path)
    if not tqsl:
        raise ConfigError("TQSL wurde nicht gefunden. Bitte TQSL installieren oder den Pfad eintragen.")
    call = items[0].fields.get("STATION_CALLSIGN", "") if items else ""
    location_call = dict(tqsl_locations()).get(cfg.extra, "")
    if location_call and location_call != call:
        raise ConfigError(f"Der TQSL-Stationsstandort gehört zu {location_call}, das Profil zu {call}")
    with tempfile.TemporaryDirectory(prefix="wol-lotw-") as folder:
        path = Path(folder) / "wavelog-offline-logger.adi"
        path.write_bytes(_document(i.fields for i in items))
        options: dict[str, Any] = {}
        if sys.platform == "win32":
            options["creationflags"] = int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
        try:
            result = run(  # nosec B603 - fixed argument list, no shell
                [tqsl, "-q", "-d", "-a", "compliant", "-u", "-l", cfg.extra, str(path)],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                timeout=300, env=_child_env(), check=False, **options)
        except subprocess.TimeoutExpired:
            raise OutcomeUnknownError("TQSL hat nicht rechtzeitig geantwortet") from None
        except OSError as exc:
            raise OnlineServiceError(f"TQSL konnte nicht gestartet werden: {exc}") from None
    output = _text(result.stdout or b"")
    code = int(result.returncode)
    ids = [i.local_id for i in items]
    if code == 0:
        return Outcome(sent=ids)
    lines = [line.strip() for line in output.splitlines() if line.strip() and not line.startswith("Final Status")]
    if code in (8, 9):
        # TQSL does not say which QSOs it skipped or why; its output is also
        # translated.  The next LoTW download settles it.
        note = ("TQSL hat QSOs übersprungen (schon gesendet, anderes Rufzeichen oder außerhalb des Zertifikatszeitraums). "
                "Der nächste LoTW-Abruf klärt es, dafür sind Benutzername und Passwort nötig")
        return Outcome(unsure={lid: note for lid in ids})
    last = _plain(lines[-1], 160) if lines else ""
    message = f"LoTW: {_TQSL_ERRORS.get(code, f'TQSL-Code {code}')}" + (f" ({last})" if last else "")
    if code in (2, 5, 10):
        raise OnlineAuthError(message)
    raise OnlineServiceError(message)


# --------------------------------------------------------------- confirmations

@dataclass(slots=True)
class Confirmation:
    qso: dict[str, Any]
    date: str
    confirmed: bool = True


def _iso_date(value: str) -> str:
    digits = re.sub(r"\D", "", value or "")[:8]
    return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}" if len(digits) == 8 else ""


def _records(text: str) -> list[dict[str, str]]:
    return parse_adif(text)


def fetch_lotw(cfg: ServiceConfig, http: Http, *, callsign: str, since: str, confirmed: bool) -> tuple[list[Confirmation], str]:
    """Confirmed QSLs, or (``confirmed=False``) the own QSOs LoTW accepted."""
    params = {"login": cfg.username, "password": cfg.secret, "qso_query": "1",
              "qso_qsl": "yes" if confirmed else "no", "qso_owncall": callsign}
    params["qso_qslsince" if confirmed else "qso_qsorxsince"] = since or "1945-01-01"
    status, raw = http(LOTW_REPORT_URL + "?" + urllib.parse.urlencode(params), secrets=(cfg.secret,))
    text = raw.decode("latin-1")
    if status != 200:
        raise _server_problem("LoTW", status, text, (cfg.secret,))
    if not re.search(r"<eoh>", text, re.I):
        if re.search(r"password|username|login", text, re.I):
            raise OnlineAuthError("LoTW: Benutzername oder Passwort falsch")
        raise OnlineServiceError("LoTW hat keine ADIF-Daten geliefert")
    if not re.search(r"<APP_LoTW_EOF", text, re.I):
        raise OnlineServiceError("LoTW-Antwort ist unvollständig")
    header = re.split(r"<eoh>", text, maxsplit=1, flags=re.I)[0]
    name = "APP_LoTW_LASTQSL" if confirmed else "APP_LoTW_LASTQSORX"
    match = re.search(rf"<{name}:(\d+)>", header, re.I)
    watermark = header[match.end():match.end() + int(match.group(1))].strip() if match else ""
    out = []
    for f in _records(text):
        if not f.get("CALL"):
            continue
        out.append(Confirmation(adif_fields_to_qso(f), _iso_date(f.get("QSLRDATE", "")),
                                confirmed and (f.get("QSL_RCVD") or "").strip().upper() == "Y"))
    return out, watermark


def _eqsl_get(url: str, params: dict[str, str], cfg: ServiceConfig, http: Http) -> str:
    # Form POST instead of a query keeps the password out of proxy/server logs.
    data = urllib.parse.urlencode(params).encode("utf-8")
    status, raw = http(url, data=data, content_type="application/x-www-form-urlencoded", secrets=(cfg.secret,))
    text = _text(raw)
    if status != 200:
        raise _server_problem("eQSL.cc", status, text, (cfg.secret,))
    return text


def _eqsl_file_url(base: str, link: str) -> str:
    url = urllib.parse.urljoin(base, html.unescape(link.strip()))
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not (host == "eqsl.cc" or host.endswith(".eqsl.cc")):
        raise OnlineServiceError("eQSL.cc verweist auf eine fremde Adresse")
    return urllib.parse.urlunsplit(("https", parts.netloc, urllib.parse.quote(parts.path, safe="/%"), parts.query, ""))


def fetch_eqsl(cfg: ServiceConfig, http: Http, *, since: str) -> list[Confirmation]:
    params = {"UserName": cfg.username, "Password": cfg.secret, "HamOnly": "1"}
    if cfg.extra:
        params["QTHNickname"] = cfg.extra
    if since:
        params["RcvdSince"] = re.sub(r"\D", "", since)[:12]
    text = _eqsl_get(EQSL_INBOX_URL, params, cfg, http)
    if re.search(r"no such username|no match on|invalid (?:user|password)", text, re.I):
        raise OnlineAuthError("eQSL.cc: Benutzername oder Passwort falsch")
    if "you have no log entries" in text.lower():
        return []
    link = re.search(r"href\s*=\s*[\"']?([^\"'>\s]+\.adi)\b", text, re.I)
    if not link:
        raise OnlineServiceError("eQSL.cc hat keine ADIF-Datei bereitgestellt: " + _plain(text, 120, (cfg.secret,)))
    status, raw = http(_eqsl_file_url(EQSL_INBOX_URL, link.group(1)))
    adif = raw.decode("latin-1")  # ADIF lengths may count bytes
    if status != 200 or not re.search(r"<eoh>", adif, re.I) or not re.search(r"<eo[hr]>\s*$", adif, re.I):
        raise OnlineServiceError("eQSL.cc hat eine unvollständige ADIF-Datei geliefert")
    return [
        Confirmation(adif_fields_to_qso(f), _iso_date(f.get("EQSL_QSLRDATE", "")))
        for f in _records(adif) if f.get("CALL") and (f.get("APP_EQSL_SWL") or "").upper() != "Y"
    ]


def fetch_qrz(cfg: ServiceConfig, http: Http, *, since: str) -> list[Confirmation]:
    out: list[Confirmation] = []
    after = 0
    for _page in range(4000):
        option = f"MAX:{QRZ_PAGE},AFTERLOGID:{after},STATUS:CONFIRMED"
        if since:
            option += f",MODSINCE:{since[:10]}"
        reply = _qrz_call(cfg, {"ACTION": "FETCH", "OPTION": option}, http)
        if reply.get("RESULT") != "OK":
            # Verified: an empty result is exactly "RESULT=FAIL&COUNT=0".
            if reply.get("COUNT") == "0" and not reply.get("REASON"):
                return out
            raise OnlineServiceError(f"QRZ.com: {reply.get('REASON') or 'Abruf fehlgeschlagen'}")
        records = _records(reply.get("ADIF", ""))
        highest = after
        for f in records:
            try:
                highest = max(highest, int(f.get("APP_QRZLOG_LOGID") or 0) + 1)
            except ValueError:
                continue
            if (f.get("APP_QRZLOG_STATUS") or "").strip().upper() == "C":
                out.append(Confirmation(adif_fields_to_qso(f), _iso_date(f.get("APP_QRZLOG_QSLDATE", ""))))
        if len(records) < QRZ_PAGE or highest <= after:
            return out
        after = highest
    raise OnlineServiceError("QRZ.com liefert unerwartet viele Seiten")


_PHONE = frozenset({"SSB", "USB", "LSB", "AM", "FM", "PHONE", "DIGITALVOICE", "DV", "DSTAR", "DMR", "C4FM", "FREEDV"})


def _mode_group(mode: str) -> str:
    mode = mode.strip().upper()
    if mode in _PHONE:
        return "PHONE"
    return "CW" if mode in ("CW", "PCW") else "DATA"


# Generic spellings a service may use instead of the exact digital mode.
_GENERIC_DATA = frozenset({"DATA", "DIGI", "DIGITAL", "MFSK"})


def _mode_rank(local: str, remote: str) -> int | None:
    """0 = same mode, 1 = compatible spelling, None = different mode."""
    local, remote = local.strip().upper(), remote.strip().upper()
    if not local or not remote:
        return None
    if local == remote:
        return 0
    if _mode_group(local) != _mode_group(remote):
        return None
    if _mode_group(local) != "DATA" or {local, remote} & _GENERIC_DATA:
        return 1
    return 1 if local.startswith(remote) or remote.startswith(local) else None  # PSK/PSK31, JT65/JT65A


def _qso_band(q: dict[str, Any]) -> str:
    band = str(q.get("band") or "").strip().lower()
    if band and band != "sat":
        return band
    try:
        return str(band_from_mhz(float(str(q.get("freq") or "").replace(",", "."))) or "").lower()
    except ValueError:
        return ""


def _moment(q: dict[str, Any]) -> datetime | None:
    digits = re.sub(r"\D", "", str(q.get("qso_date") or ""))[:8] + (re.sub(r"\D", "", str(q.get("time_on") or "")) + "000000")[:6]
    try:
        return datetime.strptime(digits, "%Y%m%d%H%M%S")
    except ValueError:
        return None


def match_confirmations(confirmations: Iterable[Confirmation], qsos: Iterable[dict[str, Any]], *,
                        callsign: str, tolerance_minutes: int) -> tuple[dict[str, str], int]:
    """``({local_id: date}, unmatched)``; every QSO is used once, best pair first."""
    index: dict[tuple[str, str], list[tuple[datetime, dict[str, Any]]]] = {}
    for q in qsos:
        station = str(q.get("station_call") or "").strip().upper()
        moment = _moment(q)
        if moment is None or (station and callsign and station != callsign):
            continue
        index.setdefault((str(q.get("call") or "").strip().upper(), _qso_band(q)), []).append((moment, q))
    limit = timedelta(minutes=tolerance_minutes)
    pairs: list[tuple[int, timedelta, str, int]] = []
    dates: list[str] = []
    for number, conf in enumerate(confirmations):
        c = conf.qso
        dates.append(conf.date)
        station = str(c.get("station_call") or "").strip().upper()
        moment = _moment(c)
        if moment is None or (station and callsign and station != callsign):
            continue
        key = (str(c.get("call") or "").strip().upper(), _qso_band(c))
        for local_moment, q in index.get(key, ()):
            distance = abs(local_moment - moment)
            rank = _mode_rank(str(q.get("mode") or ""), str(c.get("mode") or ""))
            if distance <= limit and rank is not None:
                pairs.append((rank, distance, str(q.get("local_id")), number))
    matched: dict[str, str] = {}
    settled: set[int] = set()
    for _rank, distance, local_id, number in sorted(pairs):
        if number in settled:
            continue
        if local_id not in matched:
            matched[local_id] = dates[number]
            settled.add(number)
        elif distance <= timedelta(minutes=2):
            settled.add(number)  # the same QSO confirmed twice, not its neighbour
    return matched, len(dates) - len(settled)


# ----------------------------------------------------------------- eQSL card

_card_lock = threading.Lock()
_card_last = 0.0


def card_stem(local_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", local_id)[:80]


def card_wait_seconds(clock: Callable[[], float] = time.monotonic) -> float:
    """Seconds until eQSL.cc may be asked for the next card."""
    return max(0.0, _card_last + EQSL_CARD_MIN_INTERVAL - clock()) if _card_last else 0.0


def card_path(folder: Path, local_id: str) -> Path | None:
    stem = card_stem(local_id)
    return next((p for ext in (".jpg", ".png", ".gif") if (p := folder / (stem + ext)).is_file()), None)


def fetch_eqsl_card(cfg: ServiceConfig, qso: dict[str, Any], folder: Path, http: Http,
                    sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic) -> Path:
    """Return the received eQSL card, from the local cache whenever possible."""
    global _card_last
    local_id = str(qso.get("local_id") or "")
    cached = card_path(folder, local_id)
    if cached:
        return cached
    if not (cfg.username and cfg.secret):
        raise OnlineAuthError("eQSL.cc-Zugangsdaten fehlen (Schnittstellen → Online-Logbücher)")
    moment = _moment(qso)
    if moment is None:
        raise OnlineServiceError("Datum oder Uhrzeit des QSOs ist ungültig")
    fields = upload_fields(qso, EQSL, "")
    params = {
        "Username": cfg.username, "Password": cfg.secret, "CallsignFrom": str(qso.get("call") or "").upper(),
        "QSOYear": f"{moment:%Y}", "QSOMonth": f"{moment:%m}", "QSODay": f"{moment:%d}",
        "QSOHour": f"{moment:%H}", "QSOMinute": f"{moment:%M}", "QSOBand": fields.get("BAND", ""),
        # eQSL compares the mode the sender used: FT8/FT4 rather than MFSK.
        "QSOMode": "SSB" if _mode_group(str(qso.get("mode") or "")) == "PHONE" and str(qso.get("mode")).upper() in ("USB", "LSB")
        else str(qso.get("mode") or "").upper(),
    }
    with _card_lock:  # one request at a time, slower than 6 per minute
        wait = _card_last + EQSL_CARD_MIN_INTERVAL - clock()
        if _card_last and wait > 0:
            sleep(wait)
        try:
            text = _eqsl_get(EQSL_CARD_URL, params, cfg, http)
        finally:
            _card_last = clock()
    # The page explains itself in comments that contain a sample "<IMG SRC=".
    busy = "throttling" in text.lower()
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    error = re.search(r"Error:\s*([^<\r\n]+)", text, re.I)
    if error:
        message = _plain(error.group(1), 200, (cfg.secret,))
        if re.search(r"No match on Username|Missing Password", message, re.I):
            raise OnlineAuthError(f"eQSL.cc: {message}")
        if "cannot find" in message.lower():
            raise OnlineServiceError("Für dieses QSO liegt bei eQSL.cc keine Karte vor.")
        raise OnlineServiceError(f"eQSL.cc: {message}")
    link = re.search(r"<img\s+src\s*=\s*(?:\"([^\">]+)\"|'([^'>]+)'|([^\"'>\s]+))", text, re.I)
    if not link:
        raise OnlineServiceError("eQSL.cc ist gerade überlastet, bitte später erneut versuchen" if busy
                                 else "eQSL.cc hat keine Karte geliefert")
    source = next(value for value in link.groups() if value)
    status, raw = http(_eqsl_file_url(EQSL_CARD_URL, source), limit=MAX_CARD_BYTES)
    ext = {b"\xff\xd8": ".jpg", b"\x89P": ".png", b"GI": ".gif"}.get(raw[:2])
    if status != 200 or ext is None:
        raise OnlineServiceError("eQSL.cc hat kein gültiges Bild geliefert")
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / (card_stem(local_id) + ext)
    temporary = target.with_suffix(".part")
    temporary.write_bytes(raw)
    os.replace(temporary, target)
    return target


# ---------------------------------------------------------------------- engine

@dataclass(slots=True)
class ServiceResult:
    service: str
    uploaded: int = 0
    rejected: int = 0
    unsure: int = 0
    waiting: int = 0
    via_wavelog: int = 0
    other_call: int = 0
    confirmed_new: int = 0
    confirmed_total: int = 0
    unmatched: int = 0
    blocked: str = ""
    error: str = ""
    auth_error: bool = False
    paused: bool = False
    verified: int = 0
    first_reason: str = ""


_qrzcq_last_post = 0.0


class OnlineServiceEngine:
    """Runs uploads and confirmation downloads of one profile (worker thread)."""

    def __init__(self, store, db, *, http: Http | None = None, run: Callable[..., Any] | None = None,
                 cancel: threading.Event | None = None, progress: Callable[[str], None] | None = None,
                 manual: bool = True):
        self.store, self.db = store, db
        self.http = http or Http()
        self.manual = manual
        self.cancel = cancel or threading.Event()
        self.run = run or cancellable_run(self.cancel)
        self.progress = progress or (lambda _text: None)
        self.states = ServiceStateStore(db)
        self.callsign = profile_callsign(db)

    def _check(self) -> None:
        if self.cancel.is_set():
            raise Cancelled("Abgebrochen")

    def selection(self, service: str, qsos: list[dict[str, Any]] | None = None) -> Selection:
        cfg = load_config(self.db, service)
        meta = {str(m.get("local_id") or ""): m for m in self.db.list_meta()}
        return select_uploads(
            self.store.scan() if qsos is None else qsos, service=service, callsign=self.callsign, since=cfg.since,
            states=self.states.rows(service), meta_by_id=meta, wavelog_active=wavelog_configured(self.db))

    def _guarded(self, service: str, direction: str, cfg: ServiceConfig, result: ServiceResult,
                 work: Callable[[], None]) -> ServiceResult:
        """Run one direction; one failing service never affects the others."""
        # Club Log blocks clients that go on after "access denied", so its
        # pause also holds for manual runs until the access data change.
        if service_paused(self.db, service, direction) and (service == CLUBLOG or not self.manual):
            result.paused = True
            if self.manual:
                result.error = "pausiert, bitte Zugangsdaten prüfen und neu speichern"
            return result
        try:
            wait_until = float(self.db.get_setting(f"online_{service}_wait_until", "0") or 0)
        except ValueError:
            wait_until = 0.0
        if 0 < wait_until - time.time() <= 86400:
            result.paused = True
            if self.manual:
                result.error = f"Anfragelimit erreicht, weiter ab {datetime.fromtimestamp(wait_until):%d.%m. %H:%M}"
            return result
        try:
            work()
            if self.manual:
                self.db.set_setting(f"online_{service}_paused_{direction}", "0")
        except Cancelled:
            result.error = "Abgebrochen"
        except OnlineAuthError as exc:
            result.error, result.auth_error = str(exc), True
            self.db.set_setting(f"online_{service}_paused_{direction}", "1")
        except RateLimitedError as exc:
            result.error = str(exc)
            self.db.set_setting(f"online_{service}_wait_until", f"{time.time() + exc.seconds:.0f}")
        except OnlineServiceError as exc:
            result.error = str(exc)
        except Exception as exc:
            result.error = f"Unerwarteter Fehler ({type(exc).__name__})"
        result.error = _scrub(result.error, (cfg.secret,))
        return result

    def upload(self, service: str) -> ServiceResult:
        result = ServiceResult(service)
        cfg = load_config(self.db, service)
        return self._guarded(service, "up", cfg, result, lambda: self._upload(service, cfg, result))

    def _upload(self, service: str, cfg: ServiceConfig, result: ServiceResult) -> None:
        if service in WAVELOG_SERVICES and wavelog_configured(self.db):
            result.blocked = "wavelog"
            return
        if not self.callsign:
            raise ConfigError("Im Profil ist kein Stationsrufzeichen eingetragen")
        if callsign_changed(self.db, service):
            raise ConfigError("Das Stationsrufzeichen wurde geändert, bitte die Online-Logbücher prüfen und neu speichern")
        selection = self.selection(service)
        result.blocked = selection.blocked
        result.via_wavelog, result.other_call = selection.via_wavelog, selection.other_call
        if selection.blocked or not selection.qsos:
            return
        if cfg.missing():
            raise ConfigError(cfg.missing())
        hashes = {str(q["local_id"]): qso_hash(q) for q in selection.qsos}
        items = []
        invalid: dict[str, str] = {}
        for q in selection.qsos:
            item = Item(str(q["local_id"]), upload_fields(q, service, self.callsign))
            reason = invalid_reason(item.fields)
            if reason:
                invalid[item.local_id] = reason
            else:
                items.append(item)
        self._store(result, service, Outcome(rejected=invalid), hashes)
        had_meta = {i.local_id for i in items if self.db.get_meta(i.local_id)}
        size = {EQSL: EQSL_BATCH, LOTW: LOTW_BATCH, CLUBLOG: CLUBLOG_BATCH, QRZ: 1, QRZCQ: QRZCQ_BATCH}[service]
        repeat_safe = service in REPEAT_SAFE
        for start in range(0, len(items), size):
            result.waiting = len(items) - start
            self._check()
            # The profile may have changed since the selection was made.
            if not repeat_safe or not wavelog_configured(self.db):
                batch = [i for i in items[start:start + size] if self._still_wanted(service, i.local_id, had_meta)]
            else:
                result.blocked = "wavelog"
                return
            if not batch:
                continue
            if service == QRZCQ and not self._qrzcq_slot():
                return  # at most one request per minute; rest next run
            self.progress(f"{SERVICE_LABELS[service]}: {start} von {len(items)} QSOs übertragen")
            if service == CLUBLOG and start:
                self._clublog_wait()
            ids = [i.local_id for i in batch]
            if not repeat_safe:
                # Written first: whatever happens from here on, these QSOs
                # are never sent a second time without the user's decision.
                self.states.set_upload(service, ids, UNSURE, hashes=hashes, error="Übertragung ohne klare Antwort")
            try:
                outcome = self._send(service, cfg, batch)
            except OutcomeUnknownError as exc:
                if not repeat_safe:
                    self._store(result, service, Outcome(unsure={lid: str(exc) for lid in ids}), hashes)
                raise
            except OnlineServiceError:
                if not repeat_safe:  # a clear "no": nothing was accepted
                    self.states.set_upload(service, ids, "")
                raise
            self._store(result, service, outcome, hashes)
        result.waiting = 0

    def _still_wanted(self, service: str, local_id: str, had_meta: set[str]) -> bool:
        meta = self.db.get_meta(local_id)
        if meta is None:
            return local_id not in had_meta  # deleted meanwhile
        return meta.get("status") != "pending_delete" and not (
            service in WAVELOG_SERVICES and meta.get("wavelog_id") is not None)

    def _clublog_wait(self) -> None:
        self.cancel.wait(CLUBLOG_PAUSE)
        self._check()

    def _qrzcq_slot(self) -> bool:
        try:
            last = float(self.db.get_setting("online_qrzcq_last_post", "0") or 0)
        except ValueError:
            last = 0.0
        global _qrzcq_last_post
        now = time.time()
        # Per computer, not per profile: only one logger runs at a time.
        if min(abs(now - last), abs(now - _qrzcq_last_post)) < QRZCQ_MIN_INTERVAL:
            return False
        _qrzcq_last_post = now
        self.db.set_setting("online_qrzcq_last_post", f"{now:.0f}")
        return True

    def _send(self, service: str, cfg: ServiceConfig, batch: list[Item]) -> Outcome:
        if service == LOTW:
            return upload_lotw(cfg, batch, self.run)
        if service == EQSL:
            return upload_eqsl(cfg, batch, self.http, self._check)
        if service == CLUBLOG:
            return upload_clublog(cfg, batch, self.http, self.callsign)
        if service == QRZ:
            return upload_qrz(cfg, batch, self.http)
        return upload_qrzcq(cfg, batch, self.http, self.callsign)

    def _store(self, result: ServiceResult, service: str, outcome: Outcome, hashes: dict[str, str]) -> None:
        if outcome.sent:
            self.states.set_upload(service, outcome.sent, SENT, hashes=hashes)
        for state, reasons in ((REJECTED, outcome.rejected), (UNSURE, outcome.unsure)):
            grouped: dict[str, list[str]] = {}
            for lid, reason in reasons.items():
                grouped.setdefault(reason, []).append(lid)
            for reason, ids in grouped.items():
                self.states.set_upload(service, ids, state, hashes=hashes, error=reason)
                result.first_reason = result.first_reason or reason
        result.uploaded += len(outcome.sent)
        result.rejected += len(outcome.rejected)
        result.unsure += len(outcome.unsure)

    def download(self, service: str) -> ServiceResult:
        result = ServiceResult(service)
        if service not in DOWNLOAD_SERVICES:
            return result
        cfg = load_config(self.db, service)
        return self._guarded(service, "down", cfg, result, lambda: self._download(service, cfg, result))

    def _download(self, service: str, cfg: ServiceConfig, result: ServiceResult) -> None:
        if not (cfg.secret and (cfg.username or service in (QRZ, CLUBLOG))):
            raise ConfigError("Zugangsdaten für den Abruf fehlen")
        self._check()
        self.progress(f"{SERVICE_LABELS[service]}: Bestätigungen werden abgeholt")
        # Watermarks belong to callsign + account, not just to the service.
        scope = f"online_{service}_since_mark:{self.callsign}:{cfg.username.upper()}:{cfg.extra if service == EQSL else ''}"
        # A QSO may reach the logbook after its confirmation did, so the
        # complete list is matched again from time to time.
        full = self.db.get_setting(scope + ":full", "")[:10]
        full_due = full < f"{datetime.now(timezone.utc) - timedelta(days=CLUBLOG_FULL_DOWNLOAD_DAYS if service == CLUBLOG else FULL_DOWNLOAD_DAYS):%Y-%m-%d}"
        mark = "" if full_due else self.db.get_setting(scope, "")
        started = datetime.now(timezone.utc)
        qsos = self.store.scan()
        if service == LOTW:
            confirmations, new_mark = fetch_lotw(cfg, self.http, callsign=self.callsign, since=mark, confirmed=True)
            tolerance = 5  # LoTW returns the times of the own QSO
        elif service == CLUBLOG:
            confirmations = fetch_clublog(cfg, self.http, callsign=self.callsign, since=mark, wait=self._clublog_wait)
            # Club Log compares both logs within fifteen minutes.
            new_mark, tolerance = f"{started - timedelta(days=1):%Y-%m-%d}", 20
        else:
            fetch = fetch_eqsl if service == EQSL else fetch_qrz
            confirmations = fetch(cfg, self.http, since=mark)
            # One day of overlap; repeated confirmations are harmless.
            new_mark, tolerance = f"{started - timedelta(days=1):%Y-%m-%d}", 30
        confirmations = [c for c in confirmations if c.confirmed]
        matched, result.unmatched = match_confirmations(
            confirmations, qsos, callsign=self.callsign, tolerance_minutes=tolerance)
        result.confirmed_total = len(confirmations)
        result.confirmed_new = self.states.set_confirmed(service, matched)
        if service == LOTW:
            result.verified = self._verify_lotw(cfg, qsos)
        if new_mark:
            self.db.set_setting(scope, new_mark)
        if full_due:
            self.db.set_setting(scope + ":full", f"{started:%Y-%m-%d}")
    def _verify_lotw(self, cfg: ServiceConfig, qsos: list[dict[str, Any]]) -> int:
        """Clear ``unsure`` uploads that LoTW lists as accepted."""
        open_ids = {lid for lid, row in self.states.rows(LOTW).items() if row["upload"] == UNSURE}
        candidates = [q for q in qsos if str(q.get("local_id")) in open_ids]
        if not candidates:
            return 0
        self._check()
        accepted, _mark = fetch_lotw(cfg, self.http, callsign=self.callsign, since="", confirmed=False)
        matched, _rest = match_confirmations(accepted, candidates, callsign=self.callsign, tolerance_minutes=2)
        if matched:
            hashes = {str(q["local_id"]): qso_hash(q) for q in candidates}
            self.states.set_upload(LOTW, matched, SENT, hashes=hashes)
        return len(matched)


def today_utc() -> str:
    return f"{datetime.now(timezone.utc):%Y-%m-%d}"
