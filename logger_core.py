from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
import re
import shutil
import sqlite3
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from contextlib import contextmanager
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from qso_duplicates import QsoMatcher
from sync_write_buffer import DEFAULT_BATCH_SIZE as DEFAULT_SYNC_WRITE_BATCH, SyncWriteBuffer

APP_NAME = "DA6IT.de Wavelog Offline Logger"
VERSION = "1.0.0"
ADIF_VERSION = "3.1.8"
USER_AGENT = f"DA6IT.de-Wavelog-Offline-Logger/{VERSION}"
APP_ID_FIELD = "APP_AFUTOOLS_ID"


_tls_context = None
_tls_context_lock = threading.Lock()


def secure_tls_context():
    """Return a verified TLS context backed by the native OS trust store.

    ``truststore`` lets Windows and macOS use their native certificate APIs,
    including safe intermediate-certificate discovery. Linux uses its system
    OpenSSL trust configuration. The fallback remains fully verified and can
    additionally use certifi's Mozilla CA bundle in portable runtimes.
    """
    global _tls_context
    with _tls_context_lock:
        if _tls_context is not None:
            return _tls_context
        try:
            import truststore
            context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        except (ImportError, OSError, RuntimeError):
            context = ssl.create_default_context()
            try:
                import certifi
                context.load_verify_locations(cafile=certifi.where())
            except (ImportError, OSError, ssl.SSLError):
                pass
        context.check_hostname = True
        context.verify_mode = ssl.CERT_REQUIRED
        _tls_context = context
        return context


def _url_origin(parts: urllib.parse.SplitResult) -> tuple[str, str, int]:
    scheme = (parts.scheme or "").lower()
    host = (parts.hostname or "").lower().rstrip(".")
    try:
        port = parts.port
    except ValueError as exc:
        raise ValueError("Ungültiger URL-Port") from exc
    if port is None:
        port = 443 if scheme == "https" else 80
    return scheme, host, port


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Keep redirects on HTTP(S), prevent TLS downgrade and avoid credential leaks."""

    _SENSITIVE_HEADERS = ("Authorization", "Proxy-Authorization", "Cookie", "X-API-Key")

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        old_parts = urllib.parse.urlsplit(req.full_url)
        new_parts = urllib.parse.urlsplit(resolved)
        old_scheme, _old_host, _old_port = _url_origin(old_parts)
        new_scheme, new_host, _new_port = _url_origin(new_parts)

        if new_scheme not in {"http", "https"} or not new_host:
            raise urllib.error.HTTPError(
                resolved, code, "Unsicheres Redirect-Ziel", headers, fp
            )
        if old_scheme == "https" and new_scheme != "https":
            raise urllib.error.HTTPError(
                resolved, code, "HTTPS-Downgrade per Redirect blockiert", headers, fp
            )

        redirected = super().redirect_request(req, fp, code, msg, headers, resolved)
        if redirected is None:
            return None

        if _url_origin(old_parts) != _url_origin(new_parts):
            # urllib stores header names via str.capitalize() ("X-api-key"),
            # remove_header() needs that exact spelling.
            for name in self._SENSITIVE_HEADERS:
                redirected.remove_header(name)
                redirected.remove_header(name.capitalize())
        return redirected


def secure_urlopen(request, *, timeout: int = 15):
    """Open only HTTP(S); HTTPS uses verified TLS and redirects are hardened."""
    url = request.full_url if isinstance(request, urllib.request.Request) else str(request)
    parsed = urllib.parse.urlsplit(url)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower().rstrip(".")
    if scheme not in {"http", "https"} or not host:
        raise ValueError("Nur HTTP- und HTTPS-URLs sind erlaubt")
    _url_origin(parsed)  # validates the explicit port, if present

    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=secure_tls_context()),
        _SafeRedirectHandler(),
    )
    return opener.open(request, timeout=timeout)

BAND_RANGES = [
    (0.1357, 0.1378, "2190m"), (0.472, 0.479, "630m"),
    (1.8, 2.0, "160m"), (3.5, 4.0, "80m"), (5.25, 5.45, "60m"),
    (7.0, 7.3, "40m"), (10.1, 10.15, "30m"), (14.0, 14.35, "20m"),
    (18.068, 18.168, "17m"), (21.0, 21.45, "15m"), (24.89, 24.99, "12m"),
    (28.0, 29.7, "10m"), (50.0, 54.0, "6m"), (70.0, 70.5, "4m"),
    (144.0, 148.0, "2m"), (430.0, 440.0, "70cm"), (1240.0, 1300.0, "23cm"),
]
BANDS = [x[2] for x in BAND_RANGES] + ["SAT"]
MODES = ["SSB", "USB", "LSB", "CW", "FT8", "FT4", "FM", "AM", "RTTY", "PSK31", "JS8", "MFSK", "DIGITALVOICE"]

# Hash schema v2 (v0.11 - v0.22): contest exchange fields are part of the synchronized QSO.
SYNC_FIELDS_V2 = [
    "call", "band", "mode", "freq", "qso_date", "time_on", "rst_sent", "rst_rcvd",
    "gridsquare", "name", "qth", "comment", "notes", "pota_ref", "sota_ref", "wwff_ref", "tx_pwr",
    "operator_call", "contest_id", "stx", "srx", "stx_string", "srx_string",
]

# Additional ADIF fields that Wavelog API v2 returns in its JSON QSO object
# and accepts via PATCH.  Locally they live in ``adif_extra`` (ADIF name ->
# value); Wavelog uses the lower-case ADIF name as JSON key.
WAVELOG_EXTRA_FIELDS = (
    "SAT_NAME", "SAT_MODE", "IOTA", "SIG", "SIG_INFO", "DARC_DOK", "STATE", "CNTY", "QSL_VIA",
)

# Hash schema v3 (v0.23+): propagation mode and the extra Wavelog fields are
# synchronized as well.  Stored v2 baselines are recognised by
# ``qso_hash_matches`` so an upgrade never looks like a local/remote edit.
SYNC_FIELDS = SYNC_FIELDS_V2 + ["prop_mode"] + [f"x:{name}" for name in WAVELOG_EXTRA_FIELDS]

# ADIF space weather fields (adif_extra) sent to Wavelog on create only, with
# their ADIF upper bound.  Deliberately NOT in SYNC_FIELDS / the remote hash.
SPACE_WEATHER_CREATE_FIELDS = (("SFI", 300), ("A_INDEX", 400), ("K_INDEX", 9))

# v0.10 and earlier did not include the contest fields in the sync hash.  Keep
# that exact schema so old metadata can be upgraded without being mistaken for
# a real local+remote edit (which would otherwise create mass conflicts).
LEGACY_SYNC_FIELDS_V010 = [
    "call", "band", "mode", "freq", "qso_date", "time_on", "rst_sent", "rst_rcvd",
    "gridsquare", "name", "qth", "comment", "notes", "pota_ref", "sota_ref", "wwff_ref", "tx_pwr",
    "operator_call",
]


def app_data_dir() -> Path:
    if sys.platform == "win32":
        root = Path(os.environ.get("LOCALAPPDATA", Path.home()))
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        root = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    p = root / "AFU-Tools" / "WavelogOfflineLogger"
    p.mkdir(parents=True, exist_ok=True)
    return p


def default_log_dir() -> Path:
    docs = Path.home() / "Documents"
    if not docs.exists():
        docs = Path.home()
    p = docs / "DA6IT.de Wavelog Logger" / "Logs"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _safe_profile_name(value: str) -> str:
    value = re.sub(r"[^A-Za-z0-9._-]+", "-", (value or "Profil").strip()).strip("-._")
    return value or "Profil"


class ProfileManager:
    """Manage completely isolated logger profiles.

    Every profile owns its own settings/sync SQLite database and a dedicated
    default ADI directory.  Profiles are addressed by UUID so renaming a
    profile can never move/collide with another profile's data.
    """
    def __init__(self, root: Path, *, log_root: Path | None = None):
        self.root = Path(root)
        # Tests and portable callers can keep generated ADI files below an
        # isolated root. Normal application use keeps the established
        # Documents/DA6IT.de Wavelog Logger/Profiles layout.
        self.log_root = Path(log_root) if log_root is not None else None
        self.root.mkdir(parents=True, exist_ok=True)
        self.registry_path = self.root / "profiles.json"
        self.profiles_root = self.root / "profiles"
        self.profiles_root.mkdir(parents=True, exist_ok=True)
        self._registry = self._load_registry()
        if not self._registry.get("profiles"):
            self._bootstrap_first_profile()
        self._normalize_registry()
        self._save_registry()

    def _load_registry(self) -> dict[str, Any]:
        try:
            data = json.loads(self.registry_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("profiles"), list):
                return data
        except Exception:
            pass
        return {"version": 1, "active_id": "", "profiles": []}

    def _save_registry(self):
        tmp = self.registry_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self._registry, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.registry_path)

    def _normalize_registry(self):
        seen_ids, seen_names = set(), set()
        cleaned = []
        for raw in self._registry.get("profiles", []):
            pid = str(raw.get("id") or "").strip()
            name = str(raw.get("name") or "").strip()
            if not pid or not name or pid in seen_ids:
                continue
            base, n = name, 2
            while name.casefold() in seen_names:
                name = f"{base} ({n})"; n += 1
            seen_ids.add(pid); seen_names.add(name.casefold())
            cleaned.append({"id": pid, "name": name, "created_at": raw.get("created_at") or utc_now_iso()})
        self._registry["profiles"] = cleaned
        ids = {x["id"] for x in cleaned}
        if self._registry.get("active_id") not in ids and cleaned:
            self._registry["active_id"] = cleaned[0]["id"]

    def _legacy_profile_name(self, db_path: Path) -> str:
        try:
            con = sqlite3.connect(db_path)
            try:
                rows = dict(con.execute("SELECT key,value FROM settings").fetchall())
            finally:
                con.close()
            return (rows.get("station_call") or rows.get("operator_call") or "Importiertes Profil").strip()
        except Exception:
            return "Importiertes Profil"

    def _bootstrap_first_profile(self):
        legacy = self.root / "metadata_v04.db"
        if legacy.exists():
            name = self._legacy_profile_name(legacy)
            p = self.create(name, make_active=True, _save=False)
            # Copy instead of move: v0.9 remains a rollback path.
            try:
                shutil.copy2(legacy, self.metadata_path(p["id"]))
            except Exception:
                pass
        else:
            self.create("Standard", make_active=True, _save=False)

    def list_profiles(self) -> list[dict[str, str]]:
        return [dict(x) for x in self._registry.get("profiles", [])]

    @property
    def active_id(self) -> str:
        return str(self._registry.get("active_id") or "")

    def active_profile(self) -> dict[str, str]:
        p = self.get(self.active_id)
        if not p:
            raise RuntimeError("Kein aktives Profil vorhanden")
        return p

    def get(self, profile_id: str) -> dict[str, str] | None:
        for p in self._registry.get("profiles", []):
            if p["id"] == profile_id:
                return dict(p)
        return None

    def by_name(self, name: str) -> dict[str, str] | None:
        key = (name or "").strip().casefold()
        for p in self._registry.get("profiles", []):
            if p["name"].casefold() == key:
                return dict(p)
        return None

    def profile_dir(self, profile_id: str) -> Path:
        p = self.profiles_root / profile_id
        p.mkdir(parents=True, exist_ok=True)
        return p

    def metadata_path(self, profile_id: str) -> Path:
        return self.profile_dir(profile_id) / "metadata.db"

    def default_log_dir(self, profile_id: str) -> Path:
        p = self.get(profile_id) or {"name": "Profil"}
        if self.log_root is None:
            docs = Path.home() / "Documents"
            if not docs.exists():
                docs = Path.home()
            base = docs / "DA6IT.de Wavelog Logger" / "Profiles"
        else:
            base = self.log_root
        folder = f"{_safe_profile_name(p['name'])}-{profile_id[:6]}"
        out = base / folder / "Logs"
        out.mkdir(parents=True, exist_ok=True)
        return out

    def _unique_name(self, requested: str, exclude_id: str | None = None) -> str:
        name = (requested or "").strip()
        if not name:
            raise ValueError("Bitte einen Profilnamen eingeben")
        for p in self._registry.get("profiles", []):
            if p["id"] != exclude_id and p["name"].casefold() == name.casefold():
                raise ValueError(f"Ein Profil namens '{name}' existiert bereits")
        return name

    def create(self, name: str, *, duplicate_from: str | None = None, make_active: bool = False, _save: bool = True) -> dict[str, str]:
        name = self._unique_name(name)
        pid = uuid.uuid4().hex
        row = {"id": pid, "name": name, "created_at": utc_now_iso()}
        self._registry.setdefault("profiles", []).append(row)
        self.profile_dir(pid)
        target = MetadataDB(self.metadata_path(pid))
        try:
            if duplicate_from:
                src_path = self.metadata_path(duplicate_from)
                if src_path.exists():
                    con = sqlite3.connect(src_path)
                    try:
                        settings = con.execute("SELECT key,value FROM settings").fetchall()
                    finally:
                        con.close()
                    for key, value in settings:
                        # Online logbooks: a copy starts with an empty log and is
                        # often used for another callsign, so services are off
                        # until the user enables them; download marks stay behind.
                        if key in ("log_dir", "online_auto") or (str(key).startswith("online_") and (
                                str(key).endswith("_enabled") or "_paused_" in str(key) or "_since_mark:" in str(key)
                                or str(key).startswith("online_last_"))):
                            continue
                        target.set_setting(str(key), value)
            target.set_setting("log_dir", str(self.default_log_dir(pid)))
        finally:
            target.close()
        if make_active or not self._registry.get("active_id"):
            self._registry["active_id"] = pid
        if _save:
            self._save_registry()
        return dict(row)

    def rename(self, profile_id: str, new_name: str):
        new_name = self._unique_name(new_name, exclude_id=profile_id)
        found = False
        for p in self._registry.get("profiles", []):
            if p["id"] == profile_id:
                p["name"] = new_name
                found = True
                break
        if not found:
            raise KeyError(profile_id)
        self._save_registry()

    def set_active(self, profile_id: str):
        if not self.get(profile_id):
            raise KeyError(profile_id)
        self._registry["active_id"] = profile_id
        self._save_registry()

    def delete(self, profile_id: str, *, delete_adi: bool = False) -> dict[str, Any]:
        """Delete a *local logger profile* only.

        This method deliberately has no Wavelog client dependency and therefore
        cannot delete a remote station profile or remote QSOs.  Optionally it
        removes only ``*.adi`` files from the profile's configured local log
        directory.  Other files are left untouched.
        """
        if len(self._registry.get("profiles", [])) <= 1:
            raise ValueError("Das letzte Profil kann nicht gelöscht werden")
        p = self.get(profile_id)
        if not p:
            return {"log_dir": None, "adi_deleted": 0}

        log_dir = None
        db_path = self.metadata_path(profile_id)
        if db_path.exists():
            try:
                con = sqlite3.connect(db_path)
                row = con.execute("SELECT value FROM settings WHERE key='log_dir'").fetchone()
                con.close()
                if row and row[0]:
                    log_dir = Path(str(row[0])).expanduser()
            except Exception:
                pass

        # Never delete ADI files from a directory that another profile also uses.
        adi_deleted = 0
        if delete_adi and log_dir and log_dir.exists():
            shared_by = []
            for other in self._registry.get("profiles", []):
                if other["id"] == profile_id:
                    continue
                try:
                    odb = self.metadata_path(other["id"])
                    if not odb.exists():
                        continue
                    con = sqlite3.connect(odb)
                    row = con.execute("SELECT value FROM settings WHERE key='log_dir'").fetchone()
                    con.close()
                    if row and row[0] and Path(str(row[0])).expanduser().resolve() == log_dir.resolve():
                        shared_by.append(other["name"])
                except Exception:
                    continue
            if shared_by:
                raise ValueError(
                    "Die ADI-Dateien wurden nicht gelöscht, weil der Log-Ordner auch von "
                    + ", ".join(shared_by) + " verwendet wird."
                )
            for adi in list(log_dir.glob("*.adi")):
                try:
                    adi.unlink()
                    adi_deleted += 1
                except FileNotFoundError:
                    pass

        self._registry["profiles"] = [x for x in self._registry["profiles"] if x["id"] != profile_id]
        if self._registry.get("active_id") == profile_id:
            self._registry["active_id"] = self._registry["profiles"][0]["id"]
        self._save_registry()

        # Internal settings/sync metadata are deleted. Remote Wavelog data is
        # intentionally outside the scope of profile deletion.
        shutil.rmtree(self.profiles_root / profile_id, ignore_errors=True)
        return {"log_dir": log_dir, "adi_deleted": adi_deleted}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def band_from_mhz(mhz: float) -> str | None:
    for lo, hi, band in BAND_RANGES:
        if lo <= mhz <= hi:
            return band
    return None


def build_fast_log_qso(
    call: str,
    band: str,
    mode: str,
    freq: str,
    rst_sent: str,
    rst_rcvd: str,
    tx_pwr: str,
    profile: dict[str, Any],
    country_fields: dict[str, str] | None = None,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Build a minimal local QSO for the DXpedition/Fast-Log workflow."""
    normalized_call = (call or "").strip().upper()
    if not normalized_call:
        raise ValueError("Bitte ein Rufzeichen eingeben")
    normalized_band = (band or "").strip()
    normalized_mode = (mode or "").strip().upper()
    if normalized_band not in BANDS:
        raise ValueError("Bitte ein gültiges Band auswählen")
    if normalized_mode not in MODES:
        raise ValueError("Bitte einen gültigen Mode auswählen")
    normalized_freq = (freq or "").strip().replace(",", ".")
    if normalized_freq and float(normalized_freq) <= 0:
        raise ValueError("Die Frequenz muss größer als 0 sein")
    normalized_power = (tx_pwr or "").strip().replace(",", ".")
    if normalized_power and float(normalized_power) < 0:
        raise ValueError("Die Leistung darf nicht negativ sein")
    station_call = str(profile.get("station_call") or profile.get("operator_call") or "").strip().upper()
    if not station_call:
        raise ValueError("Bitte in den Einstellungen mindestens das eigene/Stations-Rufzeichen eintragen")
    timestamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    country = dict(country_fields or {})
    return {
        "call": normalized_call,
        "country": country.get("country", ""),
        "cont": country.get("cont", ""),
        "cqz": country.get("cqz", ""),
        "ituz": country.get("ituz", ""),
        "band": normalized_band,
        "mode": normalized_mode,
        "freq": normalized_freq,
        "qso_date": timestamp.strftime("%Y-%m-%d"),
        "time_on": timestamp.strftime("%H%M%S"),
        "rst_sent": (rst_sent or "").strip(),
        "rst_rcvd": (rst_rcvd or "").strip(),
        "gridsquare": "",
        "name": "",
        "qth": "",
        "pota_ref": "",
        "sota_ref": "",
        "wwff_ref": "",
        "comment": "",
        "notes": "",
        "tx_pwr": normalized_power,
        **profile,
        "station_call": station_call,
    }


def sanitize_call_for_filename(call: str) -> str:
    value = (call or "NOCALL").strip().upper().replace("/", "_")
    return re.sub(r"[^A-Z0-9_-]", "_", value) or "NOCALL"




@dataclass
class CountryInfo:
    country: str
    cqz: str
    ituz: str
    cont: str
    primary_prefix: str
    matched_prefix: str = ""
    # Approximate entity centre from CTY.DAT (latitude north-positive,
    # longitude east-positive; CTY.DAT itself stores west as positive).
    lat: float | None = None
    lon: float | None = None


class CountryDB:
    """Offline amateur-radio country lookup using a standard CTY.DAT file."""
    def __init__(self, path: Path, *, background: bool = False):
        self.path = Path(path)
        self.exact: dict[str, CountryInfo] = {}
        self.prefixes: list[tuple[str, CountryInfo]] = []
        # Longest-prefix index: prefix -> first entry in self.prefixes order.
        self._prefix_index: dict[str, CountryInfo] = {}
        self._max_prefix_len = 0
        self.loaded = False
        self._ready = threading.Event()
        if background:
            # Parsing CTY.DAT takes ~0.1 s; the UI can be built meanwhile.
            # lookup() waits for completion, so results are identical.
            threading.Thread(target=self._load_and_signal, name="cty-load", daemon=True).start()
        else:
            self._load_and_signal()

    def _load_and_signal(self):
        try:
            self._load()
        finally:
            self._ready.set()

    @staticmethod
    def _clean_alias(token: str) -> tuple[str, bool, str | None, str | None, str | None]:
        token = token.strip().rstrip(';')
        exact = token.startswith('=')
        if exact:
            token = token[1:]
        m = re.match(r"([A-Z0-9/]+)", token.upper())
        if not m:
            return "", exact, None, None, None
        base = m.group(1)
        cq = re.search(r"\((\d+)\)", token)
        itu = re.search(r"\[(\d+)\]", token)
        cont = re.search(r"\{([A-Z]{2})\}", token.upper())
        return base, exact, cq.group(1) if cq else None, itu.group(1) if itu else None, cont.group(1) if cont else None

    def _load(self):
        if not self.path.exists():
            return
        try:
            lines = self.path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
        except Exception:
            return
        current = None
        aliases: list[str] = []

        def finish():
            nonlocal current, aliases
            if not current:
                return
            country, cqz, ituz, cont, primary, lat, lon = current
            primary = primary.lstrip('*').strip().upper()
            base_info = CountryInfo(country, cqz, ituz, cont, primary, primary, lat, lon)
            if primary:
                self.prefixes.append((primary.upper(), base_info))
            text = "".join(aliases)
            for tok in text.split(','):
                base, exact, cq_override, itu_override, cont_override = self._clean_alias(tok)
                if not base:
                    continue
                info = CountryInfo(
                    country, cq_override or cqz, itu_override or ituz, cont_override or cont, primary, base,
                    lat, lon,
                )
                if exact:
                    self.exact[base] = info
                else:
                    self.prefixes.append((base, info))
            current = None
            aliases = []

        for line in lines:
            if not line.strip():
                continue
            # Header lines have the fixed CTY.DAT fields separated by colons.
            parts = line.split(':')
            if len(parts) >= 9 and not line[:1].isspace():
                finish()
                try:
                    country = parts[0].strip()
                    cqz = str(int(parts[1].strip()))
                    ituz = str(int(parts[2].strip()))
                    cont = parts[3].strip().upper()
                    primary = parts[7].strip()
                    try:
                        lat: float | None = float(parts[4].strip())
                        lon: float | None = -float(parts[5].strip())
                    except ValueError:
                        lat = lon = None
                    current = (country, cqz, ituz, cont, primary, lat, lon)
                except Exception:
                    current = None
                continue
            if current:
                aliases.append(line.strip())
                if ';' in line:
                    finish()
        finish()
        # Longest prefix wins; exact calls are checked first.
        self.prefixes.sort(key=lambda x: len(x[0]), reverse=True)
        for prefix, info in self.prefixes:
            self._prefix_index.setdefault(prefix, info)
        self._max_prefix_len = max((len(prefix) for prefix in self._prefix_index), default=0)
        self.loaded = bool(self.prefixes)

    def lookup(self, callsign: str) -> CountryInfo | None:
        if not self._ready.is_set():
            self._ready.wait()
        call = re.sub(r"[^A-Z0-9/]", "", (callsign or "").strip().upper())
        if not call:
            return None
        if call in self.exact:
            return self.exact[call]
        index = self._prefix_index
        if "/" in call:
            # CTY.DAT has entity prefixes containing a slash (VP8/G South
            # Georgia, 3Y/P Peter 1, FK/C Chesterfield): they win.
            slash = call.index("/")
            for length in range(min(len(call), self._max_prefix_len), slash, -1):
                info = index.get(call[:length])
                if info is not None:
                    return info
            call = _country_part_of_slash_call(call)
            if not call:
                return None
            if call in self.exact:
                return self.exact[call]
        # Exact portable/special entries can still exist for the full call.
        # Dictionary probes from the longest possible prefix down give the
        # same result as scanning the length-sorted prefix list.
        for length in range(min(len(call), self._max_prefix_len), 0, -1):
            info = index.get(call[:length])
            if info is not None:
                return info
        return None

