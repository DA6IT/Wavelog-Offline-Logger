"""Direct connection to online logbooks (v1.0.0), Tk-free.

Uploads QSOs to LoTW (via TQSL), eQSL.cc, Club Log, QRZ.com and QRZCQ and
fetches confirmations from LoTW, eQSL.cc and QRZ.com.  This is deliberately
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

from clublog_key import CLUBLOG_API_KEY
from logger_core import (
    USER_AGENT, VERSION, adif_field, adif_fields_to_qso, band_from_mhz, parse_adif, qso_hash,
    qso_to_adif_fields, secure_urlopen, service_statuses_from_adif, utc_now_iso,
)

LOTW, EQSL, CLUBLOG, QRZ, QRZCQ = "lotw", "eqsl", "clublog", "qrz", "qrzcq"
SERVICES = (LOTW, EQSL, CLUBLOG, QRZ, QRZCQ)
SERVICE_LABELS = {LOTW: "LoTW", EQSL: "eQSL.cc", CLUBLOG: "Club Log", QRZ: "QRZ.com", QRZCQ: "QRZCQ"}
# Services Wavelog uploads to itself; the logger must stay out of the way.
WAVELOG_SERVICES = frozenset({LOTW, EQSL, CLUBLOG, QRZ})
DOWNLOAD_SERVICES = (LOTW, EQSL, QRZ)
# These services recognise a repeated QSO as a duplicate (documented).
REPEAT_SAFE = frozenset({LOTW, EQSL, CLUBLOG, QRZ})

SENT, REJECTED, UNSURE = "sent", "rejected", "unsure"

LOTW_REPORT_URL = "https://lotw.arrl.org/lotwuser/lotwreport.adi"
EQSL_UPLOAD_URL = "https://www.eqsl.cc/qslcard/ImportADIF.cfm"
EQSL_INBOX_URL = "https://www.eqsl.cc/qslcard/DownloadInBox.cfm"
EQSL_CARD_URL = "https://www.eqsl.cc/qslcard/GeteQSL.cfm"
CLUBLOG_BATCH_URL = "https://clublog.org/putlogs.php"
CLUBLOG_REALTIME_URL = "https://clublog.org/realtime.php"
QRZ_API_URL = "https://logbook.qrz.com/api"
QRZCQ_UPLOAD_URL = "https://ssl.qrzcq.com/api/logupload"

MAX_RESPONSE_BYTES = 64 * 1024 * 1024
MAX_CARD_BYTES = 12 * 1024 * 1024
EQSL_BATCH = 100
LOTW_BATCH = 5000
CLUBLOG_BATCH = 5000
CLUBLOG_REALTIME_MAX = 3
QRZCQ_BATCH = 1000
QRZCQ_MIN_INTERVAL = 60
EQSL_CARD_MIN_INTERVAL = 11  # eQSL: "slower than 6 per minute"
QRZ_PAGE = 250
FULL_DOWNLOAD_DAYS = 14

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

    def reset_problems(self, service: str) -> int:
        """Let rejected/unsure QSOs be uploaded again (explicit user action)."""
        with self.db.lock:
            cursor = self.db.conn.execute(
                "UPDATE online_service_state SET upload='',error='' WHERE service=? AND upload IN (?,?)",
                (service, REJECTED, UNSURE))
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
    secret: str = ""         # password or logbook/API key
    extra: str = ""          # eQSL QTH nickname, TQSL station location
    api_key: str = ""        # Club Log application key
    tqsl_path: str = ""

    def missing(self) -> str:
        need_user = self.service in (EQSL, CLUBLOG)
        if self.service == LOTW:
            return "" if self.extra else "TQSL-Stationsstandort fehlt"
        if need_user and not self.username:
            return "E-Mail-Adresse fehlt" if self.service == CLUBLOG else "Benutzername fehlt"
        if not self.secret:
            return "API-Schlüssel fehlt" if self.service in (QRZ, QRZCQ) else "Passwort fehlt"
        if self.service == CLUBLOG and not self.api_key:
            return "Club-Log-API-Schlüssel der App fehlt"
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
        cfg.username, cfg.secret = get("online_clublog_email", ""), secret("online_clublog_password")
        cfg.api_key = CLUBLOG_API_KEY or secret("online_clublog_api_key")
    else:
        cfg.secret = secret(f"online_{service}_key")
    return cfg


def save_config(db, cfg: ServiceConfig) -> None:
    if cfg.since:
        datetime.strptime(cfg.since, "%Y-%m-%d")
    s = cfg.service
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
        db.set_setting("online_clublog_email", cfg.username)
        db.set_secret("online_clublog_password", cfg.secret)
        if not CLUBLOG_API_KEY:
            db.set_secret("online_clublog_api_key", cfg.api_key)
    else:
        db.set_secret(f"online_{s}_key", cfg.secret)


def wavelog_configured(db) -> bool:
    return bool(db.get_setting("wavelog_url", "").strip() and db.get_token().strip())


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


def _plain(text: str, limit: int = 200) -> str:
    text = re.sub(r"<!--.*?-->|<[^>]+>", " ", text, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()[:limit]


class Http:
    """Small HTTPS client; errors never contain URLs or credentials."""

    def __init__(self, opener: Callable[..., Any] = secure_urlopen, timeout: int = 60):
        self.opener = opener
        self.timeout = timeout

    def __call__(self, url: str, *, data: bytes | None = None, content_type: str = "",
                 secrets: Iterable[str] = (), limit: int = MAX_RESPONSE_BYTES) -> tuple[int, bytes]:
        headers = {"User-Agent": USER_AGENT}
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
            return int(exc.code), body
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            message = _scrub(f"{host} nicht erreichbar: {reason}", secrets)
            # DNS/refused/TLS errors happen before the request was sent.
            sent = isinstance(reason, TimeoutError) or "timed out" in str(reason).lower()
            raise (OutcomeUnknownError if data is not None and sent else OnlineServiceError)(message) from None
        except (OSError, ValueError) as exc:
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
    return (head + "".join(_record(r) for r in records)).encode("ascii", "ignore")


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


def _server_problem(label: str, status: int, text: str) -> OnlineServiceError:
    return OnlineServiceError(f"{label} antwortet mit HTTP {status}: {_plain(text, 120)}")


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
        raise _server_problem("eQSL.cc", status, text)
    return text


_EQSL_RESULT = re.compile(r"Result:\s*(\d+)\s+out of\s+(\d+)\s+records added", re.I)


def upload_eqsl(cfg: ServiceConfig, items: list[Item], http: Http) -> Outcome:
    text = _eqsl_post(cfg, items, http)
    error = re.search(r"Error:\s*([^<\r\n]+)", text, re.I)
    result = _EQSL_RESULT.search(text)
    if error:
        message = error.group(1).strip()
        if re.search(r"No match on eQSL_User|Missing eQSL|Multiple accounts", message, re.I):
            raise OnlineAuthError(f"eQSL.cc: {message}")
        raise OnlineServiceError(f"eQSL.cc: {message}")
    if not result:
        raise OnlineServiceError("eQSL.cc hat kein auswertbares Ergebnis geliefert")
    added, total = int(result.group(1)), int(result.group(2))
    warnings = [_plain(w) for w in re.findall(r"Warning:\s*([^<\r\n]+)", text, re.I)]
    duplicates = [w for w in warnings if "duplicate" in w.lower()]
    if total == len(items) and added + len(duplicates) >= total:
        return Outcome(sent=[i.local_id for i in items])
    if len(items) == 1:
        return Outcome(rejected={items[0].local_id: warnings[0] if warnings else "Von eQSL.cc nicht angenommen"})
    # Warnings do not name the QSO reliably: ask once per QSO.  Records that
    # were accepted above simply come back as duplicates.
    outcome = Outcome()
    for item in items:
        single = upload_eqsl(cfg, [item], http)
        outcome.sent += single.sent
        outcome.rejected.update(single.rejected)
    return outcome


def upload_clublog(cfg: ServiceConfig, items: list[Item], http: Http, callsign: str) -> Outcome:
    base = {"email": cfg.username, "password": cfg.secret, "callsign": callsign, "api": cfg.api_key}
    secrets = (cfg.secret, cfg.api_key)
    outcome = Outcome()

    def check(status: int, text: str) -> None:
        if status == 403:
            # Club Log firewalls clients that keep sending after a 403.
            raise OnlineAuthError(f"Club Log lehnt den Zugang ab: {_plain(_scrub(text, secrets), 160)}")
        if status != 200:
            raise _server_problem("Club Log", status, _scrub(text, secrets))

    if len(items) <= CLUBLOG_REALTIME_MAX:
        for item in items:
            data = urllib.parse.urlencode({**base, "adif": _record(item.fields).strip()}).encode("ascii")
            status, raw = http(CLUBLOG_REALTIME_URL, data=data,
                               content_type="application/x-www-form-urlencoded", secrets=secrets)
            text = _text(raw)
            if status == 400:
                outcome.rejected[item.local_id] = _plain(_scrub(text, secrets)) or "Von Club Log abgelehnt"
                continue
            check(status, text)
            outcome.sent.append(item.local_id)
        return outcome
    # No "clear": the upload is merged into the existing Club Log logbook.
    body, content_type = _multipart(base, "file", "upload.adi", _document(i.fields for i in items))
    status, raw = http(CLUBLOG_BATCH_URL, data=body, content_type=content_type, secrets=secrets)
    check(status, _text(raw))
    outcome.sent = [i.local_id for i in items]
    return outcome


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
    text = _text(raw)
    if status != 200:
        raise _server_problem("QRZ.com", status, _scrub(text, (cfg.secret,)))
    reply = _qrz_reply(text)
    reason = reply.get("REASON", "")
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
        elif reply.get("RESULT") == "FAIL":
            outcome.rejected[item.local_id] = reason or "Von QRZ.com abgelehnt"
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
    if status != 200:
        raise _server_problem("QRZCQ", status, _scrub(text, (cfg.secret,)))
    try:
        reply = json.loads(text)
        result, message = str(reply.get("status") or ""), str(reply.get("message") or "")
    except (ValueError, AttributeError):
        raise OutcomeUnknownError("QRZCQ hat kein auswertbares Ergebnis geliefert") from None
    if result.upper() == "OK":
        return Outcome(sent=[i.local_id for i in items])
    message = _plain(_scrub(message, (cfg.secret,))) or result or "unbekannter Fehler"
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
    10: "ungültiger TQSL-Aufruf", 11: "keine Verbindung zu LoTW",
}


def upload_lotw(cfg: ServiceConfig, items: list[Item], run: Callable[..., Any] = subprocess.run) -> Outcome:
    """Sign and upload with TQSL.  TQSL skips duplicates on its own."""
    tqsl = find_tqsl(cfg.tqsl_path)
    if not tqsl:
        raise OnlineAuthError("TQSL wurde nicht gefunden. Bitte TQSL installieren oder den Pfad eintragen.")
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
        # Skipped QSOs are duplicates or outside the certificate dates.  TQSL
        # translates its output, so only a clear English text counts as sent;
        # everything else is settled by the next LoTW download.
        text = " ".join(lines).lower()
        if "duplicate" in text and "range" not in text and "invalid" not in text:
            return Outcome(sent=ids)
        note = "TQSL hat QSOs übersprungen (Dublette oder außerhalb des Zertifikatszeitraums); der nächste Abruf klärt es"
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
    text = _text(raw)
    if status != 200:
        raise _server_problem("LoTW", status, _scrub(text, (cfg.secret,)))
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
        raise _server_problem("eQSL.cc", status, _scrub(text, (cfg.secret,)))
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
        raise OnlineServiceError("eQSL.cc hat keine ADIF-Datei bereitgestellt: " + _plain(_scrub(text, (cfg.secret,)), 120))
    status, raw = http(_eqsl_file_url(EQSL_INBOX_URL, link.group(1)))
    adif = _text(raw)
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
            # An empty result is reported as FAIL without a reason or COUNT=0.
            if reply.get("COUNT", "0") in ("", "0") and not re.search(r"error|param", reply.get("REASON", ""), re.I):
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


def _moment(q: dict[str, Any]) -> datetime | None:
    digits = re.sub(r"\D", "", str(q.get("qso_date") or ""))[:8] + (re.sub(r"\D", "", str(q.get("time_on") or "")) + "000000")[:6]
    try:
        return datetime.strptime(digits, "%Y%m%d%H%M%S")
    except ValueError:
        return None


def match_confirmations(confirmations: Iterable[Confirmation], qsos: Iterable[dict[str, Any]], *,
                        callsign: str, tolerance_minutes: int) -> tuple[dict[str, str], int]:
    """``({local_id: date}, unmatched)``; nearest QSO wins, equal mode first."""
    index: dict[tuple[str, str], list[tuple[datetime, dict[str, Any]]]] = {}
    for q in qsos:
        station = str(q.get("station_call") or "").strip().upper()
        moment = _moment(q)
        if moment is None or (station and callsign and station != callsign):
            continue
        key = (str(q.get("call") or "").strip().upper(), str(q.get("band") or "").strip().lower())
        index.setdefault(key, []).append((moment, q))
    limit = timedelta(minutes=tolerance_minutes)
    matched: dict[str, str] = {}
    unmatched = 0
    for conf in confirmations:
        c = conf.qso
        moment = _moment(c)
        mode = str(c.get("mode") or "").strip().upper()
        best: tuple[int, timedelta, str] | None = None
        key = (str(c.get("call") or "").strip().upper(), str(c.get("band") or "").strip().lower())
        for local_moment, q in index.get(key, ()) if moment else ():
            distance = abs(local_moment - moment)
            local_mode = str(q.get("mode") or "").strip().upper()
            if distance > limit or _mode_group(local_mode) != _mode_group(mode):
                continue
            rank = (0 if local_mode == mode else 1, distance, str(q.get("local_id")))
            if best is None or rank < best:
                best = rank
        if best is None:
            unmatched += 1
        else:
            matched[best[2]] = conf.date
    return matched, unmatched


# ----------------------------------------------------------------- eQSL card

_card_lock = threading.Lock()
_card_last = 0.0


def card_path(folder: Path, local_id: str) -> Path | None:
    stem = re.sub(r"[^A-Za-z0-9_-]", "_", local_id)[:80]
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
        raise OnlineAuthError("eQSL.cc-Zugangsdaten fehlen (Einstellungen → Online-Logbücher)")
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
        message = error.group(1).strip()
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
    target = folder / (re.sub(r"[^A-Za-z0-9_-]", "_", local_id)[:80] + ext)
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
    first_reason: str = ""


class OnlineServiceEngine:
    """Runs uploads and confirmation downloads of one profile (worker thread)."""

    def __init__(self, store, db, *, http: Http | None = None, run: Callable[..., Any] = subprocess.run,
                 cancel: threading.Event | None = None, progress: Callable[[str], None] | None = None):
        self.store, self.db = store, db
        self.http = http or Http()
        self.run = run
        self.cancel = cancel or threading.Event()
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

    def upload(self, service: str) -> ServiceResult:
        result = ServiceResult(service)
        cfg = load_config(self.db, service)
        try:
            if not self.callsign:
                raise OnlineAuthError("Im Profil ist kein Stationsrufzeichen eingetragen")
            selection = self.selection(service)
            result.blocked = selection.blocked
            result.via_wavelog, result.other_call = selection.via_wavelog, selection.other_call
            if selection.blocked or not selection.qsos:
                return result
            if cfg.missing():
                raise OnlineAuthError(cfg.missing())
            hashes = {str(q["local_id"]): qso_hash(q) for q in selection.qsos}
            items = []
            for q in selection.qsos:
                item = Item(str(q["local_id"]), upload_fields(q, service, self.callsign))
                reason = invalid_reason(item.fields)
                if reason:
                    self._store(result, service, Outcome(rejected={item.local_id: reason}), hashes)
                else:
                    items.append(item)
            size = {EQSL: EQSL_BATCH, LOTW: LOTW_BATCH, CLUBLOG: CLUBLOG_BATCH, QRZ: 1, QRZCQ: QRZCQ_BATCH}[service]
            done = 0
            for start in range(0, len(items), size):
                batch = items[start:start + size]
                result.waiting = len(items) - start
                self._check()
                if service == QRZCQ and not self._qrzcq_slot():
                    return result  # at most one request per minute; rest next run
                self.progress(f"{SERVICE_LABELS[service]}: {done} von {len(items)} QSOs übertragen")
                try:
                    outcome = self._send(service, cfg, batch)
                except OutcomeUnknownError as exc:
                    if service not in REPEAT_SAFE:
                        self._store(result, service, Outcome(unsure={i.local_id: str(exc) for i in batch}), hashes)
                    raise
                self._store(result, service, outcome, hashes)
                done += len(batch)
            result.waiting = 0
        except Cancelled:
            result.error = "Abgebrochen"
        except OnlineAuthError as exc:
            result.error, result.auth_error = str(exc), True
        except OnlineServiceError as exc:
            result.error = str(exc)
        return result

    def _qrzcq_slot(self) -> bool:
        try:
            last = float(self.db.get_setting("online_qrzcq_last_post", "0") or 0)
        except ValueError:
            last = 0.0
        now = time.time()
        if abs(now - last) < QRZCQ_MIN_INTERVAL:
            return False
        self.db.set_setting("online_qrzcq_last_post", f"{now:.0f}")
        return True

    def _send(self, service: str, cfg: ServiceConfig, batch: list[Item]) -> Outcome:
        if service == LOTW:
            return upload_lotw(cfg, batch, self.run)
        if service == EQSL:
            return upload_eqsl(cfg, batch, self.http)
        if service == CLUBLOG:
            return upload_clublog(cfg, batch, self.http, self.callsign)
        if service == QRZ:
            return upload_qrz(cfg, batch, self.http)
        return upload_qrzcq(cfg, batch, self.http, self.callsign)

    def _store(self, result: ServiceResult, service: str, outcome: Outcome, hashes: dict[str, str]) -> None:
        if outcome.sent:
            self.states.set_upload(service, outcome.sent, SENT, hashes=hashes)
        for state, reasons in ((REJECTED, outcome.rejected), (UNSURE, outcome.unsure)):
            for lid, reason in reasons.items():
                self.states.set_upload(service, [lid], state, hashes=hashes, error=reason)
                result.first_reason = result.first_reason or reason
        result.uploaded += len(outcome.sent)
        result.rejected += len(outcome.rejected)
        result.unsure += len(outcome.unsure)

    def download(self, service: str) -> ServiceResult:
        result = ServiceResult(service)
        cfg = load_config(self.db, service)
        try:
            if service not in DOWNLOAD_SERVICES:
                return result
            if not (cfg.secret and (cfg.username or service == QRZ)):
                raise OnlineAuthError("Zugangsdaten für den Abruf fehlen")
            self._check()
            self.progress(f"{SERVICE_LABELS[service]}: Bestätigungen werden abgeholt")
            # Watermarks belong to callsign + account, not just to the service.
            scope = f"online_{service}_since_mark:{self.callsign}:{cfg.username.upper()}:{cfg.extra if service == EQSL else ''}"
            # A QSO may reach the logbook after its confirmation did, so the
            # complete list is matched again from time to time.
            full = self.db.get_setting(scope + ":full", "")[:10]
            full_due = full < f"{datetime.now(timezone.utc) - timedelta(days=FULL_DOWNLOAD_DAYS):%Y-%m-%d}"
            mark = "" if full_due else self.db.get_setting(scope, "")
            started = datetime.now(timezone.utc)
            qsos = self.store.scan()
            if service == LOTW:
                confirmations, new_mark = fetch_lotw(cfg, self.http, callsign=self.callsign, since=mark, confirmed=True)
                tolerance = 30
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
                self._verify_lotw(cfg, qsos)
            if new_mark:
                self.db.set_setting(scope, new_mark)
            if full_due:
                self.db.set_setting(scope + ":full", f"{started:%Y-%m-%d}")
        except Cancelled:
            result.error = "Abgebrochen"
        except OnlineAuthError as exc:
            result.error, result.auth_error = str(exc), True
        except OnlineServiceError as exc:
            result.error = str(exc)
        return result

    def _verify_lotw(self, cfg: ServiceConfig, qsos: list[dict[str, Any]]) -> None:
        """Clear ``unsure`` uploads that LoTW lists as accepted."""
        open_ids = {lid for lid, row in self.states.rows(LOTW).items() if row["upload"] == UNSURE}
        candidates = [q for q in qsos if str(q.get("local_id")) in open_ids]
        if not candidates:
            return
        self._check()
        accepted, _mark = fetch_lotw(cfg, self.http, callsign=self.callsign, since="", confirmed=False)
        matched, _rest = match_confirmations(accepted, candidates, callsign=self.callsign, tolerance_minutes=2)
        if matched:
            hashes = {str(q["local_id"]): qso_hash(q) for q in candidates}
            self.states.set_upload(LOTW, matched, SENT, hashes=hashes)


def today_utc() -> str:
    return f"{datetime.now(timezone.utc):%Y-%m-%d}"
