from __future__ import annotations

import re
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable


DEFAULT_TIME_TOLERANCE_SECONDS = 90
DEFAULT_FREQUENCY_TOLERANCE_MHZ = 0.010
# WSJT-X/WS log the same contact again when the operator presses "Log QSO"
# after a repeated final exchange.  Such repeat logs follow each other closely
# (next start <= this gap after the previous end) ...
REPEAT_LOG_GAP_SECONDS = 90
# ... or carry the identical report pair a few minutes apart.  A genuinely
# new contact with the same station on the same band (e.g. a DXpedition worked
# again after a busted first try) has different reports and stays separate.
SAME_REPORT_WINDOW_SECONDS = 600
# Upper bound for a plausible digital contact; a longer TIME_OFF is ignored.
_MAX_CONTACT_SECONDS = 30 * 60
FUZZY_DIGITAL_MODES = frozenset({
    "FT8", "FT4", "JS8", "JT65", "JT9", "Q65",
    "MSK144", "FST4", "FST4W", "WSPR", "MFSK",
})


def _digits(value: Any) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def _normalize_date(value: Any) -> str:
    raw = str(value or "").strip()
    digits = _digits(raw)
    if len(digits) >= 8:
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"
    return raw[:10]


def _normalize_time(value: Any) -> str:
    digits = _digits(value)
    if len(digits) == 4:
        digits += "00"
    return digits[:6]


def _normalize_frequency(value: Any) -> str:
    raw = str(value or "").strip().replace(",", ".")
    if not raw:
        return ""
    try:
        return format(
            Decimal(raw).quantize(Decimal("0.000001")).normalize(),
            "f",
        )
    except InvalidOperation:
        return raw


def _qso_datetime(qso: dict[str, Any]) -> datetime | None:
    date = _normalize_date(qso.get("qso_date"))
    time_on = _normalize_time(qso.get("time_on"))
    try:
        return datetime.strptime(date + time_on, "%Y-%m-%d%H%M%S")
    except ValueError:
        return None


def _match_bucket(qso: dict[str, Any]) -> tuple[str, str, str]:
    return (
        str(qso.get("call") or "").strip().upper(),
        str(qso.get("band") or "").strip().upper(),
        str(qso.get("mode") or "").strip().upper(),
    )


def _station_compatible(left: dict[str, Any], right: dict[str, Any]) -> bool:
    a = str(left.get("station_call") or "").strip().upper()
    b = str(right.get("station_call") or "").strip().upper()
    return not (a and b and a != b)


def _frequency_compatible(
    left: dict[str, Any],
    right: dict[str, Any],
    tolerance_mhz: float,
) -> bool:
    try:
        a = float(str(left.get("freq") or "").replace(",", "."))
        b = float(str(right.get("freq") or "").replace(",", "."))
    except (TypeError, ValueError):
        return True
    return abs(a - b) <= max(0.0, float(tolerance_mhz))


def _normalize_report(value: Any) -> str:
    """'-03', '-3', 'R-03' and '+05'/'5' compare equal; other reports as text."""
    raw = str(value or "").strip().upper()
    if raw == "R":
        return ""
    match = re.fullmatch(r"R?([+-]?)(\d+)", raw)
    if match and len(match.group(2)) <= 3:
        number = int(match.group(2))
        return str(-number if match.group(1) == "-" else number)
    return raw


def _report_pair(qso: dict[str, Any]) -> tuple[str, str]:
    return (
        _normalize_report(qso.get("rst_sent")),
        _normalize_report(qso.get("rst_rcvd")),
    )


def _same_reports(left: dict[str, Any], right: dict[str, Any]) -> bool:
    """Both sides carry both reports and they are identical."""
    pair = _report_pair(left)
    return all(pair) and pair == _report_pair(right)


def _qso_end(qso: dict[str, Any], start: datetime) -> datetime:
    """End of a contact from TIME_OFF (same day, midnight wrap), else start."""
    time_off = _normalize_time(qso.get("time_off"))
    if len(time_off) != 6:
        return start
    try:
        end = datetime.strptime(start.strftime("%Y-%m-%d") + time_off, "%Y-%m-%d%H%M%S")
    except ValueError:
        return start
    if end < start:
        end += timedelta(days=1)
    if (end - start).total_seconds() > _MAX_CONTACT_SECONDS:
        return start
    return end


def _strict_same_contact(
    left: dict[str, Any],
    right: dict[str, Any],
) -> bool:
    return (
        _normalize_date(left.get("qso_date"))
        == _normalize_date(right.get("qso_date"))
        and _normalize_time(left.get("time_on"))
        == _normalize_time(right.get("time_on"))
        and _normalize_frequency(left.get("freq"))
        == _normalize_frequency(right.get("freq"))
    )


