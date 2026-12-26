"""Extended logbook statistics (pure, Tk-free).

Everything the statistics page shows beyond the overview is computed here in
ONE pass over the (already period/operator filtered) QSO list, so the stats
worker thread can build it and the Tk thread only renders.  Per-call CTY.DAT
lookups and locator conversions are memoised per call, which keeps 30k QSOs
well below a second.

Blocks (keys of :func:`compute_extended_stats`):

* ``reach``  – distances (own locator → QSO locator), ODX, classes, per band
* ``awards`` – DXCC (CTY.DAT first) per band, continents, zones, locator
  fields, US states, IOTA – each worked/confirmed
* ``time``   – per month/weekday/year, UTC hour x band heatmap, active days
* ``signal`` – numeric dB reports of the WSJT mode family (bins, averages per
  band); other digital reports (RTTY 599 …) are only counted
* ``map``    – points per 4-character locator field plus the home position

"Confirmed" means: at least one of the selected services (``lotw``, ``qrz``,
``eqsl``, ``clublog``, ``dcl``) has status ``confirmed`` in the logger's QSL
cache for the QSO's Wavelog id.

DXCC entities: CTY.DAT also lists WAE-only areas (``*`` prefix, e.g. Sicily),
which :class:`logger_core.CountryDB` returns like entities.  They are folded
into their DXCC entity via :data:`WAE_PARENT_ENTITIES` wherever an entity is
counted.  Not every ``*`` entry is WAE-only: Kosovo (``*Z6``) is DXCC #522.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import date, datetime, timezone
from typing import Any, Callable, Iterable

from xota import distance_m, maidenhead_coordinates

try:  # band order of the logger (single source of truth)
    from logger_core import BANDS as _LOGGER_BANDS
except Exception:  # pragma: no cover - logger_core is always shipped
    _LOGGER_BANDS = []

CONFIRM_SERVICES = ("lotw", "qrz", "eqsl", "clublog", "dcl")
DEFAULT_CONFIRM_SERVICES = ("lotw", "qrz", "eqsl", "clublog")
CONFIRM_SERVICE_LABELS = {
    "lotw": "LoTW", "qrz": "QRZ", "eqsl": "eQSL", "clublog": "ClubLog", "dcl": "DCL",
}
CONFIRM_SETTING_KEY = "stats_confirm_services"

BAND_ORDER = tuple(_LOGGER_BANDS) or (
    "2190m", "630m", "160m", "80m", "60m", "40m", "30m", "20m", "17m", "15m", "12m",
    "10m", "6m", "4m", "2m", "70cm", "23cm", "SAT",
)
_BAND_RANK = {band: index for index, band in enumerate(BAND_ORDER)}

# Distance classes in km: (lower bound inclusive, upper bound exclusive).
DISTANCE_CLASSES = (
    (0, 500), (500, 1000), (1000, 2000), (2000, 5000), (5000, 10000), (10000, None),
)

# dB report bins for digital modes (FT8/FT4/...).
SIGNAL_BINS = (
    ("≤ -20", None, -20), ("-19…-15", -19, -15), ("-14…-10", -14, -10),
    ("-9…-5", -9, -5), ("-4…0", -4, 0), ("> 0", 1, None),
)
SIGNAL_BIN_LABELS = tuple(label for label, _lo, _hi in SIGNAL_BINS)

CONTINENTS = ("EU", "AS", "AF", "NA", "SA", "OC")
_ALL_CONTINENTS = frozenset(CONTINENTS + ("AN",))

# WAE-only CTY.DAT areas -> (DXCC entity, primary prefix, continent of the
# entity).  Deliberately a fixed list: Kosovo (*Z6) is a DXCC entity.
WAE_PARENT_ENTITIES = {
    "Sicily": ("Italy", "I", "EU"),
    "African Italy": ("Italy", "I", "EU"),
    "European Turkey": ("Asiatic Turkey", "TA", "AS"),
    "Vienna Intl Ctr": ("Austria", "OE", "EU"),
    "Shetland and Fair Isle": ("Scotland", "GM", "EU"),
    "Bear Island": ("Svalbard", "JW", "EU"),
}
_WAE_BY_LOWER = {name.lower(): parent for name, parent in WAE_PARENT_ENTITIES.items()}
US_ENTITIES = frozenset({"United States", "Alaska", "Hawaii"})
US_STATES = frozenset("""
AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ
NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY
""".split())

MODE_GROUPS = ("PHONE", "CW", "DIGI")
_PHONE_MODES = frozenset({
    "SSB", "USB", "LSB", "AM", "FM", "DIGITALVOICE", "DV", "C4FM", "DSTAR", "DMR", "FREEDV", "M17",
})
_CW_MODES = frozenset({"CW", "CWR"})
# Modes whose reports are SNR values in dB (WSJT-X/JS8 family).  Checked
# against MODE and SUBMODE (ADIF: MODE=MFSK SUBMODE=FT4/JS8/Q65/FST4 ...).
WSJT_MODES = frozenset({
    "FT8", "FT4", "FT2", "JT65", "JT65A", "JT65B", "JT65C", "JT9", "JT4", "JT6M", "JTMS", "Q65", "QRA64",
    "FST4", "FST4W", "MSK144", "JS8", "WSPR", "ISCAT", "FSK441",
})
_DB_REPORT_RE = re.compile(r"^([+-]?)(\d{1,2})$")
# Unsigned values above this are RST-like ("45", "59"), not SNR in dB.
_MAX_UNSIGNED_DB = 30
_MIN_YEAR = 1930
_IOTA_RE = re.compile(r"^(AF|AN|AS|EU|NA|OC|SA)-?(\d{1,3})$")
_FIELD_RE = re.compile(r"^[A-R]{2}[0-9]{2}$")
_WEEKDAYS = 7


def parse_confirm_services(value: Any) -> tuple[str, ...]:
    """Parse the persisted comma list; unknown names are dropped.

    ``None`` (setting never saved) gives the defaults; an empty string is a
    deliberate "no service" choice and stays empty.
    """
    if value is None:
        return DEFAULT_CONFIRM_SERVICES
    wanted = {part.strip().lower() for part in str(value).split(",") if part.strip()}
    return tuple(service for service in CONFIRM_SERVICES if service in wanted)


def format_confirm_services(services: Iterable[str]) -> str:
    wanted = {str(service).strip().lower() for service in services}
    return ",".join(service for service in CONFIRM_SERVICES if service in wanted)


def normalize_band(value: Any) -> str:
    band = str(value or "").strip()
    if not band:
        return ""
    lower = band.lower()
    return "SAT" if lower == "sat" else lower


def band_sort_key(band: str) -> tuple[int, str]:
    return (_BAND_RANK.get(band, len(_BAND_RANK)), band)


def sort_bands(bands: Iterable[str]) -> list[str]:
    return sorted({band for band in bands if band}, key=band_sort_key)


def mode_group(mode: Any) -> str:
    value = str(mode or "").strip().upper()
    if not value:
        return ""
    if value in _CW_MODES:
        return "CW"
    if value in _PHONE_MODES:
        return "PHONE"
    return "DIGI"


def dxcc_entity(name: Any) -> str:
    """Map a CTY.DAT/stored country name to its DXCC entity (WAE areas)."""
    text = str(name or "").strip()
    parent = _WAE_BY_LOWER.get(text.lower()) if text else None
    return parent[0] if parent else text


def qso_operator(q: dict) -> str:
    """OPERATOR of a QSO, the station callsign when OPERATOR is empty."""
    return (
        str(q.get("operator_call") or "").strip().upper()
        or str(q.get("station_call") or "").strip().upper()
    )


def is_wsjt_mode(mode: Any, submode: Any = "") -> bool:
    return (
        str(mode or "").strip().upper() in WSJT_MODES
        or str(submode or "").strip().upper() in WSJT_MODES
    )


def locator_field(value: Any) -> str:
    """Return the 4-character field (``JO31``) of a locator or ``""``."""
    text = valid_locator(value)
    return text[:4] if len(text) >= 4 else ""


def valid_locator(value: Any) -> str:
    """Longest valid even-length (4-10) prefix of a locator, else ``""``.

    ``JO31E`` gives ``JO31``, ``JN58TD5`` gives ``JN58TD``.
    """
    text = _clean_locator(value)
    for length in (10, 8, 6, 4):
        if len(text) < length:
            continue
        candidate = text[:length]
        try:
            maidenhead_coordinates(candidate)
        except ValueError:
            continue
        return candidate
    return ""


def _clean_locator(value: Any) -> str:
    text = str(value or "").strip().upper()
    for separator in (",", " ", ";"):
        if separator in text:
            text = text.split(separator, 1)[0]
    return text


class StatsCancelled(Exception):
    """Raised by :func:`compute_extended_stats` when ``cancel()`` is true."""


def _db_report(value: Any) -> int | None:
    """SNR report in dB (``-05``, ``+3``, ``R-12``, ``-10 dB``) or ``None``.

    Unsigned values above +30 are RST-like (``45``, ``59``) and rejected.
    """
    text = str(value or "").strip().replace(" ", "").upper()
    if text.startswith("R"):
        text = text[1:]
    if text.endswith("DB"):
        text = text[:-2]
    match = _DB_REPORT_RE.match(text) if text else None
    if not match:
        return None
    number = int(text)
    if not match.group(1) and number > _MAX_UNSIGNED_DB:
        return None
    return number if -50 <= number <= 49 else None


def _signal_bin(value: int) -> int:
    for index, (_label, low, high) in enumerate(SIGNAL_BINS):
        if (low is None or value >= low) and (high is None or value <= high):
            return index
    return len(SIGNAL_BINS) - 1


def _distance_class(km: float) -> int:
    for index, (low, high) in enumerate(DISTANCE_CLASSES):
        if km >= low and (high is None or km < high):
            return index
    return len(DISTANCE_CLASSES) - 1


def _zone(value: Any, maximum: int) -> int | None:
    try:
        number = int(str(value or "").strip())
    except (TypeError, ValueError):
        return None
    return number if 1 <= number <= maximum else None


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    count = len(ordered)
    if not count:
        return 0.0
    middle = count // 2
    if count % 2:
        return float(ordered[middle])
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def _record(q: dict, band: str, mode: str, **extra: Any) -> dict:
    out = {
        "call": str(q.get("call") or "").upper(),
        "date": str(q.get("qso_date") or ""),
        "time": str(q.get("time_on") or ""),
        "band": band,
        "mode": mode,
    }
    out.update(extra)
    return out


def compute_extended_stats(
    qsos: Iterable[dict],
    *,
    meta_by_id: dict | None = None,
    qsl_by_wid: dict | None = None,
    direct_qsl: dict | None = None,
    country_lookup: Callable[[str], Any] | None = None,
    services: Iterable[str] = DEFAULT_CONFIRM_SERVICES,
    home_locator: str = "",
    top_n: int = 10,
    cancel: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Compute all extended statistics blocks in one pass.

    ``country_lookup(call)`` returns a CountryInfo-like object (``country``,
    ``cont``, ``cqz``, ``ituz``, ``primary_prefix``) or ``None``.
    ``home_locator`` is the profile locator, used when a QSO has no valid
    ``my_gridsquare``.  ``cancel()`` is polled every 1000 QSOs; when it
    returns true, :class:`StatsCancelled` is raised.
    """
    top_n = max(0, int(top_n or 0))
    max_year = datetime.now(timezone.utc).year + 1
    meta_by_id = meta_by_id or {}
    qsl_by_wid = qsl_by_wid or {}
    direct_qsl = direct_qsl or {}
    services = tuple(s for s in (str(x).lower() for x in services) if s in CONFIRM_SERVICES)

    coord_memo: dict[str, tuple[float, float] | None] = {}

    def coords(locator: str) -> tuple[float, float] | None:
        if locator in coord_memo:
            return coord_memo[locator]
        value = None
        if len(locator) >= 4:
            try:
                value = maidenhead_coordinates(locator)
            except ValueError:
                value = None
        coord_memo[locator] = value
        return value

    profile_locator = valid_locator(home_locator)
    profile_coords = coords(profile_locator) if profile_locator else None

    lookup_memo: dict[str, Any] = {}

    def lookup(call: str):
        if call in lookup_memo:
            return lookup_memo[call]
        info = None
        if call and country_lookup is not None:
            try:
                info = country_lookup(call)
            except Exception:
                info = None
        lookup_memo[call] = info
        return info

    entity_memo: dict[str, tuple[Any, str, str, str]] = {}

    def entity_info(call: str) -> tuple[Any, str, str, str]:
        """(CountryInfo, DXCC entity, prefix, entity continent) of a call."""
        found = entity_memo.get(call)
        if found is None:
            info = lookup(call) if call else None
            name = str(getattr(info, "country", "") or "").strip() if info else ""
            parent = _WAE_BY_LOWER.get(name.lower()) if name else None
            if parent:
                found = (info, parent[0], parent[1], parent[2])
            elif name:
                found = (info, name, str(getattr(info, "primary_prefix", "") or ""),
                         str(getattr(info, "cont", "") or "").upper())
            else:
                found = (info, "", "", "")
            entity_memo[call] = found
        return found

    def confirmed_for(local_id: str) -> bool:
        direct = direct_qsl.get(local_id)
        if direct and any(direct.get(svc) == "confirmed" for svc in services):
            return True
        meta = meta_by_id.get(local_id)
        wid = meta.get("wavelog_id") if meta else None
        if wid is None:
            return False
        try:
            status = qsl_by_wid.get(int(wid))
        except (TypeError, ValueError):
            return False
        if not status:
            return False
        for svc in services:
            value = status.get(svc)
            if value and (value == "confirmed" or str(value).lower() == "confirmed"):
                return True
        return False

    # Per-value memos: bands, modes, zones, locators, dates and reports
    # repeat thousands of times in a real logbook.
    grid_memo: dict[Any, tuple[str, tuple[float, float] | None, str]] = {}

    def grid_info(raw: Any) -> tuple[str, tuple[float, float] | None, str]:
        found = grid_memo.get(raw)
        if found is None:
            text = valid_locator(raw)
            position = coords(text) if text else None
            field = text[:4] if position is not None and _FIELD_RE.match(text[:4]) else ""
            found = grid_memo[raw] = (text, position, field)
        return found

    date_memo: dict[Any, tuple[str, str, int | None] | None] = {}

    def date_info(raw: Any) -> tuple[str, str, int | None] | None:
        if raw in date_memo:
            return date_memo[raw]
        text = str(raw or "")
        found = None
        if (
            len(text) == 10 and text[4] == "-" and text[7] == "-"
            and text[:4].isdigit() and _MIN_YEAR <= int(text[:4]) <= max_year
        ):
            # Implausible years (1900-01-01 placeholders) are ignored: they
            # would stretch the month series over a century.
            try:
                weekday = date.fromisoformat(text).weekday()
            except ValueError:
                weekday = None
            found = (text[:7], text[:4], weekday)
        date_memo[raw] = found
        return found

    hour_memo: dict[str, int | None] = {}
    report_memo: dict[Any, tuple[int, int] | None] = {}

    def report_info(raw: Any) -> tuple[int, int] | None:
        if raw in report_memo:
            return report_memo[raw]
        value = _db_report(raw)
        found = (value, _signal_bin(value)) if value is not None else None
        report_memo[raw] = found
        return found

    distance_memo: dict[tuple[str, str], float | None] = {}

    # --- accumulators -------------------------------------------------------
    total = 0
    confirmed_total = 0
    # reach
    km_by_band: dict[str, list[float]] = {}
    km_all: list[float] = []
    odx: dict | None = None
    odx_band: dict[str, dict] = {}
    odx_group: dict[str, dict] = {}
    class_counts = [0] * len(DISTANCE_CLASSES)
    top_records: list[dict] = []
    own_grids: Counter = Counter()
    # awards
    entities: dict[str, dict] = {}
    entity_counts: Counter = Counter()
    dxcc_group: dict[str, dict[str, set]] = {g: {"worked": set(), "confirmed": set()} for g in MODE_GROUPS}
    cont_w: set = set(); cont_c: set = set()
    antarctica = {"worked": False, "confirmed": False}
    cq_w: set = set(); cq_c: set = set()
    itu_w: set = set(); itu_c: set = set()
    field_w: set = set(); field_c: set = set()
    state_w: set = set(); state_c: set = set()
    iota_w: set = set(); iota_c: set = set()
    # time
    months: Counter = Counter()
    years: Counter = Counter()
    days: Counter = Counter()
    weekdays = [0] * _WEEKDAYS
    hours = [0] * 24
    hour_band: dict[str, list[int]] = {}
    first: dict | None = None
    last: dict | None = None
    first_key = last_key = None
    # signal
    sig_all = {"sent": [0] * len(SIGNAL_BINS), "rcvd": [0] * len(SIGNAL_BINS),
               "sum_sent": 0, "n_sent": 0, "sum_rcvd": 0, "n_rcvd": 0}
    sig_band: dict[str, dict] = {}
    other_sent: Counter = Counter()
    other_rcvd: Counter = Counter()
    weakest_rcvd: dict | None = None
    weakest_sent: dict | None = None
    digital_qsos = 0
    digi_other = 0
    # map
    points: dict[str, dict] = {}

    band_memo: dict[Any, str] = {}
    mode_memo: dict[Any, tuple[str, str]] = {}
    cq_memo: dict[Any, int | None] = {}
    itu_memo: dict[Any, int | None] = {}

    for q in qsos:
        if cancel is not None and total % 1000 == 0 and cancel():
            raise StatsCancelled()
        total += 1
        call = str(q.get("call") or "").strip().upper()
        raw_band = q.get("band")
        band = band_memo.get(raw_band)
        if band is None:
            band = band_memo[raw_band] = normalize_band(raw_band)
        raw_mode = q.get("mode")
        mode_pair = mode_memo.get(raw_mode)
        if mode_pair is None:
            mode_text = str(raw_mode or "").strip().upper()
            mode_pair = mode_memo[raw_mode] = (mode_text, mode_group(mode_text))
        mode, group = mode_pair
        is_confirmed = confirmed_for(str(q.get("local_id") or "")) if services else False
        if is_confirmed:
            confirmed_total += 1

        # ---- DXCC entity: CTY.DAT first, stored country as fallback ------
        info, entity, entity_prefix, entity_cont = entity_info(call)
        if not entity:
            entity = dxcc_entity(q.get("country"))
        if entity:
            entity_counts[entity] += 1
            row = entities.get(entity)
            if row is None:
                row = entities[entity] = {
                    "entity": entity,
                    "prefix": entity_prefix,
                    "cont": entity_cont,
                    "count": 0,
                    "bands": {},
                    "confirmed": False,
                }
            row["count"] += 1
            if is_confirmed:
                row["confirmed"] = True
            if band:
                previous = row["bands"].get(band)
                if is_confirmed:
                    row["bands"][band] = "confirmed"
                elif previous is None:
                    row["bands"][band] = "worked"
            if group:
                dxcc_group[group]["worked"].add(entity)
                if is_confirmed:
                    dxcc_group[group]["confirmed"].add(entity)

        # ---- continent / zones (stored value first: it is per QSO) -------
        cont = str(q.get("cont") or "").strip().upper()
        if cont not in _ALL_CONTINENTS:
            cont = str(getattr(info, "cont", "") or "").upper() if info else ""
        if cont == "AN":
            # Antarctica is not one of the six WAC continents.
            antarctica["worked"] = True
            if is_confirmed:
                antarctica["confirmed"] = True
        elif cont in _ALL_CONTINENTS:
            cont_w.add(cont)
            if is_confirmed:
                cont_c.add(cont)
        raw_cqz = q.get("cqz")
        cqz = cq_memo.get(raw_cqz, 0)
        if cqz == 0:
            cqz = cq_memo[raw_cqz] = _zone(raw_cqz, 40)
        if cqz is None and info is not None:
            cqz = _zone(getattr(info, "cqz", None), 40)
        if cqz is not None:
            cq_w.add(cqz)
            if is_confirmed:
                cq_c.add(cqz)
        raw_ituz = q.get("ituz")
        ituz = itu_memo.get(raw_ituz, 0)
        if ituz == 0:
            ituz = itu_memo[raw_ituz] = _zone(raw_ituz, 90)
        if ituz is None and info is not None:
            ituz = _zone(getattr(info, "ituz", None), 90)
        if ituz is not None:
            itu_w.add(ituz)
            if is_confirmed:
                itu_c.add(ituz)

        extra = q.get("adif_extra")
        if not isinstance(extra, dict):
            extra = {}
        if entity in US_ENTITIES:
            state = str(q.get("state") or extra.get("STATE") or "").strip().upper()
            if state in US_STATES:
                state_w.add(state)
                if is_confirmed:
                    state_c.add(state)
        iota_raw = q.get("iota") or extra.get("IOTA")
        iota_match = _IOTA_RE.match(str(iota_raw).upper().replace(" ", "")) if iota_raw else None
        if iota_match:
            iota = f"{iota_match.group(1)}-{int(iota_match.group(2)):03d}"
            iota_w.add(iota)
            if is_confirmed:
                iota_c.add(iota)

        # ---- locator / distance ------------------------------------------
        grid, remote, field = grid_info(q.get("gridsquare"))
        if field:
            field_w.add(field)
            if is_confirmed:
                field_c.add(field)
            point = points.get(field)
            if point is None:
                centre = coords(field) or remote
                point = points[field] = {
                    "grid": field,
                    "lat": centre[0],
                    "lon": centre[1],
                    "count": 0,
                    "bands": Counter(),
                    "calls": [],
                    "call_set": set(),
                    "confirmed": False,
                }
            point["count"] += 1
            if band:
                point["bands"][band] += 1
            if call:
                point["call_set"].add(call)
                if len(point["calls"]) < 5 and call not in point["calls"]:
                    point["calls"].append(call)
            if is_confirmed:
                point["confirmed"] = True

        own, own_coords, _own_field = grid_info(q.get("my_gridsquare"))
        if own_coords is None:
            own, own_coords = profile_locator, profile_coords
        else:
            own_grids[own] += 1
        if remote is not None and own_coords is not None:
            pair = (own, grid)
            km = distance_memo.get(pair)
            if km is None:
                km = distance_memo[pair] = distance_m(own_coords[0], own_coords[1], remote[0], remote[1]) / 1000.0
            km_all.append(km)
            class_counts[_distance_class(km)] += 1
            if band:
                km_by_band.setdefault(band, []).append(km)
            if odx is None or km > odx["km"]:
                odx = _record(q, band, mode, km=km, grid=grid)
            if band and (band not in odx_band or km > odx_band[band]["km"]):
                odx_band[band] = _record(q, band, mode, km=km, grid=grid)
            if group and (group not in odx_group or km > odx_group[group]["km"]):
                odx_group[group] = _record(q, band, mode, km=km, grid=grid)
            if top_n and (len(top_records) < top_n or km > top_records[-1]["km"]):
                top_records.append(_record(q, band, mode, km=km, grid=grid))
                top_records.sort(key=lambda r: -r["km"])
                del top_records[top_n:]

        # ---- time ----------------------------------------------------------
        qso_date = q.get("qso_date")
        time_on = str(q.get("time_on") or "")
        day = date_info(qso_date)
        if day is not None:
            month_key, year_key, weekday = day
            months[month_key] += 1
            years[year_key] += 1
            days[qso_date] += 1
            if weekday is not None:
                weekdays[weekday] += 1
            sort_key = (qso_date, time_on)
            if first_key is None or sort_key < first_key:
                first_key, first = sort_key, _record(q, band, mode)
            if last_key is None or sort_key > last_key:
                last_key, last = sort_key, _record(q, band, mode)
        hour_text = time_on[:2]
        if hour_text in hour_memo:
            hour = hour_memo[hour_text]
        else:
            hour = int(hour_text) if len(hour_text) == 2 and hour_text.isdigit() else None
            if hour is not None and not 0 <= hour <= 23:
                hour = None
            hour_memo[hour_text] = hour
        if hour is not None:
            hours[hour] += 1
            if band:
                hour_band.setdefault(band, [0] * 24)[hour] += 1

        # ---- signal reports ------------------------------------------------
        sent_raw, rcvd_raw = q.get("rst_sent"), q.get("rst_rcvd")
        if group == "DIGI" and not is_wsjt_mode(mode, q.get("submode") or extra.get("SUBMODE")):
            # RTTY/PSK & co. use RST, not dB; they are neither dB reports
            # nor Phone/CW reports.
            if str(sent_raw or "").strip() or str(rcvd_raw or "").strip():
                digi_other += 1
        elif group == "DIGI":
            sent_info = report_info(sent_raw)
            rcvd_info = report_info(rcvd_raw)
            if sent_info is not None or rcvd_info is not None:
                sent_db = sent_info[0] if sent_info else None
                rcvd_db = rcvd_info[0] if rcvd_info else None
                digital_qsos += 1
                per_band = sig_band.get(band) if band else None
                if band and per_band is None:
                    per_band = sig_band[band] = {
                        "sent": [0] * len(SIGNAL_BINS), "rcvd": [0] * len(SIGNAL_BINS),
                        "sum_sent": 0, "n_sent": 0, "sum_rcvd": 0, "n_rcvd": 0,
                        "min_rcvd": None, "max_rcvd": None, "qsos": 0,
                    }
                if per_band is not None:
                    per_band["qsos"] += 1
                for kind, report in (("sent", sent_info), ("rcvd", rcvd_info)):
                    if report is None:
                        continue
                    value, index = report
                    sig_all[kind][index] += 1
                    sig_all["sum_" + kind] += value
                    sig_all["n_" + kind] += 1
                    if per_band is not None:
                        per_band[kind][index] += 1
                        per_band["sum_" + kind] += value
                        per_band["n_" + kind] += 1
                if rcvd_db is not None:
                    if per_band is not None:
                        if per_band["min_rcvd"] is None or rcvd_db < per_band["min_rcvd"]:
                            per_band["min_rcvd"] = rcvd_db
                        if per_band["max_rcvd"] is None or rcvd_db > per_band["max_rcvd"]:
                            per_band["max_rcvd"] = rcvd_db
                    if weakest_rcvd is None or rcvd_db < weakest_rcvd["db"]:
                        weakest_rcvd = _record(q, band, mode, db=rcvd_db)
                if sent_db is not None and (weakest_sent is None or sent_db < weakest_sent["db"]):
                    weakest_sent = _record(q, band, mode, db=sent_db)
            elif str(sent_raw or "").strip() or str(rcvd_raw or "").strip():
                digi_other += 1
        elif group:
            if str(sent_raw or "").strip():
                other_sent[str(sent_raw).strip()] += 1
            if str(rcvd_raw or "").strip():
                other_rcvd[str(rcvd_raw).strip()] += 1

    # --- reach summary -------------------------------------------------------
    per_band_km = {}
    for band, values in km_by_band.items():
        per_band_km[band] = {
            "count": len(values),
            "avg": sum(values) / len(values),
            "median": _median(values),
            "max": max(values),
        }
    reach = {
        "total": total,
        "with_distance": len(km_all),
        "share": (len(km_all) / total) if total else 0.0,
        "avg": (sum(km_all) / len(km_all)) if km_all else 0.0,
        "median": _median(km_all),
        "odx": odx,
        "odx_band": odx_band,
        "odx_group": odx_group,
        "classes": [
            (low, high, class_counts[index]) for index, (low, high) in enumerate(DISTANCE_CLASSES)
        ],
        "per_band": per_band_km,
        "top": top_records,
    }

    # --- awards summary ------------------------------------------------------
    bands_seen = sort_bands(
        band for row in entities.values() for band in row["bands"]
    )
    per_band_dxcc = {}
    for band in bands_seen:
        worked = confirmed = 0
        for row in entities.values():
            status = row["bands"].get(band)
            if status:
                worked += 1
                if status == "confirmed":
                    confirmed += 1
        per_band_dxcc[band] = {"worked": worked, "confirmed": confirmed}
    awards = {
        "services": services,
        "confirmed_qsos": confirmed_total,
        "dxcc": {
            "worked": len(entities),
            "confirmed": sum(1 for row in entities.values() if row["confirmed"]),
            "bands": bands_seen,
            "per_band": per_band_dxcc,
            "rows": sorted(entities.values(), key=lambda row: row["entity"].lower()),
            "per_group": {
                g: {"worked": len(v["worked"]), "confirmed": len(v["confirmed"])}
                for g, v in dxcc_group.items()
            },
        },
        "continents": {
            "worked": sorted(cont_w, key=_continent_key),
            "confirmed": sorted(cont_c, key=_continent_key),
            "missing": [c for c in CONTINENTS if c not in cont_w],
            "antarctica": antarctica,
        },
        "cq_zones": {
            "worked": sorted(cq_w), "confirmed": sorted(cq_c),
            "missing": [z for z in range(1, 41) if z not in cq_w],
        },
        "itu_zones": {"worked": sorted(itu_w), "confirmed": sorted(itu_c)},
        "fields": {"worked": len(field_w), "confirmed": len(field_c)},
        "us_states": {
            "worked": sorted(state_w), "confirmed": sorted(state_c),
            "missing": sorted(US_STATES - state_w),
        },
        "iota": {"worked": len(iota_w), "confirmed": len(iota_c)},
    }

    # --- time summary --------------------------------------------------------
    month_series = _fill_months(months)
    busiest = None
    if days:
        busiest_day, busiest_count = max(days.items(), key=lambda item: (item[1], item[0]))
        busiest = {"date": busiest_day, "count": busiest_count}
    time_block = {
        "months": month_series,
        "years": sorted(years.items()),
        "weekdays": weekdays,
        "hours": hours,
        "hour_band": {band: hour_band[band] for band in sort_bands(hour_band)},
        "active_days": len(days),
        "busiest_day": busiest,
        "first": first,
        "last": last,
        "per_active_day": (sum(days.values()) / len(days)) if days else 0.0,
    }

    # --- signal summary ------------------------------------------------------
    def averages(block: dict) -> dict:
        return {
            "avg_sent": (block["sum_sent"] / block["n_sent"]) if block["n_sent"] else None,
            "avg_rcvd": (block["sum_rcvd"] / block["n_rcvd"]) if block["n_rcvd"] else None,
        }

    signal = {
        "bins": SIGNAL_BIN_LABELS,
        "digital_qsos": digital_qsos,
        "digi_other": digi_other,
        "all": {"sent": sig_all["sent"], "rcvd": sig_all["rcvd"],
                "n_sent": sig_all["n_sent"], "n_rcvd": sig_all["n_rcvd"], **averages(sig_all)},
        "per_band": {
            band: {
                "sent": block["sent"], "rcvd": block["rcvd"], "qsos": block["qsos"],
                "n_sent": block["n_sent"], "n_rcvd": block["n_rcvd"],
                "min_rcvd": block["min_rcvd"], "max_rcvd": block["max_rcvd"],
                **averages(block),
            }
            for band, block in ((b, sig_band[b]) for b in sort_bands(sig_band))
        },
        "other_sent": other_sent,
        "other_rcvd": other_rcvd,
        "weakest_rcvd": weakest_rcvd,
        "weakest_sent": weakest_sent,
    }

    # --- map -----------------------------------------------------------------
    map_points = []
    for point in sorted(points.values(), key=lambda p: (-p["count"], p["grid"])):
        bands = point["bands"]
        dominant = ""
        if bands:
            dominant = max(bands.items(), key=lambda item: (item[1], -band_sort_key(item[0])[0]))[0]
        map_points.append({
            "grid": point["grid"], "lat": point["lat"], "lon": point["lon"],
            "count": point["count"], "band": dominant, "bands": dict(bands),
            "calls": list(point["calls"]), "call_count": len(point["call_set"]),
            "confirmed": point["confirmed"],
        })
    home = None
    home_grid = own_grids.most_common(1)[0][0] if own_grids else ""
    home_coords = coords(home_grid) if home_grid else None
    if home_coords is None and profile_coords is not None:
        home_grid, home_coords = profile_locator, profile_coords
    if home_coords is not None:
        home = {"lat": home_coords[0], "lon": home_coords[1], "grid": home_grid}

    return {
        "count": total,
        "entities": entity_counts,
        "reach": reach,
        "awards": awards,
        "time": time_block,
        "signal": signal,
        "map": {"points": map_points, "home": home},
    }


def _continent_key(value: str) -> int:
    order = CONTINENTS + ("AN",)
    return order.index(value) if value in order else len(order)


def _fill_months(months: Counter) -> list[tuple[str, int]]:
    """Return (YYYY-MM, count) from the first to the last month, gaps as 0."""
    valid = sorted(
        key for key in months
        if len(key) == 7 and key[:4].isdigit() and key[5:7].isdigit() and 1 <= int(key[5:7]) <= 12
    )
    if not valid:
        return []
    year, month = int(valid[0][:4]), int(valid[0][5:7])
    end_year, end_month = int(valid[-1][:4]), int(valid[-1][5:7])
    out = []
    # Guard against absurd spans from broken dates (max 100 years).
    for _ in range(1200):
        key = f"{year:04d}-{month:02d}"
        out.append((key, int(months.get(key, 0))))
        if (year, month) >= (end_year, end_month):
            break
        month += 1
        if month > 12:
            year, month = year + 1, 1
    return out
