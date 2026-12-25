"""Compact space weather ("Funkwetter") from HamQSL / N0NBH (v0.26).

Design (owner decisions 25.12.2026):

* Data source is ONLY ``https://www.hamqsl.com/solarxml.php`` (N0NBH), fetched
  directly -- not via Wavelog, no NOAA.  HamQSL allows the use of the data as
  long as the credit to N0NBH/hamqsl.com stays visible: the strip's tooltip
  says "Daten: N0NBH · hamqsl.com" (plus THIRD_PARTY_NOTICES).
* Only a compact one-line strip under the profile selector in the page header
  (visible on every page, no extra row): ``SFI 92 · K 5 · A 44`` plus one
  traffic-light dot per HamQSL band group (80-40 / 30-20 / 17-15 / 12-10) for
  the current day/night at the own locator.  Labels, then dots are dropped when
  the header is narrow, so the profile selector and the clock never move.
* On by default (owner: "gern direkt an machen"), master switch in Settings →
  Allgemein.  OFF = no timer, no network, strip hidden.  Background traffic:
  one plain GET with the app user agent, at most once per hour.
* Offline or HTTP errors are silent: no dialog, no notification, no
  traceback -- only "zuletzt aktualisiert … · offline" in the tooltip and
  changed-only lines in startup.log.  The last good result is cached in
  ``app_data_dir()`` so an offline start shows the last values with their age.
* SFI / A_INDEX / K_INDEX go into NEW live-logged QSOs only (QSO form, Fast
  Log, Contest, UDP), only with fresh data (fetched ≤ 3 h ago, HamQSL "updated"
  ≤ 3 h old) and a QSO time within 3 h of now; existing values are never
  overwritten and imports/pulls/file syncs never pass through this hook.  They
  live in ``adif_extra`` (lossless ADIF store/export).  They are NOT part of
  ``qso_hash``/``remote_hash`` and are sent to Wavelog only on create (API v2
  POST passes them to Logbook_model::import; PATCH has no such columns).

The feed is flat XML; it is parsed with strict per-field regular expressions
and ``html.unescape`` (no xml.etree/minidom: bandit B314/B318).
"""
from __future__ import annotations

import dataclasses
import html
import json
import math
import os
import re
import threading
import time
import tkinter as tk
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from app_common import write_startup_log
from logger_core import USER_AGENT, app_data_dir, secure_urlopen
from ui_preferences import save_ui_preferences
from ui_theme import theme

SPACEWX_URL = "https://www.hamqsl.com/solarxml.php"
SPACEWX_CREDIT = "Daten: N0NBH · hamqsl.com (NOAA SWPC, Space WX Canada, LGDC)"
SPACEWX_MAX_RESPONSE_BYTES = 64 * 1024
SPACEWX_TIMEOUT_SECONDS = 15
SPACEWX_CACHE_FILE = "spaceweather_cache.json"
# Automatic downloads: at most once per hour (Wavelog itself refreshes hourly).
SPACEWX_MIN_FETCH_INTERVAL = 3600
# A cache younger than this is not downloaded again after an app restart.
SPACEWX_CACHE_REUSE_SECONDS = 60 * 60
# Manual "refresh now": at most once a minute.
SPACEWX_MANUAL_MIN_INTERVAL = 60
# One timer while the feature is ON: re-render (day/night, age) and download
# when due.
SPACEWX_TICK_MS = 5 * 60 * 1000
SPACEWX_STARTUP_DELAY_MS = 4000
SPACEWX_TOOLTIP_DELAY_MS = 350
# Values are "fresh" for display colours and for QSO fields up to 3 hours.
SPACEWX_FRESH_SECONDS = 3 * 3600

BAND_GROUPS = ("80m-40m", "30m-20m", "17m-15m", "12m-10m")
BAND_GROUP_LABELS = {"80m-40m": "80-40", "30m-20m": "30-20", "17m-15m": "17-15", "12m-10m": "12-10"}
CONDITIONS = ("Good", "Fair", "Poor")
CONDITION_TEXT_DE = {"Good": "gut", "Fair": "mittel", "Poor": "schlecht"}

# ADIF 3.1 types/ranges: SFI Integer 0-300, A_INDEX 0-400, K_INDEX Integer 0-9.
QSO_INDEX_FIELDS = (("SFI", "sfi", 300), ("A_INDEX", "a_index", 400), ("K_INDEX", "k_index", 9))