class QsoMatcher:
    """Duplicate matcher for externally supplied QSOs.

    WSJT-family digital modes use a short tolerant time/frequency window so a
    repeated final exchange does not create two or three QSOs. Other modes use
    strict date/time/frequency equality to avoid collapsing legitimate repeats.
    """

    def __init__(
        self,
        qsos: Iterable[dict[str, Any]],
        tolerance_seconds: int = DEFAULT_TIME_TOLERANCE_SECONDS,
        frequency_tolerance_mhz: float = DEFAULT_FREQUENCY_TOLERANCE_MHZ,
        same_report_window_seconds: int = 0,
    ):
        self.tolerance_seconds = max(0, int(tolerance_seconds))
        # Optional (file sync only): digital QSOs with the identical report
        # pair within this window count as the same contact.
        self.same_report_window_seconds = max(0, int(same_report_window_seconds))
        self.frequency_tolerance_mhz = max(
            0.0,
            float(frequency_tolerance_mhz),
        )
        self.by_id: dict[str, dict[str, Any]] = {}
        self.by_bucket: dict[
            tuple[str, str, str],
            list[tuple[datetime | None, dict[str, Any]]],
        ] = {}
        for qso in qsos:
            self.add(qso)

    def add(self, qso: dict[str, Any]) -> None:
        local_id = str(qso.get("local_id") or "").strip()
        if local_id:
            self.by_id[local_id] = qso
        self.by_bucket.setdefault(_match_bucket(qso), []).append(
            (_qso_datetime(qso), qso)
        )

    def find(self, qso: dict[str, Any]) -> dict[str, Any] | None:
        local_id = str(qso.get("local_id") or "").strip()
        if local_id and local_id in self.by_id:
            return self.by_id[local_id]

        bucket = _match_bucket(qso)
        target_mode = bucket[2]
        target_dt = _qso_datetime(qso)

        for candidate_dt, candidate in self.by_bucket.get(bucket, []):
            if not _station_compatible(qso, candidate):
                continue

            if target_mode not in FUZZY_DIGITAL_MODES:
                if _strict_same_contact(qso, candidate):
                    return candidate
                continue

            if not _frequency_compatible(
                qso,
                candidate,
                self.frequency_tolerance_mhz,
            ):
                continue

            if target_dt is None or candidate_dt is None:
                if _strict_same_contact(qso, candidate):
                    return candidate
                continue

            distance = abs((target_dt - candidate_dt).total_seconds())
            if distance <= self.tolerance_seconds:
                return candidate
            if (
                self.same_report_window_seconds
                and distance <= self.same_report_window_seconds
                and _same_reports(qso, candidate)
            ):
                return candidate
        return None


def find_duplicate_qso(
    qsos: Iterable[dict[str, Any]],
    incoming: dict[str, Any],
    *,
    tolerance_seconds: int = DEFAULT_TIME_TOLERANCE_SECONDS,
    frequency_tolerance_mhz: float = DEFAULT_FREQUENCY_TOLERANCE_MHZ,
) -> dict[str, Any] | None:
    return QsoMatcher(
        qsos,
        tolerance_seconds=tolerance_seconds,
        frequency_tolerance_mhz=frequency_tolerance_mhz,
    ).find(incoming)


def group_repeated_logs(
    qsos: Iterable[dict[str, Any]],
    *,
    gap_seconds: int = REPEAT_LOG_GAP_SECONDS,
    frequency_tolerance_mhz: float = DEFAULT_FREQUENCY_TOLERANCE_MHZ,
) -> list[list[dict[str, Any]]]:
    """Group repeat logs of one digital contact from a single log file.

    Records of a WSJT-family mode with the same call, band, mode and station
    call form one group when each record starts at most ``gap_seconds`` after
    the previous one ended (TIME_OFF, else TIME_ON).  Every other record is a
    group of its own.  Groups keep the input order of their first record and
    members are sorted by start time.
    """
    items = list(qsos)
    groups: list[tuple[int, list[dict[str, Any]]]] = []
    chains: dict[tuple[str, str, str, str], list[tuple[int, datetime, dict[str, Any]]]] = {}
    for index, qso in enumerate(items):
        bucket = _match_bucket(qso)
        start = _qso_datetime(qso)
        if bucket[2] not in FUZZY_DIGITAL_MODES or start is None:
            groups.append((index, [qso]))
            continue
        station = str(qso.get("station_call") or "").strip().upper()
        chains.setdefault(bucket + (station,), []).append((index, start, qso))

    gap = max(0, int(gap_seconds))
    for entries in chains.values():
        entries.sort(key=lambda entry: (entry[1], entry[0]))
        current: list[dict[str, Any]] = []
        first_index = 0
        current_end: datetime | None = None
        for index, start, qso in entries:
            if (
                current
                and current_end is not None
                and (start - current_end).total_seconds() <= gap
                and _frequency_compatible(current[-1], qso, frequency_tolerance_mhz)
            ):
                current.append(qso)
                first_index = min(first_index, index)
                current_end = max(current_end, _qso_end(qso, start))
                continue
            if current:
                groups.append((first_index, current))
            current = [qso]
            first_index = index
            current_end = _qso_end(qso, start)
        if current:
            groups.append((first_index, current))

    groups.sort(key=lambda group: group[0])
    return [members for _, members in groups]


def group_representative(group: list[dict[str, Any]]) -> dict[str, Any]:
    """The record to keep from a repeat-log group: first one with both reports."""
    for qso in group:
        if all(_report_pair(qso)):
            return qso
    return group[0]