# Operating suffixes that do not change the DXCC entity of a callsign.
_NON_COUNTRY_SUFFIXES = frozenset({"P", "M", "QRP", "QRPP", "A", "LH", "R", "B", "J", "E", "X", "T", "PM"})
# Maritime/aeronautical mobile: no DXCC entity at all.
_NO_COUNTRY_SUFFIXES = frozenset({"MM", "AM"})


def _country_part_of_slash_call(call: str) -> str:
    """The part of ``A/B`` that determines the DXCC entity ("" = none).

    ``DL1ABC/P`` -> ``DL1ABC``, ``EA8/DL1ABC`` -> ``EA8``,
    ``K6VHF/HR9`` -> ``HR9``, ``W1AW/KH6`` -> ``KH6``, ``DL1ABC/MM`` -> "".
    Of two callsign-like parts the shorter one is the prefix (on a tie the
    first one, as in ``VP2V/NY9K``).
    """
    parts = [part for part in call.split("/") if part]
    if not parts:
        return ""
    if any(part in _NO_COUNTRY_SUFFIXES for part in parts[1:]):
        return ""
    parts = [
        part for index, part in enumerate(parts)
        if index == 0 or (part not in _NON_COUNTRY_SUFFIXES and not part.isdigit())
    ]
    if len(parts) == 1:
        return parts[0]
    first, second = parts[0], parts[1]
    return second if len(second) < len(first) else first


def _qso_hash_with_fields(qso: dict[str, Any], fields: list[str]) -> str:
    obj = {}
    extra = qso.get("adif_extra") or {}
    for k in fields:
        if k.startswith("x:"):
            v = extra.get(k[2:]) if isinstance(extra, dict) else None
            if isinstance(v, str):
                v = v.strip().upper() or None
            obj[k] = v
            continue
        v = qso.get(k)
        if v == "":
            v = None
        if k == "prop_mode" and isinstance(v, str):
            v = v.strip().upper() or None
        if k == "freq" and v not in (None, ""):
            try:
                v = round(float(v), 6)
            except Exception:
                pass
        if k == "tx_pwr" and v not in (None, ""):
            try:
                v = round(float(v), 2)
            except Exception:
                pass
        obj[k] = v
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def qso_hash(qso: dict[str, Any]) -> str:
    return _qso_hash_with_fields(qso, SYNC_FIELDS)


def legacy_qso_hash_v010(qso: dict[str, Any]) -> str:
    return _qso_hash_with_fields(qso, LEGACY_SYNC_FIELDS_V010)


def legacy_qso_hash_v2(qso: dict[str, Any]) -> str:
    return _qso_hash_with_fields(qso, SYNC_FIELDS_V2)


def qso_hash_matches(stored: str | None, qso: dict[str, Any]) -> bool:
    """True when ``stored`` is the current OR a legacy hash of ``qso``.

    v0.23 extended the hash schema.  A baseline written by an older version
    must still count as "unchanged" when the synchronized fields of that
    older schema are unchanged, otherwise every linked QSO would look edited
    after the upgrade (mass PATCH/overwrite or conflicts).
    """
    if not stored:
        return False
    return stored in (qso_hash(qso), legacy_qso_hash_v2(qso), legacy_qso_hash_v010(qso))


def qso_hash_is_current(stored: str | None, qso: dict[str, Any]) -> bool:
    return bool(stored) and stored == qso_hash(qso)


# ---------- DPAPI token protection ----------
class DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]


def _blob_from_bytes(data: bytes):
    buf = ctypes.create_string_buffer(data)
    return DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_byte))), buf


def protect_text(text: str) -> str:
    raw = (text or "").encode("utf-8")
    if not raw:
        return ""
    if sys.platform != "win32":
        return "plain:" + base64.b64encode(raw).decode("ascii")
    try:
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        in_blob, keepalive = _blob_from_bytes(raw)
        out_blob = DATA_BLOB()
        if not crypt32.CryptProtectData(ctypes.byref(in_blob), APP_NAME, None, None, None, 0, ctypes.byref(out_blob)):
            raise ctypes.WinError()
        try:
            encrypted = ctypes.string_at(out_blob.pbData, out_blob.cbData)
            return "dpapi:" + base64.b64encode(encrypted).decode("ascii")
        finally:
            kernel32.LocalFree(out_blob.pbData)
    except Exception as exc:
        # Never silently downgrade token storage on Windows. Existing
        # ``plain:`` values remain readable for migration, but all new writes
        # must be protected by DPAPI or fail visibly.
        raise RuntimeError(
            "Die Zugangsdaten konnten nicht sicher mit Windows-DPAPI gespeichert werden"
        ) from exc


def unprotect_text(value: str | None) -> str:
    if not value:
        return ""
    if value.startswith("plain:"):
        try:
            return base64.b64decode(value[6:]).decode("utf-8")
        except Exception:
            return ""
    if not value.startswith("dpapi:") or sys.platform != "win32":
        return ""
    try:
        encrypted = base64.b64decode(value[6:])
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        in_blob, keepalive = _blob_from_bytes(encrypted)
        out_blob = DATA_BLOB()
        if not crypt32.CryptUnprotectData(ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)):
            raise ctypes.WinError()
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData).decode("utf-8")
        finally:
            kernel32.LocalFree(out_blob.pbData)
    except Exception:
        return ""


# ---------- ADIF ----------
FIELD_RE = re.compile(r"<([^:>]+):(\d+)(?::[^>]*)?>", re.IGNORECASE)
EOH_RE = re.compile(r"<EOH\s*>", re.IGNORECASE)
EOR_RE = re.compile(r"<EOR\s*>", re.IGNORECASE)
EOR_MARKER_RE = re.compile(r"<EOR", re.IGNORECASE)
ADIF_FIELD_NAME_RE = re.compile(r"[^,:<>{}\s]{1,64}")
# Populated after qso_to_adif_fields() is defined (see below LogStore marker).
KNOWN_ADIF_FIELDS: frozenset[str] = frozenset()


def adif_field(name: str, value: Any) -> str:
    if value is None:
        return ""
    s = str(value)
    if s == "":
        return ""
    return f"<{name.upper()}:{len(s)}>{s}"


def parse_adif(text: str) -> list[dict[str, str]]:
    # Ignore file header; parse each record between previous EOR/start and EOR.
    # Search positions/end bounds are used instead of slicing ``text[pos:]``:
    # slicing copied the remaining file once per record (quadratic runtime).
    pos = 0
    eoh = EOH_RE.search(text)
    if eoh:
        pos = eoh.end()
    out: list[dict[str, str]] = []
    search_field = FIELD_RE.search
    search_eor = EOR_RE.search
    while True:
        eor = search_eor(text, pos)
        if not eor:
            break
        end = eor.start()
        fields: dict[str, str] = {}
        p = pos
        while True:
            m = search_field(text, p, end)
            if not m:
                break
            name = m.group(1).upper().strip()
            length = int(m.group(2))
            start = m.end()
            # A declared length never reaches past this record's <EOR>.
            value = text[start:min(start + length, end)]
            fields[name] = value
            p = start + length
        if fields:
            out.append(fields)
        pos = eor.end()
    return out


def adif_header() -> str:
    lines = [
        f"Generated by {APP_NAME} {VERSION}",
        adif_field("ADIF_VER", ADIF_VERSION) + adif_field("PROGRAMID", "DA6IT.de OfflineLogger") + adif_field("PROGRAMVERSION", VERSION) + "<EOH>",
        "",
    ]
    return "\n".join(lines)


# Frequent ADIF 3.1.x submodes and their MODE (subset of the ADIF spec).
ADIF_SUBMODE_PARENTS = {
    "Q65": "MFSK", "FST4": "MFSK", "FST4W": "MFSK", "JS8": "MFSK", "FSQCALL": "MFSK", "JTMS": "MFSK",
    "MFSK8": "MFSK", "MFSK16": "MFSK", "MFSK32": "MFSK", "FREEDV": "DIGITALVOICE", "M17": "DIGITALVOICE",
    "PSK63": "PSK", "PSK125": "PSK", "PSK250": "PSK", "BPSK31": "PSK", "QPSK31": "PSK", "QPSK63": "PSK",
    "PSK31": "PSK", "PCW": "CW", "ASCI": "RTTY", "OLIVIA 8/250": "OLIVIA", "OLIVIA 8/500": "OLIVIA",
    "OLIVIA 16/500": "OLIVIA", "OLIVIA 16/1000": "OLIVIA", "OLIVIA 32/1000": "OLIVIA",
    "DOMINOEX": "DOMINO", "VARA HF": "DYNAMIC", "VARA FM 1200": "DYNAMIC", "JT9-1": "JT9",
    "JT65A": "JT65", "JT65B": "JT65", "JT65C": "JT65", "JT4A": "JT4", "JT4B": "JT4",
}


def _mode_for_adif(mode: str) -> tuple[str, str | None]:
    mode = (mode or "").upper()
    if mode in ("USB", "LSB"):
        return "SSB", mode
    if mode == "FT8" or mode == "FT4":
        return "MFSK", mode
    if mode == "JS8":
        return "MFSK", "JS8"
    if mode == "PSK31":
        return "PSK", "PSK31"
    return mode, None


def _clean_adif_extra(extra: Any) -> dict[str, str]:
    """Return a safe copy of preserved ADIF fields (name -> non-empty value)."""
    if not isinstance(extra, dict):
        return {}
    out: dict[str, str] = {}
    for name, value in extra.items():
        key = str(name or "").strip().upper()
        if not key or not ADIF_FIELD_NAME_RE.fullmatch(key) or key in KNOWN_ADIF_FIELDS:
            continue
        if value is None:
            continue
        text = str(value)
        if text == "":
            continue
        out[key] = text
    return out


# Values derived from the Wavelog *station profile* (not from the QSO): they
# describe the profile as it is today and must never overwrite what a QSO
# recorded (portable locator, POTA reference ...).
STATION_DERIVED_KEYS = frozenset({
    "my_gridsquare", "my_qth", "my_pota_ref", "my_sota_ref", "my_wwff_ref", "station_call",
})


def _is_empty(value: Any) -> bool:
    return value is None or str(value).strip() == ""


def merge_qso_records(base: dict[str, Any] | None, overlay: dict[str, Any], *,
                      fill_only: bool = False,
                      fill_only_keys: Iterable[str] = ()) -> dict[str, Any]:
    """Overlay ``overlay`` on ``base`` without dropping fields it does not carry.

    Default: keys present in ``overlay`` win (an empty string clears the
    value). ``adif_extra`` is merged per ADIF field: an overlay entry with an
    empty value removes that field, missing entries keep the base value.

    ``fill_only=True`` (or a key listed in ``fill_only_keys``) only fills
    values that are empty in ``base`` and never clears anything.  Used when
    an existing local QSO is linked to Wavelog and for station-profile data.
    """
    merged = {k: v for k, v in (base or {}).items() if k != "_file"}
    base_extra = _clean_adif_extra((base or {}).get("adif_extra"))
    guarded = set(fill_only_keys)
    for key, value in overlay.items():
        if key in ("adif_extra", "_file"):
            continue
        if base is not None and (fill_only or key in guarded):
            if _is_empty(merged.get(key)) and not _is_empty(value):
                merged[key] = value
            continue
        merged[key] = value
    if "adif_extra" in overlay and isinstance(overlay.get("adif_extra"), dict):
        for name, value in overlay["adif_extra"].items():
            key = str(name or "").strip().upper()
            if not key:
                continue
            if base is not None and fill_only:
                if not base_extra.get(key) and not _is_empty(value):
                    base_extra[key] = str(value)
                continue
            if value is None or str(value) == "":
                base_extra.pop(key, None)
            else:
                base_extra[key] = str(value)
    merged["adif_extra"] = _clean_adif_extra(base_extra)
    return merged


def merge_remote_into_local(base: dict[str, Any] | None, remote_local: dict[str, Any], *,
                            link: bool = False) -> dict[str, Any]:
    """Apply a Wavelog QSO (already mapped by ``remote_to_local``) locally.

    ``link=True`` (a local QSO is linked to Wavelog for the first time): the
    local record wins and only empty fields are filled from Wavelog.
    Otherwise Wavelog's QSO fields win, but station-profile values only fill.
    """
    if link:
        return merge_qso_records(base, remote_local, fill_only=True)
    return merge_qso_records(base, remote_local, fill_only_keys=STATION_DERIVED_KEYS)


def qso_to_adif_fields(qso: dict[str, Any]) -> dict[str, Any]:
    mode, submode = _mode_for_adif(str(qso.get("mode") or ""))
    original_main, _, original_sub = str(qso.get("adif_main_mode") or "").upper().partition("/")
    if submode is None and original_main and original_sub == mode and original_main != mode:
        # Original pair from the ADIF file, still valid for this mode.
        mode, submode = original_main, original_sub
    elif submode is None and mode in ADIF_SUBMODE_PARENTS:
        mode, submode = ADIF_SUBMODE_PARENTS[mode], mode
    f: dict[str, Any] = {
        APP_ID_FIELD: qso.get("local_id"),
        "CALL": (qso.get("call") or "").upper(),
        "QSO_DATE": str(qso.get("qso_date") or "").replace("-", ""),
        "TIME_ON": str(qso.get("time_on") or "").replace(":", "")[:6],
        "QSO_DATE_OFF": str(qso.get("qso_date_off") or "").replace("-", ""),
        "TIME_OFF": str(qso.get("time_off") or "").replace(":", "")[:6],
        "BAND": qso.get("band"),
        "MODE": mode,
        "SUBMODE": submode,
        "FREQ": qso.get("freq"),
        "RST_SENT": qso.get("rst_sent"),
        "RST_RCVD": qso.get("rst_rcvd"),
        "GRIDSQUARE": qso.get("gridsquare"),
        "COUNTRY": qso.get("country"),
        "CONT": qso.get("cont"),
        "CQZ": qso.get("cqz"),
        "ITUZ": qso.get("ituz"),
        "NAME": qso.get("name"),
        "QTH": qso.get("qth"),
        "COMMENT": qso.get("comment"),
        "NOTES": qso.get("notes"),
        "TX_PWR": qso.get("tx_pwr"),
        "POTA_REF": qso.get("pota_ref"),
        "SOTA_REF": qso.get("sota_ref"),
        "WWFF_REF": qso.get("wwff_ref"),
        "OPERATOR": (qso.get("operator_call") or "").upper(),
        "STATION_CALLSIGN": (qso.get("station_call") or "").upper(),
        "CONTEST_ID": (qso.get("contest_id") or "").upper(),
        "STX": qso.get("stx"),
        "SRX": qso.get("srx"),
        "STX_STRING": qso.get("stx_string"),
        "SRX_STRING": qso.get("srx_string"),
        "PROP_MODE": (qso.get("prop_mode") or "").upper(),
        "MY_GRIDSQUARE": (qso.get("my_gridsquare") or "").upper(),
        "MY_CITY": qso.get("my_qth"),
        "MY_STATE": qso.get("my_state"),
        "MY_DXCC": qso.get("my_dxcc"),
        "MY_CQ_ZONE": qso.get("my_cq_zone"),
        "MY_ITU_ZONE": qso.get("my_itu_zone"),
        "MY_POTA_REF": qso.get("my_pota_ref"),
        "MY_SOTA_REF": qso.get("my_sota_ref"),
        "MY_WWFF_REF": qso.get("my_wwff_ref"),
        "MY_IOTA": qso.get("my_iota"),
        "MY_SIG": qso.get("my_sig"),
        "MY_SIG_INFO": qso.get("my_sig_info"),
    }
    for name, value in _clean_adif_extra(qso.get("adif_extra")).items():
        f.setdefault(name, value)
    return f


def adif_fields_to_qso(f: dict[str, str]) -> dict[str, Any]:
    qso_date = f.get("QSO_DATE", "")
    if len(qso_date) == 8:
        qso_date = f"{qso_date[:4]}-{qso_date[4:6]}-{qso_date[6:8]}"
    time_on = f.get("TIME_ON", "")
    if len(time_on) == 4:
        time_on += "00"
    qso_date_off = f.get("QSO_DATE_OFF", "")
    if len(qso_date_off) == 8:
        qso_date_off = f"{qso_date_off[:4]}-{qso_date_off[4:6]}-{qso_date_off[6:8]}"
    time_off = f.get("TIME_OFF", "")
    if len(time_off) == 4:
        time_off += "00"
    mode = f.get("SUBMODE") or f.get("MODE") or ""
    # Remember the original MODE/SUBMODE pair (Q65, PSK63 ... cannot always be
    # mapped back); it is only reused while the QSO keeps that submode.
    main_mode = (
        f"{(f.get('MODE') or '').strip().upper()}/{(f.get('SUBMODE') or '').strip().upper()}"
        if f.get("SUBMODE") and f.get("MODE") else ""
    )
    return {
        "adif_main_mode": main_mode,
        "local_id": f.get(APP_ID_FIELD) or str(uuid.uuid4()),
        "call": f.get("CALL", "").upper(),
        "band": f.get("BAND", ""),
        "mode": mode.upper(),
        "freq": f.get("FREQ", ""),
        "qso_date": qso_date,
        "time_on": time_on[:6],
        "qso_date_off": qso_date_off,
        "time_off": time_off[:6],
        "rst_sent": f.get("RST_SENT", ""),
        "rst_rcvd": f.get("RST_RCVD", ""),
        "gridsquare": f.get("GRIDSQUARE", "").upper(),
        "country": f.get("COUNTRY", ""),
        "cont": f.get("CONT", "").upper(),
        "cqz": f.get("CQZ", ""),
        "ituz": f.get("ITUZ", ""),
        "name": f.get("NAME", ""),
        "qth": f.get("QTH", ""),
        "comment": f.get("COMMENT", ""),
        "notes": f.get("NOTES", ""),
        "tx_pwr": f.get("TX_PWR", ""),
        "pota_ref": f.get("POTA_REF", ""),
        "sota_ref": f.get("SOTA_REF", ""),
        "wwff_ref": f.get("WWFF_REF", ""),
        "operator_call": f.get("OPERATOR", "").upper(),
        "station_call": f.get("STATION_CALLSIGN", "").upper(),
        "contest_id": f.get("CONTEST_ID", "").upper(),
        "stx": f.get("STX", ""),
        "srx": f.get("SRX", ""),
        "stx_string": f.get("STX_STRING", ""),
        "srx_string": f.get("SRX_STRING", ""),
        "prop_mode": f.get("PROP_MODE", "").upper(),
        "my_gridsquare": f.get("MY_GRIDSQUARE", "").upper(),
        "my_qth": f.get("MY_CITY", ""),
        "my_state": f.get("MY_STATE", ""),
        "my_dxcc": f.get("MY_DXCC", ""),
        "my_cq_zone": f.get("MY_CQ_ZONE", ""),
        "my_itu_zone": f.get("MY_ITU_ZONE", ""),
        "my_pota_ref": f.get("MY_POTA_REF", ""),
        "my_sota_ref": f.get("MY_SOTA_REF", ""),
        "my_wwff_ref": f.get("MY_WWFF_REF", ""),
        "my_iota": f.get("MY_IOTA", ""),
        "my_sig": f.get("MY_SIG", ""),
        "my_sig_info": f.get("MY_SIG_INFO", ""),
        # Every other ADIF field is kept verbatim, so rewriting the logbook
        # (edit, delete, import, migration, sync) never drops data such as
        # DARC_DOK, IOTA, SAT_NAME or QSL information.
        "adif_extra": _clean_adif_extra(f),
    }


def qso_to_adif_record(qso: dict[str, Any]) -> str:
    fields = qso_to_adif_fields(qso)
    order = [
        APP_ID_FIELD, "CALL", "QSO_DATE", "TIME_ON", "QSO_DATE_OFF", "TIME_OFF", "BAND", "FREQ", "MODE", "SUBMODE",
        "RST_SENT", "RST_RCVD", "GRIDSQUARE", "COUNTRY", "CONT", "CQZ", "ITUZ", "NAME", "QTH", "POTA_REF", "SOTA_REF", "WWFF_REF",
        "TX_PWR", "COMMENT", "NOTES", "OPERATOR", "STATION_CALLSIGN", "CONTEST_ID", "STX", "SRX", "STX_STRING", "SRX_STRING", "PROP_MODE", "MY_GRIDSQUARE", "MY_CITY",
        "MY_STATE", "MY_DXCC", "MY_CQ_ZONE", "MY_ITU_ZONE",
        "MY_POTA_REF", "MY_SOTA_REF", "MY_WWFF_REF", "MY_IOTA", "MY_SIG", "MY_SIG_INFO",
    ]
    known = "".join(adif_field(k, fields.get(k)) for k in order)
    extra = "".join(adif_field(k, v) for k, v in sorted(_clean_adif_extra(qso.get("adif_extra")).items()))
    return known + extra + "<EOR>\n"


# ADIF field names that have a first-class local key (see
# ``adif_fields_to_qso``).  Everything else is preserved in ``adif_extra``.
KNOWN_ADIF_FIELDS = frozenset(qso_to_adif_fields({}).keys())