_MONTHS = {name: index for index, name in enumerate(
    ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"), start=1)}

_UPDATED_RE = re.compile(r"(\d{1,2}) ([A-Z][a-z]{2}) (\d{4}) (\d{2})(\d{2}) GMT")
_BAND_RE = re.compile(
    r"<band\s+name=\"(80m-40m|30m-20m|17m-15m|12m-10m)\"\s+time=\"(day|night)\"\s*>\s*(Good|Fair|Poor)\s*</band>",
    re.IGNORECASE,
)
_INT_RE = re.compile(r"\d{1,4}")
_FLOAT_RE = re.compile(r"\d{1,5}(?:\.\d{1,3})?")
_XRAY_RE = re.compile(r"[ABCMX]\d{1,3}(?:\.\d{1,2})?")
_TEXT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 .+\-/]{0,31}")
_NO_REPORT = frozenset({"", "NO REPORT", "NORPT", "N/A", "NA", "..", "-", "--"})


# --------------------------------------------------------------------------
# Pure data functions (unit-tested without Tk)
# --------------------------------------------------------------------------
def _field_text(block: str, tag: str) -> str | None:
    match = re.search(rf"<{tag}>([^<>]{{0,64}})</{tag}>", block, re.IGNORECASE)
    if match is None:
        return None
    text = " ".join(html.unescape(match.group(1)).split())
    if text.upper() in _NO_REPORT:
        return None
    return text


def _int_value(text: Any, upper: int = 9999) -> int | None:
    value = str(text if text is not None else "").strip()
    if not _INT_RE.fullmatch(value):
        return None
    number = int(value)
    return number if 0 <= number <= upper else None


def _float_value(text: Any, upper: float = 99999.0) -> float | None:
    value = str(text if text is not None else "").strip()
    if not _FLOAT_RE.fullmatch(value):
        return None
    number = float(value)
    return number if 0.0 <= number <= upper else None


def _pattern_value(text: Any, pattern: re.Pattern) -> str:
    value = " ".join(str(text if text is not None else "").split())
    if value.upper() in _NO_REPORT:
        return ""
    return value if pattern.fullmatch(value) else ""


def parse_hamqsl_time(text: Any) -> float | None:
    """``"25 Dec 2026 0012 GMT"`` -> epoch seconds (locale independent)."""
    match = _UPDATED_RE.fullmatch(" ".join(str(text or "").split()))
    if match is None:
        return None
    day, month_name, year, hour, minute = match.groups()
    month = _MONTHS.get(month_name)
    if month is None:
        return None
    try:
        moment = datetime(int(year), month, int(day), int(hour), int(minute), tzinfo=timezone.utc)
    except ValueError:
        return None
    return moment.timestamp()


def _normalize_bands(raw: Any) -> dict[str, dict[str, str]]:
    bands: dict[str, dict[str, str]] = {}
    if not isinstance(raw, dict):
        return bands
    for group in BAND_GROUPS:
        entry = raw.get(group)
        if not isinstance(entry, dict):
            continue
        cleaned = {}
        for period in ("day", "night"):
            value = str(entry.get(period) or "").strip().capitalize()
            if value in CONDITIONS:
                cleaned[period] = value
        if cleaned:
            bands[group] = cleaned
    return bands


def normalize_spaceweather(raw: Any) -> dict[str, Any] | None:
    """Validated copy of a parsed/cached record, or None when it has no core value."""
    if not isinstance(raw, dict):
        return None
    updated = " ".join(str(raw.get("updated") or "").split())
    if not _UPDATED_RE.fullmatch(updated):
        updated = ""
    data = {
        "updated": updated,
        "updated_ts": parse_hamqsl_time(updated),
        "sfi": _int_value(raw.get("sfi"), 999),
        "sunspots": _int_value(raw.get("sunspots"), 999),
        "a_index": _int_value(raw.get("a_index"), 999),
        "k_index": _int_value(raw.get("k_index"), 9),
        "xray": _pattern_value(raw.get("xray"), _XRAY_RE),
        "aurora": _int_value(raw.get("aurora"), 99),
        "solarwind": _float_value(raw.get("solarwind"), 5000.0),
        "geomagfield": _pattern_value(raw.get("geomagfield"), _TEXT_RE),
        "signalnoise": _pattern_value(raw.get("signalnoise"), _TEXT_RE),
        "bands": _normalize_bands(raw.get("bands")),
    }
    if data["sfi"] is None and data["a_index"] is None and data["k_index"] is None:
        return None
    return data


def parse_hamqsl(text: Any) -> dict[str, Any] | None:
    """Parse HamQSL ``solarxml.php`` with strict per-field patterns.

    Returns None for anything that is not a solardata feed with at least one
    of SFI, A or K.  Values may carry leading spaces or be "No Report".
    """
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    if not isinstance(text, str) or len(text) > SPACEWX_MAX_RESPONSE_BYTES * 2:
        return None
    # Plain find() instead of a lazy DOTALL regex: a hostile response without a
    # closing tag would otherwise make the search quadratic (holding the GIL).
    lowered = text.lower()
    start = lowered.find("<solardata>")
    if start < 0:
        return None
    start += len("<solardata>")
    end = lowered.find("</solardata>", start)
    if end < 0:
        return None
    block = text[start:end]
    raw: dict[str, Any] = {
        "updated": _field_text(block, "updated") or "",
        "sfi": _field_text(block, "solarflux"),
        "sunspots": _field_text(block, "sunspots"),
        "a_index": _field_text(block, "aindex"),
        "k_index": _field_text(block, "kindex"),
        "xray": _field_text(block, "xray"),
        "aurora": _field_text(block, "aurora"),
        "solarwind": _field_text(block, "solarwind"),
        "geomagfield": _field_text(block, "geomagfield"),
        "signalnoise": _field_text(block, "signalnoise"),
    }
    bands: dict[str, dict[str, str]] = {}
    for name, period, value in _BAND_RE.findall(block):
        bands.setdefault(name.lower(), {})[period.lower()] = value.capitalize()
    raw["bands"] = bands
    return normalize_spaceweather(raw)


def fetch_hamqsl(*, timeout: int = SPACEWX_TIMEOUT_SECONDS) -> str:
    request = urllib.request.Request(
        SPACEWX_URL, headers={"User-Agent": USER_AGENT, "Accept": "text/xml, application/xml"},
    )
    with secure_urlopen(request, timeout=timeout) as response:
        payload = response.read(SPACEWX_MAX_RESPONSE_BYTES + 1)
    if len(payload) > SPACEWX_MAX_RESPONSE_BYTES:
        raise ValueError("Antwort von hamqsl.com ist unerwartet groß")
    return payload.decode("utf-8", errors="replace")


_SPACEWX_CACHE_MAX_BYTES = 256 * 1024


def _read_cache_payload(data_dir: Path) -> dict[str, Any] | None:
    path = Path(data_dir) / SPACEWX_CACHE_FILE
    try:
        if path.stat().st_size > _SPACEWX_CACHE_MAX_BYTES:
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # missing, unreadable, corrupt, absurdly nested JSON ...
        return None
    return payload if isinstance(payload, dict) else None


def load_spaceweather_attempt(data_dir: Path) -> float:
    """Time of the last download attempt (also failed ones) from the cache file."""
    payload = _read_cache_payload(data_dir) or {}
    try:
        value = float(payload.get("last_attempt") or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return value if math.isfinite(value) and value > 0 else 0.0


def store_spaceweather_attempt(data_dir: Path, attempt: float) -> None:
    payload = _read_cache_payload(data_dir) or {"version": 1}
    payload["last_attempt"] = attempt
    path = Path(data_dir) / SPACEWX_CACHE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=1), encoding="utf-8")
    os.replace(temporary, path)


