"""DX-Alarm (v0.25.0): desktop notification for a new DXCC, band or mode.

A spot raises an alarm when the local logbook of the active profile has
* never worked its DXCC entity (``new_dxcc``, default on),
* worked the entity, but not on this band (``new_band``, default on),
* worked the entity on this band, but not in this mode (``new_mode``,
  default off).
The entity comes from the CTY.DAT lookup of the callsign (stored country only
as fallback) – the same rule as the DX Cluster "Gearbeitet" column and the
DXpedition worked status.  SSB/USB/LSB count as one mode, FT8 and FT4 stay
separate (as in ``normalize_worked_mode``).

Sources:
* spots of the own DX Cluster connection as they arrive (no extra network);
* Live DXpeditionen: while the alarm is on, the da6it.de spot summary is
  fetched in the background every 5 minutes with the existing fetch code of
  ``feature_dxpeditions`` (worker thread, timeout, size cap).  While the alarm
  is off nothing changes: that page still fetches only while it is visible.

Offline, a disconnected cluster or a failing da6it.de request never show an
error: there are simply no alarms, and the settings card shows a quiet status
line.  Settings are stored per logger profile (like the DX Cluster host and
the DXpedition auto refresh), because "new" always refers to the logbook of
that profile; the alarm is off by default.

The decision logic is a pure function (:func:`decide_alarm`) with O(1) set
lookups; the sets are built once per logbook refresh in the refresh worker
(:func:`build_alarm_index`), never per spot on the Tk thread.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Collection, Iterable

import tkinter as tk
from tkinter import ttk

import notifications
from app_common import write_startup_log
from dx_cluster import comment_spot_mode, ft_window_mode, normalize_worked_mode
from feature_dxpeditions import active_slots
from logger_core import band_from_mhz
from ui_theme import theme


ALARM_NEW_DXCC = "new_dxcc"
ALARM_NEW_BAND = "new_band"
ALARM_NEW_MODE = "new_mode"
ALARM_PRIORITY = {ALARM_NEW_DXCC: 0, ALARM_NEW_BAND: 1, ALARM_NEW_MODE: 2}
ALARM_TITLES = {
    "de": {
        ALARM_NEW_DXCC: "DX-Alarm: neues DXCC",
        ALARM_NEW_BAND: "DX-Alarm: neues Band",
        ALARM_NEW_MODE: "DX-Alarm: neuer Mode",
    },
    "en": {
        ALARM_NEW_DXCC: "DX alert: new DXCC",
        ALARM_NEW_BAND: "DX alert: new band",
        ALARM_NEW_MODE: "DX alert: new mode",
    },
}
# German status texts of the last alarm (translated via ui_preferences).
ALARM_KIND_LABELS = {
    ALARM_NEW_DXCC: "neues DXCC",
    ALARM_NEW_BAND: "neues Band",
    ALARM_NEW_MODE: "neuer Mode",
}

# Bands offered in the filter (160 m – 6 m).  A licence-class preset can later
# simply narrow this set; spots on other bands never alarm.
ALARM_BANDS = ("160m", "80m", "60m", "40m", "30m", "20m", "17m", "15m", "12m", "10m", "6m")
# Mode groups: key, German label.  AM/FM count as phone ("SSB").
ALARM_MODE_GROUPS = (("cw", "CW"), ("ssb", "SSB"), ("ft", "FT8/FT4"), ("digi", "andere Digi"))
_PHONE_MODES = frozenset({"SSB", "USB", "LSB", "AM", "FM"})
_FT_MODES = frozenset({"FT8", "FT4"})

SOURCE_CLUSTER = "cluster"
SOURCE_DXPED = "dxped"

CLUSTER_MAX_AGE_SECONDS = 10 * 60  # a cluster connect may replay a backlog
DXPED_MAX_AGE_SECONDS = 30 * 60  # "active" as on the Live DXpeditionen page
FUTURE_TOLERANCE_SECONDS = 5 * 60
RATE_LIMIT_SECONDS = 30 * 60
RATE_LIMIT_MAX_KEYS = 1000
DXPED_BACKGROUND_SECONDS = 5 * 60
ALARM_TICK_MS = 30_000
# The notification queue keeps 3 items (shared with the QSO notification); a
# burst (cluster backlog, first DXpedition download) shows at most the two most
# important alarms and one summary for the rest.  Hits of both sources are
# collected for ALARM_BATCH_MS and leave in one batch.
MAX_INDIVIDUAL_PER_BATCH = 2
ALARM_BATCH_MS = 1500
# A (re)connect may replay older spots: ignore spots from before the login.
CLUSTER_CONNECT_SLACK_SECONDS = 60
# Just-logged QSOs count as worked until the next worked index contains them.
PENDING_WORKED_MAX_SECONDS = 15 * 60
# Several consecutive cluster spots dropped for age with (nearly) the same age
# point to a wrong PC clock (spot times are cluster UTC, age uses the PC clock).
CLOCK_HINT_MIN_DROPS = 5
CLOCK_HINT_MAX_SPREAD_SECONDS = 120
CLOCK_HINT_CONNECT_GRACE_SECONDS = 60
CLOCK_HINT_TEXT = "PC-Uhr weicht ab? Cluster-Spots werden ignoriert"

SETTING_PREFIX = "dx_alarm_"
_MISSING = "\u0000missing"  # get_setting default: tells "never saved" from "saved empty"
_BOOL_DEFAULTS = (
    ("enabled", False),
    ("new_dxcc", True),
    ("new_band", True),
    ("new_mode", False),
    ("source_cluster", True),
    ("source_dxped", True),
)


@dataclass(frozen=True)
class DxAlarmConfig:
    enabled: bool = False
    new_dxcc: bool = True
    new_band: bool = True
    new_mode: bool = False
    source_cluster: bool = True
    source_dxped: bool = True
    bands: frozenset = frozenset(ALARM_BANDS)
    mode_groups: frozenset = frozenset(key for key, _label in ALARM_MODE_GROUPS)

    @classmethod
    def from_getter(cls, getter: Callable[[str, str], str]) -> "DxAlarmConfig":
        values: dict = {}
        for name, default in _BOOL_DEFAULTS:
            raw = str(getter(SETTING_PREFIX + name, "1" if default else "0") or "").strip()
            values[name] = raw == "1" if raw in {"0", "1"} else default
        raw_bands = getter(SETTING_PREFIX + "bands", _MISSING)
        if raw_bands == _MISSING:
            bands = frozenset(ALARM_BANDS)
        else:
            bands = frozenset(part for part in str(raw_bands).split(",") if part in ALARM_BANDS)
        raw_modes = getter(SETTING_PREFIX + "modes", _MISSING)
        groups = {key for key, _label in ALARM_MODE_GROUPS}
        if raw_modes == _MISSING:
            modes = frozenset(groups)
        else:
            modes = frozenset(part for part in str(raw_modes).split(",") if part in groups)
        return cls(bands=bands, mode_groups=modes, **values)

    def settings(self) -> dict[str, str]:
        result = {SETTING_PREFIX + name: "1" if getattr(self, name) else "0" for name, _default in _BOOL_DEFAULTS}
        result[SETTING_PREFIX + "bands"] = ",".join(band for band in ALARM_BANDS if band in self.bands)
        result[SETTING_PREFIX + "modes"] = ",".join(key for key, _label in ALARM_MODE_GROUPS if key in self.mode_groups)
        return result

    def source_enabled(self, source: str) -> bool:
        return self.source_cluster if source == SOURCE_CLUSTER else self.source_dxped


@dataclass(frozen=True)
class DxAlarmIndex:
    """What the logbook has worked, per DXCC entity (built in the worker)."""

    entities: frozenset = frozenset()
    entity_bands: frozenset = frozenset()  # (entity, band)
    entity_band_modes: frozenset = frozenset()  # (entity, band, alarm mode)


@dataclass(frozen=True)
class AlarmCandidate:
    call: str
    entity: str  # CTY.DAT country name ("" = unknown)
    band: str
    mode: str  # as spotted (may be empty or "?")
    frequency_hz: int
    spotted_ts: float  # epoch seconds
    source: str = SOURCE_CLUSTER
    dxpedition: bool = False
    # Mode only guessed from a generic digital band-plan segment ("MFSK"):
    # good enough for the mode filter, never a "new mode" on its own.
    mode_estimated: bool = False


@dataclass
class AlarmRateLimiter:
    """Same call + band + mode at most once per window; bounded memory."""

    window_seconds: float = RATE_LIMIT_SECONDS
    max_keys: int = RATE_LIMIT_MAX_KEYS
    last: dict = field(default_factory=dict)

    def allowed(self, key: tuple, now: float) -> bool:
        previous = self.last.get(key)
        return previous is None or now - previous >= self.window_seconds or previous - now > self.window_seconds

    def record(self, key: tuple, now: float) -> None:
        self.last[key] = now
        if len(self.last) > self.max_keys:
            cutoff = now - self.window_seconds
            for old in [k for k, ts in self.last.items() if ts < cutoff]:
                del self.last[old]
            if len(self.last) > self.max_keys:
                # Still full of recent keys: forget the oldest ones.
                for old, _ts in sorted(self.last.items(), key=lambda item: item[1])[: len(self.last) - self.max_keys]:
                    del self.last[old]


def alarm_mode(mode: str, frequency_hz: int = 0, band: str = "") -> str:
    """Mode used for "new mode": worked-mode normalisation, SSB/USB/LSB as one."""
    text = (mode or "").strip().upper()
    if text in {"", "?"}:
        return ""
    value = normalize_worked_mode(text, frequency_hz, band)
    return "SSB" if value in {"USB", "LSB"} else value


def mode_group(mode: str) -> str:
    """Filter group of a mode; "" when the mode is unknown."""
    value = alarm_mode(mode)
    if not value:
        return ""
    if value == "CW":
        return "cw"
    if value in _PHONE_MODES:
        return "ssb"
    if value in _FT_MODES:
        return "ft"
    return "digi"


def cluster_alarm_mode(mode: str, comment: str, frequency_hz: int) -> tuple[str, bool]:
    """Mode of a cluster spot for the alarm: ``(mode, estimated)``.

    A mode named in the comment wins.  Without one, the standard FT8/FT4
    windows decide (14075.3 kHz = FT8, as da6it.de estimates it), so both
    sources agree on band + mode.  A remaining band-plan "MFSK" guess is only
    "some digital mode" and is marked as estimated.
    """
    value = (mode or "").strip().upper()
    if comment_spot_mode(comment, frequency_hz):
        return value, False
    window = ft_window_mode(frequency_hz)
    if window:
        return window, False
    return value, value == "MFSK"


def worked_key(qso: dict, lookup: Callable[[str], object] | None = None) -> tuple[str, str, str] | None:
    """(entity, band, alarm mode) of a saved QSO – same rules as the worked index."""
    call = str(qso.get("call") or "").strip().upper()
    entity = ""
    if call and lookup is not None:
        try:
            info = lookup(call)
        except Exception:
            info = None
        entity = getattr(info, "country", "") or "" if info else ""
    if not entity:
        entity = str(qso.get("country") or "").strip()
    if not entity:
        return None
    band = str(qso.get("band") or "").strip().lower()
    frequency_hz = 0
    if not band:
        try:
            frequency_hz = int(round(float(str(qso.get("freq") or "0").replace(",", ".")) * 1_000_000))
        except (TypeError, ValueError):
            frequency_hz = 0
        if frequency_hz:
            band = band_from_mhz(frequency_hz / 1_000_000) or ""
    mode = normalize_worked_mode(str(qso.get("mode") or ""), frequency_hz, band) if band else ""
    if mode in {"USB", "LSB"}:
        mode = "SSB"
    return entity, band, mode


def build_alarm_index(
    worked_countries: Iterable[tuple[str, str, str]],
    entities: Iterable[str] = (),
    entity_bands: Iterable[tuple[str, str]] = (),
) -> DxAlarmIndex:
    """Index from the worked-country set of the logbook refresh worker.

    ``entities``/``entity_bands`` add QSOs that have no mode or band (they
    still count as "entity worked").
    """
    all_entities = set(entities)
    bands = set(entity_bands)
    modes = set()
    for country, band, mode in worked_countries:
        if not country:
            continue
        all_entities.add(country)
        bands.add((country, band))
        value = "SSB" if mode in {"USB", "LSB"} else mode
        if value:
            modes.add((country, band, value))
    return DxAlarmIndex(frozenset(all_entities), frozenset(bands), frozenset(modes))


def base_call(call: str) -> str:
    """Longest part of a slash call: ``EA8/DL1ABC`` and ``DL1ABC/P`` -> ``DL1ABC``."""
    text = (call or "").strip().upper()
    parts = [part for part in text.split("/") if part]
    return max(parts, key=len) if parts else ""


def _call_keys(call: str) -> set[str]:
    text = (call or "").strip().upper()
    return {value for value in (text, base_call(text)) if value}


def own_call_set(*calls: str) -> frozenset:
    """Own callsigns incl. their base call (DA6IT/P is still DA6IT)."""
    result: set[str] = set()
    for call in calls:
        result |= _call_keys(call)
    return frozenset(result)


def rate_key(candidate: AlarmCandidate) -> tuple[str, str, str]:
    """(call, band, mode group): FT8 from da6it.de and an FT8/digital cluster
    spot of the same call and band are one alarm, not two."""
    return (
        (candidate.call or "").strip().upper(),
        (candidate.band or "").strip().lower(),
        mode_group(candidate.mode) or "?",
    )


def classify_alarm(
    candidate: AlarmCandidate,
    config: DxAlarmConfig,
    index: DxAlarmIndex | None,
    *,
    now: float,
    own_calls: frozenset = frozenset(),
    pending: Collection = (),
) -> str | None:
    """Alarm kind for one spot, or ``None`` (pure; no rate limit).

    ``pending`` holds (entity, band, mode) of QSOs saved after the index was
    built; they count as worked until the next index contains them.
    """
    if not config.enabled or not config.source_enabled(candidate.source) or index is None:
        return None
    call = (candidate.call or "").strip().upper()
    if not call or (own_calls and _call_keys(call) & own_calls):
        return None
    max_age = DXPED_MAX_AGE_SECONDS if candidate.source == SOURCE_DXPED else CLUSTER_MAX_AGE_SECONDS
    age = now - float(candidate.spotted_ts or 0)
    if age > max_age or age < -FUTURE_TOLERANCE_SECONDS:
        return None
    band = (candidate.band or "").strip().lower()
    if band not in config.bands:
        return None
    group = mode_group(candidate.mode)
    if group:
        if group not in config.mode_groups:
            return None
    elif len(config.mode_groups) < len(ALARM_MODE_GROUPS):
        return None  # unknown mode passes only an unrestricted mode filter
    entity = (candidate.entity or "").strip()
    if not entity or entity == "—":
        return None
    if entity not in index.entities and not any(item[0] == entity for item in pending):
        return ALARM_NEW_DXCC if config.new_dxcc else None
    if (entity, band) not in index.entity_bands and not any(item[:2] == (entity, band) for item in pending):
        return ALARM_NEW_BAND if config.new_band else None
    mode = alarm_mode(candidate.mode, candidate.frequency_hz, band)
    if candidate.mode_estimated or not mode:
        return None  # an unknown or guessed mode is never "new"
    if (entity, band, mode) not in index.entity_band_modes and (entity, band, mode) not in pending:
        return ALARM_NEW_MODE if config.new_mode else None
    return None


def decide_alarm(
    candidate: AlarmCandidate,
    config: DxAlarmConfig,
    index: DxAlarmIndex | None,
    limiter: AlarmRateLimiter,
    *,
    now: float,
    own_calls: frozenset = frozenset(),
    pending: Collection = (),
) -> str | None:
    """:func:`classify_alarm` plus the 30-minute rate limit (records a hit)."""
    kind = classify_alarm(candidate, config, index, now=now, own_calls=own_calls, pending=pending)
    if kind is None:
        return None
    key = rate_key(candidate)
    if not limiter.allowed(key, now):
        return None
    limiter.record(key, now)
    return kind


def format_frequency(frequency_hz: int) -> str:
    try:
        hz = int(frequency_hz)
    except (TypeError, ValueError):
        return ""
    return f"{hz / 1_000_000:.3f} MHz" if hz > 0 else ""


def alarm_text(kind: str, candidate: AlarmCandidate, language: str = "de") -> tuple[str, str]:
    """Notification title and line, e.g. ``5H1LM · 20m CW · 14.025 MHz · Tanzania``."""
    titles = ALARM_TITLES["en" if language == "en" else "de"]
    band = (candidate.band or "").strip().lower()
    mode = alarm_mode(candidate.mode, candidate.frequency_hz, band)
    parts = [(candidate.call or "").strip().upper(), " ".join(value for value in (band, mode) if value)]
    parts.append(format_frequency(candidate.frequency_hz))
    parts.append(candidate.entity or "")
    if candidate.dxpedition or candidate.source == SOURCE_DXPED:
        parts.append("DXpedition")
    return titles.get(kind, titles[ALARM_NEW_DXCC]), " · ".join(part for part in parts if part)


def summary_text(rest: list[tuple[str, AlarmCandidate]], language: str = "de") -> tuple[str, str]:
    count = len(rest)
    title = f"DX alert: {count} more" if language == "en" else f"DX-Alarm: {count} weitere"
    calls = []
    for _kind, candidate in rest[:8]:
        band = (candidate.band or "").strip().lower()
        calls.append(f"{candidate.call} {band}".strip())
    more = " …" if count > 8 else ""
    return title, ", ".join(calls) + more


# --------------------------------------------------------------------------
# Tk feature
# --------------------------------------------------------------------------
class DxAlarmFeatureMixin:
    def _init_dxalarm_feature(self) -> None:
        self.dx_alarm_config = DxAlarmConfig()
        self.dx_alarm_index: DxAlarmIndex | None = None  # None = logbook not loaded yet
        self.dx_alarm_limiter = AlarmRateLimiter()
        self.dx_alarm_job = None
        self.dx_alarm_dxped_checked = 0.0  # last DXpedition download attempt (any trigger)
        self.dx_alarm_dxped_requested = 0.0  # last background download started by the alarm
        self.dx_alarm_cluster_checked = 0.0
        self.dx_alarm_last: tuple[float, str, str] | None = None  # (ts, kind, line)
        self.dx_alarm_count = 0
        self.dx_alarm_last_logged_error = ""
        self._dx_alarm_dxped_calls_source = None
        self._dx_alarm_dxped_calls: frozenset = frozenset()
        self.dx_alarm_status_labels: list[tk.Label] = []
        self.dx_alarm_loading = False
        self.dx_alarm_own_calls_cache: frozenset = frozenset()
        self.dx_alarm_batch: list[tuple[str, AlarmCandidate]] = []  # hits waiting for the batch flush
        self.dx_alarm_flush_job = None
        self.dx_alarm_pending_worked: dict[tuple[str, str, str], float] = {}  # just logged -> saved at
        self.dx_alarm_cluster_connected_ts = 0.0  # login of the current cluster connection (PC clock)
        self.dx_alarm_clock_drops: list[float] = []  # ages of consecutive age-dropped cluster spots
        self.dx_alarm_clock_hint = False

    # -- settings ----------------------------------------------------------------
    def _dx_alarm_settings_ready(self) -> bool:
        return getattr(self, "db", None) is not None

    def _dx_alarm_vars(self) -> None:
        """Tk variables shared by the settings card and the quick toggles."""
        if hasattr(self, "dx_alarm_enabled_var"):
            return
        config = self.dx_alarm_config
        self.dx_alarm_enabled_var = tk.BooleanVar(value=config.enabled)
        self.dx_alarm_flag_vars = {
            name: tk.BooleanVar(value=getattr(config, name))
            for name, _default in _BOOL_DEFAULTS if name != "enabled"
        }
        self.dx_alarm_band_vars = {band: tk.BooleanVar(value=band in config.bands) for band in ALARM_BANDS}
        self.dx_alarm_mode_vars = {
            key: tk.BooleanVar(value=key in config.mode_groups) for key, _label in ALARM_MODE_GROUPS
        }

    def _load_dx_alarm_settings_to_ui(self) -> None:
        """Called on start and after every profile switch (settings per profile)."""
        if self._dx_alarm_settings_ready():
            self.dx_alarm_config = DxAlarmConfig.from_getter(self.db.get_setting)
        else:
            self.dx_alarm_config = DxAlarmConfig()
        # The worked sets belong to the previous profile until the next
        # logbook refresh delivers the new ones: no alarms until then.  The
        # rate limiter stays: a profile switch must not repeat the alarms of
        # the last 30 minutes (same call, band and mode).
        self.dx_alarm_index = None
        self.dx_alarm_pending_worked.clear()
        self._dx_alarm_drop_batch()
        self.dx_alarm_last = None
        self.dx_alarm_count = 0
        self._dx_alarm_vars()
        self.dx_alarm_loading = True
        try:
            config = self.dx_alarm_config
            self.dx_alarm_enabled_var.set(config.enabled)
            for name, var in self.dx_alarm_flag_vars.items():
                var.set(getattr(config, name))
            for band, var in self.dx_alarm_band_vars.items():
                var.set(band in config.bands)
            for key, var in self.dx_alarm_mode_vars.items():
                var.set(key in config.mode_groups)
        finally:
            self.dx_alarm_loading = False
        self._dx_alarm_refresh_own_calls()
        self._dx_alarm_update_status()
        self._dx_alarm_schedule(immediate=True)

    def _dx_alarm_config_from_vars(self) -> DxAlarmConfig:
        flags = {name: bool(var.get()) for name, var in self.dx_alarm_flag_vars.items()}
        return DxAlarmConfig(
            enabled=bool(self.dx_alarm_enabled_var.get()),
            bands=frozenset(band for band, var in self.dx_alarm_band_vars.items() if var.get()),
            mode_groups=frozenset(key for key, var in self.dx_alarm_mode_vars.items() if var.get()),
            **flags,
        )

    def _dx_alarm_changed(self, *_args) -> None:
        """Any checkbox: store immediately (no extra save button needed)."""
        if self.dx_alarm_loading:
            return
        old = self.dx_alarm_config
        config = self._dx_alarm_config_from_vars()
        self.dx_alarm_config = config
        if self._dx_alarm_settings_ready():
            for key, value in config.settings().items():
                try:
                    self.db.set_setting(key, value)
                except Exception as exc:  # a locked/closed DB must not raise into Tk
                    self._dx_alarm_log("DX-Alarm-Einstellung konnte nicht gespeichert werden: " + repr(exc))
                    break
        if config.enabled != old.enabled or config.source_dxped != old.source_dxped:
            self._dx_alarm_schedule(immediate=True)
            if not config.enabled:
                self._dx_alarm_drop_batch()
            if config.enabled != old.enabled and hasattr(self, "status_var"):
                self.status_var.set(self._tr("DX-Alarm eingeschaltet" if config.enabled else "DX-Alarm ausgeschaltet"))
            if config.enabled:
                # Already downloaded DXpedition data counts at once, not only
                # after the next background download (up to 5 minutes).
                self._dx_alarm_check_dxpeditions()
        elif config.enabled:
            # New triggers/filters apply to the current DXpedition data too.
            self._dx_alarm_check_dxpeditions()
        self._dx_alarm_update_status()

    # -- UI ----------------------------------------------------------------------
    def _build_dx_alarm_settings(self, tab) -> None:
        """Settings tab "DX-Alarm" (called from the settings page)."""
        self._dx_alarm_vars()
        self.dx_alarm_settings_tab = tab
        tab.columnconfigure(0, weight=1, uniform="dxalarm")
        tab.columnconfigure(1, weight=1, uniform="dxalarm")
        left = self._card(tab, row=0, column=0, sticky="nsew", padx=(0, 8))
        left.columnconfigure(0, weight=1)
        ttk.Label(left, text="DX-Alarm", style="CardTitle.TLabel").grid(row=0, column=0, sticky="w")
        help_label = ttk.Label(
            left,
            text=(
                "Systemhinweis, wenn ein DX-Spot ein neues DXCC, ein neues Band oder einen neuen Mode für das "
                "Logbuch dieses Profils bringt (DXCC per CTY.DAT aus dem Rufzeichen). Gilt pro Profil und sofort."
            ),
            style="Muted.Card.TLabel", wraplength=420,
        )
        help_label.grid(row=1, column=0, sticky="ew", pady=(3, 8))
        help_label.bind("<Configure>", lambda e: help_label.configure(wraplength=max(200, e.width - 4)))
        ttk.Checkbutton(
            left, text="DX-Alarm einschalten", variable=self.dx_alarm_enabled_var, command=self._dx_alarm_changed,
        ).grid(row=2, column=0, sticky="w", pady=(0, 8))
        ttk.Label(left, text="Auslöser", style="Card.TLabel").grid(row=3, column=0, sticky="w", pady=(2, 2))
        row = 4
        for name, label in (
            ("new_dxcc", "Neues DXCC (noch nie gearbeitet)"),
            ("new_band", "Neues Band für ein gearbeitetes DXCC"),
            ("new_mode", "Neuer Mode auf einem gearbeiteten Band"),
        ):
            ttk.Checkbutton(
                left, text=label, variable=self.dx_alarm_flag_vars[name], command=self._dx_alarm_changed,
            ).grid(row=row, column=0, sticky="w", padx=(12, 0))
            row += 1
        ttk.Label(left, text="Quellen", style="Card.TLabel").grid(row=row, column=0, sticky="w", pady=(8, 2))
        row += 1
        for name, label in (
            ("source_cluster", "Eigener DX Cluster (wenn verbunden)"),
            ("source_dxped", "Live DXpeditionen (da6it.de, alle 5 Min.)"),
        ):
            ttk.Checkbutton(
                left, text=label, variable=self.dx_alarm_flag_vars[name], command=self._dx_alarm_changed,
            ).grid(row=row, column=0, sticky="w", padx=(12, 0))
            row += 1
        status = tk.Label(
            left, text="", bg=theme.CARD, fg=theme.MUTED, font=("Segoe UI", 9), anchor="w", justify="left",
            wraplength=420,
        )
        status.grid(row=row, column=0, sticky="ew", pady=(10, 0))
        status.bind("<Configure>", lambda e: status.configure(wraplength=max(200, e.width - 4)))
        self.dx_alarm_settings_status = status
        self.dx_alarm_status_labels.append(status)

        right = self._card(tab, row=0, column=1, sticky="nsew", padx=(8, 0))
        ttk.Label(right, text="Filter", style="CardTitle.TLabel").grid(row=0, column=0, columnspan=4, sticky="w")
        ttk.Label(right, text="Bänder", style="Card.TLabel").grid(row=1, column=0, columnspan=4, sticky="w", pady=(6, 2))
        for index, band in enumerate(ALARM_BANDS):
            ttk.Checkbutton(
                right, text=band, variable=self.dx_alarm_band_vars[band], command=self._dx_alarm_changed,
            ).grid(row=2 + index // 4, column=index % 4, sticky="w", padx=(0, 10))
        ttk.Label(right, text="Betriebsarten", style="Card.TLabel").grid(row=5, column=0, columnspan=4, sticky="w", pady=(8, 2))
        for index, (key, label) in enumerate(ALARM_MODE_GROUPS):
            ttk.Checkbutton(
                right, text=label, variable=self.dx_alarm_mode_vars[key], command=self._dx_alarm_changed,
            ).grid(row=6 + index // 2, column=(index % 2) * 2, columnspan=2, sticky="w", padx=(0, 10))
        rules = ttk.Label(
            right,
            text=(
                "Gleicher Call auf gleichem Band und Mode höchstens alle 30 Minuten. Ignoriert werden Cluster-Spots "
                "älter als 10 Minuten, das eigene Rufzeichen und Spots, solange das Logbuch noch lädt. "
                "Offline gibt es keine Fehlermeldung, nur keine Alarme."
            ),
            style="Muted.Card.TLabel", wraplength=420,
        )
        rules.grid(row=8, column=0, columnspan=4, sticky="ew", pady=(10, 0))
        rules.bind("<Configure>", lambda e: rules.configure(wraplength=max(200, e.width - 4)))
        self._dx_alarm_update_status()

    def _build_dx_alarm_quick_toggle(self, parent) -> ttk.Frame:
        """Compact "DX-Alarm" switch + settings link for the DX pages."""
        self._dx_alarm_vars()
        frame = ttk.Frame(parent, style="Card.TFrame")
        ttk.Checkbutton(
            frame, text="DX-Alarm", variable=self.dx_alarm_enabled_var, command=self._dx_alarm_changed,
        ).pack(side="left")
        ttk.Button(
            frame, text="Alarm-Einstellungen", style="Secondary.TButton", command=self._dx_alarm_open_settings,
        ).pack(side="left", padx=(6, 0))
        return frame

    def _dx_alarm_open_settings(self) -> None:
        self._show_page("settings")
        tab = getattr(self, "dx_alarm_settings_tab", None)
        notebook = getattr(self, "settings_notebook", None)
        if tab is not None and notebook is not None:
            try:
                notebook.select(tab)
            except tk.TclError:
                pass

    def _dx_alarm_status_text(self) -> tuple[str, str]:
        config = self.dx_alarm_config
        if not config.enabled:
            return self._tr("DX-Alarm ist aus."), theme.MUTED
        parts: list[str] = []
        color = theme.OK
        if self.dx_alarm_index is None:
            parts.append(self._tr("Logbuch wird geladen – noch keine Alarme"))
            color = theme.MUTED
        checked = max(self.dx_alarm_dxped_checked if config.source_dxped else 0.0,
                      self.dx_alarm_cluster_checked if config.source_cluster else 0.0)
        if checked:
            stamp = datetime.fromtimestamp(checked, timezone.utc).strftime("%H:%M")
            parts.append(f"{self._tr('zuletzt geprüft')} {stamp} UTC")
        else:
            parts.append(self._tr("noch nicht geprüft"))
        if config.source_dxped:
            if getattr(self, "dxped_last_error", ""):
                parts.append(self._tr("DXpeditionen: offline"))
                color = theme.MUTED
            elif self.dx_alarm_dxped_checked:
                parts.append(self._tr("DXpeditionen: ok"))
        if config.source_cluster:
            cluster = getattr(self, "dx_cluster", None)
            connected = bool(getattr(cluster, "connected", False))
            parts.append(self._tr("DX Cluster verbunden" if connected else "DX Cluster getrennt"))
            if self.dx_alarm_clock_hint:
                parts.append(self._tr(CLOCK_HINT_TEXT))
                color = theme.WARN
        if not config.new_dxcc and not config.new_band and not config.new_mode:
            parts.append(self._tr("kein Auslöser gewählt"))
            color = theme.WARN
        elif not config.bands or not config.mode_groups:
            parts.append(self._tr("Filter lassen nichts durch"))
            color = theme.WARN
        elif not config.source_cluster and not config.source_dxped:
            parts.append(self._tr("keine Quelle gewählt"))
            color = theme.WARN
        line = " · ".join(parts)
        if self.dx_alarm_last is not None:
            ts, kind, text = self.dx_alarm_last
            stamp = datetime.fromtimestamp(ts, timezone.utc).strftime("%H:%M")
            line += f"\n{self._tr('Letzter Alarm')} {stamp} UTC: {text} ({self._tr(ALARM_KIND_LABELS.get(kind, kind))})"
        else:
            line += "\n" + self._tr("Noch kein Alarm in dieser Sitzung.")
        return line, color

    def _dx_alarm_update_status(self) -> None:
        if not self.dx_alarm_status_labels:
            return
        text, color = self._dx_alarm_status_text()
        for label in self.dx_alarm_status_labels:
            try:
                if label.cget("text") != text or str(label.cget("fg")) != color:
                    label.configure(text=text, fg=color)
            except tk.TclError:
                pass

    # -- logbook cache -----------------------------------------------------------
    def _dx_alarm_worked_ready(self, index: DxAlarmIndex | None) -> None:
        """Called on the Tk thread with the index from the refresh worker."""
        first = self.dx_alarm_index is None
        self.dx_alarm_index = index
        self._dx_alarm_prune_pending(index)
        if first and index is not None and self.dx_alarm_config.enabled:
            # DXpedition data that arrived while the logbook was loading.
            self._dx_alarm_check_dxpeditions()
        self._dx_alarm_update_status()

    def _dx_alarm_qso_saved(self, qso: dict) -> None:
        """Hook of every save path (``_notify_qso_saved``): until the next worked
        index arrives, the just-logged entity/band/mode counts as worked."""
        try:
            country_db = getattr(self, "country_db", None)
            key = worked_key(qso, getattr(country_db, "lookup", None))
            if key is None:
                return
            now = time.time()
            self._dx_alarm_prune_pending(None, now)
            self.dx_alarm_pending_worked[key] = now
        except Exception as exc:  # the saved QSO must never suffer from the alarm
            self._dx_alarm_log("DX-Alarm: gespeichertes QSO nicht vorgemerkt: " + repr(exc))

    def _dx_alarm_prune_pending(self, index: DxAlarmIndex | None, now: float | None = None) -> None:
        """Forget just-logged entries the index now contains, and stale ones."""
        pending = self.dx_alarm_pending_worked
        if not pending:
            return
        now = time.time() if now is None else now
        for key, saved in list(pending.items()):
            entity, band, mode = key
            covered = index is not None and entity in index.entities and (
                not band or (entity, band) in index.entity_bands
            ) and (not band or not mode or (entity, band, mode) in index.entity_band_modes)
            if covered or now - saved > PENDING_WORKED_MAX_SECONDS or saved - now > PENDING_WORKED_MAX_SECONDS:
                del pending[key]

    # -- background schedule -----------------------------------------------------
    def _dx_alarm_schedule(self, *, immediate: bool = False) -> None:
        job = self.dx_alarm_job
        if job is not None:
            try:
                self.after_cancel(job)
            except (tk.TclError, ValueError):
                pass
            self.dx_alarm_job = None
        if getattr(self, "closing", False) or not self.dx_alarm_config.enabled:
            return  # alarm off: no timer, no background network at all
        self.dx_alarm_job = self.after(500 if immediate else ALARM_TICK_MS, self._dx_alarm_tick)

    def _dx_alarm_tick(self) -> None:
        self.dx_alarm_job = None
        if getattr(self, "closing", False) or not self.dx_alarm_config.enabled:
            return
        try:
            self._dx_alarm_refresh_own_calls()  # station call may have been edited
            self._dx_alarm_background_fetch()
        except Exception as exc:  # never let the timer die or show an error
            self._dx_alarm_log("DX-Alarm: Hintergrundabruf nicht möglich: " + repr(exc))
        self._dx_alarm_update_status()
        self.dx_alarm_job = self.after(ALARM_TICK_MS, self._dx_alarm_tick)

    def _dx_alarm_background_fetch(self) -> None:
        """Download the DXpedition spots every 5 minutes while the alarm is on.

        Reuses ``_dxped_fetch`` (worker thread, timeout, size cap, calendar
        cache, change-only error logging).  When the visible page already
        refreshed recently, nothing extra is requested.
        """
        config = self.dx_alarm_config
        if not config.enabled or not config.source_dxped or not hasattr(self, "_dxped_fetch"):
            return
        if getattr(self, "dxped_fetch_running", False):
            return
        now = time.time()
        last = max(self.dx_alarm_dxped_checked, self.dx_alarm_dxped_requested,
                   float(getattr(self, "dxped_spots_fetched", 0.0) or 0.0))
        if now - last < DXPED_BACKGROUND_SECONDS and last <= now + 60:
            return
        self.dx_alarm_dxped_requested = now
        self._dxped_fetch()

    # -- sources -----------------------------------------------------------------
    def _dx_alarm_own_calls(self) -> frozenset:
        """Cached; refreshed on profile load, on enabling and every tick (no DB read per spot)."""
        return self.dx_alarm_own_calls_cache

    def _dx_alarm_refresh_own_calls(self) -> None:
        calls = []
        try:
            calls.append(self._active_station_callsign())
        except Exception:
            pass
        if self._dx_alarm_settings_ready():
            try:
                calls.append(self.db.get_setting("operator_call", ""))
                calls.append(self.db.get_setting("station_call", ""))
            except Exception:
                pass
        self.dx_alarm_own_calls_cache = own_call_set(*calls)

    def _dx_alarm_dxpedition_calls(self) -> frozenset:
        calendar = getattr(self, "dxped_calendar", None) or []
        if self._dx_alarm_dxped_calls_source is not calendar:
            calls: set[str] = set()
            for item in calendar:
                calls |= set(getattr(item, "calls", ()))
            self._dx_alarm_dxped_calls = frozenset(calls)
            self._dx_alarm_dxped_calls_source = calendar
        return self._dx_alarm_dxped_calls

    def _dx_alarm_cluster_connected(self) -> None:
        """Hook: the DX Cluster login just happened (Tk thread)."""
        self.dx_alarm_cluster_connected_ts = time.time()
        self.dx_alarm_clock_drops = []

    def _dx_alarm_cluster_age_ok(self, age: float, now: float) -> bool:
        """Age check of a cluster spot plus the wrong-PC-clock detection."""
        if -FUTURE_TOLERANCE_SECONDS <= age <= CLUSTER_MAX_AGE_SECONDS:
            if self.dx_alarm_clock_drops or self.dx_alarm_clock_hint:
                self.dx_alarm_clock_drops = []
                if self.dx_alarm_clock_hint:
                    self.dx_alarm_clock_hint = False
                    self._dx_alarm_update_status()
            return True
        connected = self.dx_alarm_cluster_connected_ts
        if connected and 0 <= now - connected < CLOCK_HINT_CONNECT_GRACE_SECONDS:
            return False  # login backlog: old spots are expected here
        drops = (self.dx_alarm_clock_drops + [age])[-CLOCK_HINT_MIN_DROPS:]
        self.dx_alarm_clock_drops = drops
        if (not self.dx_alarm_clock_hint and len(drops) >= CLOCK_HINT_MIN_DROPS
                and max(drops) - min(drops) <= CLOCK_HINT_MAX_SPREAD_SECONDS):
            # Live spots all arrive "N minutes old" (or a day old after the
            # HHMM day rollback): the PC clock is off, not the cluster.
            self.dx_alarm_clock_hint = True
            self._dx_alarm_log(f"DX-Alarm: Cluster-Spots wirken {int(age // 60)} Min. alt – PC-Uhr prüfen")
            self._dx_alarm_update_status()
        return False

    def _dx_alarm_cluster_spot(self, spot) -> None:
        """Hook of the DX Cluster accept path (Tk thread, O(1) per spot)."""
        try:
            config = self.dx_alarm_config
            if not config.enabled or not config.source_cluster:
                return
            now = time.time()
            self.dx_alarm_cluster_checked = now
            call = (spot.call or "").strip().upper()
            try:
                spotted_ts = spot.spotted_at_utc.timestamp()
            except (AttributeError, OverflowError, OSError, ValueError):
                return
            if not self._dx_alarm_cluster_age_ok(now - spotted_ts, now):
                return
            connected = self.dx_alarm_cluster_connected_ts
            if connected and spotted_ts < connected - CLUSTER_CONNECT_SLACK_SECONDS:
                return  # backlog replayed by a (re)connect
            if self.dx_alarm_index is None:
                return
            # Cheap rejects before the (cached) CTY.DAT lookup.
            band = (spot.band or "").strip().lower()
            if band not in config.bands:
                return
            frequency_hz = int(spot.frequency_hz or 0)
            mode, estimated = cluster_alarm_mode(spot.mode or "", getattr(spot, "comment", "") or "", frequency_hz)
            entity = self._dx_cluster_country(call) if hasattr(self, "_dx_cluster_country") else ""
            candidate = AlarmCandidate(
                call=call, entity=entity, band=band, mode=mode, frequency_hz=frequency_hz,
                spotted_ts=spotted_ts, source=SOURCE_CLUSTER, dxpedition=call in self._dx_alarm_dxpedition_calls(),
                mode_estimated=estimated,
            )
            kind = decide_alarm(
                candidate, config, self.dx_alarm_index, self.dx_alarm_limiter,
                now=now, own_calls=self._dx_alarm_own_calls(), pending=self.dx_alarm_pending_worked,
            )
            if kind:
                self._dx_alarm_queue([(kind, candidate)])
        except Exception as exc:  # the spot list must never suffer from the alarm
            self._dx_alarm_log("DX-Alarm: Spot konnte nicht geprüft werden: " + repr(exc))

    def _dx_alarm_dxped_updated(self, error: str = "") -> None:
        """Hook at the end of every DXpedition download (page or background)."""
        try:
            self.dx_alarm_dxped_checked = time.time()
            if self.dx_alarm_config.enabled:
                self._dx_alarm_check_dxpeditions()
        except Exception as exc:
            self._dx_alarm_log("DX-Alarm: DXpeditionen konnten nicht geprüft werden: " + repr(exc))
        self._dx_alarm_update_status()

    def _dx_alarm_check_dxpeditions(self) -> None:
        config = self.dx_alarm_config
        if not config.enabled or not config.source_dxped or self.dx_alarm_index is None:
            return
        payload = getattr(self, "dxped_spots_payload", None)
        calendar = getattr(self, "dxped_calendar", None)
        if not isinstance(payload, dict) or not calendar:
            return
        now = time.time()
        # Only the da6it.de summary: own cluster spots are handled on arrival.
        slots = active_slots(calendar, payload, (), now=now, skew=getattr(self, "dxped_spots_skew", 0.0))
        own_calls = self._dx_alarm_own_calls()
        hits: list[tuple[str, AlarmCandidate]] = []
        for slot in sorted(slots, key=lambda item: -item.spotted_ts):
            info = None
            if hasattr(self, "_dxped_country_info"):
                info = self._dxped_country_info(slot.call) or self._dxped_country_info(slot.dxpedition.callsign)
            candidate = AlarmCandidate(
                call=slot.call, entity=info.country if info else "", band=slot.band, mode=slot.mode,
                frequency_hz=slot.frequency_hz, spotted_ts=slot.spotted_ts, source=SOURCE_DXPED, dxpedition=True,
            )
            kind = decide_alarm(candidate, config, self.dx_alarm_index, self.dx_alarm_limiter, now=now,
                                own_calls=own_calls, pending=self.dx_alarm_pending_worked)
            if kind:
                hits.append((kind, candidate))
        if hits:
            self._dx_alarm_queue(hits)

    # -- output ------------------------------------------------------------------
    def _dx_alarm_queue(self, hits: list[tuple[str, AlarmCandidate]]) -> None:
        """Collect hits of both sources; one flush after ALARM_BATCH_MS."""
        self.dx_alarm_batch.extend(hits)
        if self.dx_alarm_flush_job is None and not getattr(self, "closing", False):
            self.dx_alarm_flush_job = self.after(ALARM_BATCH_MS, self._dx_alarm_flush)

    def _dx_alarm_flush(self) -> None:
        self.dx_alarm_flush_job = None
        hits, self.dx_alarm_batch = self.dx_alarm_batch, []
        if not hits or getattr(self, "closing", False) or not self.dx_alarm_config.enabled:
            return
        try:
            self._dx_alarm_emit(hits)
        except Exception as exc:
            self._dx_alarm_log("DX-Alarm: Hinweis nicht möglich: " + repr(exc))

    def _dx_alarm_drop_batch(self) -> None:
        """Alarm off / profile switch: waiting hits belong to the old state."""
        self.dx_alarm_batch = []
        job = self.dx_alarm_flush_job
        self.dx_alarm_flush_job = None
        if job is not None:
            try:
                self.after_cancel(job)
            except (tk.TclError, ValueError):
                pass

    def _dx_alarm_emit(self, hits: list[tuple[str, AlarmCandidate]]) -> None:
        """At most MAX_INDIVIDUAL_PER_BATCH alarms (new DXCC > band > mode) plus
        one "N weitere" summary, so a burst cannot push a "new DXCC" or a QSO
        notification out of the small shared notification queue."""
        language = getattr(self, "language", "de")
        hits = sorted(hits, key=lambda item: ALARM_PRIORITY.get(item[0], 9))
        if len(hits) > MAX_INDIVIDUAL_PER_BATCH:
            shown, rest = hits[:MAX_INDIVIDUAL_PER_BATCH], hits[MAX_INDIVIDUAL_PER_BATCH:]
        else:
            shown, rest = hits, []
        messages = [alarm_text(kind, candidate, language) for kind, candidate in shown]
        if rest:
            messages.append(summary_text(rest, language))
        for title, line in messages:
            self._dx_alarm_send(title, line)
        kind, candidate = hits[0]
        self.dx_alarm_last = (time.time(), kind, alarm_text(kind, candidate, "de")[1])
        self.dx_alarm_count += len(hits)
        if hasattr(self, "status_var"):
            try:
                title, line = alarm_text(kind, candidate, language)
                self.status_var.set(f"{title} – {line}")
            except tk.TclError:
                pass
        self._dx_alarm_update_status()

    def _dx_alarm_send(self, title: str, line: str) -> None:
        try:
            window_id = int(self.winfo_id())
        except Exception:
            window_id = 0
        try:
            notifications.notify(title, line, enabled=True, window_id=window_id)
        except Exception as exc:
            self._dx_alarm_log("DX-Alarm: Systemhinweis nicht möglich: " + repr(exc))

    def _dx_alarm_log(self, message: str) -> None:
        """startup.log, but only when the message changed (offline repeats)."""
        if message == self.dx_alarm_last_logged_error:
            return
        self.dx_alarm_last_logged_error = message
        try:
            write_startup_log(message)
        except Exception:
            pass