class LogStore:
    def __init__(self, log_dir: Path, profile_key: str = ""):
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.profile_key = re.sub(r"[^A-Za-z0-9_-]", "", str(profile_key or ""))[:12]
        self.lock = threading.RLock()
        self.migration_report: dict[str, Any] | None = None
        self._append_ready_paths: set[str] = set()
        self._invalidate_cache()
        self._recover_pending_append(self.canonical_path)
        self._consolidate_existing_files()

    @property
    def canonical_path(self) -> Path:
        suffix = f"-{self.profile_key[:6]}" if self.profile_key else ""
        return self.log_dir / f"wavelog-offline-logbook{suffix}.adi"

    def set_dir(self, path: Path, profile_key: str | None = None):
        with self.lock:
            self.log_dir = Path(path)
            self.log_dir.mkdir(parents=True, exist_ok=True)
            if profile_key is not None:
                self.profile_key = re.sub(r"[^A-Za-z0-9_-]", "", str(profile_key or ""))[:12]
            self._append_ready_paths.clear()
            self._invalidate_cache()
            self._recover_pending_append(self.canonical_path)
            self._consolidate_existing_files()

    def file_for(self, qso: dict[str, Any]) -> Path:
        # A profile owns one continuously maintained ADIF file.  The filename
        # is intentionally independent from date and callsign changes.
        return self.canonical_path

    @staticmethod
    def _append_key(path: Path) -> str:
        return str(Path(path).resolve(strict=False))

    def _decode_adif(self, path: Path) -> str:
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8-sig")
            self._append_ready_paths.add(self._append_key(path))
            return text
        except UnicodeDecodeError:
            return raw.decode("iso-8859-1")

    @staticmethod
    def _records_from_fields(fields: Iterable[dict[str, str]], path: Path) -> list[dict[str, Any]]:
        records = []
        for values in fields:
            qso = adif_fields_to_qso(values)
            qso["_file"] = str(path)
            records.append(qso)
        return records

    def _read_file_strict(self, path: Path) -> list[dict[str, Any]]:
        """Always read from disk; used for post-write verification."""
        if not path.exists() or path.stat().st_size == 0:
            return []
        text = self._decode_adif(path)
        fields = parse_adif(text)
        has_eor = EOR_MARKER_RE.search(text) is not None
        if has_eor and not fields:
            raise ValueError(f"ADIF-Datei kann nicht gelesen werden: {path.name}")
        if not has_eor and text.strip():
            raise ValueError(f"ADIF-Datei enthält keinen vollständigen QSO-Datensatz: {path.name}")
        return self._records_from_fields(fields, path)

    # ---- parsed-record cache -------------------------------------------
    # Parsing a large ADIF dominates every scan/find/update.  The canonical
    # file's parsed records are kept in memory and validated against the
    # file's stat signature on every access, so external replacements or
    # edits (restore, manual edit, another tool) are picked up.  Every write
    # performed by this class invalidates or incrementally updates the cache.
    # Cached dicts never leave the class; callers always receive copies.

    @staticmethod
    def _stat_key(path: Path) -> tuple[int, ...] | None:
        try:
            st = path.stat()
        except OSError:
            return None
        return (st.st_size, st.st_mtime_ns, int(getattr(st, "st_ino", 0) or 0), st.st_ctime_ns)

    def _invalidate_cache(self) -> None:
        self._cache_path: str | None = None
        self._cache_key: tuple[int, ...] | None = None
        self._cache_records: list[dict[str, Any]] | None = None
        self._cache_sorted: list[dict[str, Any]] | None = None
        self._cache_by_id: dict[str, dict[str, Any]] | None = None

    def _cached_records(self, path: Path) -> list[dict[str, Any]] | None:
        if self._cache_records is None or self._cache_path != str(path):
            return None
        if self._stat_key(path) != self._cache_key:
            self._invalidate_cache()
            return None
        return self._cache_records

    def _set_cache(self, path: Path, key: tuple[int, ...] | None, records: list[dict[str, Any]]) -> None:
        self._invalidate_cache()
        if key is None or path != self.canonical_path:
            return
        self._cache_path = str(path)
        self._cache_key = key
        self._cache_records = records

    def _load_records(self, path: Path, *, strict: bool) -> list[dict[str, Any]]:
        """Parsed records in file order. The result must be treated read-only."""
        cached = self._cached_records(path)
        if cached is not None:
            return cached
        key_before = self._stat_key(path)
        try:
            records = self._read_file_strict(path)
        except Exception:
            if strict:
                raise
            return []
        # Only cache when the file did not change while it was being read.
        if key_before is not None and self._stat_key(path) == key_before:
            self._set_cache(path, key_before, records)
        return records

    def _sorted_records(self, path: Path) -> list[dict[str, Any]]:
        records = self._load_records(path, strict=False)
        if records is self._cache_records:
            if self._cache_sorted is None:
                self._cache_sorted = sorted(
                    records, key=lambda q: (q.get("qso_date", ""), q.get("time_on", "")), reverse=True,
                )
            return self._cache_sorted
        return sorted(records, key=lambda q: (q.get("qso_date", ""), q.get("time_on", "")), reverse=True)

    def _read_file(self, path: Path) -> list[dict[str, Any]]:
        if not path.exists():
            return []
        try:
            return self._read_file_strict(path)
        except Exception:
            return []

    def _write_file(self, path: Path, records: Iterable[dict[str, Any]]):
        recs = list(records)
        key = self._append_key(path)
        journal = self._append_journal_path(path)
        if not recs:
            self._invalidate_cache()
            if path.exists():
                path.unlink()
            journal.unlink(missing_ok=True)
            self._append_ready_paths.discard(key)
            return
        tmp = path.with_suffix(path.suffix + ".tmp")
        data = adif_header() + "".join(qso_to_adif_record(q) for q in recs)
        self._invalidate_cache()
        # fsync before the atomic replace: otherwise a power loss right after
        # os.replace() can leave an empty/partial logbook on some filesystems.
        self._write_binary_file_fsynced(tmp, data.encode("utf-8"))
        os.replace(tmp, path)
        journal.unlink(missing_ok=True)
        self._append_ready_paths.add(key)

    @staticmethod
    def _append_journal_path(path: Path) -> Path:
        return path.with_suffix(path.suffix + ".append-journal")

    def _ensure_append_ready(self, path: Path) -> None:
        """Ensure the existing canonical ADIF can safely receive UTF-8 appends."""
        key = self._append_key(path)
        if key in self._append_ready_paths:
            return
        if not path.exists() or path.stat().st_size == 0:
            return

        raw = path.read_bytes()
        try:
            raw.decode("utf-8-sig")
            self._append_ready_paths.add(key)
            return
        except UnicodeDecodeError:
            pass

        # Legacy ISO-8859-1 logs are rewritten once to UTF-8 before the first
        # append. Afterwards normal QSO saves stay append-only.
        records = self._read_file_strict(path)
        self._write_file(path, records)

    @staticmethod
    def _write_binary_file_fsynced(path: Path, payload: bytes) -> None:
        with path.open("wb", buffering=0) as handle:
            view = memoryview(payload)
            while view:
                written = handle.write(view)
                if not written:
                    raise OSError("Datei konnte nicht vollständig geschrieben werden")
                view = view[written:]
            os.fsync(handle.fileno())

    def _write_append_journal(self, path: Path, original_size: int, payload: bytes) -> None:
        journal = self._append_journal_path(path)
        tmp = journal.with_suffix(journal.suffix + ".tmp")
        header = b"WAVELOG-OFFLINE-LOGGER-APPEND-V1\n" + str(int(original_size)).encode("ascii") + b"\n"
        self._write_binary_file_fsynced(tmp, header + payload)
        os.replace(tmp, journal)

    def _read_append_journal(self, path: Path) -> tuple[int, bytes]:
        journal = self._append_journal_path(path)
        raw = journal.read_bytes()
        try:
            magic, size_raw, payload = raw.split(b"\n", 2)
            if magic != b"WAVELOG-OFFLINE-LOGGER-APPEND-V1":
                raise ValueError("unbekanntes Journalformat")
            original_size = int(size_raw.decode("ascii"))
        except Exception as exc:
            raise RuntimeError(f"Append-Journal ist beschädigt: {journal.name}") from exc
        if original_size < 0 or not payload:
            raise RuntimeError(f"Append-Journal ist unvollständig: {journal.name}")
        return original_size, payload

    @staticmethod
    def _truncate_fsynced(path: Path, size: int) -> None:
        with path.open("r+b", buffering=0) as handle:
            handle.truncate(size)
            os.fsync(handle.fileno())

    @staticmethod
    def _append_payload_fsynced(path: Path, payload: bytes) -> None:
        with path.open("ab", buffering=0) as handle:
            view = memoryview(payload)
            while view:
                written = handle.write(view)
                if not written:
                    raise OSError("QSO konnte nicht vollständig angehängt werden")
                view = view[written:]
            os.fsync(handle.fileno())

    @staticmethod
    def _read_tail(path: Path, start: int) -> bytes:
        with path.open("rb") as handle:
            handle.seek(start)
            return handle.read()

    def _recover_pending_append(self, path: Path) -> None:
        """Finish or validate an interrupted append without losing old QSOs."""
        journal = self._append_journal_path(path)
        if not journal.exists():
            return

        original_size, payload = self._read_append_journal(path)
        if not path.exists():
            raise RuntimeError(
                f"Append-Journal vorhanden, aber ADIF-Datei fehlt: {path.name}"
            )

        current_size = path.stat().st_size
        if current_size < original_size:
            raise RuntimeError(
                f"ADIF-Datei ist kleiner als ihr Append-Journal erwartet: {path.name}"
            )

        tail = self._read_tail(path, original_size)
        if tail == payload:
            journal.unlink(missing_ok=True)
            self._append_ready_paths.add(self._append_key(path))
            return

        if tail and not payload.startswith(tail):
            raise RuntimeError(
                f"ADIF-Datei und Append-Journal widersprechen sich: {path.name}"
            )

        if tail:
            self._truncate_fsynced(path, original_size)

        self._append_payload_fsynced(path, payload)
        if self._read_tail(path, original_size) != payload:
            raise RuntimeError(f"Angehängtes QSO konnte nicht verifiziert werden: {path.name}")

        journal.unlink(missing_ok=True)
        self._append_ready_paths.add(self._append_key(path))

    def _append_record(self, path: Path, qso: dict[str, Any]) -> None:
        self._append_records(path, [qso])

    def _append_records(self, path: Path, qsos: list[dict[str, Any]]) -> None:
        if not qsos:
            return
        # Creating a new log remains an atomic full-file write.
        if not path.exists() or path.stat().st_size == 0:
            self._write_file(path, qsos)
            return

        self._recover_pending_append(path)
        self._ensure_append_ready(path)
        cached = self._cached_records(path)

        original_size = path.stat().st_size
        if cached is not None and (self._cache_key or (None,))[0] != original_size:
            cached = None
        prefix = b""
        with path.open("rb") as handle:
            handle.seek(-1, os.SEEK_END)
            if handle.read(1) not in (b"\n", b"\r"):
                prefix = b"\n"

        record_text = "".join(qso_to_adif_record(qso) for qso in qsos)
        payload = prefix + record_text.encode("utf-8")

        # The sidecar journal preserves the previous file size and complete
        # record before touching the ADIF. A hard crash can therefore be
        # completed safely on the next scan/start instead of leaving a partial
        # QSO at the end of the log.
        self._write_append_journal(path, original_size, payload)
        try:
            self._recover_pending_append(path)
        except Exception:
            self._invalidate_cache()
            raise
        new_key = self._stat_key(path)
        if cached is not None and new_key is not None and new_key[0] == original_size + len(payload):
            # Keep the cache valid without re-reading the whole file: only the
            # appended records are parsed.  Any size mismatch means another
            # writer touched the file, so the cache is dropped instead.
            cached.extend(self._records_from_fields(parse_adif(record_text), path))
            self._set_cache(path, new_key, cached)
        else:
            self._invalidate_cache()

    @staticmethod
    def _record_signature(qso: dict[str, Any]) -> str:
        return hashlib.sha256(qso_to_adif_record(qso).encode("utf-8")).hexdigest()

    def _backup_files(self, paths: Iterable[Path], label: str) -> Path | None:
        existing = [Path(path) for path in paths if Path(path).exists()]
        if not existing:
            return None
        backup_dir = self.log_dir / ".migration-backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        target = backup_dir / f"{label}-{stamp}.zip"
        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in existing:
                archive.write(path, arcname=path.name)
        return target

    def _consolidate_existing_files(self) -> None:
        """Safely migrate daily ADIF files into the profile's single file.

        Source files are zipped first and moved into a recovery directory only
        after the new file was written and parsed back byte-semantically.
        """
        with self.lock:
            sources = sorted(path for path in self.log_dir.glob("*.adi") if path.is_file())
            target = self.canonical_path
            if not sources or (sources == [target]):
                return
            all_records: list[dict[str, Any]] = []
            seen_ids: dict[str, str] = {}
            reassigned = 0
            for path in sources:
                for qso in self._read_file_strict(path):
                    local_id = str(qso.get("local_id") or "")
                    signature = self._record_signature(qso)
                    if local_id in seen_ids:
                        if seen_ids[local_id] == signature:
                            continue
                        # Preserve both contacts. Only the second identity is
                        # changed; the original sync mapping remains untouched.
                        qso["local_id"] = str(uuid.uuid4())
                        local_id = qso["local_id"]
                        signature = self._record_signature(qso)
                        reassigned += 1
                    seen_ids[local_id] = signature
                    all_records.append(qso)
            backup = self._backup_files(sources, "adif-consolidation")
            self._write_file(target, all_records)
            verified = self._read_file_strict(target)
            expected = sorted(self._record_signature(row) for row in all_records)
            actual = sorted(self._record_signature(row) for row in verified)
            if expected != actual:
                raise RuntimeError("Die zusammengeführte ADIF-Datei konnte nicht vollständig verifiziert werden")
            recovery_dir = self.log_dir / ".migration-backups" / f"sources-{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}"
            moved = 0
            for path in sources:
                if path == target:
                    continue
                recovery_dir.mkdir(parents=True, exist_ok=True)
                os.replace(path, recovery_dir / path.name)
                moved += 1
            self.migration_report = {
                "records": len(all_records), "sources": len(sources), "archived": moved,
                "reassigned_ids": reassigned, "backup": str(backup or ""), "target": str(target),
            }

    def scan(self) -> list[dict[str, Any]]:
        with self.lock:
            self._recover_pending_append(self.canonical_path)
            return [dict(q) for q in self._sorted_records(self.canonical_path)]

    def find(self, local_id: str) -> dict[str, Any] | None:
        with self.lock:
            path = self.canonical_path
            self._recover_pending_append(path)
            ordered = self._sorted_records(path)
            if ordered is self._cache_sorted:
                if self._cache_by_id is None:
                    index: dict[str, dict[str, Any]] = {}
                    for q in ordered:
                        index.setdefault(q.get("local_id"), q)
                    self._cache_by_id = index
                hit = self._cache_by_id.get(local_id)
                return dict(hit) if hit is not None else None
            for q in ordered:
                if q.get("local_id") == local_id:
                    return dict(q)
        return None

    def count(self) -> int:
        with self.lock:
            self._recover_pending_append(self.canonical_path)
            return len(self._load_records(self.canonical_path, strict=False))

    def add(self, qso: dict[str, Any]) -> dict[str, Any]:
        return self.add_many([qso])[0]

    def add_many(self, qsos: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
        """Append several QSOs with one journaled, fsynced append."""
        with self.lock:
            prepared = []
            for qso in qsos:
                q = dict(qso)
                q["local_id"] = q.get("local_id") or str(uuid.uuid4())
                prepared.append(q)
            if not prepared:
                return []
            path = self.canonical_path
            self._append_records(path, prepared)
            for q in prepared:
                q["_file"] = str(path)
            return prepared

    def update(self, local_id: str, new_qso: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            path = self.canonical_path
            self._recover_pending_append(path)
            records = self._load_records(path, strict=False)
            if not any(q.get("local_id") == local_id for q in records):
                raise KeyError("QSO nicht gefunden")
            updated = dict(new_qso)
            updated["local_id"] = local_id
            # Same resulting order as before: the edited QSO moves to the end.
            kept = [q for q in records if q.get("local_id") != local_id]
            kept.append(updated)
            self._write_file(path, kept)
            updated["_file"] = str(path)
            return updated

    def upsert_many(self, qsos: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
        """Replace existing QSOs by local_id and append missing ones.

        Equivalent to calling update() for existing and add() for missing
        records, but with at most one verified full rewrite.
        """
        with self.lock:
            by_id: dict[str, dict[str, Any]] = {}
            for qso in qsos:
                q = dict(qso)
                q["local_id"] = q.get("local_id") or str(uuid.uuid4())
                by_id.pop(q["local_id"], None)
                by_id[q["local_id"]] = q
            prepared = list(by_id.values())
            if not prepared:
                return []
            path = self.canonical_path
            self._recover_pending_append(path)
            # Strict: never rewrite a log that could not be read completely.
            records = self._load_records(path, strict=True)
            if not any(q.get("local_id") in by_id for q in records):
                return self.add_many(prepared)
            kept = [q for q in records if q.get("local_id") not in by_id]
            self._write_file(path, kept + prepared)
            for q in prepared:
                q["_file"] = str(path)
            return prepared

    def delete_many(self, local_ids: Iterable[str]) -> list[str]:
        requested = []
        seen = set()
        for value in local_ids:
            local_id = str(value or "").strip()
            if local_id and local_id not in seen:
                requested.append(local_id)
                seen.add(local_id)
        if not requested:
            return []

        with self.lock:
            self._recover_pending_append(self.canonical_path)
            records = self._load_records(self.canonical_path, strict=False)
            wanted = set(requested)
            deleted = {
                str(row.get("local_id") or "")
                for row in records
                if str(row.get("local_id") or "") in wanted
            }
            if not deleted:
                return []
            kept = [
                row
                for row in records
                if str(row.get("local_id") or "") not in deleted
            ]
            self._write_file(self.canonical_path, kept)
            return [local_id for local_id in requested if local_id in deleted]

    def delete(self, local_id: str) -> bool:
        return bool(self.delete_many((local_id,)))

    @staticmethod
    def _natural_key(qso: dict[str, Any]) -> tuple[str, ...]:
        return tuple(str(qso.get(key) or "").strip().upper() for key in (
            "call", "qso_date", "time_on", "band", "mode", "freq", "station_call",
        ))

    def import_adif(self, source: Path) -> dict[str, Any]:
        source = Path(source)
        with self.lock:
            incoming = self._read_file_strict(source)
            existing = self.scan()
            existing_ids = {str(row.get("local_id") or "") for row in existing}
            duplicate_matcher = QsoMatcher(existing)
            imported, skipped, invalid = [], 0, []
            for index, row in enumerate(incoming, start=1):
                if not row.get("call") or not row.get("qso_date") or not row.get("time_on"):
                    invalid.append(f"Datensatz {index}: CALL/QSO_DATE/TIME_ON fehlt")
                    continue
                if not row.get("band") and row.get("freq"):
                    row["band"] = band_from_mhz(str(row.get("freq") or ""))
                if not row.get("band") or not row.get("mode"):
                    invalid.append(f"Datensatz {index}: BAND oder MODE fehlt")
                    continue
                if duplicate_matcher.find(row) is not None:
                    skipped += 1
                    continue
                local_id = str(row.get("local_id") or "")
                if not local_id or local_id in existing_ids:
                    row["local_id"] = str(uuid.uuid4())
                existing_ids.add(row["local_id"])
                duplicate_matcher.add(row)
                imported.append(row)
            backup = self._backup_files([self.canonical_path], "before-adif-import")
            combined = existing + imported
            self._write_file(self.canonical_path, combined)
            verified = self._read_file_strict(self.canonical_path)
            if sorted(self._record_signature(row) for row in combined) != sorted(self._record_signature(row) for row in verified):
                raise RuntimeError("Der ADIF-Import konnte nach dem Schreiben nicht verifiziert werden")
            return {
                "parsed": len(incoming), "imported": len(imported), "skipped": skipped,
                "invalid": invalid, "backup": str(backup or ""), "target": str(self.canonical_path),
            }

    def export_adif(self, target: Path, local_ids: Iterable[str] | None = None) -> dict[str, Any]:
        target = Path(target)
        with self.lock:
            records = self.scan()
            if local_ids is not None:
                wanted = {str(value) for value in local_ids}
                records = [row for row in records if str(row.get("local_id")) in wanted]
            if not records:
                raise ValueError("Keine QSOs für den Export vorhanden")
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(target.suffix + ".tmp")
            tmp.write_text(adif_header() + "".join(qso_to_adif_record(row) for row in records), encoding="utf-8", newline="\n")
            parsed = self._read_file_strict(tmp)
            if len(parsed) != len(records):
                tmp.unlink(missing_ok=True)
                raise RuntimeError("Der ADIF-Export konnte nicht verifiziert werden")
            os.replace(tmp, target)
            return {"exported": len(records), "target": str(target)}


# ---------- settings + sync metadata database ----------
class MetadataDB:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self._bulk_depth = 0
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self.lock:
            self.conn.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT
                );
                CREATE TABLE IF NOT EXISTS sync_meta (
                    local_id TEXT PRIMARY KEY,
                    wavelog_id INTEGER UNIQUE,
                    status TEXT NOT NULL DEFAULT 'pending',
                    last_synced_hash TEXT,
                    remote_hash TEXT,
                    local_version INTEGER NOT NULL DEFAULT 0,
                    conflict_reason TEXT NOT NULL DEFAULT '',
                    last_error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_synced_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_sync_status ON sync_meta(status);
                CREATE INDEX IF NOT EXISTS idx_sync_wid ON sync_meta(wavelog_id);
                CREATE INDEX IF NOT EXISTS idx_sync_unlinked ON sync_meta(wavelog_id, status, local_id);
                -- Control-plane migrations: existing ADIF/QSO records remain untouched.
                CREATE TABLE IF NOT EXISTS sync_state (
                    station_id INTEGER NOT NULL,
                    profile_key TEXT NOT NULL DEFAULT '',
                    phase TEXT NOT NULL DEFAULT 'idle',
                    checkpoint TEXT NOT NULL DEFAULT '',
                    baseline_watermark TEXT NOT NULL DEFAULT '',
                    remote_watermark TEXT NOT NULL DEFAULT '',
                    qsl_watermark TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(station_id, profile_key)
                );
                CREATE TABLE IF NOT EXISTS sync_change_journal (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    local_id TEXT NOT NULL,
                    operation TEXT NOT NULL,
                    version INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    consumed_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_sync_journal_pending ON sync_change_journal(consumed_at, id);
                CREATE TABLE IF NOT EXISTS qsl_meta (
                    wavelog_id INTEGER PRIMARY KEY,
                    qrz TEXT NOT NULL DEFAULT 'unknown',
                    lotw TEXT NOT NULL DEFAULT 'unknown',
                    eqsl TEXT NOT NULL DEFAULT 'unknown',
                    clublog TEXT NOT NULL DEFAULT 'unknown',
                    dcl TEXT NOT NULL DEFAULT 'unknown',
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS callbook_cache (
                    callsign TEXT NOT NULL,
                    source TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(callsign, source)
                );
                CREATE INDEX IF NOT EXISTS idx_callbook_updated ON callbook_cache(updated_at);
                -- Write-ahead record for batched sync writes (v0.22.0): staged
                -- before the ADIF write, removed after the synced status commit.
                CREATE TABLE IF NOT EXISTS sync_pending_apply (
                    local_id TEXT PRIMARY KEY,
                    wavelog_id INTEGER NOT NULL,
                    local_hash TEXT NOT NULL,
                    remote_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
            """)
            qsl_columns = {
                str(row[1]).lower() for row in self.conn.execute("PRAGMA table_info(qsl_meta)")
            }
            if "clublog" not in qsl_columns:
                self.conn.execute(
                    "ALTER TABLE qsl_meta ADD COLUMN clublog TEXT NOT NULL DEFAULT 'unknown'"
                )
            # CREATE TABLE IF NOT EXISTS is not an upgrade.  These additive,
            # idempotent migrations never touch the ADIF/QSO data store.
            state_columns = {str(row[1]).lower() for row in self.conn.execute("PRAGMA table_info(sync_state)")}
            if "remote_watermark" not in state_columns:
                self.conn.execute("ALTER TABLE sync_state ADD COLUMN remote_watermark TEXT NOT NULL DEFAULT ''")
            meta_columns = {str(row[1]).lower() for row in self.conn.execute("PRAGMA table_info(sync_meta)")}
            if "local_version" not in meta_columns:
                self.conn.execute("ALTER TABLE sync_meta ADD COLUMN local_version INTEGER NOT NULL DEFAULT 0")
            if "conflict_reason" not in meta_columns:
                self.conn.execute("ALTER TABLE sync_meta ADD COLUMN conflict_reason TEXT NOT NULL DEFAULT ''")
            self.conn.execute("CREATE INDEX IF NOT EXISTS idx_sync_unlinked ON sync_meta(wavelog_id, status, local_id)")
            # v0.5: "pending" from older builds means the same as LOCAL ONLY.
            self.conn.execute("UPDATE sync_meta SET status='local_only' WHERE status='pending' AND wavelog_id IS NULL")
            self.conn.commit()

    def close(self):
        with self.lock:
            self.conn.close()

    def _commit(self) -> None:
        if self._bulk_depth == 0:
            self.conn.commit()

    @contextmanager
    def bulk(self):
        """Group many small metadata writes into one transaction/commit.

        Holds the DB lock for the duration; keep network I/O outside.
        Completed statements are committed even if the block raises, which
        matches the previous one-commit-per-call behaviour.
        """
        with self.lock:
            self._bulk_depth += 1
            try:
                yield self
            finally:
                self._bulk_depth -= 1
                if self._bulk_depth == 0:
                    self.conn.commit()

    def get_setting(self, key: str, default: str = "") -> str:
        with self.lock:
            r = self.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            return str(r["value"]) if r and r["value"] is not None else default

    def set_setting(self, key: str, value: Any):
        with self.lock:
            self.conn.execute(
                "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, "" if value is None else str(value)),
            )
            self._commit()

    def get_sync_state(self, station_id: int, profile_key: str = "") -> dict[str, Any]:
        with self.lock:
            row = self.conn.execute(
                "SELECT * FROM sync_state WHERE station_id=? AND profile_key=?",
                (int(station_id), str(profile_key)),
            ).fetchone()
            return dict(row) if row else {}

    def set_sync_state(self, station_id: int, *, profile_key: str = "", phase: str = "idle",
                       checkpoint: str = "", baseline_watermark: str = "", remote_watermark: str = "",
                       qsl_watermark: str = "") -> None:
        """Commit a resume checkpoint after a successful local batch only."""
        with self.lock:
            self.conn.execute(
                """INSERT INTO sync_state(station_id,profile_key,phase,checkpoint,baseline_watermark,remote_watermark,qsl_watermark,updated_at)
                   VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(station_id,profile_key) DO UPDATE SET
                   phase=excluded.phase,checkpoint=excluded.checkpoint,baseline_watermark=excluded.baseline_watermark,
                   remote_watermark=excluded.remote_watermark,qsl_watermark=excluded.qsl_watermark,updated_at=excluded.updated_at""",
                (int(station_id), str(profile_key), phase, checkpoint, baseline_watermark, remote_watermark, qsl_watermark, utc_now_iso()),
            )
            self._commit()

    def journal_change(self, local_id: str, operation: str, version: int = 1) -> None:
        if not local_id:
            return
        with self.lock:
            self.conn.execute(
                "INSERT INTO sync_change_journal(local_id,operation,version,created_at) VALUES(?,?,?,?)",
                (str(local_id), str(operation), max(1, int(version)), utc_now_iso()),
            )
            self._commit()

    def pending_journal_changes(self, limit: int = 500) -> list[dict[str, Any]]:
        with self.lock:
            return [dict(row) for row in self.conn.execute(
                "SELECT * FROM sync_change_journal WHERE consumed_at IS NULL ORDER BY id LIMIT ?",
                (max(1, int(limit)),),
            )]

    def migration_summary(self) -> dict[str, Any]:
        """Non-mutating preview suitable for a UI or automated migration gate."""
        with self.lock:
            return {
                "schema": "sync-control-v2",
                "sync_meta_rows": int(self.conn.execute("SELECT COUNT(*) FROM sync_meta").fetchone()[0]),
                "unlinked_rows": int(self.conn.execute("SELECT COUNT(*) FROM sync_meta WHERE wavelog_id IS NULL").fetchone()[0]),
                "pending_journal_rows": int(self.conn.execute("SELECT COUNT(*) FROM sync_change_journal WHERE consumed_at IS NULL").fetchone()[0]),
            }

    def consume_journal_changes(self, change_ids: Iterable[int]) -> None:
        ids = [int(value) for value in change_ids]
        if not ids:
            return
        with self.lock:
            now = utc_now_iso()
            self.conn.executemany(
                "UPDATE sync_change_journal SET consumed_at=? WHERE id=? AND consumed_at IS NULL",
                [(now, value) for value in ids],
            )
            self._commit()

    def get_token(self) -> str:
        return self.get_secret("wavelog_token")

    def set_token(self, token: str):
        self.set_secret("wavelog_token", token)

    def get_secret(self, key: str) -> str:
        return unprotect_text(self.get_setting(key, ""))

    def set_secret(self, key: str, value: str):
        self.set_setting(key, protect_text(value))

    def set_callbook_cache(self, callsign: str, source: str, payload: str):
        call = (callsign or "").strip().upper()
        source = (source or "").strip().lower()
        if not call or not source or not payload:
            return
        now = utc_now_iso()
        with self.lock:
            self.conn.execute(
                """INSERT INTO callbook_cache(callsign,source,payload,updated_at) VALUES(?,?,?,?)
                   ON CONFLICT(callsign,source) DO UPDATE SET
                   payload=excluded.payload,updated_at=excluded.updated_at""",
                (call, source, payload, now),
            )
            self._commit()

    def get_callbook_cache(self, callsign: str, source: str, max_age_seconds: int = 604800) -> str | None:
        call = (callsign or "").strip().upper()
        source = (source or "").strip().lower()
        with self.lock:
            row = self.conn.execute(
                "SELECT payload,updated_at FROM callbook_cache WHERE callsign=? AND source=?",
                (call, source),
            ).fetchone()
        if not row:
            return None
        try:
            stamp = datetime.fromisoformat(str(row["updated_at"]).replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            age = (datetime.now(timezone.utc) - stamp.astimezone(timezone.utc)).total_seconds()
            if age > max(0, int(max_age_seconds)):
                return None
        except Exception:
            return None
        return str(row["payload"])

    def get_meta(self, local_id: str) -> dict[str, Any] | None:
        with self.lock:
            r = self.conn.execute("SELECT * FROM sync_meta WHERE local_id=?", (local_id,)).fetchone()
            return dict(r) if r else None

    def get_by_wavelog_id(self, wid: int) -> dict[str, Any] | None:
        with self.lock:
            r = self.conn.execute("SELECT * FROM sync_meta WHERE wavelog_id=?", (int(wid),)).fetchone()
            return dict(r) if r else None

    def version_snapshot(self, local_ids: Iterable[str] | None = None) -> dict[str, int]:
        """Capture local mutation versions before a remote sync starts."""
        with self.lock:
            if local_ids is None:
                rows = self.conn.execute("SELECT local_id,local_version FROM sync_meta")
            else:
                ids = [str(value) for value in local_ids if value]
                if not ids:
                    return {}
                rows = self.conn.execute(
                    f"SELECT local_id,local_version FROM sync_meta WHERE local_id IN ({','.join('?' for _ in ids)})", ids  # nosec B608
                )
            return {str(row["local_id"]): int(row["local_version"] or 0) for row in rows}

    def unchanged_since(self, local_id: str, snapshot_version: int | None) -> bool:
        if snapshot_version is None:
            return False
        meta = self.get_meta(local_id)
        return bool(meta and int(meta.get("local_version") or 0) == int(snapshot_version))

    def ensure_local(self, local_id: str, current_hash: str):
        now = utc_now_iso()
        with self.lock:
            r = self.conn.execute("SELECT * FROM sync_meta WHERE local_id=?", (local_id,)).fetchone()
            if not r:
                self.conn.execute(
                    "INSERT INTO sync_meta(local_id,status,local_version,created_at,updated_at) VALUES(?,'local_only',1,?,?)",
                    (local_id, now, now),
                )
                self.conn.execute(
                    "INSERT INTO sync_change_journal(local_id,operation,version,created_at) VALUES(?,'create',1,?)",
                    (local_id, now),
                )
            else:
                row = dict(r)
                if row["status"] == "synced" and row.get("last_synced_hash") and current_hash != row["last_synced_hash"]:
                    version = int(row.get("local_version") or 0) + 1
                    self.conn.execute(
                        "UPDATE sync_meta SET status='modified',local_version=?,updated_at=? WHERE local_id=?",
                        (version, now, local_id),
                    )
                    self.conn.execute(
                        "INSERT INTO sync_change_journal(local_id,operation,version,created_at) VALUES(?,'change',?,?)",
                        (local_id, version, now),
                    )
            self._commit()

    def mark_pending_delete(self, local_id: str):
        self.mark_pending_delete_many((local_id,))

    def mark_pending_delete_many(self, local_ids: Iterable[str]) -> int:
        requested = []
        seen = set()
        for value in local_ids:
            local_id = str(value or "").strip()
            if local_id and local_id not in seen:
                requested.append(local_id)
                seen.add(local_id)
        if not requested:
            return 0

        changed = 0
        now = utc_now_iso()
        with self.lock:
            for local_id in requested:
                r = self.conn.execute(
                    "SELECT wavelog_id,local_version FROM sync_meta WHERE local_id=?",
                    (local_id,),
                ).fetchone()
                if not r:
                    continue
                if r["wavelog_id"] is None:
                    self.conn.execute(
                        "INSERT INTO sync_change_journal(local_id,operation,version,created_at) VALUES(?,'delete',?,?)",
                        (local_id, max(1, int(r["local_version"] or 0) + 1), now),
                    )
                    self.conn.execute(
                        "DELETE FROM sync_meta WHERE local_id=?",
                        (local_id,),
                    )
                else:
                    version = int(r["local_version"] or 0) + 1
                    self.conn.execute(
                        "UPDATE sync_meta SET status='pending_delete',local_version=?,updated_at=? WHERE local_id=?",
                        (version, now, local_id),
                    )
                    self.conn.execute(
                        "INSERT INTO sync_change_journal(local_id,operation,version,created_at) VALUES(?,'delete',?,?)",
                        (local_id, version, now),
                    )
                changed += 1
            self._commit()
        return changed

    def stage_pending_apply(self, items: Iterable[tuple[str, int, str, str]]) -> None:
        """Persist (local_id, wavelog_id, local_hash, remote_hash) before an ADIF batch write."""
        now = utc_now_iso()
        with self.lock:
            self.conn.executemany(
                "INSERT OR REPLACE INTO sync_pending_apply(local_id,wavelog_id,local_hash,remote_hash,created_at) "
                "VALUES(?,?,?,?,?)",
                [(lid, int(wid), lh, rh, now) for lid, wid, lh, rh in items],
            )
            self._commit()

    def clear_pending_apply(self, local_ids: Iterable[str]) -> None:
        with self.lock:
            self.conn.executemany("DELETE FROM sync_pending_apply WHERE local_id=?", [(str(v),) for v in local_ids])
            self._commit()

    def _resolve_pending_apply(self, local_by_id: dict[str, dict[str, Any]], hash_for) -> None:
        """Finish a sync batch interrupted between ADIF write and status commit.

        If the ADIF already contains exactly the staged record, the link and
        baselines are applied (no re-upload, no false conflict).  Otherwise the
        write never happened and the staged row is simply discarded.
        """
        pending = self.conn.execute(
            "SELECT local_id,wavelog_id,local_hash,remote_hash FROM sync_pending_apply"
        ).fetchall()
        for local_id, wavelog_id, local_hash, remote_hash in pending:
            qso = local_by_id.get(local_id)
            if qso is not None and hash_for(qso) == local_hash:
                owner = self.conn.execute(
                    "SELECT local_id FROM sync_meta WHERE wavelog_id=?", (int(wavelog_id),)
                ).fetchone()
                if owner is None or owner[0] == local_id:
                    self.set_status(local_id, "synced", wavelog_id=int(wavelog_id),
                                    last_synced_hash=local_hash, remote_hash=remote_hash)
            self.conn.execute("DELETE FROM sync_pending_apply WHERE local_id=?", (local_id,))

    def reconcile_index(self, local_qsos: list[dict[str, Any]], *, scan_started: str | None = None):
        """Bulk equivalent of ensure_local() for every QSO plus orphan cleanup.

        One metadata read and one commit instead of one query/commit per QSO.
        ``scan_started`` (``utc_now_iso()`` taken before the scan) protects
        metadata rows created after that point: their QSO may have been
        saved after the snapshot and must not be treated as an orphan.
        """
        ids = {q["local_id"] for q in local_qsos if q.get("local_id")}
        now = utc_now_iso()
        # Hash outside the DB lock so other threads (UI) are not blocked; only
        # synced rows and staged sync writes need a hash comparison.
        with self.lock:
            need_hash = {
                str(r[0]) for r in self.conn.execute(
                    "SELECT local_id FROM sync_meta WHERE status='synced' AND last_synced_hash IS NOT NULL "
                    "UNION SELECT local_id FROM sync_pending_apply"
                ).fetchall()
            }
        hashes = {q["local_id"]: qso_hash(q) for q in local_qsos if q["local_id"] in need_hash}

        def hash_for(qso: dict[str, Any]) -> str:
            value = hashes.get(qso["local_id"])
            if value is None:  # row changed after the pre-read
                value = hashes[qso["local_id"]] = qso_hash(qso)
            return value

        local_by_id = {q["local_id"]: q for q in local_qsos}
        with self.lock:
            self._resolve_pending_apply(local_by_id, hash_for)
            # local_id -> [wavelog_id, status, last_synced_hash, local_version, created_at]
            rows: dict[str, list[Any]] = {  # read after pending resolution
                str(r[0]): [r[1], r[2], r[3], r[4], r[5]]
                for r in self.conn.execute(
                    "SELECT local_id,wavelog_id,status,last_synced_hash,local_version,created_at FROM sync_meta"
                ).fetchall()
            }
            for q in local_qsos:
                local_id = q["local_id"]
                row = rows.get(local_id)
                if row is None:
                    self.conn.execute(
                        "INSERT INTO sync_meta(local_id,status,local_version,created_at,updated_at) VALUES(?,'local_only',1,?,?)",
                        (local_id, now, now),
                    )
                    self.conn.execute(
                        "INSERT INTO sync_change_journal(local_id,operation,version,created_at) VALUES(?,'create',1,?)",
                        (local_id, now),
                    )
                    rows[local_id] = [None, "local_only", None, 1, now]
                elif row[1] == "synced" and row[2]:
                    if hash_for(q) != row[2] and not qso_hash_matches(row[2], q):
                        version = int(row[3] or 0) + 1
                        self.conn.execute(
                            "UPDATE sync_meta SET status='modified',local_version=?,updated_at=? WHERE local_id=?",
                            (version, now, local_id),
                        )
                        self.conn.execute(
                            "INSERT INTO sync_change_journal(local_id,operation,version,created_at) VALUES(?,'change',?,?)",
                            (local_id, version, now),
                        )
                        row[1] = "modified"
                        row[3] = version
            for local_id, (wavelog_id, status, _hash, _version, created_at) in rows.items():
                if local_id not in ids and status not in ("pending_delete",):
                    if scan_started is not None and created_at and str(created_at) >= scan_started:
                        continue  # created after the snapshot was taken
                    if wavelog_id is None:
                        self.conn.execute("DELETE FROM sync_meta WHERE local_id=?", (local_id,))
                    # A linked QSO missing from the current ADI scan is not an
                    # implicit delete request. The file may have been moved,
                    # damaged, or temporarily unreadable. Keep its metadata so
                    # SyncEngine can restore the local record from Wavelog.
                    # Only the explicit UI deletion path calls
                    # mark_pending_delete() and may delete remotely.
            self._commit()

    def set_status(self, local_id: str, status: str, *, wavelog_id: int | None = None,
                   last_synced_hash: str | None = None, remote_hash: str | None = None,
                   error: str | None = None):
        now = utc_now_iso()
        with self.lock:
            self.conn.execute(
                "INSERT OR IGNORE INTO sync_meta(local_id,status,created_at,updated_at) VALUES(?,?,?,?)",
                (local_id, status, now, now),
            )
            sets = ["status=?", "updated_at=?", "last_error=?"]
            vals: list[Any] = [status, now, error]
            if wavelog_id is not None:
                sets.append("wavelog_id=?"); vals.append(int(wavelog_id))
            if last_synced_hash is not None:
                sets.append("last_synced_hash=?"); vals.append(last_synced_hash)
                sets.append("last_synced_at=?"); vals.append(now)
            if remote_hash is not None:
                sets.append("remote_hash=?"); vals.append(remote_hash)
            vals.append(local_id)
            # Column fragments in sets are fixed literals above; every value remains parameterized.
            self.conn.execute(f"UPDATE sync_meta SET {','.join(sets)} WHERE local_id=?", vals)  # nosec B608
            self._commit()

    def delete_meta(self, local_id: str):
        with self.lock:
            r = self.conn.execute("SELECT wavelog_id FROM sync_meta WHERE local_id=?", (local_id,)).fetchone()
            if r and r["wavelog_id"] is not None:
                self.conn.execute("DELETE FROM qsl_meta WHERE wavelog_id=?", (int(r["wavelog_id"]),))
            self.conn.execute("DELETE FROM sync_meta WHERE local_id=?", (local_id,))
            self._commit()

    def get_qsl_status(self, wavelog_id: int | None) -> dict[str, Any]:
        if not wavelog_id:
            return {"qrz":"unknown","lotw":"unknown","eqsl":"unknown","clublog":"unknown","dcl":"unknown"}
        with self.lock:
            r = self.conn.execute("SELECT * FROM qsl_meta WHERE wavelog_id=?", (int(wavelog_id),)).fetchone()
            return dict(r) if r else {"qrz":"unknown","lotw":"unknown","eqsl":"unknown","clublog":"unknown","dcl":"unknown"}

    def qsl_status_map(self) -> dict[int, dict[str, Any]]:
        """All cached QSL rows keyed by Wavelog id (one query)."""
        with self.lock:
            return {
                int(r["wavelog_id"]): dict(r)
                for r in self.conn.execute("SELECT * FROM qsl_meta")
                if r["wavelog_id"] is not None
            }

    def set_qsl_status(self, wavelog_id: int, statuses: dict[str, str]):
        now = utc_now_iso()
        vals = [statuses.get(k, "unknown") for k in ("qrz","lotw","eqsl","clublog","dcl")]
        with self.lock:
            self.conn.execute(
                """INSERT INTO qsl_meta(wavelog_id,qrz,lotw,eqsl,clublog,dcl,updated_at) VALUES(?,?,?,?,?,?,?)
                   ON CONFLICT(wavelog_id) DO UPDATE SET qrz=excluded.qrz,lotw=excluded.lotw,
                   eqsl=excluded.eqsl,clublog=excluded.clublog,dcl=excluded.dcl,
                   updated_at=excluded.updated_at""",
                (int(wavelog_id), *vals, now),
            )
            self._commit()

    def delete_qsl_status(self, wavelog_id: int | None):
        if not wavelog_id:
            return
        with self.lock:
            self.conn.execute("DELETE FROM qsl_meta WHERE wavelog_id=?", (int(wavelog_id),))
            self._commit()

    def list_meta(self) -> list[dict[str, Any]]:
        with self.lock:
            # Plain tuples + zip are much cheaper than sqlite3.Row -> dict for
            # tens of thousands of rows (logbook refresh, full sync).
            cursor = self.conn.cursor()
            cursor.row_factory = None
            cursor.execute("SELECT * FROM sync_meta ORDER BY created_at")
            columns = [column[0] for column in cursor.description]
            return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def list_candidates(self) -> list[dict[str, Any]]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(
                "SELECT * FROM sync_meta WHERE status IN ('local_only','pending','modified','pending_delete','error') ORDER BY created_at"
            )]

    def list_new_upload_candidates(self) -> list[dict[str, Any]]:
        """Return only never-linked QSOs safe for a first automatic upload.

        Rows in ``error`` are deliberately excluded. A failed request may have
        reached Wavelog before the response was lost; the next full sync must
        link it safely instead of risking a duplicate blind retry.
        """
        with self.lock:
            return [dict(r) for r in self.conn.execute(
                "SELECT * FROM sync_meta WHERE wavelog_id IS NULL AND status IN ('local_only','pending') ORDER BY created_at"
            )]

    def xota_station_id_for_qso(self, local_id: str) -> int | None:
        with self.lock:
            exists = self.conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='xota_activation_qsos'"
            ).fetchone()
            if not exists:
                return None
            row = self.conn.execute(
                "SELECT station_id FROM xota_activation_qsos WHERE local_id=?", (local_id,),
            ).fetchone()
        return int(row[0]) if row and row[0] not in (None, "") else None

    def xota_station_ids(self) -> list[int]:
        with self.lock:
            exists = self.conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='xota_activation_qsos'"
            ).fetchone()
            if not exists:
                return []
            rows = self.conn.execute(
                "SELECT DISTINCT station_id FROM xota_activation_qsos WHERE station_id IS NOT NULL"
            ).fetchall()
        return sorted({int(row[0]) for row in rows})

    def bind_xota_remote_qso(self, station_id: int, local_id: str) -> None:
        with self.lock:
            exists = self.conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='xota_activations'"
            ).fetchone()
            if not exists:
                return
            row = self.conn.execute(
                "SELECT activation_uuid FROM xota_activations WHERE wavelog_station_id=? ORDER BY created_at DESC LIMIT 1",
                (int(station_id),),
            ).fetchone()
            if not row:
                return
            self.conn.execute(
                "INSERT INTO xota_activation_qsos(activation_uuid,local_id,station_id,created_at) VALUES(?,?,?,?) "
                "ON CONFLICT(local_id) DO UPDATE SET activation_uuid=excluded.activation_uuid,station_id=excluded.station_id",
                (str(row[0]), local_id, int(station_id), utc_now_iso()),
            )
            self._commit()


# ---------- Wavelog API ----------
class WavelogError(RuntimeError):
    def __init__(self, message: str = "", *, status: int | None = None):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class WavelogOnlineSettings:
    base_url: str
    token: str
    station_id: int
    auto_sync: bool = False
    auto_sync_delay_seconds: int = 300
    delta_sync_on_start: bool = False
    delta_sync_on_exit: bool = False

    @classmethod
    def migrate_delta_sync_setting(cls, get_setting, set_setting, *, legacy_key: str, delta_key: str) -> bool:
        """Copy a legacy automatic-sync preference to its delta successor once."""
        delta_value = get_setting(delta_key, None)
        if delta_value is not None:
            return False
        legacy_value = get_setting(legacy_key, "0")
        set_setting(delta_key, "1" if str(legacy_value or "0") == "1" else "0")
        return True

    @classmethod
    def migrate_automatic_sync_settings(cls, get_setting, set_setting) -> None:
        """Preserve historical automatic-sync choices while moving to delta keys."""
        cls.migrate_delta_sync_setting(
            get_setting, set_setting,
            legacy_key="full_sync_on_start", delta_key="delta_sync_on_start",
        )
        cls.migrate_delta_sync_setting(
            get_setting, set_setting,
            legacy_key="full_sync_on_exit", delta_key="delta_sync_on_exit",
        )

    @classmethod
    def migrate_shutdown_sync_setting(cls, get_setting, set_setting) -> bool:
        """Compatibility wrapper for callers that only migrate the exit switch."""
        return cls.migrate_delta_sync_setting(
            get_setting, set_setting,
            legacy_key="full_sync_on_exit", delta_key="delta_sync_on_exit",
        )

    @classmethod
    def from_storage(cls, get_setting, get_token) -> "WavelogOnlineSettings":
        raw_station_id = str(get_setting("station_profile_id", "0") or "0").strip()
        try:
            station_id = int(raw_station_id)
        except ValueError:
            station_id = 0
        raw_delay = str(get_setting("auto_sync_delay_seconds", "300") or "300").strip()
        try:
            auto_sync_delay_seconds = int(raw_delay)
        except ValueError:
            auto_sync_delay_seconds = 300
        auto_sync_delay_seconds = min(3600, max(60, auto_sync_delay_seconds))
        return cls(
            base_url=str(get_setting("wavelog_url", "") or "").strip(),
            token=str(get_token() or "").strip(),
            station_id=station_id,
            auto_sync=str(get_setting("auto_sync_online", "0") or "0") == "1",
            auto_sync_delay_seconds=auto_sync_delay_seconds,
            delta_sync_on_start=(
                str(get_setting("delta_sync_on_start", get_setting("full_sync_on_start", "0")) or "0")
                == "1"
            ),
            delta_sync_on_exit=(
                str(get_setting("delta_sync_on_exit", get_setting("full_sync_on_exit", "0")) or "0")
                == "1"
            ),
        )

    @property
    def configured(self) -> bool:
        return (
            self.base_url.startswith(("http://", "https://"))
            and bool(self.token)
            and self.station_id > 0
        )

    def should_auto_sync(self, *, online: bool, sync_busy: bool, candidate_count: int) -> bool:
        return self.configured and self.auto_sync and online and not sync_busy and candidate_count > 0


class WavelogClient:
    MAX_RESPONSE_BYTES = 16 * 1024 * 1024
    MAX_PAGE_SIZE = 500
    # A remote ``has_more`` flag is untrusted.  This remains far beyond a
    # practical logbook while putting a hard ceiling on a broken endpoint.
    MAX_QSO_PAGES = 100_000
    MAX_RETRIES = 3

    def __init__(self, base_url: str, token: str, timeout: int = 15):
        base = (base_url or "").strip().rstrip("/")
        if base.endswith("/index.php"):
            base = base[:-10]
        self.base = base
        self.token = (token or "").strip()
        self.timeout = timeout

    @staticmethod
    def _wait_for_retry(delay: float, cancel_event: threading.Event | None,
                        deadline: float | None) -> None:
        """Wait in short intervals so cancellation and a deadline remain responsive."""
        until = time.monotonic() + max(0.0, delay)
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise WavelogError("Synchronisierung wurde abgebrochen")
            now = time.monotonic()
            if deadline is not None and now >= deadline:
                raise WavelogError("Synchronisierungs-Deadline überschritten")
            remaining = until - now
            if remaining <= 0:
                return
            time.sleep(min(0.1, remaining))

    def _url(self, resource: str, ident: int | None = None, params: dict[str, Any] | None = None) -> str:
        url = f"{self.base}/index.php/api/v2/{resource}"
        if ident is not None:
            url += f"/{int(ident)}"
        if params:
            clean = {k: v for k, v in params.items() if v not in (None, "")}
            if clean:
                url += "?" + urllib.parse.urlencode(clean)
        return url

    def _request(self, method: str, resource: str, ident: int | None = None,
                 params: dict[str, Any] | None = None, payload: dict[str, Any] | None = None,
                 *, cancel_event: threading.Event | None = None,
                 deadline: float | None = None) -> dict[str, Any] | None:
        if not self.base.startswith(("http://", "https://")):
            raise WavelogError("Wavelog-URL muss mit http:// oder https:// beginnen")
        if not self.token:
            raise WavelogError("Kein Wavelog API-v2-Token eingetragen")
        data = None
        # Wavelog reads ``Authorization: Bearer`` and falls back to ``X-API-Key``.
        # Apache with PHP-FPM/CGI drops the Authorization header unless the
        # server sets ``CGIPassAuth On``; X-API-Key reaches PHP in that case.
        headers = {
            "Authorization": f"Bearer {self.token}",
            "X-API-Key": self.token,
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        }
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self._url(resource, ident, params), data=data, headers=headers, method=method)
        for attempt in range(self.MAX_RETRIES + 1):
            if cancel_event is not None and cancel_event.is_set():
                raise WavelogError("Synchronisierung wurde abgebrochen")
            if deadline is not None and time.monotonic() >= deadline:
                raise WavelogError("Synchronisierungs-Deadline überschritten")
            try:
                timeout = self.timeout if deadline is None else max(0.1, min(self.timeout, deadline - time.monotonic()))
                with secure_urlopen(req, timeout=timeout) as resp:
                    declared = resp.headers.get("Content-Length")
                    if declared:
                        try:
                            if int(declared) > self.MAX_RESPONSE_BYTES:
                                raise WavelogError("Wavelog-Antwort ist zu groß")
                        except ValueError as exc:
                            raise WavelogError("Wavelog-Antwort enthält eine ungültige Content-Length") from exc
                    raw = resp.read(self.MAX_RESPONSE_BYTES + 1)
                    if len(raw) > self.MAX_RESPONSE_BYTES:
                        raise WavelogError("Wavelog-Antwort ist zu groß")
                if not raw:
                    return None
                return json.loads(raw.decode("utf-8"))
            except urllib.error.HTTPError as e:
                if e.code == 429 and attempt < self.MAX_RETRIES:
                    try:
                        delay = min(30.0, max(0.0, float(e.headers.get("Retry-After", ""))))
                    except (TypeError, ValueError):
                        delay = min(30.0, float(2 ** attempt))
                    if deadline is not None and time.monotonic() + delay >= deadline:
                        raise WavelogError("Synchronisierungs-Deadline überschritten") from e
                    self._wait_for_retry(delay, cancel_event, deadline)
                    continue
                raw = e.read().decode("utf-8", errors="replace")
                try:
                    j = json.loads(raw)
                    error = j.get("error") if isinstance(j, dict) else None
                    if isinstance(error, dict):
                        code = str(error.get("code") or "").strip()
                        message = str(error.get("message") or "").strip()
                        details = error.get("details")
                        msg = f"{code}: {message}" if code and message else (message or code or raw)
                        if details not in (None, "", [], {}):
                            msg += " · " + json.dumps(details, ensure_ascii=False, separators=(",", ":"))
                    else:
                        msg = raw
                except Exception:
                    msg = raw or str(e)
                if e.code == 401 and "missing api token" in msg.lower():
                    msg += (" · Der Webserver hat das API-Token nicht an Wavelog weitergereicht. "
                            "Bei Apache mit PHP-FPM hilft in der Wavelog-.htaccess: CGIPassAuth On")
                raise WavelogError(f"HTTP {e.code}: {msg}", status=e.code) from e
            except urllib.error.URLError as e:
                if attempt < self.MAX_RETRIES:
                    self._wait_for_retry(min(8.0, float(2 ** attempt)), cancel_event, deadline)
                    continue
                raise WavelogError(f"Verbindung fehlgeschlagen: {e.reason}") from e
        raise WavelogError("Wavelog-Anfrage konnte nicht abgeschlossen werden")

    def token_info(self) -> dict[str, Any]:
        r = self._request("GET", "token") or {}
        return r.get("data") or {}

    def stations(self) -> list[dict[str, Any]]:
        r = self._request("GET", "station") or {}
        data = r.get("data") or []
        return data if isinstance(data, list) else []

    def get_station(self, station_id: int) -> dict[str, Any]:
        r = self._request("GET", "station", ident=int(station_id)) or {}
        return r.get("data") or {}

    def create_station(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Create a location through Wavelog API v2 (Wavelog >= 3.1.0)."""
        r = self._request("POST", "station", payload=payload) or {}
        return r.get("data") or {}

    def lookup_callsign(self, callsign: str, *, band: str = "", mode: str = "", include_callbook: bool = True,
                        date: str = "") -> dict[str, Any]:
        params = {
            "callsign": (callsign or "").strip().upper(),
            "detail": "full",
            "callbook": "true" if include_callbook else "false",
            "band": band,
            "mode": mode,
        }
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(date or "")):
            # Older Wavelog versions ignore unknown query parameters.
            params["date"] = date
        return self._request("GET", "lookup", params=params) or {}

    def iter_qso_pages(self, *, since_id: int = 0, qso_since: str | None = None, qso_until: str | None = None,
                       station_ids: Iterable[int] | None = None, cancel_event: threading.Event | None = None,
                       deadline: float | None = None, start_page: int = 1,
                       max_pages: int | None = None) -> Iterable[list[dict[str, Any]]]:
        """Yield bounded pages and reject untrusted pagination before looping.

        ``start_page`` makes a persisted, successfully committed page checkpoint
        resumable without retaining any remote rows in memory.  ``max_pages`` is
        primarily useful for callers that intentionally split a long baseline
        into batches; neither value can remove the global safety limit.
        """
        try:
            page = max(1, int(start_page))
        except (TypeError, ValueError) as exc:
            raise WavelogError("Ungültiger QSO-Seiten-Checkpoint") from exc
        try:
            requested_pages = self.MAX_QSO_PAGES if max_pages is None else max(1, int(max_pages))
        except (TypeError, ValueError) as exc:
            raise WavelogError("Ungültiges QSO-Seitenlimit") from exc
        page_limit = min(self.MAX_QSO_PAGES, requested_pages)
        yielded_pages = 0
        seen_pages: set[str] = set()
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise WavelogError("Synchronisierung wurde abgebrochen")
            if deadline is not None and time.monotonic() >= deadline:
                raise WavelogError("Synchronisierungs-Deadline überschritten")
            if yielded_pages >= page_limit:
                raise WavelogError("Wavelog-Paginierung überschreitet das Seitenlimit")
            station_filter = ",".join(str(int(value)) for value in (station_ids or []))
            params = {"since_id": since_id, "qso_since": qso_since, "qso_until": qso_until,
                      "station_id": station_filter, "page": page, "per_page": self.MAX_PAGE_SIZE}
            r = self._request("GET", "qso", params=params, cancel_event=cancel_event, deadline=deadline) or {}
            data = r.get("data") or []
            if not isinstance(data, list):
                raise WavelogError("Ungültige QSO-Seite von Wavelog")
            meta = r.get("meta") or {}
            signature = hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode("utf-8")).hexdigest()
            if meta.get("has_more") and (not data or signature in seen_pages):
                raise WavelogError("Wavelog-Paginierung liefert eine leere oder wiederholte Seite")
            seen_pages.add(signature)
            if data:
                yield data
                yielded_pages += 1
            if not meta.get("has_more"):
                break
            page += 1

    def list_qsos(self, *, since_id: int = 0, qso_since: str | None = None, qso_until: str | None = None,
                  station_ids: Iterable[int] | None = None, cancel_event: threading.Event | None = None,
                  deadline: float | None = None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for rows in self.iter_qso_pages(since_id=since_id, qso_since=qso_since, qso_until=qso_until,
                                        station_ids=station_ids, cancel_event=cancel_event, deadline=deadline):
            out.extend(rows)
        return out

    def _guard_page(self, page: int, meta: dict[str, Any], signature: str, seen: set[str],
                    cancel_event: threading.Event | None, deadline: float | None) -> None:
        """Shared safety checks for paged downloads with an untrusted ``has_more``."""
        if cancel_event is not None and cancel_event.is_set():
            raise WavelogError("Synchronisierung wurde abgebrochen")
        if deadline is not None and time.monotonic() >= deadline:
            raise WavelogError("Synchronisierungs-Deadline überschritten")
        if page > self.MAX_QSO_PAGES:
            raise WavelogError("Wavelog-Paginierung überschreitet das Seitenlimit")
        if meta.get("has_more") and signature in seen:
            raise WavelogError("Wavelog-Paginierung liefert eine leere oder wiederholte Seite")
        seen.add(signature)

    def export_qsos_adif(self, *, qso_since: str | None = None, qso_until: str | None = None,
                         station_ids: Iterable[int] | None = None, since_id: int = 0,
                         cancel_event: threading.Event | None = None,
                         deadline: float | None = None) -> list[dict[str, str]]:
        """Download the ADIF view (all fields), keyset-paged by Wavelog id.

        Wavelog orders the ADIF export by primary key and reports
        ``lastfetchedid``.  Continuing with ``since_id`` instead of page numbers
        cannot skip or repeat records while the remote log changes.
        """
        out: list[dict[str, str]] = []
        seen: set[str] = set()
        cursor = max(0, int(since_id or 0))
        station_filter = ",".join(str(int(value)) for value in (station_ids or []))
        for page in range(1, self.MAX_QSO_PAGES + 2):
            params = {"format": "adif", "qso_since": qso_since, "qso_until": qso_until,
                      "station_id": station_filter, "since_id": cursor or None, "page": 1, "per_page": 5000}
            r = self._request("GET", "qso", params=params, cancel_event=cancel_event, deadline=deadline) or {}
            data = r.get("data") or {}
            adif = data.get("adif") if isinstance(data, dict) else None
            meta = r.get("meta") or {}
            try:
                last = int((data or {}).get("lastfetchedid") or 0) if isinstance(data, dict) else 0
            except (TypeError, ValueError):
                last = 0
            self._guard_page(page, meta, f"{cursor}:{last}:{len(adif or '')}", seen, cancel_event, deadline)
            if adif:
                out.extend(parse_adif(adif))
            if not meta.get("has_more"):
                break
            if last <= cursor:
                raise WavelogError("Wavelog-ADIF-Export kommt nicht voran (lastfetchedid unverändert)")
            cursor = last
        return out

    def list_confirmations(
        self, *, station_ids: Iterable[int] | None = None,
        qso_since: str | None = None, qso_until: str | None = None,
        types: str = "lotw,eqsl,qrz,clublog",
    ) -> list[dict[str, Any]]:
        page = 1
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        station_filter = ",".join(str(int(value)) for value in (station_ids or []))
        while True:
            params = {
                "type": types, "station_id": station_filter,
                "qso_since": qso_since, "qso_until": qso_until,
                "page": page, "per_page": 1000,
            }
            r = self._request("GET", "confirmation", params=params) or {}
            data = r.get("data") or []
            meta = r.get("meta") or {}
            signature = hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode("utf-8")).hexdigest()
            self._guard_page(page, meta, signature, seen, None, None)
            if isinstance(data, list):
                out.extend(data)
            if not meta.get("has_more") or not data:
                break
            page += 1
        return out

    def get_qso(self, wid: int) -> dict[str, Any]:
        r = self._request("GET", "qso", ident=wid) or {}
        return r.get("data") or {}

    def create_qso(self, payload: dict[str, Any]) -> dict[str, Any]:
        r = self._request("POST", "qso", payload=payload) or {}
        return r.get("data") or {}

    def patch_qso(self, wid: int, payload: dict[str, Any]) -> dict[str, Any]:
        r = self._request("PATCH", "qso", ident=wid, payload=payload) or {}
        return r.get("data") or {}

    def delete_qso(self, wid: int):
        self._request("DELETE", "qso", ident=wid)

    def post_radio(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Upsert the live CAT state of one radio (scope radio:write)."""
        r = self._request("POST", "radio", payload=payload) or {}
        return r.get("data") or {}

    def contest_catalog(self) -> list[dict[str, Any]]:
        r = self._request("GET", "catalog", params={"topic": "contest"}) or {}
        data = r.get("data") or []
        return data if isinstance(data, list) else []

    def contests(self, station_ids: Iterable[int] | None = None) -> list[dict[str, Any]]:
        station_filter = ",".join(str(int(value)) for value in (station_ids or []))
        r = self._request("GET", "contest", params={"station_id": station_filter}) or {}
        data = r.get("data") or []
        return data if isinstance(data, list) else []

    def get_contest(self, contest_session_id: int) -> dict[str, Any]:
        r = self._request("GET", "contest", ident=int(contest_session_id)) or {}
        return r.get("data") or {}

    def create_contest(self, payload: dict[str, Any]) -> dict[str, Any]:
        r = self._request("POST", "contest", payload=payload) or {}
        return r.get("data") or {}

    def patch_contest(self, contest_session_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        r = self._request("PATCH", "contest", ident=int(contest_session_id), payload=payload) or {}
        return r.get("data") or {}


def _status_from_adif(fields: dict[str, str], sent_names: tuple[str, ...], rcvd_names: tuple[str, ...]) -> str:
    def values(names):
        return [(fields.get(n) or "").strip().upper() for n in names if n in fields]
    rvals = values(rcvd_names)
    if any(v in ("Y", "V") for v in rvals):
        return "confirmed"
    svals = values(sent_names)
    if any(v in ("Y", "V") for v in svals):
        return "sent"
    if any(v in ("Q", "M", "R") for v in svals):
        return "pending"
    if svals and all(v in ("N", "") for v in svals):
        return "none"
    return "unknown"


def service_statuses_from_adif(fields: dict[str, str]) -> dict[str, str]:
    return {
        "lotw": _status_from_adif(fields, ("LOTW_QSL_SENT",), ("LOTW_QSL_RCVD",)),
        "eqsl": _status_from_adif(fields, ("EQSL_QSL_SENT",), ("EQSL_QSL_RCVD",)),
        "qrz": _status_from_adif(
            fields,
            ("QRZCOM_QSO_UPLOAD_STATUS", "QRZ_QSO_UPLOAD_STATUS"),
            ("QRZCOM_QSL_RCVD", "QRZ_QSL_RCVD", "QRZCOM_QSO_DOWNLOAD_STATUS"),
        ),
        "clublog": _status_from_adif(fields, ("CLUBLOG_QSO_UPLOAD_STATUS",), ()),
        "dcl": _status_from_adif(fields, ("DCL_QSL_SENT",), ("DCL_QSL_RCVD",)),
    }


def _remote_status_key(remote: dict[str, Any]) -> tuple[str, str, str, str]:
    call = str(remote.get("call") or "").upper()
    dt = str(remote.get("qso_date") or "")
    date = dt[:10].replace("-", "")
    timepart = ""
    if " " in dt:
        timepart = dt.split(" ",1)[1].replace(":", "")[:6]
    band = str(remote.get("band") or "").upper()
    return call, date, timepart, band


def _adif_status_key(fields: dict[str, str]) -> tuple[str, str, str, str]:
    return (
        str(fields.get("CALL") or "").upper(),
        str(fields.get("QSO_DATE") or "").replace("-", "")[:8],
        (str(fields.get("TIME_ON") or "").replace(":", "") + "000000")[:6],
        str(fields.get("BAND") or "").upper(),
    )

# ADIF 3.1.8 PROP_MODE enumeration; Wavelog 3.2.6 rejects any other value
# (config adif_propmodes + input_validation_helper::valid_prop_mode).
ADIF_PROP_MODES = frozenset({
    "AS", "AUE", "AUR", "BS", "ECH", "EME", "ES", "F2", "FAI", "GWAVE", "INTERNET", "ION", "IRL",
    "LOS", "MS", "RPT", "RS", "SAT", "TEP", "TR",
})
_WAVELOG_GRID_RE = {
    2: re.compile(r"[A-R]{2}"), 4: re.compile(r"[A-R]{2}[0-9]{2}"),
    6: re.compile(r"[A-R]{2}[0-9]{2}[A-X]{2}"), 8: re.compile(r"[A-R]{2}[0-9]{2}[A-X]{2}[0-9]{2}"),
    10: re.compile(r"[A-R]{2}[0-9]{2}[A-X]{2}[0-9]{2}[A-X]{2}"),
}
_WAVELOG_SAT_MODE_RE = re.compile(r"[A-Z](?:/?[A-Z])?")


def wavelog_single_grid_ok(value: Any) -> bool:
    """One Maidenhead locator as Wavelog 3.2.6 ``valid_grid()`` accepts it for PATCH."""
    grid = re.sub(r"\s+", "", str(value or "")).upper()
    pattern = _WAVELOG_GRID_RE.get(len(grid))
    return bool(pattern and pattern.fullmatch(grid))


def wavelog_sat_mode_ok(value: Any) -> bool:
    """SAT_MODE as Wavelog 3.2.6 ``valid_sat_mode()`` accepts it (``U/V``, ``VU``, ``B``)."""
    return bool(_WAVELOG_SAT_MODE_RE.fullmatch(str(value or "").strip().upper()))


def wavelog_prop_mode(value: Any) -> str:
    """Upper-case PROP_MODE if it is an ADIF enumeration value, else ``""``.

    Wavelog 3.2.6 rejects a QSO (create) or PATCH with any other value with
    HTTP 400; the logger cannot edit PROP_MODE, so such a QSO could never be
    uploaded.  The local value is kept, it is only not sent.
    """
    mode = str(value or "").strip().upper()
    return mode if mode in ADIF_PROP_MODES else ""


def local_to_wavelog(q: dict[str, Any], station_profile_id: int, *, include_operator: bool = False) -> dict[str, Any]:
    freq_hz = None
    if q.get("freq") not in (None, ""):
        try:
            freq_hz = int(round(float(q["freq"]) * 1_000_000))
        except Exception:
            freq_hz = None
    p: dict[str, Any] = {
        "station_profile_id": int(station_profile_id),
        "call": (q.get("call") or "").upper(),
        "band": q.get("band"),
        "mode": q.get("mode"),
        "qso_date": q.get("qso_date"),
        "time_on": q.get("time_on"),
        "freq": freq_hz,
        "rst_sent": q.get("rst_sent") or None,
        "rst_rcvd": q.get("rst_rcvd") or None,
        "gridsquare": q.get("gridsquare") or None,
        "name": q.get("name") or None,
        "qth": q.get("qth") or None,
        "comment": q.get("comment") or None,
        "notes": q.get("notes") or None,
        "tx_pwr": float(q["tx_pwr"]) if q.get("tx_pwr") not in (None, "") else None,
        "pota_ref": q.get("pota_ref") or None,
        "sota_ref": q.get("sota_ref") or None,
        "wwff_ref": q.get("wwff_ref") or None,
        "srx": int(q["srx"]) if str(q.get("srx") or "").strip().isdigit() else None,
        "stx": int(q["stx"]) if str(q.get("stx") or "").strip().isdigit() else None,
        "srx_string": q.get("srx_string") or None,
        "stx_string": q.get("stx_string") or None,
        "prop_mode": wavelog_prop_mode(q.get("prop_mode")) or None,
        # Wavelog derives the end date itself (next day when time_off < time_on).
        "time_off": str(q.get("time_off") or "").replace(":", "")[:6] or None,
    }
    extra = _clean_adif_extra(q.get("adif_extra"))
    for name in WAVELOG_EXTRA_FIELDS:
        value = str(extra.get(name) or "").strip()
        if name == "SAT_MODE" and value and not wavelog_sat_mode_ok(value):
            # Wavelog 3.2.6 rejects the whole QSO/PATCH for it; keep it local only.
            continue
        if value:
            p[name.lower()] = value
    # OPERATOR is especially important for club/special callsigns. Wavelog
    # accepts it when creating a QSO; for member-scoped club tokens Wavelog
    # intentionally overwrites it with the acting member. PATCH does not
    # document OPERATOR as an editable field, so only include it on create.
    if include_operator and q.get("operator_call"):
        p["operator"] = str(q.get("operator_call") or "").upper()
    # API v2 accepts any valid ADIF field name when creating a QSO. CONTEST_ID
    # is therefore sent on create/import, but not on PATCH because it is not in
    # Wavelog's documented PATCH field allow-list.
    if include_operator and q.get("contest_id"):
        p["contest_id"] = str(q.get("contest_id") or "").upper()
    # Space weather indices (SFI, A_INDEX, K_INDEX; filled by the logger's
    # Funkwetter feature or present in an imported ADIF).  Wavelog API v2
    # passes unknown keys of a create to Logbook_model::import (COL_SFI,
    # COL_A_INDEX, COL_K_INDEX); PATCH has no such editable fields and the
    # JSON object does not return them, so they are sent on create only and
    # never enter qso_hash()/remote_hash().  Out-of-range values stay local.
    if include_operator:
        for name, upper in SPACE_WEATHER_CREATE_FIELDS:
            text = str(extra.get(name) or "").strip()
            if text.isascii() and text.isdigit() and len(text) <= 3 and int(text) <= upper:
                p[name.lower()] = int(text)
    return {k: v for k, v in p.items() if v is not None}



# Fields the logger lets the user edit and Wavelog's PATCH accepts.  When such
# a field is empty locally it is sent as "" so a deletion reaches Wavelog.
# Not included: tx_pwr (older versions could blank it locally) and the extra
# ADIF fields (not editable in the logger UI).
PATCH_CLEARABLE_FIELDS = (
    "comment", "name", "qth", "notes", "gridsquare", "rst_sent", "rst_rcvd",
    "pota_ref", "sota_ref", "wwff_ref", "srx_string", "stx_string",
)


def local_patch_payload(q: dict[str, Any], station_profile_id: int,
                        remote: dict[str, Any] | None = None) -> dict[str, Any]:
    """PATCH body: changed values plus explicit clears; keeps Wavelog's end time.

    Wavelog resets COL_TIME_OFF to time_on when a PATCH carries qso_date and
    time_on without time_off.  If the local end time is unknown and the start
    is unchanged, the date/time pair is therefore left out.
    """
    payload = local_to_wavelog(q, station_profile_id)
    for key in PATCH_CLEARABLE_FIELDS:
        if key not in payload and key in q:
            payload[key] = ""
    # Wavelog 3.2.6 rejects the whole PATCH (HTTP 400) for a gridsquare that
    # is not one single locator (2-10 chars).  Such a value (typo, VUCC list)
    # cannot be stored there anyway; leave it out so the rest of the edit
    # still arrives.  The local value stays untouched.
    grid = str(payload.get("gridsquare") or "").strip()
    if grid and not wavelog_single_grid_ok(grid):
        payload.pop("gridsquare", None)
    # Sending station_profile_id moves the QSO.  Since Wavelog 3.2.6 a move
    # also rewrites MY_GRIDSQUARE, MY_*_REF, MY_SIG, MY_CITY, STATION_CALLSIGN,
    # DXCC/zones of the QSO with the location's CURRENT values, even when the
    # id is unchanged.  Only send it for a real move to another location.
    target = payload.pop("station_profile_id", None)
    remote_station = remote_station_profile_id(remote) if remote is not None else None
    if target is not None and remote_station is not None and remote_station != int(target):
        payload["station_profile_id"] = int(target)
    if remote is not None and not str(q.get("time_off") or "").strip():
        rq = remote_to_local(remote, {})
        same_start = (
            str(rq.get("qso_date") or "") == str(q.get("qso_date") or "")
            and str(rq.get("time_on") or "")[:4] == str(q.get("time_on") or "")[:4]
        )
        if same_start:
            payload.pop("qso_date", None)
            payload.pop("time_on", None)
            payload.pop("time_off", None)
    return payload

# (local key, Wavelog JSON key, upper-case).  A field is only mapped when the
# JSON object contains its key: Wavelog's compact QSO object omits several
# fields (country, cont, ...).  Mapping an absent key to "" would blank the
# local value when the remote record is merged into the local one.
_REMOTE_TEXT_FIELDS: tuple[tuple[str, str, bool], ...] = (
    ("rst_sent", "rst_sent", False), ("rst_rcvd", "rst_rcvd", False),
    ("gridsquare", "gridsquare", True), ("country", "country", False), ("cont", "cont", True),
    ("cqz", "cqz", False), ("ituz", "ituz", False), ("name", "name", False), ("qth", "qth", False),
    ("comment", "comment", False), ("notes", "notes", False),
    ("pota_ref", "pota_ref", False), ("sota_ref", "sota_ref", False), ("wwff_ref", "wwff_ref", False),
    ("stx", "stx", False), ("srx", "srx", False), ("stx_string", "stx_string", False),
    ("srx_string", "srx_string", False), ("prop_mode", "prop_mode", True),
)

# Wavelog 3.2.6 added these to the JSON QSO object (read-only there: set on
# create, not changeable via PATCH; tx_pwr is PATCH-able but never cleared by
# the logger).  Up to 3.2.5 they only came from the ADIF export, and only
# when non-empty.  They keep that meaning: a value fills/updates the local
# QSO, an empty value never clears local data the logger cannot send back.
# Exception: TX power that was set in Wavelog at the last sync against
# >= 3.2.6 (marked remote baseline) and is empty now was cleared there and is
# cleared locally too -- decided in SyncEngine.sync() and, when the user picks
# "take Wavelog's version" for a conflict, in resolve_conflict().
_REMOTE_FILL_FIELDS: tuple[tuple[str, str, bool], ...] = (
    ("operator_call", "operator", True), ("contest_id", "contest_id", True), ("tx_pwr", "tx_pwr", False),
)

# JSON keys that entered Wavelog's QSO object with 3.2.6 and are part of the
# sync hash.  Remote baselines stored against 3.2.5 or older lack them; see
# remote_hash_matches().
_JSON_KEYS_NEW_IN_WAVELOG_326 = ("tx_pwr", "operator", "contest_id")


def _compact_number(value: Any) -> str:
    """``100.0`` (Wavelog 3.2.6 sends TX_PWR as JSON float) -> ``"100"``."""
    text = str(value).strip()
    try:
        number = float(text)
    except (TypeError, ValueError):
        return text
    if number != number or number in (float("inf"), float("-inf")):
        return text
    if number.is_integer():
        return str(int(number))
    return f"{number:.3f}".rstrip("0").rstrip(".")


def _split_wavelog_datetime(value: Any) -> tuple[str, str]:
    """``"2026-12-07 12:34:56"`` -> (``"2026-12-07"``, ``"123456"``); ("", "") if invalid."""
    text = str(value or "").strip()
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?", text)
    if not m or m.group(1).startswith("0000"):
        return "", ""
    return m.group(1), f"{m.group(2)}{m.group(3)}{m.group(4) or '00'}"


def remote_to_local(r: dict[str, Any], station: dict[str, Any] | None = None) -> dict[str, Any]:
    qdt = str(r.get("qso_date") or "")
    if " " in qdt:
        date, tm = qdt.split(" ", 1)
        time_on = tm.replace(":", "")[:6]
    else:
        date = qdt[:10]
        time_on = str(r.get("time_on") or "").replace(":", "")[:6]
    freq_mhz = ""
    if r.get("freq") not in (None, ""):
        try:
            freq_mhz = f"{float(r['freq']) / 1_000_000:.6f}".rstrip("0").rstrip(".")
        except Exception:
            pass
    st = station or {}
    out: dict[str, Any] = {
        "local_id": str(uuid.uuid4()),
        "call": str(r.get("call") or "").upper(),
        "band": str(r.get("band") or ""),
        "mode": str(r.get("submode") or r.get("mode") or "").upper(),
        "freq": freq_mhz,
        "qso_date": date,
        "time_on": time_on,
    }
    for local_key, remote_key, upper in _REMOTE_TEXT_FIELDS:
        if remote_key in r:
            value = str(r.get(remote_key) or "")
            out[local_key] = value.upper() if upper else value
    for local_key, remote_key, upper in _REMOTE_FILL_FIELDS:
        value = str(r.get(remote_key) if r.get(remote_key) is not None else "").strip()
        if value:
            if remote_key == "tx_pwr":
                value = _compact_number(value)
            out[local_key] = value.upper() if upper else value
    # End of the QSO.  ``time_off`` + ``qso_date_off`` (YYYY-MM-DD) come from
    # the ADIF export (see _enrich_remote_identity_from_adif).  Wavelog 3.2.6
    # also returns ``qso_date_off`` in its JSON object, but as the full
    # COL_TIME_OFF datetime ("YYYY-MM-DD HH:MM:SS"); split it, never store it
    # as an ADIF date.
    date_off, time_from_json = _split_wavelog_datetime(r.get("qso_date_off"))
    if r.get("time_off"):
        out["time_off"] = str(r.get("time_off"))
        if date_off:
            out["qso_date_off"] = date_off
        elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(r.get("qso_date_off") or "").strip()):
            out["qso_date_off"] = str(r.get("qso_date_off")).strip()
    elif date_off:
        out["qso_date_off"] = date_off
        out["time_off"] = time_from_json
    elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(r.get("qso_date_off") or "").strip()):
        out["qso_date_off"] = str(r.get("qso_date_off")).strip()
    if "station_callsign" in r or st.get("callsign"):
        out["station_call"] = str(r.get("station_callsign") or st.get("callsign") or "").upper()
    if st:
        out.update({
            "my_gridsquare": str(st.get("gridsquare") or "").upper(),
            "my_qth": st.get("city") or "",
            "my_pota_ref": st.get("pota") or "",
            "my_sota_ref": st.get("sota") or "",
            "my_wwff_ref": st.get("wwff") or "",
        })
    extra: dict[str, str] = {}
    for name in WAVELOG_EXTRA_FIELDS:
        key = name.lower()
        if key in r:
            value = r.get(key)
            extra[name] = "" if value is None else str(value)
    if extra:
        # Empty values are kept here on purpose: merge_qso_records() treats
        # them as "cleared in Wavelog"; writing drops empty ADIF fields.
        out["adif_extra"] = extra
    return out


# Remote baselines computed from a Wavelog >= 3.2.6 JSON object carry a
# schema marker: "wl326p:<sha>" (TX power was set in Wavelog) or
# "wl326-:<sha>" (TX power empty there).  With the marker an empty
# tx_pwr/operator/contest_id in the baseline is known to be really empty in
# Wavelog, so "empty -> value" and "value -> cleared" are real remote edits.
# Unmarked baselines (stored against 3.2.5 or older, where the JSON object
# lacked these keys) keep the tolerance of remote_hash_matches().
#
# A third part carries the "core" hash of the same object without tx_pwr:
# "wl326p:<sha>:<core sha>".  It is compared when the server no longer sends
# tx_pwr (downgrade or switch to a server older than 3.2.6), so such a server
# does not make every marked QSO look changed in Wavelog.  Baselines in the
# two-part format (only ever written by unreleased test builds) are still
# understood; they compare strictly and are rewritten by the next sync.
_REMOTE_HASH_326_PREFIX = "wl326"


def _is_wavelog_326_object(r: dict[str, Any]) -> bool:
    """True for a JSON QSO object of Wavelog >= 3.2.6 (it always carries the tx_pwr key).

    ``tx_pwr`` is the reliable indicator: up to 3.2.5 it was neither in the
    JSON object nor added by the ADIF enrichment (operator/contest_id were).
    """
    return isinstance(r, dict) and "tx_pwr" in r


def _remote_hash_body(r: dict[str, Any]) -> str:
    return qso_hash(remote_to_local(r, {}))


def _split_remote_hash_parts(stored: str | None) -> tuple[bool, bool, str, str]:
    text = str(stored or "")
    if text.startswith(_REMOTE_HASH_326_PREFIX) and ":" in text:
        flags, _, rest = text[len(_REMOTE_HASH_326_PREFIX):].partition(":")
        body, _, core = rest.partition(":")
        return True, "p" in flags, body, core
    return False, False, text, ""


def split_remote_hash(stored: str | None) -> tuple[bool, bool, str]:
    """``stored`` -> (3.2.6 schema, TX power was set in Wavelog, plain hash).

    The plain hash is the full one; the optional core hash (third part, see
    ``remote_hash``) is returned by ``remote_hash_core``.
    """
    marked, had_power, body, _core = _split_remote_hash_parts(stored)
    return marked, had_power, body


def remote_hash_core(stored: str | None) -> str:
    """Core hash (without tx_pwr) of a marked baseline; "" if absent."""
    marked, _had_power, _body, core = _split_remote_hash_parts(stored)
    return core if marked else ""


def wavelog_power_cleared(r: dict[str, Any]) -> bool:
    """True when a Wavelog >= 3.2.6 JSON QSO says TX power is empty.

    Older servers do not send the key at all; their silence means "unknown",
    never "cleared".
    """
    return isinstance(r, dict) and "tx_pwr" in r and not str(
        r.get("tx_pwr") if r.get("tx_pwr") is not None else ""
    ).strip()


def remote_hash(r: dict[str, Any]) -> str:
    body = _remote_hash_body(r)
    if not _is_wavelog_326_object(r):
        return body
    has_power = bool(str(r.get("tx_pwr") if r.get("tx_pwr") is not None else "").strip())
    core = _remote_hash_body({k: v for k, v in r.items() if k != "tx_pwr"}) if has_power else body
    return f"{_REMOTE_HASH_326_PREFIX}{'p' if has_power else '-'}:{body}:{core}"


def remote_hash_unmarked(r: dict[str, Any]) -> str:
    """Baseline without the 3.2.6 marker: the upgrade adoption is still pending."""
    return _remote_hash_body(r)


def legacy_remote_hash_v010(r: dict[str, Any]) -> str:
    return legacy_qso_hash_v010(remote_to_local(r, {}))


def remote_hash_matches(stored: str | None, r: dict[str, Any]) -> bool:
    """Schema-tolerant comparison, see ``qso_hash_matches``.

    Wavelog 3.2.6 added tx_pwr (plus operator/contest_id, which older
    versions only exposed through the ADIF export) to the JSON QSO object.
    A remote baseline stored against an older server lacks them; without this
    tolerance every linked QSO with a TX power would count as "changed in
    Wavelog" after the server upgrade (mass rewrite, conflicts for QSOs with
    a pending local edit).

    The tolerance applies ONLY to unmarked baselines (see remote_hash()).  A
    baseline stored from a 3.2.6 object is compared strictly, so a value
    added or cleared in Wavelog is a remote change.  For an unmarked baseline
    that matched, SyncEngine adopts Wavelog's tx_pwr/operator/contest_id once
    (``_adopt_wavelog_326_fields``) before it stores the marked hash.
    """
    if not stored:
        return False
    marked, _had_power, body, core = _split_remote_hash_parts(stored)
    if marked:
        if core and not _is_wavelog_326_object(r):
            # Server older than 3.2.6 again: it cannot show tx_pwr, compare
            # everything else.
            return qso_hash_matches(core, remote_to_local(r, {}))
        return qso_hash_matches(body, remote_to_local(r, {}))
    if qso_hash_matches(stored, remote_to_local(r, {})):
        return True
    without_power = {k: v for k, v in r.items() if k != "tx_pwr"}
    if qso_hash_matches(stored, remote_to_local(without_power, {})):
        return True
    without_new = {k: v for k, v in r.items() if k not in _JSON_KEYS_NEW_IN_WAVELOG_326}
    return qso_hash_matches(stored, remote_to_local(without_new, {}))


def remote_station_profile_id(remote: dict[str, Any]) -> int | None:
    """Read Wavelog's station-location id without assuming one JSON spelling."""
    for key in ("station_profile_id", "station_id"):
        value = remote.get(key)
        try:
            if value not in (None, ""):
                return int(value)
        except (TypeError, ValueError):
            continue
    for key in ("station_profile", "station"):
        value = remote.get(key)
        if isinstance(value, dict):
            try:
                return int(value.get("id"))
            except (TypeError, ValueError):
                pass
    return None


def remote_qsos_for_station(
    remote_rows: Iterable[dict[str, Any]], station_profile_id: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split QSO rows into the selected station location and everything else.

    Wavelog's QSO list is token-scoped, not necessarily station-scoped. Importing
    rows without checking their station id mixes multiple station logbooks into
    one local logger profile. Unknown rows are deliberately out of scope: data
    safety is more important than guessing.
    """
    selected = int(station_profile_id)
    scoped: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    for row in remote_rows:
        (scoped if remote_station_profile_id(row) == selected else excluded).append(row)
    return scoped, excluded


@dataclass
class SyncSummary:
    pushed: int = 0
    patched: int = 0
    deleted: int = 0
    pulled: int = 0
    linked: int = 0
    remote_updated: int = 0
    remote_deleted: int = 0
    conflicts: int = 0
    errors: int = 0
    qsl_updated: int = 0
    qsl_errors: int = 0
    scope_skipped: int = 0
    # Remote deletions that were NOT applied locally because unusually many
    # linked QSOs were missing at once (see SyncEngine.MASS_DELETE_*).
    deletions_withheld: int = 0
    # Linked QSOs absent from the list but still present when fetched by id.
    deletion_false_alarms: int = 0
    # Local QSOs whose lost ADIF fields were restored from Wavelog (v0.23 upgrade).
    fields_restored: int = 0
    # Local QSOs that took TX power/operator/contest ID from Wavelog once
    # after its upgrade to 3.2.6 (values the older JSON object did not show;
    # not an edit made in Wavelog, so not counted as remote_updated).
    fields_adopted: int = 0


@dataclass
class ContestSyncSummary:
    available: bool = True
    created: int = 0
    updated: int = 0
    pulled: int = 0
    linked: int = 0
    skipped: int = 0
    errors: int = 0
    history_imported: int = 0
    reason: str = ""


def _contest_exchange_fields(preset: dict[str, Any]) -> list[str]:
    fields: list[str] = []
    if preset.get("use_serial"):
        fields.append("serial")
    if preset.get("use_grid"):
        fields.append("gridsquare")
    if preset.get("use_text"):
        fields.append("exchange")
    return fields or ["serial"]


def valid_contest_adif_name(value: object) -> bool:
    name = str(value or "").strip().upper()
    return bool(
        not name.isdigit()
        and re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{1,63}", name)
        and re.search(r"[A-Z]", name)
    )


def _contest_preset_from_remote(remote: dict[str, Any], existing: dict[str, Any] | None = None) -> dict[str, Any]:
    preset = dict(existing or {})
    settings = remote.get("settings") if isinstance(remote.get("settings"), dict) else {}
    exchange = settings.get("exchangefields") if isinstance(settings.get("exchangefields"), list) else ["serial"]
    contest = str(remote.get("contest") or "").strip().upper()
    start = str(remote.get("time_start") or "")
    label = str(remote.get("contest_name") or contest or "Contest").strip()
    if not existing:
        label = f"{label} · {start[:16]}" if start else label
    preset.update({
        "name": str(preset.get("name") or label), "contest_id": contest,
        "use_serial": "serial" in exchange, "use_grid": "gridsquare" in exchange,
        "use_text": "exchange" in exchange, "time_start": start,
        "time_end": str(remote.get("time_end") or ""), "comment": str(remote.get("comment") or ""),
        "station_id": int(remote.get("station_id") or 0),
        "wavelog_session_id": int(remote.get("id") or 0),
        "wavelog_updated_at": str(remote.get("updated_at") or ""),
        "sync_dirty": False, "sync_enabled": True,
        "serial_per_band": bool(settings.get("serial_per_band", False)),
        "serial_scope": str(settings.get("serial_scope") or "station"),
    })
    preset.setdefault("start_serial", 1)
    preset.setdefault("freq", "")
    preset.setdefault("band", "2m")
    preset.setdefault("mode", "SSB")
    preset.setdefault("rst_default", "59")
    preset.setdefault("sent_exchange", "")
    return preset


class ContestSyncEngine:
    """Mirrors Wavelog contest sessions without making local logging depend on it."""

    def __init__(self, store: LogStore, db: MetadataDB, client: WavelogClient):
        self.store, self.db, self.client = store, db, client

    def _load_presets(self) -> list[dict[str, Any]]:
        try:
            rows = json.loads(self.db.get_setting("contest_presets", "[]") or "[]")
            return [dict(row) for row in rows if isinstance(row, dict)]
        except Exception:
            return []

    def _merge_qso_history(self, presets: list[dict[str, Any]], summary: ContestSyncSummary) -> list[dict[str, Any]]:
        """Recover selectable contests from synchronized ADIF CONTEST_ID data.

        Released Wavelog versions can synchronize the QSO fields even when
        their contest-session API is not present yet. Grouping by ADIF name
        and year mirrors Wavelog's "Import Historical Contests" fallback and
        keeps the desktop contest chooser useful without pretending that a
        server-side session was created.
        """
        groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for qso in self.store.scan():
            contest = str(qso.get("contest_id") or "").strip().upper()
            date = str(qso.get("qso_date") or "")[:10]
            if not contest or len(date) < 4:
                continue
            groups.setdefault((contest, date[:4]), []).append(qso)

        for (contest, year), qsos in sorted(groups.items()):
            local_ids = [str(qso.get("local_id")) for qso in qsos if qso.get("local_id")]
            existing = next((
                row for row in presets
                if str(row.get("contest_id") or "").upper() == contest
                and (str(row.get("time_start") or "")[:4] in ("", year))
            ), None)
            if existing is not None:
                merged_ids = list(existing.get("local_qso_ids") or [])
                for local_id in local_ids:
                    if local_id not in merged_ids:
                        merged_ids.append(local_id)
                existing["local_qso_ids"] = merged_ids
                continue

            ordered = sorted(qsos, key=lambda q: (str(q.get("qso_date") or ""), str(q.get("time_on") or "")))
            first, last = ordered[0], ordered[-1]
            first_time = (str(first.get("time_on") or "000000") + "000000")[:6]
            last_time = (str(last.get("time_on") or "235959") + "235959")[:6]
            modes = [str(q.get("mode") or "") for q in ordered if q.get("mode")]
            bands = [str(q.get("band") or "") for q in ordered if q.get("band")]
            presets.append({
                "name": f"{contest} · {year}", "contest_id": contest,
                "time_start": f"{str(first.get('qso_date'))[:10]} {first_time[:2]}:{first_time[2:4]}:{first_time[4:6]}",
                "time_end": f"{str(last.get('qso_date'))[:10]} {last_time[:2]}:{last_time[2:4]}:{last_time[4:6]}",
                "comment": "Aus synchronisierten Wavelog-QSOs rekonstruiert",
                "use_serial": any(str(q.get("stx") or "").strip() for q in ordered),
                "use_grid": any(str(q.get("gridsquare") or "").strip() for q in ordered),
                "use_text": any(str(q.get("stx_string") or "").strip() for q in ordered),
                "start_serial": 1, "sent_exchange": "", "freq": "",
                "band": max(set(bands), key=bands.count) if bands else "2m",
                "mode": max(set(modes), key=modes.count) if modes else "SSB",
                "rst_default": "59", "local_qso_ids": local_ids,
                "sync_dirty": False, "sync_enabled": True,
                "session_source": "qso_history",
            })
            summary.history_imported += 1
        return presets

    @staticmethod
    def _catalog_from_presets(presets: list[dict[str, Any]]) -> list[dict[str, Any]]:
        values: dict[str, dict[str, Any]] = {}
        for preset in presets:
            contest = str(preset.get("contest_id") or "").strip().upper()
            if contest and not contest.isdigit():
                values.setdefault(contest, {"adif_name": contest, "name": contest, "source": "local"})
        return [values[key] for key in sorted(values)]

    def _link_pending_presets(self, presets: list[dict[str, Any]], summary: ContestSyncSummary) -> None:
        """Attach already-uploaded local QSOs to their Wavelog contest session."""
        for preset in presets:
            remote_id = int(preset.get("wavelog_session_id") or 0)
            if not remote_id:
                continue
            qso_ids: list[int] = []
            for local_id in preset.get("local_qso_ids") or []:
                meta = self.db.get_meta(str(local_id))
                if meta and meta.get("wavelog_id"):
                    qso_ids.append(int(meta["wavelog_id"]))
            if not qso_ids:
                continue
            try:
                result = self.client.patch_contest(remote_id, {"link_qso_ids": sorted(set(qso_ids))})
                summary.linked += int(result.get("linked") or 0)
                summary.skipped += len(result.get("skipped") or [])
                preset.pop("sync_error", None)
            except Exception as exc:
                preset["sync_error"] = str(exc)
                summary.errors += 1

    def link_pending(self) -> ContestSyncSummary:
        """Small companion operation for the automatic new-QSO push.

        It deliberately avoids catalog and session-list requests. If an older
        Wavelog instance does not expose the contest resource, normal QSO
        upload remains successful and the reason is retained for the UI.
        """
        summary = ContestSyncSummary()
        presets = self._load_presets()
        self._link_pending_presets(presets, summary)
        self.db.set_setting("contest_presets", json.dumps(presets, ensure_ascii=False))
        if summary.errors:
            summary.available = False
            summary.reason = next((str(row.get("sync_error")) for row in presets if row.get("sync_error")), "Fehler")
            self.db.set_setting("contest_sync_status", summary.reason)
        return summary

    def sync(self, station_id: int) -> ContestSyncSummary:
        summary = ContestSyncSummary()
        presets = self._load_presets()
        catalog: list[dict[str, Any]] = []
        catalog_error = ""
        try:
            catalog = self.client.contest_catalog()
            self.db.set_setting("contest_catalog", json.dumps(catalog, ensure_ascii=False))
        except WavelogError as exc:
            catalog_error = str(exc)

        try:
            remote_rows = self.client.contests([station_id])
        except WavelogError as exc:
            text = str(exc)
            scope_missing = "insufficient_scope" in text or "contest:read" in text or "required scope: contest" in text.lower()
            if "HTTP 404" in text or "HTTP 405" in text or scope_missing:
                summary.available = False
                summary.reason = (
                    "Der API-v2-Token benötigt contest:read und contest:write. "
                    "Contest-QSOs werden mit CONTEST_ID weiterhin normal synchronisiert."
                    if scope_missing else
                    "Diese Wavelog-Version bietet noch keine Contest-Session-API. "
                    "Contest-QSOs werden mit CONTEST_ID normal synchronisiert; "
                    "eine Wavelog-Session kann erst nach einem Wavelog-Update automatisch angelegt werden."
                )
                presets = self._merge_qso_history(presets, summary)
                if not catalog:
                    catalog = self._catalog_from_presets(presets)
                    self.db.set_setting("contest_catalog", json.dumps(catalog, ensure_ascii=False))
                self.db.set_setting("contest_presets", json.dumps(presets, ensure_ascii=False))
                self.db.set_setting("contest_sync_status", summary.reason)
                return summary
            summary.errors += 1
            summary.reason = text
            self.db.set_setting("contest_sync_status", text)
            return summary

        by_remote = {int(row.get("id") or 0): row for row in remote_rows if int(row.get("id") or 0) > 0}
        if catalog_error and not catalog:
            # Some transitional Wavelog builds expose /contest before the
            # catalog resource. Derive a safe dropdown from returned sessions.
            catalog = [
                {"adif_name": str(row.get("contest") or "").upper(), "name": str(row.get("contest_name") or row.get("contest") or "")}
                for row in remote_rows if row.get("contest")
            ]
            self.db.set_setting("contest_catalog", json.dumps(catalog, ensure_ascii=False))

        # Local edits are pushed first; numeric ids are always assigned by
        # Wavelog and are never invented by the desktop client.
        for index, preset in enumerate(presets):
            if not preset.get("sync_enabled", True) or not preset.get("sync_dirty"):
                continue
            if not valid_contest_adif_name(preset.get("contest_id")):
                preset["sync_error"] = "Ungültiger ADIF-Contest-Name; eine numerische Wavelog-ID ist nicht zulässig."
                summary.errors += 1
                continue
            try:
                payload = {
                    "contest": str(preset.get("contest_id") or "").upper(),
                    "time_start": str(preset.get("time_start") or ""),
                    "time_end": str(preset.get("time_end") or ""),
                    "station_id": int(preset.get("station_id") or station_id),
                    "comment": str(preset.get("comment") or ""),
                    "settings": {
                        "exchangefields": _contest_exchange_fields(preset),
                        "serial_per_band": bool(preset.get("serial_per_band", False)),
                        "serial_scope": str(preset.get("serial_scope") or "station"),
                    },
                }
                remote_id = int(preset.get("wavelog_session_id") or 0)
                if remote_id:
                    remote = self.client.patch_contest(remote_id, payload)
                    summary.updated += 1
                else:
                    remote = self.client.create_contest(payload)
                    summary.created += 1
                presets[index] = _contest_preset_from_remote(remote, preset)
                by_remote[int(remote.get("id") or 0)] = remote
            except Exception as exc:
                preset["sync_error"] = str(exc)
                summary.errors += 1

        # Pull every remote session and its explicit QSO linkage.
        for remote_id, row in sorted(by_remote.items()):
            try:
                detail = self.client.get_contest(remote_id)
                position = next((i for i, item in enumerate(presets) if int(item.get("wavelog_session_id") or 0) == remote_id), None)
                existing = presets[position] if position is not None else None
                merged = _contest_preset_from_remote(detail, existing)
                local_ids = list(merged.get("local_qso_ids") or [])
                for remote_qso_id in detail.get("qso_ids") or []:
                    meta = self.db.get_by_wavelog_id(int(remote_qso_id))
                    if meta and meta.get("local_id") not in local_ids:
                        local_ids.append(meta["local_id"])
                merged["local_qso_ids"] = local_ids
                if position is None:
                    base_name = str(merged.get("name") or "Contest")
                    used_names = {str(item.get("name") or "").casefold() for item in presets}
                    suffix = 2
                    while str(merged.get("name") or "").casefold() in used_names:
                        merged["name"] = f"{base_name} ({suffix})"
                        suffix += 1
                    presets.append(merged); summary.pulled += 1
                else:
                    presets[position] = merged
            except Exception as exc:
                summary.errors += 1
                summary.reason = str(exc)

        # Link locally logged contest QSOs after the normal QSO sync assigned
        # their Wavelog ids. Re-sending the list is idempotent server-side.
        self._link_pending_presets(presets, summary)

        self.db.set_setting("contest_presets", json.dumps(presets, ensure_ascii=False))
        self.db.set_setting("contest_sync_status", "ok" if not summary.errors else (summary.reason or "Fehler"))
        return summary


class SyncEngine:
    """Bidirectional reconciler.

    LOCAL ONLY records have no Wavelog id and are uploaded on sync.
    Once a record has a Wavelog id it belongs to the synchronized set:
    - remote-only changes are pulled to ADI
    - local-only changes are patched to Wavelog
    - remote deletions delete unchanged local records
    - local deletions are propagated to Wavelog
    - changes on both sides become a conflict
    """

    def __init__(self, store: LogStore, db: MetadataDB, client: WavelogClient):
        self.store = store
        self.db = db
        self.client = client

    @staticmethod
    def _check_cancel(cancel_event: threading.Event | None) -> None:
        """Stop before a local or remote mutation when the UI requests it."""
        if cancel_event is not None and cancel_event.is_set():
            raise WavelogError("Synchronisierung wurde abgebrochen")

    @staticmethod
    def _report_progress(progress_callback, phase: str, current: int = 0, total: int = 0) -> None:
        if progress_callback is not None:
            progress_callback(phase, current, total)

    def push_new_only(
        self,
        station_profile_id: int,
        *,
        cancel_event: threading.Event | None = None,
        progress_callback=None,
    ) -> SyncSummary:
        """Upload new LOCAL ONLY QSOs without pulling, patching or deleting.

        This is the narrow online-mode operation. It intentionally performs no
        remote listing, QSL refresh, conflict resolution, PATCH or DELETE.
        """
        self._check_cancel(cancel_event)
        summary = SyncSummary()
        # The automatic path must not run the full local integrity/index
        # reconciliation.  Its persistent candidate list is the checkpoint;
        # scan only supplies the payload for those already queued records.
        local_qsos = self.store.scan()
        local_map = {q["local_id"]: q for q in local_qsos}
        candidates = self.db.list_new_upload_candidates()
        for index, meta in enumerate(candidates, start=1):
            self._check_cancel(cancel_event)
            self._report_progress(progress_callback, "Delta-Sync: neue QSOs werden hochgeladen", index - 1, len(candidates))
            local_id = meta["local_id"]
            qso = local_map.get(local_id)
            if not qso:
                self.db.delete_meta(local_id)
                continue
            try:
                target_station_id = self.db.xota_station_id_for_qso(local_id) or station_profile_id
                remote = self.client.create_qso(
                    local_to_wavelog(qso, target_station_id, include_operator=True)
                )
                wavelog_id = int(remote.get("id"))
                self.db.set_status(
                    local_id,
                    "synced",
                    wavelog_id=wavelog_id,
                    last_synced_hash=qso_hash(qso),
                    remote_hash=remote_hash(remote),
                )
                summary.pushed += 1
            except Exception as exc:
                self.db.set_status(local_id, "error", error=str(exc))
                summary.errors += 1
            self._report_progress(progress_callback, "Delta-Sync: neue QSOs werden hochgeladen", index, len(candidates))
        # A cancellation can arrive while the final upload is in flight.  Do
        # not report a successful automatic shutdown sync in that case: the
        # caller must take its cancellation path and finish closing.
        self._check_cancel(cancel_event)
        return summary

    def _local_map(self) -> dict[str, dict[str, Any]]:
        scan_started = utc_now_iso()
        qsos = self.store.scan()
        self.db.reconcile_index(qsos, scan_started=scan_started)
        return {q["local_id"]: q for q in qsos}

    @staticmethod
    def _qso_epoch(date: Any, time_on: Any) -> float | None:
        try:
            d = str(date or "").replace("-", "")[:8]
            t = (str(time_on or "").replace(":", "") + "000000")[:6]
            return datetime.strptime(d + t, "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc).timestamp()
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _neighbour_dates(date: Any) -> list[str]:
        """The QSO date plus the adjacent days (a 90 s window can cross midnight)."""
        try:
            day = datetime.strptime(str(date or "")[:10], "%Y-%m-%d")
        except ValueError:
            return [str(date or "")]
        return [(day + timedelta(days=offset)).strftime("%Y-%m-%d") for offset in (0, -1, 1)]

    @staticmethod
    def _match_local(remote: dict[str, Any], locals_: Iterable[dict[str, Any]]) -> dict[str, Any] | None:
        rq = remote_to_local(remote, {})
        remote_epoch = SyncEngine._qso_epoch(rq.get("qso_date"), rq.get("time_on"))
        for q in locals_:
            if (q.get("call") or "").upper() != rq["call"]:
                continue
            if q.get("band") != rq["band"]:
                continue
            # within 90 seconds, also across midnight UTC
            local_epoch = SyncEngine._qso_epoch(q.get("qso_date"), q.get("time_on"))
            if local_epoch is not None and remote_epoch is not None:
                if abs(local_epoch - remote_epoch) <= 90:
                    return q
                continue
            if q.get("qso_date") == rq["qso_date"] and q.get("time_on", "")[:4] == rq.get("time_on", "")[:4]:
                return q
        return None

    @staticmethod
    def _station_for(remote: dict[str, Any], station_map: dict[int, dict[str, Any]]) -> dict[str, Any]:
        try:
            return station_map.get(int(remote.get("station_id") or remote.get("station_profile_id") or 0), {})
        except Exception:
            return {}

    def _replace_local_from_remote(self, local_id: str, remote: dict[str, Any], station_map: dict[int, dict[str, Any]]) -> dict[str, Any]:
        rq = remote_to_local(remote, self._station_for(remote, station_map))
        rq["local_id"] = local_id
        existing = self.store.find(local_id)
        if existing:
            # Wavelog's JSON carries only a subset of fields; keep the rest.
            return self.store.update(local_id, merge_remote_into_local(existing, rq))
        return self.store.add(merge_qso_records(None, rq))

    def _enrich_remote_identity_from_adif(self, remote_rows: list[dict[str, Any]],
                                          station_ids: Iterable[int] | None = None) -> list[dict[str, str]] | None:
        """Fill OPERATOR/STATION_CALLSIGN when the compact JSON QSO object omits them.

        Wavelog's ADIF export carries the standard identity fields. Matching is
        done with the same call/date/time/band key already used for QSL status.
        This is particularly useful for clubstation logs where OPERATOR is the
        actual member who made the contact while STATION_CALLSIGN is the club call.
        Failure is deliberately non-fatal: JSON sync can continue without it.
        """
        if not remote_rows:
            return None
        dates = []
        for r in remote_rows:
            dt = str(r.get("qso_date") or "")[:10]
            if len(dt) == 10:
                dates.append(dt)
        qso_since = min(dates) if dates else None
        try:
            adif_rows = self.client.export_qsos_adif(qso_since=qso_since, station_ids=station_ids)
        except Exception:
            return None
        by_key: dict[tuple[str, str, str, str], list[dict[str, Any]]] = {}
        for r in sorted(remote_rows, key=lambda x: int(x.get("id") or 0)):
            by_key.setdefault(_remote_status_key(r), []).append(r)
        for f in adif_rows:
            candidates = by_key.get(_adif_status_key(f)) or []
            if not candidates:
                continue
            r = candidates.pop(0)
            op = str(f.get("OPERATOR") or "").strip().upper()
            stcall = str(f.get("STATION_CALLSIGN") or "").strip().upper()
            if op and not r.get("operator"):
                r["operator"] = op
            if stcall and not r.get("station_callsign"):
                r["station_callsign"] = stcall
            # Not part of Wavelog's JSON object; needed so a later PATCH does
            # not reset Wavelog's end time and so the local copy keeps it.
            time_off = str(f.get("TIME_OFF") or "").strip()
            if time_off and not r.get("time_off"):
                r["time_off"] = (time_off + "00")[:6] if len(time_off) == 4 else time_off[:6]
                date_off = str(f.get("QSO_DATE_OFF") or "").strip()
                if len(date_off) == 8:
                    r["qso_date_off"] = f"{date_off[:4]}-{date_off[4:6]}-{date_off[6:8]}"
            # Contest exchange fields are standard ADIF but are not guaranteed
            # to be present in Wavelog's compact JSON list representation.
            for adif_name, json_name in (("CONTEST_ID","contest_id"),("STX","stx"),("SRX","srx"),
                                          ("STX_STRING","stx_string"),("SRX_STRING","srx_string")):
                value = str(f.get(adif_name) or "").strip()
                if value and not r.get(json_name):
                    r[json_name] = value
        return adif_rows

    def _refresh_qsl_statuses(self, station_profile_id: int, station_ids: Iterable[int] | None = None, *,
                              remote_rows: list[dict[str, Any]] | None = None,
                              adif_rows: list[dict[str, str]] | None = None) -> tuple[int, int]:
        """Refresh cached service status for linked Wavelog QSOs.

        Sent/upload state is read from Wavelog's ADIF export where present.
        Received/confirmed state is overlaid from API v2 /confirmation when
        the token has confirmation:read. Missing optional data never breaks QSO sync.
        """
        metas = [m for m in self.db.list_meta() if m.get("wavelog_id")]
        if not metas:
            return 0, 0
        linked = {int(m["wavelog_id"]): m for m in metas}
        errors = 0
        updated = 0
        # Limit exports to the date range represented by the local synchronized set.
        # Only the dates are needed here; a second integrity reconciliation is not.
        dates = []
        local_map = {q["local_id"]: q for q in self.store.scan()}
        for m in metas:
            q = local_map.get(m["local_id"])
            if q and q.get("qso_date"):
                dates.append(str(q["qso_date"])[:10])
        qso_since = min(dates) if dates else None

        allowed = {int(value) for value in (station_ids or [station_profile_id])}
        if remote_rows is not None:
            # The full sync already downloaded this exact view in the same run
            # (and nothing was pushed/patched afterwards); apply the same
            # qso_since filter locally instead of downloading everything again.
            remote_rows = [
                row for row in remote_rows
                if remote_station_profile_id(row) in allowed
                and (not qso_since or str(row.get("qso_date") or "")[:10] >= qso_since)
            ]
        else:
            try:
                all_remote_rows = self.client.list_qsos(since_id=0, qso_since=qso_since, station_ids=allowed)
                remote_rows = [row for row in all_remote_rows if remote_station_profile_id(row) in allowed]
            except Exception:
                return 0, 1
        remote_linked = [r for r in remote_rows if str(r.get("id") or "").isdigit() and int(r["id"]) in linked]
        by_key: dict[tuple[str,str,str,str], list[int]] = {}
        for r in sorted(remote_linked, key=lambda x: int(x.get("id") or 0)):
            by_key.setdefault(_remote_status_key(r), []).append(int(r["id"]))

        visible_ids = {int(r.get("id")) for r in remote_linked if str(r.get("id") or "").isdigit()}
        # Only refresh records actually visible to this token. This matters for
        # member-scoped clubstation tokens, which intentionally see only their
        # own OPERATOR QSOs; cached status for other operators must not be wiped.
        statuses: dict[int, dict[str,str]] = {
            wid: {"qrz":"unknown","lotw":"unknown","eqsl":"unknown","clublog":"unknown","dcl":"unknown"}
            for wid in linked if wid in visible_ids
        }
        try:
            if adif_rows is not None:
                since_compact = (qso_since or "").replace("-", "")
                adif_rows = [
                    f for f in adif_rows
                    if not since_compact or str(f.get("QSO_DATE") or "").replace("-", "")[:8] >= since_compact
                ]
            else:
                adif_rows = self.client.export_qsos_adif(qso_since=qso_since, station_ids=allowed)
            for f in adif_rows:
                ids = by_key.get(_adif_status_key(f)) or []
                if not ids:
                    continue
                wid = ids.pop(0)
                statuses[wid].update(service_statuses_from_adif(f))
        except Exception:
            errors += 1

        # Confirmation endpoint is authoritative for received confirmations.
        try:
            for c in self.client.list_confirmations(
                station_ids=allowed, qso_since=qso_since,
                types="lotw,eqsl,qrz,clublog",
            ):
                try:
                    wid = int(c.get("qso_id"))
                except Exception:
                    continue
                if wid not in statuses:
                    continue
                typ = str(c.get("type") or "").lower()
                if typ == "lotw": statuses[wid]["lotw"] = "confirmed"
                elif typ == "eqsl": statuses[wid]["eqsl"] = "confirmed"
                elif typ in ("qrz.com", "qrz"): statuses[wid]["qrz"] = "confirmed"
                elif typ == "clublog": statuses[wid]["clublog"] = "confirmed"
        except Exception:
            # Typically means confirmation:read is missing. Keep ADIF sent states.
            errors += 1

        with self.db.bulk():
            for wid, st in statuses.items():
                self.db.set_qsl_status(wid, st)
                updated += 1
        return updated, errors

    # More missing linked QSOs than max(MIN, RATIO * linked) in one run is
    # treated as suspicious (wrong profile/token, broken listing) and needs an
    # explicit confirmation before anything is deleted locally.
    MASS_DELETE_MIN = 10
    MASS_DELETE_RATIO = 0.05

    def _confirm_remote_deleted(self, wid: int) -> tuple[str, dict[str, Any] | None]:
        """Ask Wavelog for one QSO that is missing from the list download.

        Returns ("deleted", None) for HTTP 404, ("present", row) when the QSO
        still exists (the paged list skipped it) and ("unknown", None) for any
        other failure.  Only a confirmed 404 may delete local data.
        """
        try:
            row = self.client.get_qso(int(wid))
        except WavelogError as exc:
            # Only Wavelog's own JSON error counts, not a proxy/maintenance 404.
            if getattr(exc, "status", None) == 404 and "not_found" in str(exc):
                return "deleted", None
            if "abgebrochen" in str(exc):
                raise
            return "unknown", None
        except Exception:
            return "unknown", None
        if isinstance(row, dict) and row.get("id") is not None:
            return "present", row
        return "unknown", None

    @staticmethod
    def _restore_missing_fields(q: dict[str, Any], remote: dict[str, Any]) -> dict[str, Any] | None:
        """Refill fields that older versions dropped locally, from Wavelog.

        Only fills locally EMPTY values of the fields added to the v0.23 sync
        schema; never overwrites local data.  Returns None if nothing changed.
        """
        rq = remote_to_local(remote, {})
        local_extra = _clean_adif_extra(q.get("adif_extra"))
        restored_extra = {}
        for name, value in (rq.get("adif_extra") or {}).items():
            if str(value or "").strip() and not local_extra.get(name):
                restored_extra[name] = value
        patch: dict[str, Any] = {}
        if str(rq.get("prop_mode") or "").strip() and not str(q.get("prop_mode") or "").strip():
            patch["prop_mode"] = rq["prop_mode"]
        if restored_extra:
            patch["adif_extra"] = restored_extra
        if not patch:
            return None
        return merge_qso_records(q, patch)

    @staticmethod
    def _adopt_wavelog_326_fields(q: dict[str, Any], remote: dict[str, Any]) -> dict[str, Any] | None:
        """Take tx_pwr/operator/contest_id from Wavelog once after its 3.2.6 upgrade.

        Called for a QSO changed on neither side whose remote baseline
        predates Wavelog 3.2.6 (unmarked hash, see ``remote_hash``).  Such a
        baseline never saw these values, so a Wavelog edit between the last
        sync against 3.2.5 and the first against 3.2.6 is invisible to the
        hash comparison.  All three only FILL empty local values: a local TX
        power that differs from Wavelog's is not provably older -- logger
        versions up to v0.22 linked existing Wavelog QSOs without sending the
        local power, so Wavelog may hold its station default (e.g. 100 W)
        for a 5 W QSO.  That case is a conflict for the user to decide, see
        ``_upgrade_power_differs``; the caller checks it first.
        OPERATOR/CONTEST_ID cannot be PATCHed, a local value may be
        deliberate.  An empty Wavelog value never clears local data here, it
        is not provably a deletion.  Returns the changed record or None.
        """
        if not _is_wavelog_326_object(remote):
            return None
        rq = remote_to_local(remote, {})
        patch: dict[str, Any] = {}
        remote_power = str(rq.get("tx_pwr") or "").strip()
        local_power = str(q.get("tx_pwr") or "").strip()
        if remote_power and not local_power:
            patch["tx_pwr"] = remote_power
        for key in ("operator_call", "contest_id"):
            if str(rq.get(key) or "").strip() and not str(q.get(key) or "").strip():
                patch[key] = rq[key]
        if not patch:
            return None
        return merge_qso_records(q, patch)

    @staticmethod
    def _upgrade_power_differs(m: dict[str, Any], q: dict[str, Any], remote: dict[str, Any]) -> bool:
        """Remote baseline from before Wavelog 3.2.6, TX power set on both sides and different.

        Such a baseline never saw Wavelog's TX power, so it cannot tell which
        side is current: Wavelog may have been edited around the upgrade, or
        (links made by logger <= v0.22) Wavelog never got the local power and
        holds its station default.  Neither side may overwrite the other
        silently; the caller marks a both_changed conflict.
        """
        if not _is_wavelog_326_object(remote) or split_remote_hash(m.get("remote_hash"))[0]:
            return False
        remote_power = str(remote_to_local(remote, {}).get("tx_pwr") or "").strip()
        local_power = str(q.get("tx_pwr") or "").strip()
        return bool(remote_power and local_power and _compact_number(remote_power) != _compact_number(local_power))

    @staticmethod
    def _upgrade_power_conflict(m: dict[str, Any], q: dict[str, Any], remote: dict[str, Any]) -> bool:
        """Local edit pending across the Wavelog 3.2.6 upgrade, TX power differs.

        The unmarked baseline cannot tell whether Wavelog changed TX power.
        PATCHing the local value is only safe when the local edit provably
        changed TX power from Wavelog's current value (and nothing else);
        otherwise the user decides (both_changed conflict) instead of the
        PATCH silently overwriting a power edit made in Wavelog.
        """
        if not SyncEngine._upgrade_power_differs(m, q, remote):
            return False
        remote_power = str(remote_to_local(remote, {}).get("tx_pwr") or "").strip()
        return not qso_hash_matches(m.get("last_synced_hash"), dict(q, tx_pwr=remote_power))

    def sync(self, station_profile_id: int, station_map: dict[int, dict[str, Any]] | None = None,
             *, cancel_event: threading.Event | None = None, progress_callback=None,
             allow_mass_delete: bool = False) -> SyncSummary:
        summary = SyncSummary()
        station_map = station_map or {}
        self._check_cancel(cancel_event)
        locals_map = self._local_map()
        # Remote fetches may take minutes.  Never apply their stale view over a
        # local edit made after this point; the journal/version remains for the
        # following delta run instead.
        sync_snapshot = self.db.version_snapshot(locals_map)
        journal_at_start = self.db.pending_journal_changes()
        allowed_station_ids = {int(station_profile_id), *self.db.xota_station_ids()}
        self._report_progress(progress_callback, "Baseline wird geladen", 0, 0)

        # Clubstation safety: a normal member token intentionally sees only the
        # QSOs of its acting OPERATOR. In that case an absent QSO must NOT be
        # interpreted as remotely deleted for a different operator. club:read is
        # only offered to officers/admins and therefore acts as an explicit
        # signal that club-wide reconciliation is safe.
        current_operator = str(self.db.get_setting("operator_call", "") or "").upper()
        selected_station = station_map.get(int(station_profile_id), {}) if station_map else {}
        selected_station_call = str(selected_station.get("callsign") or "").upper()
        club_mode = bool(selected_station_call and current_operator and selected_station_call != current_operator)
        club_full_visibility = not club_mode
        if club_mode:
            try:
                token_info = self.client.token_info()
                club_full_visibility = "club:read" in set(token_info.get("scopes") or [])
            except Exception:
                club_full_visibility = False

        # Fetch the complete current Wavelog view first. This is what lets us
        # detect remote edits and deletions, not just newly created IDs.
        try:
            all_remote_rows = self.client.list_qsos(
                since_id=0, station_ids=allowed_station_ids, cancel_event=cancel_event,
            )
        except WavelogError:
            # Cancellation is not a successful, checkpointable partial sync.
            raise
        except Exception:
            summary.errors += 1
            return summary

        self._check_cancel(cancel_event)

        remote_rows = [row for row in all_remote_rows if remote_station_profile_id(row) in allowed_station_ids]
        excluded_remote_rows = [row for row in all_remote_rows if remote_station_profile_id(row) not in allowed_station_ids]
        if all_remote_rows and not any(
            remote_station_profile_id(row) is not None for row in all_remote_rows
        ):
            raise WavelogError(
                "Wavelog liefert beim QSO-Download keine Stationsprofil-ID. "
                "Der sichere profilspezifische Import wurde abgebrochen; lokale QSOs bleiben unverändert."
            )
        summary.scope_skipped = len(excluded_remote_rows)

        # The compact JSON QSO representation may not expose all ADIF identity
        # fields. Supplement OPERATOR/STATION_CALLSIGN from the ADIF view.
        adif_rows = self._enrich_remote_identity_from_adif(remote_rows, allowed_station_ids)

        remote_by_id: dict[int, dict[str, Any]] = {}
        for r in remote_rows:
            try:
                remote_by_id[int(r.get("id"))] = r
            except Exception:
                continue

        all_remote_by_id: dict[int, dict[str, Any]] = {}
        for r in all_remote_rows:
            try:
                all_remote_by_id[int(r.get("id"))] = r
            except Exception:
                continue

        claimed_remote: set[int] = set()

        # 1) Reconcile records that are already linked to Wavelog.
        # Local ADIF/metadata writes are batched; see sync_write_buffer.py.
        # Every flushed batch rewrites the whole ADIF, so the batch grows with
        # the logbook: a phase that changes every QSO (the one-time adoption
        # after Wavelog's 3.2.6 upgrade) needs about four rewrites instead of
        # one per 500 QSOs.  Crash safety does not depend on the batch size
        # (sync_pending_apply), a cancelled sync only redoes more work.
        linked_metas = list(self.db.list_meta())
        writes = SyncWriteBuffer(self.store, self.db, qso_hash, summary,
                                 batch_size=max(DEFAULT_SYNC_WRITE_BATCH, len(linked_metas) // 4 + 1))

        def club_invisible(q: dict[str, Any] | None) -> bool:
            q_operator = str((q or {}).get("operator_call") or "").upper()
            # A member token only sees its own OPERATOR's QSOs; a QSO without
            # a recorded operator cannot be proven to be one of them.
            return bool(club_mode and not club_full_visibility and q_operator != current_operator)

        # Mass-deletion guard: count linked QSOs that look remotely deleted.
        linked_wids = [
            int(m["wavelog_id"]) for m in linked_metas
            if m.get("wavelog_id") and m.get("status") != "pending_delete"
        ]
        missing_wids = [
            int(m["wavelog_id"]) for m in linked_metas
            if m.get("wavelog_id") and m.get("status") != "pending_delete"
            and int(m["wavelog_id"]) not in all_remote_by_id
            and locals_map.get(m["local_id"]) is not None
            and not club_invisible(locals_map.get(m["local_id"]))
        ]
        mass_threshold = max(self.MASS_DELETE_MIN, int(len(linked_wids) * self.MASS_DELETE_RATIO))
        withhold_deletions = len(missing_wids) > mass_threshold and not allow_mass_delete
        if withhold_deletions:
            summary.deletions_withheld = len(missing_wids)
        self._report_progress(progress_callback, "Verknüpfte QSOs werden abgeglichen", 0, len(linked_metas))
        for index, m in enumerate(linked_metas, 1):
            self._check_cancel(cancel_event)
            self._report_progress(progress_callback, "Verknüpfte QSOs werden abgeglichen", index, len(linked_metas))
            wid = m.get("wavelog_id")
            if not wid:
                continue
            wid = int(wid)
            lid = m["local_id"]
            q = locals_map.get(lid)
            remote = remote_by_id.get(wid)
            if remote is not None:
                claimed_remote.add(wid)

            try:
                # Intentional local deletion: propagate it to Wavelog.
                if m.get("status") == "pending_delete":
                    if remote is not None:
                        self.client.delete_qso(wid)
                        summary.deleted += 1
                    self.db.delete_meta(lid)
                    locals_map.pop(lid, None)
                    continue

                # A local profile may contain an older link created before
                # station-scoped downloads were enforced. Preserve both the
                # ADI record and its remote id, but make the mismatch visible.
                # In particular, do this before the external-ADI-loss branch:
                # dropping the metadata there would make later diagnosis and
                # safe manual repair impossible.
                if remote is None:
                    other_station = all_remote_by_id.get(wid)
                    if other_station is not None:
                        actual_station_id = remote_station_profile_id(other_station)
                        self.db.set_status(
                            lid,
                            "error",
                            wavelog_id=wid,
                            error=(
                                "Das verknüpfte Wavelog-QSO gehört zum Stationsprofil "
                                f"{actual_station_id if actual_station_id is not None else 'unbekannt'}, "
                                f"nicht zum ausgewählten Profil {station_profile_id}."
                            ),
                        )
                        summary.errors += 1
                        continue

                # An ADI record disappeared outside the app. If Wavelog still
                # has it, restore it rather than silently deleting remote data.
                if q is None:
                    if remote is not None:
                        writes.upsert(
                            lid, remote_to_local(remote, self._station_for(remote, station_map)),
                            wavelog_id=wid, remote_hash=remote_hash(remote), counter="remote_updated",
                        )
                    else:
                        self.db.delete_meta(lid)
                    continue

                local_now_hash = qso_hash(q)

                # A QSO missing from the paged list is only treated as deleted
                # after Wavelog confirms it with a 404 for its id.
                if remote is None and not club_invisible(q):
                    if withhold_deletions:
                        continue
                    state, fetched = self._confirm_remote_deleted(wid)
                    if state == "unknown":
                        summary.errors += 1
                        continue
                    if state == "present" and fetched is not None:
                        summary.deletion_false_alarms += 1
                        if remote_station_profile_id(fetched) not in allowed_station_ids:
                            self.db.set_status(
                                lid, "error", wavelog_id=wid,
                                error=("Das verknüpfte Wavelog-QSO gehört zum Stationsprofil "
                                       f"{remote_station_profile_id(fetched)}, nicht zum ausgewählten Profil "
                                       f"{station_profile_id}."),
                            )
                            summary.errors += 1
                            continue
                        remote = fetched
                        remote_by_id[wid] = fetched
                        claimed_remote.add(wid)

                # v0.11.0 introduced contest exchange fields into the hash. Existing
                # v0.10 baselines therefore looked changed on BOTH sides even when
                # the QSO itself had not changed. Detect that exact schema-only
                # transition and upgrade the stored baselines safely. This also
                # auto-heals conflicts that v0.11.0 already marked as both_changed.
                if remote is not None and m.get("last_synced_hash") and m.get("remote_hash"):
                    remote_now_hash_for_migration = remote_hash(remote)
                    if (m.get("last_synced_hash") == legacy_qso_hash_v010(q) and
                            m.get("remote_hash") == legacy_remote_hash_v010(remote) and
                            (m.get("last_synced_hash") != local_now_hash or
                             m.get("remote_hash") != remote_now_hash_for_migration)):
                        # Unmarked: a following sync still adopts the values
                        # Wavelog >= 3.2.6 returns (see _adopt_wavelog_326_fields).
                        writes.defer_status(lid, "synced", snapshot=sync_snapshot.get(lid), wavelog_id=wid,
                                            last_synced_hash=local_now_hash,
                                            remote_hash=remote_hash_unmarked(remote))
                        continue

                local_changed = bool(m.get("last_synced_hash") and not qso_hash_matches(m.get("last_synced_hash"), q))
                if not m.get("last_synced_hash") and m.get("status") in ("modified", "error"):
                    local_changed = True

                # Keep genuine unresolved conflicts unresolved until the user decides.
                if m.get("status") == "conflict":
                    summary.conflicts += 1
                    continue

                # Remote deletion. For an unchanged WAVELOG record this means
                # delete it locally too. If the local copy changed meanwhile,
                # preserve data and ask the user to resolve the conflict.
                if remote is None:
                    # With a member-scoped club token, another member's QSO is
                    # invisible and looks exactly like a 404/deletion. Preserve
                    # those records until an officer token with club:read is used.
                    if club_invisible(q):
                        continue
                    if local_changed:
                        self.db.set_status(lid, "conflict", wavelog_id=wid, error="remote_deleted")
                        summary.conflicts += 1
                    elif not self.db.unchanged_since(lid, sync_snapshot.get(lid)):
                        self.db.set_status(lid, "conflict", wavelog_id=wid, error="local_changed_during_sync")
                        summary.conflicts += 1
                    else:
                        writes.delete(lid, wavelog_id=wid, snapshot=sync_snapshot.get(lid))
                        locals_map.pop(lid, None)
                    continue

                remote_now_hash = remote_hash(remote)
                remote_changed = bool(m.get("remote_hash") and not remote_hash_matches(m.get("remote_hash"), remote))

                if local_changed and remote_changed:
                    self.db.set_status(lid, "conflict", wavelog_id=wid, error="both_changed")
                    summary.conflicts += 1
                elif local_changed and self._upgrade_power_conflict(m, q, remote):
                    self.db.set_status(lid, "conflict", wavelog_id=wid, error="both_changed")
                    summary.conflicts += 1
                elif local_changed:
                    target_station_id = self.db.xota_station_id_for_qso(lid) or station_profile_id
                    payload = local_patch_payload(q, target_station_id, remote)
                    patched = self.client.patch_qso(wid, payload)
                    rh = remote_hash(patched) if patched else local_now_hash
                    if patched and not split_remote_hash(m.get("remote_hash"))[0]:
                        # Baseline predates Wavelog 3.2.6: keep it unmarked so
                        # the next unchanged sync still adopts Wavelog's
                        # tx_pwr/operator/contest_id (the PATCH sends no empty
                        # TX power and never operator/contest_id).
                        rh = remote_hash_unmarked(patched)
                    self.db.set_status(lid, "synced", wavelog_id=wid,
                                       last_synced_hash=local_now_hash, remote_hash=rh)
                    summary.patched += 1
                elif remote_changed and self._upgrade_power_differs(m, q, remote):
                    # Edited in Wavelog, but the baseline predates 3.2.6: taking
                    # Wavelog's record would silently replace a local TX power
                    # that Wavelog may never have received (see
                    # _upgrade_power_differs).  The user decides.
                    self.db.set_status(lid, "conflict", wavelog_id=wid, error="both_changed")
                    summary.conflicts += 1
                elif remote_changed:
                    if not self.db.unchanged_since(lid, sync_snapshot.get(lid)):
                        self.db.set_status(lid, "conflict", wavelog_id=wid, error="local_changed_during_sync")
                        summary.conflicts += 1
                    else:
                        record = remote_to_local(remote, self._station_for(remote, station_map))
                        marked, had_power, _body = split_remote_hash(m.get("remote_hash"))
                        if (marked and had_power and _is_wavelog_326_object(remote)
                                and not str(record.get("tx_pwr") or "").strip()):
                            # TX power was set in Wavelog at the last sync
                            # (3.2.6 baseline) and is empty now: cleared there
                            # deliberately.  Clear it locally too, or the next
                            # local edit would PATCH the old value back.
                            record["tx_pwr"] = ""
                        writes.upsert(
                            lid, record,
                            wavelog_id=wid, remote_hash=remote_now_hash, counter="remote_updated",
                            snapshot=sync_snapshot.get(lid), check_snapshot=True, existing=q,
                        )
                elif self._upgrade_power_differs(m, q, remote):
                    # First sync against 3.2.6 with an older baseline, TX power
                    # differs: never overwrite either side silently (QSOs
                    # linked by logger <= v0.22 may carry Wavelog's station
                    # default there).  The user decides.
                    self.db.set_status(lid, "conflict", wavelog_id=wid, error="both_changed")
                    summary.conflicts += 1
                else:
                    # Baselines from before v0.23 (older hash schema): restore
                    # fields that older versions dropped locally, once.
                    legacy_baseline = (
                        not qso_hash_is_current(m.get("last_synced_hash"), q)
                        or m.get("remote_hash") != remote_now_hash
                    )
                    healed = self._restore_missing_fields(q, remote) if legacy_baseline else None
                    # Remote baseline from before Wavelog 3.2.6: take the
                    # values it could not see (tx_pwr/operator/contest_id) once.
                    adopted = None
                    if not split_remote_hash(m.get("remote_hash"))[0]:
                        adopted = self._adopt_wavelog_326_fields(healed or q, remote)
                    # Both are complete records derived from q (the record the
                    # snapshot check protects): written as they are, without
                    # re-reading the logbook per QSO.
                    if adopted is not None:
                        writes.upsert(
                            lid, adopted, wavelog_id=wid, remote_hash=remote_now_hash, counter="fields_adopted",
                            snapshot=sync_snapshot.get(lid), check_snapshot=True, merge="exact", existing=q,
                        )
                    elif healed is not None:
                        writes.upsert(
                            lid, healed, wavelog_id=wid, remote_hash=remote_now_hash, counter="fields_restored",
                            snapshot=sync_snapshot.get(lid), check_snapshot=True, merge="exact", existing=q,
                        )
                    else:
                        # Establish/refresh the baseline for older metadata rows.
                        writes.defer_status(lid, "synced", snapshot=sync_snapshot.get(lid), wavelog_id=wid,
                                            last_synced_hash=local_now_hash, remote_hash=remote_now_hash)
            except Exception as e:
                self.db.set_status(lid, "error", wavelog_id=wid, error=str(e))
                summary.errors += 1
        writes.flush()

        # 2) New/previously unlinked Wavelog records -> link to a matching
        # LOCAL ONLY QSO or create a new ADI record.
        locals_now = self.store.scan()
        remote_items = sorted(remote_by_id.items())
        # Unlinked LOCAL ONLY candidates, bucketed by the exact fields that
        # _match_local() requires to be equal.  Bucket order preserves the
        # previous scan order, so the first match is unchanged; matched
        # records are removed so they cannot be linked twice.
        linked_local_ids = {
            str(meta.get("local_id")) for meta in self.db.list_meta() if meta.get("wavelog_id") is not None
        }
        candidate_buckets: dict[tuple[Any, Any, Any], list[dict[str, Any]]] = {}
        for q in locals_now:
            if q["local_id"] in linked_local_ids:
                continue
            key = ((q.get("call") or "").upper(), q.get("qso_date"), q.get("band"))
            candidate_buckets.setdefault(key, []).append(q)
        xota_ids = set(self.db.xota_station_ids())
        consumed_local_ids: set[str] = set()
        writes = SyncWriteBuffer(self.store, self.db, qso_hash, summary, raise_errors=True)

        def bind_xota(station_id: int | None, local_id: str):
            if station_id in xota_ids:
                return lambda: self.db.bind_xota_remote_qso(station_id, local_id)
            return None

        linked_now: list[tuple[str, int, dict[str, Any], int | None]] = []
        self._report_progress(progress_callback, "Neue Wavelog-QSOs werden übernommen", 0, len(remote_items))
        for index, (wid, r) in enumerate(remote_items, 1):
            self._check_cancel(cancel_event)
            self._report_progress(progress_callback, "Neue Wavelog-QSOs werden übernommen", index, len(remote_items))
            if wid in claimed_remote or self.db.get_by_wavelog_id(wid):
                continue
            q = remote_to_local(r, self._station_for(r, station_map))
            # Same day first, then the neighbouring days (QSOs around 00:00 UTC).
            bucket = [
                row
                for day in self._neighbour_dates(q["qso_date"])
                for row in candidate_buckets.get((q["call"], day, q["band"]), [])
                if row["local_id"] not in consumed_local_ids
            ]
            match = self._match_local(r, bucket)
            actual_station_id = remote_station_profile_id(r)
            if match:
                # Every record carrying this local_id is linked now (the same
                # rule get_meta() enforced before), even duplicated ids.
                consumed_local_ids.add(match["local_id"])
                # Wavelog becomes the synchronized representation of this QSO.
                # The existing local QSO wins; Wavelog only fills empty fields.
                # The baseline is Wavelog's version, so if the local record
                # holds more/other data the next sync PATCHes it to Wavelog.
                writes.upsert(
                    match["local_id"], q,
                    wavelog_id=wid, remote_hash=remote_hash(r), counter="linked",
                    after=bind_xota(actual_station_id, match["local_id"]),
                    merge="link", baseline_hash=qso_hash(merge_qso_records(None, q)),
                )
                linked_now.append((match["local_id"], wid, r, actual_station_id))
            else:
                writes.upsert(
                    q["local_id"], q, wavelog_id=wid, remote_hash=remote_hash(r), counter="pulled",
                    after=bind_xota(actual_station_id, q["local_id"]),
                )
        writes.flush()

        # 2b) A freshly linked local QSO that holds more or other data than
        # Wavelog (it won the merge) is sent to Wavelog right away, so a later
        # remote edit is not mistaken for a both-sides conflict.
        for lid, wid, r, actual_station_id in linked_now:
            self._check_cancel(cancel_event)
            meta = self.db.get_meta(lid)
            current = self.store.find(lid)
            if not meta or not current or meta.get("wavelog_id") != wid:
                continue
            if qso_hash_matches(meta.get("last_synced_hash"), current):
                continue
            try:
                target_station_id = actual_station_id or self.db.xota_station_id_for_qso(lid) or station_profile_id
                patched = self.client.patch_qso(wid, local_patch_payload(current, target_station_id, r))
                self.db.set_status(lid, "synced", wavelog_id=wid, last_synced_hash=qso_hash(current),
                                   remote_hash=remote_hash(patched) if patched else remote_hash(r))
                summary.patched += 1
            except Exception as exc:
                # Stays linked with Wavelog's baseline: the next sync retries.
                self.db.set_status(lid, "modified", wavelog_id=wid, error=str(exc))
                summary.errors += 1

        # 3) Upload everything that is still LOCAL ONLY (including a failed
        # first upload from an earlier run). This happens after linking remote
        # rows so the same QSO is not duplicated.
        locals_map = {q["local_id"]: q for q in self.store.scan()}
        upload_metas = list(self.db.list_meta())
        self._report_progress(progress_callback, "Lokale Änderungen werden übertragen", 0, len(upload_metas))
        for index, m in enumerate(upload_metas, 1):
            self._check_cancel(cancel_event)
            self._report_progress(progress_callback, "Lokale Änderungen werden übertragen", index, len(upload_metas))
            if m.get("wavelog_id") is not None:
                continue
            if m.get("status") not in ("local_only", "pending", "error"):
                continue
            lid = m["local_id"]
            q = locals_map.get(lid)
            if not q:
                self.db.delete_meta(lid)
                continue
            try:
                target_station_id = self.db.xota_station_id_for_qso(lid) or station_profile_id
                remote = self.client.create_qso(local_to_wavelog(q, target_station_id, include_operator=True))
                wid = int(remote.get("id"))
                self.db.set_status(lid, "synced", wavelog_id=wid,
                                   last_synced_hash=qso_hash(q), remote_hash=remote_hash(remote))
                summary.pushed += 1
            except Exception as e:
                self.db.set_status(lid, "error", error=str(e))
                summary.errors += 1

        self._check_cancel(cancel_event)
        self._report_progress(progress_callback, "QSL-Status wird aktualisiert", 0, 0)
        try:
            # Reuse this run's downloads unless Wavelog was changed by us
            # afterwards (uploads/patches); then fetch the fresh view as before.
            reuse = summary.pushed == 0 and summary.patched == 0
            summary.qsl_updated, summary.qsl_errors = self._refresh_qsl_statuses(
                station_profile_id, allowed_station_ids,
                remote_rows=all_remote_rows if reuse else None,
                adif_rows=adif_rows if reuse else None,
            )
        except Exception:
            summary.qsl_errors += 1
        # Only consume changes that predate this run.  Edits made while the
        # baseline was fetched retain a newer journal row for the next delta.
        self.db.consume_journal_changes([change["id"] for change in journal_at_start])
        self.db.set_sync_state(int(station_profile_id), phase="idle")
        self._report_progress(progress_callback, "Synchronisierung abgeschlossen", 1, 1)
        return summary

    def status_for(self, local_id: str) -> str:
        m = self.db.get_meta(local_id)
        return (m or {}).get("status", "local_only")