def load_spaceweather_cache(data_dir: Path) -> tuple[dict[str, Any] | None, float]:
    try:
        payload = _read_cache_payload(data_dir)
        if payload is None:
            return None, 0.0
        if not isinstance(payload, dict):
            return None, 0.0
        fetched = float(payload.get("fetched") or 0.0)
        data = normalize_spaceweather(payload.get("data"))
        if data is None or not math.isfinite(fetched) or fetched <= 0:
            return None, 0.0
        return data, fetched
    except Exception:
        return None, 0.0


def store_spaceweather_cache(data_dir: Path, data: dict[str, Any], fetched: float) -> None:
    path = Path(data_dir) / SPACEWX_CACHE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps({"version": 1, "fetched": fetched, "last_attempt": fetched, "data": data}, indent=1),
                         encoding="utf-8")
    os.replace(temporary, path)


def solar_elevation(latitude: float, longitude: float, when: datetime) -> float:
    """Approximate solar elevation in degrees (NOAA general solar position)."""
    moment = when.astimezone(timezone.utc)
    day_of_year = moment.timetuple().tm_yday
    hour = moment.hour + moment.minute / 60.0 + moment.second / 3600.0
    gamma = 2.0 * math.pi / 365.0 * (day_of_year - 1 + (hour - 12.0) / 24.0)
    equation_of_time = 229.18 * (
        0.000075 + 0.001868 * math.cos(gamma) - 0.032077 * math.sin(gamma)
        - 0.014615 * math.cos(2 * gamma) - 0.040849 * math.sin(2 * gamma)
    )
    declination = (
        0.006918 - 0.399912 * math.cos(gamma) + 0.070257 * math.sin(gamma)
        - 0.006758 * math.cos(2 * gamma) + 0.000907 * math.sin(2 * gamma)
        - 0.002697 * math.cos(3 * gamma) + 0.00148 * math.sin(3 * gamma)
    )
    true_solar_minutes = hour * 60.0 + equation_of_time + 4.0 * longitude
    hour_angle = math.radians(true_solar_minutes / 4.0 - 180.0)
    lat = math.radians(latitude)
    cos_zenith = math.sin(lat) * math.sin(declination) + math.cos(lat) * math.cos(declination) * math.cos(hour_angle)
    cos_zenith = max(-1.0, min(1.0, cos_zenith))
    return 90.0 - math.degrees(math.acos(cos_zenith))


def locator_position(locator: str) -> tuple[float, float] | None:
    try:
        from xota import maidenhead_coordinates
        return maidenhead_coordinates(locator)
    except Exception:
        return None


def is_daytime(locator: str, when: datetime) -> tuple[bool, bool]:
    """(day?, from locator?) -- sun elevation > -6° at the locator, else 06-18 UTC."""
    position = locator_position(locator) if str(locator or "").strip() else None
    if position is not None:
        return solar_elevation(position[0], position[1], when) > -6.0, True
    hour = when.astimezone(timezone.utc).hour
    return 6 <= hour < 18, False


def qso_epoch(qso: dict[str, Any]) -> float | None:
    date = re.sub(r"\D", "", str(qso.get("qso_date") or ""))
    clock = re.sub(r"\D", "", str(qso.get("time_on") or ""))
    if len(date) != 8 or len(clock) not in (4, 6):
        return None
    try:
        moment = datetime(
            int(date[:4]), int(date[4:6]), int(date[6:8]), int(clock[:2]), int(clock[2:4]),
            int(clock[4:6] or 0) if len(clock) == 6 else 0, tzinfo=timezone.utc,
        )
    except ValueError:
        return None
    return moment.timestamp()


def data_is_fresh(data: dict[str, Any] | None, fetched: float, now: float) -> bool:
    """Fetched ≤ 3 h ago (local clock) and the feed was not a stale cached page.

    HamQSL's <updated> is the time the page was rendered (server clock). It is
    compared with OUR fetch time, not with "now": a page rendered more than 3 h
    before we fetched it is stale (e.g. an old proxy copy). Up to 2 h in the
    other direction is tolerated, so a PC clock that runs behind does not
    silently disable the QSO fields.
    """
    if not data:
        return False
    if not -300 <= now - float(fetched or 0.0) <= SPACEWX_FRESH_SECONDS:
        return False
    updated = data.get("updated_ts")
    if updated is None:
        return False
    return -7200 <= float(fetched) - float(updated) <= SPACEWX_FRESH_SECONDS


def qso_index_fields(data: dict[str, Any] | None, fetched: float, qso: dict[str, Any], now: float) -> dict[str, str]:
    """ADIF SFI/A_INDEX/K_INDEX values for a NEW QSO, or {} when the rules forbid it."""
    if not data_is_fresh(data, fetched, now):
        return {}
    qso_time = qso_epoch(qso)
    if qso_time is None or abs(now - qso_time) > SPACEWX_FRESH_SECONDS:
        return {}
    fields: dict[str, str] = {}
    for adif_name, key, upper in QSO_INDEX_FIELDS:
        value = data.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= upper:
            fields[adif_name] = str(value)
    return fields


def fill_qso_indices(qso: dict[str, Any], fields: dict[str, str]) -> list[str]:
    """Add the fields to ``qso['adif_extra']``; never overwrite a present value."""
    if not fields:
        return []
    extra = qso.get("adif_extra")
    extra = dict(extra) if isinstance(extra, dict) else {}
    present = {str(name or "").strip().upper(): value for name, value in extra.items()}
    added = []
    for name, value in fields.items():
        if str(present.get(name) if present.get(name) is not None else "").strip():
            continue
        if str(qso.get(name.lower()) if qso.get(name.lower()) is not None else "").strip():
            continue
        for existing in [key for key in extra if str(key or "").strip().upper() == name]:
            del extra[existing]  # an empty variant spelled differently
        extra[name] = value
        added.append(name)
    if added:
        qso["adif_extra"] = extra
    return added


def condition_color(value: str | None, *, stale: bool = False) -> str:
    if stale:
        return theme.MUTED
    return {"Good": theme.OK, "Fair": theme.WARN, "Poor": theme.ERR}.get(str(value or ""), theme.MUTED)


def k_index_color(k_index: int | None, *, stale: bool = False) -> str:
    if stale or k_index is None:
        return theme.MUTED if stale else theme.TEXT
    if k_index >= 5:
        return theme.ERR
    if k_index == 4:
        return theme.WARN
    return theme.TEXT


def format_age(seconds: float, tr: Callable[[str], str]) -> str:
    seconds = max(0.0, float(seconds))
    if seconds < 90:
        return tr("{n} min").format(n=1)
    if seconds < 2 * 3600:
        return tr("{n} min").format(n=int(round(seconds / 60)))
    if seconds < 48 * 3600:
        return tr("{n} h").format(n=int(seconds // 3600))
    days = int(seconds // 86400)
    return tr("1 Tag") if days == 1 else tr("{n} Tagen").format(n=days)


def condition_label(value: str | None, language: str) -> str:
    if value not in CONDITIONS:
        return "–"
    return value if language == "en" else CONDITION_TEXT_DE[value]


def _shown(value: Any) -> str:
    if value is None or value == "":
        return "–"
    if isinstance(value, float):
        return f"{value:.0f}" if value >= 100 else f"{value:g}"
    return str(value)


def strip_values_text(data: dict[str, Any] | None) -> tuple[str, str, str]:
    """('SFI 92 ·', 'K 5', '· A 44') -- three labels so K can be coloured."""
    data = data or {}
    return (f"SFI {_shown(data.get('sfi'))} ·", f"K {_shown(data.get('k_index'))}",
            f"· A {_shown(data.get('a_index'))}")


def tooltip_model(
    data: dict[str, Any] | None, fetched: float, now: float, *, offline: bool, loading: bool,
    is_day: bool, day_from_locator: bool, language: str, tr: Callable[[str], str],
) -> dict[str, Any]:
    """Every tooltip text (translated) -- kept pure for tests."""
    lines: list[str] = []
    bands: list[tuple[str, str, str, str | None, str | None]] = []
    if data:
        lines.append(tr("SFI {sfi} · Sonnenflecken {ssn}").format(sfi=_shown(data.get("sfi")), ssn=_shown(data.get("sunspots"))))
        lines.append(tr("A-Index {a} · K-Index {k}").format(a=_shown(data.get("a_index")), k=_shown(data.get("k_index"))))
        lines.append(tr("Röntgen {xray} · Sonnenwind {wind} km/s").format(
            xray=_shown(data.get("xray")), wind=_shown(data.get("solarwind"))))
        lines.append(tr("Erdmagnetfeld: {value}").format(value=_shown(data.get("geomagfield"))))
        lines.append(tr("Rauschen: {value} · Polarlicht: {aurora}").format(
            value=_shown(data.get("signalnoise")), aurora=_shown(data.get("aurora"))))
        for group in BAND_GROUPS:
            entry = (data.get("bands") or {}).get(group, {})
            day, night = entry.get("day"), entry.get("night")
            bands.append((group, condition_label(day, language), condition_label(night, language), day, night))
    period = tr("Jetzt: Tag") if is_day else tr("Jetzt: Nacht")
    period += " " + (tr("(Sonnenstand am eigenen Locator)") if day_from_locator else tr("(ohne Locator: 06–18 UTC)"))
    status: list[str] = []
    if data and data.get("updated"):
        status.append(tr("HamQSL-Stand: {updated}").format(updated=data["updated"]))
    if data and fetched > 0:
        age = format_age(now - fetched, tr)
        if offline:
            status.append(tr("zuletzt aktualisiert vor {age} · offline").format(age=age))
        else:
            status.append(tr("Abgerufen vor {age}").format(age=age))
    elif loading:
        status.append(tr("Wird geladen …"))
    elif offline:
        status.append(tr("Noch keine Daten · offline"))
    else:
        status.append(tr("Noch keine Daten"))
    return {"title": tr("Funkwetter (HamQSL)"), "lines": lines, "bands": bands, "period": period,
            "status": status, "credit": tr(SPACEWX_CREDIT), "hint": tr("Rechtsklick: aktualisieren oder ausblenden"),
            "is_day": is_day}


# --------------------------------------------------------------------------
# Tk mixin
# --------------------------------------------------------------------------
class SpaceWeatherFeatureMixin:
    def _init_spaceweather_feature(self) -> None:
        self.spacewx_data: dict[str, Any] | None = None
        self.spacewx_fetched = 0.0
        self.spacewx_job = None
        self.spacewx_fetch_running = False
        self.spacewx_last_attempt = 0.0
        self.spacewx_last_error = ""
        self.spacewx_offline = False
        self.spacewx_strip: tk.Frame | None = None
        self.spacewx_tip: tk.Toplevel | None = None
        self.spacewx_tip_job = None
        self.spacewx_layout_mode = ""
        self._spacewx_settings_loading = False
        data, fetched = load_spaceweather_cache(self._spacewx_data_dir())
        if data is not None:
            self.spacewx_data, self.spacewx_fetched = data, fetched
        attempt = load_spaceweather_attempt(self._spacewx_data_dir())
        if 0 < attempt <= time.time():
            # Persisted so a restart (also offline) does not download again
            # within the hour.
            self.spacewx_last_attempt = attempt

    # -- settings ----------------------------------------------------------------
    def _spacewx_data_dir(self) -> Path:
        return Path(getattr(self, "data_dir", None) or app_data_dir())

    def _spacewx_enabled(self) -> bool:
        return bool(getattr(getattr(self, "ui_preferences", None), "spaceweather_enabled", True))

    def _spacewx_qso_fields_enabled(self) -> bool:
        return self._spacewx_enabled() and bool(
            getattr(getattr(self, "ui_preferences", None), "spaceweather_qso_fields", True))

    def _spacewx_store_preferences(self, *, enabled: bool, qso_fields: bool) -> None:
        current = self.ui_preferences
        updated = dataclasses.replace(current, spaceweather_enabled=bool(enabled), spaceweather_qso_fields=bool(qso_fields))
        self.ui_preferences = updated
        try:
            save_ui_preferences(self._spacewx_data_dir(), updated)
        except OSError as exc:
            write_startup_log("Funkwetter-Einstellung konnte nicht gespeichert werden: " + repr(exc))

    def _build_spaceweather_settings(self, parent, row: int) -> int:
        """Two checkbuttons + muted explanation in the 'App-weite Einstellungen' card."""
        from tkinter import ttk

        self._spacewx_settings_loading = True
        self.set_spacewx_enabled = tk.BooleanVar(value=self._spacewx_enabled())
        self.set_spacewx_qso_fields = tk.BooleanVar(
            value=bool(getattr(self.ui_preferences, "spaceweather_qso_fields", True)))
        ttk.Checkbutton(
            parent, text="Funkwetter anzeigen\n(lädt stündlich von hamqsl.com)", variable=self.set_spacewx_enabled,
        ).grid(row=row, column=0, columnspan=2, sticky="w", pady=(8, 0))
        self.spacewx_qso_check = ttk.Checkbutton(
            parent, text="SFI, A- und K-Index\nin neue QSOs eintragen", variable=self.set_spacewx_qso_fields,
        )
        self.spacewx_qso_check.grid(row=row + 1, column=0, columnspan=2, sticky="w", padx=(22, 0), pady=(4, 0))
        ttk.Label(
            parent,
            text=(
                "Standardmäßig an: SFI, K- und A-Index plus HamQSL-Bandbedingungen oben neben dem Profil "
                "(Daten N0NBH, höchstens stündlich, offline ohne Meldung). Die Indizes kommen nur in frisch "
                "geloggte QSOs, nie in Importe. Wirkt sofort."
            ),
            style="Muted.Card.TLabel", wraplength=470,
        ).grid(row=row + 2, column=0, columnspan=2, sticky="w", pady=(4, 0))
        self.set_spacewx_enabled.trace_add("write", self._spacewx_settings_changed)
        self.set_spacewx_qso_fields.trace_add("write", self._spacewx_settings_changed)
        self._spacewx_update_settings_state()
        self._spacewx_settings_loading = False
        return row + 3

    def _spacewx_update_settings_state(self) -> None:
        check = getattr(self, "spacewx_qso_check", None)
        if check is None:
            return
        try:
            check.state(["!disabled"] if self.set_spacewx_enabled.get() else ["disabled"])
        except tk.TclError:
            pass

    def _spacewx_settings_changed(self, *_args) -> None:
        if self._spacewx_settings_loading:
            return
        try:
            enabled = bool(self.set_spacewx_enabled.get())
            qso_fields = bool(self.set_spacewx_qso_fields.get())
        except tk.TclError:
            return
        self._spacewx_update_settings_state()
        was_enabled = self._spacewx_enabled()
        self._spacewx_store_preferences(enabled=enabled, qso_fields=qso_fields)
        if enabled != was_enabled:
            self._spacewx_apply_enabled()

    def _spacewx_set_enabled(self, enabled: bool) -> None:
        """Quick toggle (strip context menu): same path as the settings checkbox."""
        var = getattr(self, "set_spacewx_enabled", None)
        if var is not None:
            var.set(bool(enabled))  # trace stores and applies
            return
        was_enabled = self._spacewx_enabled()
        self._spacewx_store_preferences(
            enabled=enabled, qso_fields=bool(getattr(self.ui_preferences, "spaceweather_qso_fields", True)))
        if enabled != was_enabled:
            self._spacewx_apply_enabled()

    def _spacewx_apply_enabled(self) -> None:
        if self._spacewx_enabled():
            self._spacewx_schedule(500)
        else:
            self._spacewx_cancel_job()
        self._spacewx_render()

    # -- timer / download --------------------------------------------------------
    def _spacewx_startup(self) -> None:
        """Called from _schedule_startup_tasks (after the autostarts)."""
        if self._spacewx_enabled():
            self._spacewx_schedule(0)

    def _spacewx_cancel_job(self) -> None:
        job, self.spacewx_job = self.spacewx_job, None
        if job is not None:
            try:
                self.after_cancel(job)
            except (tk.TclError, ValueError):
                pass

    def _spacewx_schedule(self, delay_ms: int) -> None:
        self._spacewx_cancel_job()
        if not self._spacewx_enabled() or getattr(self, "closing", False):
            return
        self.spacewx_job = self.after(max(0, int(delay_ms)), self._spacewx_tick)

    def _spacewx_tick(self) -> None:
        self.spacewx_job = None
        if not self._spacewx_enabled() or getattr(self, "closing", False):
            return
        if self._spacewx_fetch_due(time.time()):
            self._spacewx_fetch()
        self._spacewx_render()
        self.spacewx_job = self.after(SPACEWX_TICK_MS, self._spacewx_tick)

    def _spacewx_fetch_due(self, now: float) -> bool:
        if self.spacewx_fetch_running:
            return False
        since_attempt = now - self.spacewx_last_attempt
        if self.spacewx_last_attempt and 0 <= since_attempt < SPACEWX_MIN_FETCH_INTERVAL:
            return False
        since_fetch = now - self.spacewx_fetched
        if self.spacewx_data is not None and 0 <= since_fetch < SPACEWX_CACHE_REUSE_SECONDS:
            return False
        return True

    def _spacewx_refresh_now(self) -> None:
        if not self._spacewx_enabled() or self.spacewx_fetch_running:
            return
        if 0 <= time.time() - self.spacewx_last_attempt < SPACEWX_MANUAL_MIN_INTERVAL:
            return
        self._spacewx_fetch()
        self._spacewx_render()

    def _spacewx_fetch(self) -> None:
        if self.spacewx_fetch_running or getattr(self, "closing", False):
            return
        self.spacewx_fetch_running = True
        self.spacewx_last_attempt = time.time()
        try:
            store_spaceweather_attempt(self._spacewx_data_dir(), self.spacewx_last_attempt)
        except OSError:
            pass

        def worker():
            data = None
            error = ""
            try:
                data = parse_hamqsl(fetch_hamqsl())
                if data is None:
                    error = "Antwort von hamqsl.com nicht lesbar"
            except Exception as exc:  # network, TLS, HTTP status, size cap
                error = str(exc) or exc.__class__.__name__
            received = time.time()
            if getattr(self, "closing", False):
                return
            try:
                self.after(0, lambda: self._spacewx_fetch_done(data, error, received))
            except (RuntimeError, tk.TclError):
                # Window gone or no mainloop: release the flag so the next tick
                # can try again (plain attribute, no Tk call from this thread).
                self.spacewx_fetch_running = False

        threading.Thread(target=worker, name="spaceweather-fetch", daemon=True).start()

    def _spacewx_fetch_done(self, data: dict[str, Any] | None, error: str, received: float) -> None:
        self.spacewx_fetch_running = False
        if data is not None:
            self.spacewx_data, self.spacewx_fetched = data, received
            self.spacewx_offline = False
            if self.spacewx_last_error:
                write_startup_log("Funkwetter (hamqsl.com) wieder erreichbar")
            self.spacewx_last_error = ""
            try:
                store_spaceweather_cache(self._spacewx_data_dir(), data, received)
            except OSError as exc:
                write_startup_log("Funkwetter-Cache konnte nicht gespeichert werden: " + repr(exc))
        else:
            self.spacewx_offline = True
            error = (error or "unbekannter Fehler")[:200]
            if error != self.spacewx_last_error:
                # Changed-only: offline this would repeat every hour.
                write_startup_log("Funkwetter (hamqsl.com) nicht erreichbar: " + error)
            self.spacewx_last_error = error
        self._spacewx_render()

    # -- QSO fields --------------------------------------------------------------
    def _spacewx_fill_new_qso(self, qso: dict[str, Any]) -> None:
        """Hook of the four live save paths, BEFORE the record is stored."""
        try:
            if not self._spacewx_qso_fields_enabled():
                return
            fill_qso_indices(qso, qso_index_fields(self.spacewx_data, self.spacewx_fetched, qso, time.time()))
        except Exception:
            pass  # optional data: never block saving a QSO

    # -- strip -------------------------------------------------------------------
    def _spacewx_locator(self) -> str:
        try:
            return str(self.db.get_setting("locator", "") or "")
        except Exception:
            return ""

    def _build_spaceweather_strip(self) -> None:
        host = getattr(self, "header_side", None)
        if host is None:
            return
        strip = tk.Frame(host, bg=theme.BG)
        self.spacewx_strip = strip
        font = ("Segoe UI", 8)
        self.spacewx_value_labels = []
        for column in range(3):
            label = tk.Label(strip, text="", bg=theme.BG, fg=theme.TEXT, font=font, padx=0, pady=0)
            label.grid(row=0, column=column, padx=(0 if column == 0 else 3, 0))
            self.spacewx_value_labels.append(label)
        self.spacewx_groups = []
        for index, group in enumerate(BAND_GROUPS):
            dot = tk.Label(strip, text="●", bg=theme.BG, fg=theme.MUTED, font=("Segoe UI", 9), padx=0, pady=0)
            text = tk.Label(strip, text=BAND_GROUP_LABELS[group], bg=theme.BG, fg=theme.MUTED, font=font, padx=0, pady=0)
            self.spacewx_groups.append((group, dot, text, 3 + index * 2))
        for widget in [strip, *self.spacewx_value_labels, *(w for g in self.spacewx_groups for w in g[1:3])]:
            widget.bind("<Enter>", self._spacewx_tip_enter, add="+")
            widget.bind("<Leave>", self._spacewx_tip_leave, add="+")
            widget.bind("<Button-3>", self._spacewx_context_menu, add="+")
            widget.bind("<Button-2>", self._spacewx_context_menu, add="+")
        self._spacewx_render()

    def _spacewx_stale(self, now: float) -> bool:
        return not data_is_fresh(self.spacewx_data, self.spacewx_fetched, now)

    def _spacewx_render(self) -> None:
        strip = self.spacewx_strip
        if strip is None:
            return
        try:
            if not self._spacewx_enabled():
                self._spacewx_hide_tip()
                strip.grid_remove()
                return
            now = time.time()
            stale = self._spacewx_stale(now)
            data = self.spacewx_data or {}
            is_day, _from_locator = is_daytime(self._spacewx_locator(), datetime.now(timezone.utc))
            texts = strip_values_text(self.spacewx_data)
            colors = (theme.MUTED if stale else theme.TEXT, k_index_color(data.get("k_index"), stale=stale),
                      theme.MUTED if stale else theme.TEXT)
            for label, text, color in zip(self.spacewx_value_labels, texts, colors):
                if label.cget("text") != text or label.cget("fg") != color:
                    label.configure(text=text, fg=color)
            period = "day" if is_day else "night"
            for group, dot, text, _column in self.spacewx_groups:
                value = ((data.get("bands") or {}).get(group) or {}).get(period)
                color = condition_color(value, stale=stale)
                if dot.cget("fg") != color:
                    dot.configure(fg=color)
            if not strip.winfo_manager():
                strip.grid(row=1, column=0, sticky="e", pady=(1, 0))
            self._spacewx_apply_layout()
            if self.spacewx_tip is not None:
                self._spacewx_fill_tip()
        except tk.TclError:
            pass

    def _spacewx_layout_widths(self) -> dict[str, int]:
        values = sum(label.winfo_reqwidth() for label in self.spacewx_value_labels) + 6
        dots = sum(dot.winfo_reqwidth() + 6 for _g, dot, _t, _c in self.spacewx_groups)
        labels = sum(text.winfo_reqwidth() + 1 for _g, _d, text, _c in self.spacewx_groups)
        return {"values": values, "dots": values + dots, "full": values + dots + labels}

    def _spacewx_apply_layout(self) -> None:
        """Pick the richest strip that fits under the profile card (never widen the header)."""
        strip = self.spacewx_strip
        card = getattr(self, "header_profile_card", None)
        if strip is None or card is None or not self._spacewx_enabled():
            return
        try:
            limit = card.winfo_reqwidth()
            widths = self._spacewx_layout_widths()
            mode = "values"
            for candidate in ("full", "dots"):
                if widths[candidate] <= limit:
                    mode = candidate
                    break
            if mode == self.spacewx_layout_mode:
                return
            self.spacewx_layout_mode = mode
            for _group, dot, text, column in self.spacewx_groups:
                if mode == "values":
                    dot.grid_remove()
                    text.grid_remove()
                    continue
                dot.grid(row=0, column=column, padx=(6, 0))
                if mode == "full":
                    text.grid(row=0, column=column + 1, padx=(1, 0))
                else:
                    text.grid_remove()
        except tk.TclError:
            pass

    # -- tooltip -----------------------------------------------------------------
    def _spacewx_tip_enter(self, _event=None) -> None:
        if self.spacewx_tip_job is not None or self.spacewx_tip is not None:
            return
        try:
            self.spacewx_tip_job = self.after(SPACEWX_TOOLTIP_DELAY_MS, self._spacewx_show_tip)
        except tk.TclError:
            self.spacewx_tip_job = None

    def _spacewx_tip_leave(self, _event=None) -> None:
        strip = self.spacewx_strip
        try:
            if strip is not None:
                x, y = self.winfo_pointerxy()
                left, top = strip.winfo_rootx(), strip.winfo_rooty()
                if left <= x < left + strip.winfo_width() and top <= y < top + strip.winfo_height():
                    return  # moved between the strip's own labels
        except tk.TclError:
            pass
        self._spacewx_hide_tip()

    def _spacewx_hide_tip(self) -> None:
        job, self.spacewx_tip_job = self.spacewx_tip_job, None
        if job is not None:
            try:
                self.after_cancel(job)
            except (tk.TclError, ValueError):
                pass
        tip, self.spacewx_tip = self.spacewx_tip, None
        if tip is not None:
            try:
                tip.destroy()
            except tk.TclError:
                pass

    def _spacewx_show_tip(self) -> None:
        self.spacewx_tip_job = None
        strip = self.spacewx_strip
        if strip is None or getattr(self, "closing", False) or not self._spacewx_enabled():
            return
        try:
            tip = tk.Toplevel(self)
            tip.withdraw()
            tip.overrideredirect(True)
            tip.configure(bg=theme.BORDER)
            self.spacewx_tip = tip
            self._spacewx_fill_tip()
            tip.update_idletasks()
            width, height = tip.winfo_reqwidth(), tip.winfo_reqheight()
            x = strip.winfo_rootx() + strip.winfo_width() - width
            y = strip.winfo_rooty() + strip.winfo_height() + 4
            x = max(0, min(x, self.winfo_screenwidth() - width))
            if y + height > self.winfo_screenheight():
                y = max(0, strip.winfo_rooty() - height - 4)
            tip.geometry(f"+{x}+{y}")
            tip.deiconify()
            tip.lift()
        except tk.TclError:
            self.spacewx_tip = None

    def _spacewx_tooltip_model(self) -> dict[str, Any]:
        now = time.time()
        is_day, from_locator = is_daytime(self._spacewx_locator(), datetime.now(timezone.utc))
        return tooltip_model(
            self.spacewx_data, self.spacewx_fetched, now, offline=self.spacewx_offline,
            loading=self.spacewx_fetch_running, is_day=is_day, day_from_locator=from_locator,
            language=getattr(self, "language", "de"), tr=self._tr,
        )

    def _spacewx_fill_tip(self) -> None:
        tip = self.spacewx_tip
        if tip is None:
            return
        for child in tip.winfo_children():
            child.destroy()
        model = self._spacewx_tooltip_model()
        body = tk.Frame(tip, bg=theme.CARD, padx=10, pady=8)
        body.pack(padx=1, pady=1)
        row = 0

        def label(text, *, fg=None, font=("Segoe UI", 9), column=0, columnspan=4, sticky="w", pady=0, padx=0):
            widget = tk.Label(body, text=text, bg=theme.CARD, fg=fg or theme.TEXT, font=font, justify="left", anchor="w")
            widget.grid(row=row, column=column, columnspan=columnspan, sticky=sticky, pady=pady, padx=padx)
            return widget

        label(model["title"], font=("Segoe UI Semibold", 10), pady=(0, 4))
        row += 1
        for line in model["lines"]:
            label(line)
            row += 1
        if model["bands"]:
            stale = self._spacewx_stale(time.time())
            is_day = model["is_day"]
            label(self._tr("Bänder"), fg=theme.MUTED, columnspan=1, pady=(6, 0))
            label(self._tr("Tag"), fg=theme.ACCENT if is_day else theme.MUTED, column=1, columnspan=1, pady=(6, 0), padx=(12, 0))
            label(self._tr("Nacht"), fg=theme.MUTED if is_day else theme.ACCENT, column=2, columnspan=1, pady=(6, 0), padx=(12, 0))
            row += 1
            for group, day_text, night_text, day, night in model["bands"]:
                label(group, columnspan=1)
                label("● " + day_text, fg=condition_color(day, stale=stale), column=1, columnspan=1, padx=(12, 0))
                label("● " + night_text, fg=condition_color(night, stale=stale), column=2, columnspan=1, padx=(12, 0))
                row += 1
        label(model["period"], fg=theme.MUTED, pady=(6, 0))
        row += 1
        for line in model["status"]:
            label(line, fg=theme.WARN if self.spacewx_offline else theme.MUTED)
            row += 1
        label(model["credit"], fg=theme.MUTED, pady=(6, 0))
        row += 1
        label(model["hint"], fg=theme.MUTED, font=("Segoe UI", 8))

    def _spacewx_context_menu(self, event=None) -> None:
        self._spacewx_hide_tip()
        try:
            menu = tk.Menu(self, tearoff=False)
            menu.add_command(label=self._tr("Funkwetter jetzt aktualisieren"), command=self._spacewx_refresh_now)
            menu.add_command(label=self._tr("Funkwetter ausblenden"), command=self._spacewx_hide_from_menu)
            if hasattr(self, "settings_notebook"):
                menu.add_command(label=self._tr("Funkwetter-Einstellungen …"), command=self._spacewx_open_settings)
            x = event.x_root if event is not None else self.winfo_pointerx()
            y = event.y_root if event is not None else self.winfo_pointery()
            menu.tk_popup(x, y)
            menu.grab_release()
        except tk.TclError:
            pass

    def _spacewx_hide_from_menu(self) -> None:
        self._spacewx_set_enabled(False)
        try:
            self.status_var.set(self._tr("Funkwetter ausgeblendet · wieder einschalten unter Einstellungen → Allgemein"))
        except (AttributeError, tk.TclError):
            pass

    def _spacewx_open_settings(self) -> None:
        try:
            self._show_page("settings")
            self.settings_notebook.select(0)
        except (AttributeError, tk.TclError):
            pass
