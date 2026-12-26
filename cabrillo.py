"""Cabrillo 3.0 contest logs (v1.0.0), without any user interface.

Format: https://wwrof.org/cabrillo/ . DARC HF contests additionally want the
DOK in a ``SPECIFIC:`` header line, plain ASCII, and duplicates left in the log.
Nothing is dropped or made up silently: whatever had to be left out or filled
with a placeholder is reported as a finding.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Iterable

from logger_core import BAND_RANGES, band_from_mhz

# ADIF contest id -> Cabrillo name, only where the two differ.
CABRILLO_NAMES = {
    "DARC-WAG": "WAG", "DARC-FT4": "FT4", "DARC-XMAS": "XMAS", "DARC-EASTER": "EASTER",
    "EU-HF": "EUHFC", "REF-160M": "REF-160",
}
KNOWN_NAMES = (
    "WAG", "DARC-10", "XMAS", "EASTER", "DARC-CWA", "FT4", "DARC-WAEDC-CW", "DARC-WAEDC-SSB", "DARC-WAEDC-RTTY",
    "CQ-WW-CW", "CQ-WW-SSB", "CQ-WW-RTTY", "CQ-WPX-CW", "CQ-WPX-SSB", "CQ-WPX-RTTY", "CQ-160-CW", "CQ-160-SSB",
    "IARU-HF", "WW-DIGI", "RSGB-IOTA", "ARRL-10", "ARRL-160", "ARRL-DX-CW", "ARRL-DX-SSB", "EUHFC", "RDXC",
    "PACC", "HELVETIA", "OK-OM-DX", "SAC-CW", "SAC-SSB", "UBA-DX-CW", "UBA-DX-SSB", "REF-CW", "REF-SSB",
)
DOK_ONLY = {"WAG", "XMAS", "EASTER", "DARC-CWA"}     # German stations send report + DOK
SERIAL_AND_DOK = {"DARC-10"}                         # ... report + number + DOK
ZONES = {"CQ-WW-CW": 40, "CQ-WW-SSB": 40, "CQ-WW-RTTY": 40, "IARU-HF": 90}   # report + CQ or ITU zone
SHORT_GRID = {"FT4", "WW-DIGI"}                      # four character locator
WITHOUT_REPORT = {"WW-DIGI"}
DARC_CONTESTS = DOK_ONLY | SERIAL_AND_DOK | {"FT4", "DARC-WAEDC-CW", "DARC-WAEDC-SSB", "DARC-WAEDC-RTTY"}

BAND_FREQ = {
    "160m": "1800", "80m": "3500", "60m": "5300", "40m": "7000", "30m": "10100", "20m": "14000", "17m": "18068",
    "15m": "21000", "12m": "24890", "10m": "28000", "6m": "50", "4m": "70", "2m": "144", "1.25m": "222",
    "70cm": "432", "33cm": "902", "23cm": "1.2G", "13cm": "2.3G", "9cm": "3.4G", "6cm": "5.7G", "3cm": "10G",
    "1.25cm": "24G", "6mm": "47G", "4mm": "75G", "2.5mm": "122G", "2mm": "134G", "1mm": "241G",
}
GRID = re.compile(r"[A-R]{2}\d{2}([A-X]{2}(\d{2})?)?")
CHECKED_BANDS = {name for _low, _high, name in BAND_RANGES}
CATEGORY_NAMES = {"70cm": "432", "33cm": "902", "23cm": "1.2G", "1.25m": "222"}
CATEGORY_BANDS = ("ALL", "160M", "80M", "40M", "20M", "15M", "10M", "6M", "4M", "2M", "432", "1.2G")
PHONE = {"SSB", "USB", "LSB", "AM", "DIGITALVOICE", "PHONE", "DV", "C4FM", "DMR", "DSTAR", "FREEDV", "M17", "FUSION"}
MODE_CODES = {"CW": "CW", "PCW": "CW", "FM": "FM", "RTTY": "RY", "ASCI": "RY"}
MODE_NAMES = {"PH": "SSB", "CW": "CW", "RY": "RTTY", "FM": "FM", "DG": "DIGI"}

OPERATORS = (("SINGLE-OP", "Ein Operator", "Single operator"), ("MULTI-OP", "Mehrere Operatoren", "Multi operator"),
             ("CHECKLOG", "Nur Checklog", "Checklog only"))
POWERS = (("QRP", "QRP (bis 5 W)", "QRP (up to 5 W)"), ("LOW", "Low (bis 100 W)", "Low (up to 100 W)"),
          ("HIGH", "High (über 100 W)", "High (above 100 W)"))
ASSISTED = (("NON-ASSISTED", "Nein", "No"), ("ASSISTED", "Ja", "Yes"))
MODE_CATEGORIES = tuple((m, m, m) for m in ("SSB", "CW", "RTTY", "DIGI", "FM", "MIXED"))
BAND_CATEGORIES = (("ALL", "Alle Bänder", "All bands"),) + tuple((b, b, b) for b in CATEGORY_BANDS[1:])
TRANSMITTERS = (("ONE", "Einer", "One"), ("TWO", "Zwei", "Two"), ("LIMITED", "Begrenzt", "Limited"),
                ("UNLIMITED", "Unbegrenzt", "Unlimited"))
STATIONS = (("", "Keine Angabe", "Not stated"), ("FIXED", "Fest", "Fixed"), ("PORTABLE", "Portabel", "Portable"),
            ("MOBILE", "Mobil", "Mobile"), ("EXPEDITION", "Expedition", "Expedition"), ("HQ", "HQ", "HQ"),
            ("SCHOOL", "Schulstation", "School"))
OVERLAYS = (("", "Keine", "None"), ("CLASSIC", "Classic", "Classic"), ("ROOKIE", "Rookie", "Rookie"),
            ("TB-WIRES", "Tribander/Drähte", "Tribander/wires"), ("YOUTH", "Jugend", "Youth"), ("YL", "YL", "YL"))
EXCHANGES = (("auto", "Automatisch", "Automatic"), ("serial", "Nummer", "Number"), ("text", "Text / DOK", "Text / DOK"),
             ("serial+text", "Nummer + Text / DOK", "Number + text / DOK"), ("grid", "Locator", "Locator"),
             ("serial+grid", "Nummer + Locator", "Number + locator"))


@dataclass
class Options:
    contest: str = ""
    callsign: str = ""
    dok: str = ""
    start: str = ""              # "YYYY-MM-DD HH:MM", UTC, inclusive
    end: str = ""
    exchange: str = "auto"
    sent_text: str = ""          # used where the QSO has no logged text, e.g. the CQ zone
    locator: str = ""
    operator: str = "SINGLE-OP"
    power: str = ""
    assisted: str = ""
    band: str = "ALL"
    mode: str = "MIXED"
    transmitter: str = "ONE"
    station: str = ""
    overlay: str = ""
    operators: str = ""
    score: str = ""
    club: str = ""
    name: str = ""
    email: str = ""
    location: str = "DX"
    soapbox: str = ""
    preset_parts: tuple[str, ...] = ("serial",)   # exchange fields of the contest preset
    rebuilt: bool = False                         # preset derived from old QSOs, its exchange fields are a guess


@dataclass(frozen=True)
class Finding:
    level: str                   # "error" stops the export, "warning" and "info" do not
    de: str
    en: str

    def text(self, language: str) -> str:
        return self.en if language == "en" else self.de


@dataclass
class Result:
    text: str = ""
    count: int = 0
    findings: list[Finding] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(f.level == "error" for f in self.findings)


# -- helpers -------------------------------------------------------------------
def ascii_text(value: object) -> str:
    text = str(value or "")
    for old, new in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("Ä", "Ae"), ("Ö", "Oe"), ("Ü", "Ue"), ("ß", "ss"),
                     ("ø", "o"), ("Ø", "O"), ("æ", "ae"), ("Æ", "Ae"), ("ł", "l"), ("Ł", "L"), ("–", "-"), ("—", "-"),
                     ("„", '"'), ("“", '"'), ("”", '"'), ("’", "'")):
        text = text.replace(old, new)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", text)).strip()


def cabrillo_name(contest_id: object) -> str:
    name = str(contest_id or "").strip().upper()
    return CABRILLO_NAMES.get(name, name)


def is_german(call: object) -> bool:
    """Station location: OE/DA6IT is Austrian, DL/OE1ABC German."""
    return bool(re.match(r"D[A-R](\d|$)", str(call or "").strip().upper().split("/")[0]))


def is_darc(contest: str) -> bool:
    return contest in DARC_CONTESTS or contest.startswith("DARC-")


def needs_dok(contest: str) -> bool:
    return contest in DOK_ONLY | SERIAL_AND_DOK


def dok_received_is_optional(contest_id: object, call: object) -> bool:
    """In the DARC 10 m contest only German stations send a DOK besides the number."""
    return cabrillo_name(contest_id) in SERIAL_AND_DOK and not is_german(call)


def valid_call(call: str) -> bool:
    return bool(re.fullmatch(r"(?=.*\d)(?=.*[A-Z])[A-Z0-9/]{3,}", call))


def known_parts(contest: str, callsign: str) -> tuple[str, ...]:
    """What the rules make this station send; empty when QSODesk does not know them."""
    if contest in SHORT_GRID:
        return ("grid",)
    if contest in ZONES:
        return ("text",)
    if is_german(callsign) and contest in DOK_ONLY:
        return ("text",)
    if is_german(callsign) and contest in SERIAL_AND_DOK:
        return ("serial", "text")
    if contest in DOK_ONLY | SERIAL_AND_DOK:
        return ("serial",)
    return ()


def exchange_parts(contest: str, callsign: str, options: Options) -> tuple[str, ...]:
    if options.exchange not in ("", "auto"):
        return tuple(options.exchange.split("+"))
    return known_parts(contest, callsign) or tuple(options.preset_parts) or ("serial",)


def stamp(qso: dict[str, Any]) -> str:
    """UTC start as "YYYY-MM-DD HH:MM" or "" when date or time are unusable."""
    date = re.sub(r"\D", "", str(qso.get("qso_date") or ""))
    time = re.sub(r"\D", "", str(qso.get("time_on") or ""))
    try:
        return datetime.strptime(date[:8] + time[:4], "%Y%m%d%H%M").strftime("%Y-%m-%d %H:%M") if len(time) >= 4 else ""
    except ValueError:
        return ""


def parse_stamp(value: str) -> str:
    text = str(value or "").strip().replace("T", " ")
    for pattern in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text, pattern).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            continue
    return ""


def last_event(qsos: Iterable[dict[str, Any]], start: str = "", end: str = "", gap_hours: int = 72) -> tuple[str, str]:
    """First and last minute of one run of contest QSOs.

    The same contest id comes back every year; three quiet days separate two
    events. The latest event touching the preset period wins, else the latest.
    """
    gap = timedelta(hours=gap_hours)
    events: list[list[str]] = []
    for moment in sorted(filter(None, map(stamp, qsos))):
        if events and datetime.fromisoformat(moment) - datetime.fromisoformat(events[-1][1]) <= gap:
            events[-1][1] = moment
        else:
            events.append([moment, moment])
    if not events:
        return "", ""
    start, end = parse_stamp(start), parse_stamp(end)
    if start and end:
        near = [e for e in events if e[1] >= start and e[0] <= end]
        if near:
            return near[-1][0], near[-1][1]
    return events[-1][0], events[-1][1]


def mode_code(mode: object) -> str:
    name = str(mode or "").strip().upper()
    return "" if not name else MODE_CODES.get(name) or ("PH" if name in PHONE else "DG")


def megahertz(qso: dict[str, Any]) -> float:
    try:
        value = float(str(qso.get("freq") or "").replace(",", "."))
    except ValueError:
        return 0.0
    return value if 0 < value < 1e6 else 0.0


def band_name(qso: dict[str, Any]) -> str:
    band = str(qso.get("band") or "").strip().lower()
    return band if band in BAND_FREQ else (band_from_mhz(megahertz(qso)) or "")


def frequency(qso: dict[str, Any]) -> str:
    """kHz on HF, the band designator above; "" when neither band nor frequency help."""
    mhz = megahertz(qso)
    if mhz < 30 and mhz and band_from_mhz(mhz) == band_name(qso):
        return str(int(round(mhz * 1000, 3)))
    return BAND_FREQ.get(band_name(qso), "")


def frequency_fits(qso: dict[str, Any]) -> bool:
    band = band_name(qso)
    return band not in CHECKED_BANDS or band_from_mhz(megahertz(qso)) == band


def watts(qso: dict[str, Any]) -> float:
    try:
        return float(str(qso.get("tx_pwr") or "").replace(",", "."))
    except ValueError:
        return 0.0


def power_class(top: float) -> str:
    return "" if not top > 0 else "QRP" if top <= 5 else "LOW" if top <= 100 else "HIGH"


def logged_operators(qsos: Iterable[dict[str, Any]]) -> list[str]:
    return sorted({_token(q.get("operator_call")) for q in qsos} - {""})


def guess_categories(qsos: list[dict[str, Any]]) -> dict[str, str]:
    """Categories the log itself proves; power stays empty when it was not logged."""
    codes = {mode_code(q.get("mode")) for q in qsos} - {""}
    operators = logged_operators(qsos)
    return {
        "mode": MODE_NAMES[codes.pop()] if len(codes) == 1 else "MIXED",
        "power": power_class(max(map(watts, qsos), default=0)),
        "operator": "MULTI-OP" if len(operators) > 1 else "SINGLE-OP",
        "operators": " ".join(operators),
    }


def most_common(values: Iterable[object]) -> str:
    counted = Counter(str(v or "").strip().upper() for v in values)
    counted.pop("", None)
    return counted.most_common(1)[0][0] if counted else ""


def _token(value: object) -> str:
    return re.sub(r"\s+", "", ascii_text(value)).upper()


def _text(value: object) -> str:
    return ascii_text(value).upper()


def _serial(value: object) -> str:
    """Three digits as sent on the air; programs store 0 for "no number"."""
    text = _token(value)
    return "" if text.isdigit() and not int(text) else text.zfill(3) if text.isdigit() else text


def _same_number(one: str, two: str) -> bool:
    return one.isdigit() and two.isdigit() and int(one) == int(two)


def _split(number: object, text: object, one_token: bool = False) -> tuple[str, str]:
    """Number and text of one side. Some programs repeat the number in the text field."""
    number, words = _serial(number), _text(text).split()
    if words and (_same_number(words[0], number) or one_token and not number and len(words) > 1 and words[0].isdigit()):
        number, words = words[0], words[1:]
    rest = " ".join(words)
    return number, rest.replace(" ", "") if one_token else rest


def _lost_characters(value: object) -> bool:
    plain = unicodedata.normalize("NFKD", str(value or ""))
    kept = re.sub(r"\s", "", ascii_text(value))
    letters = [c for c in plain if c.isalnum() and not unicodedata.combining(c)]
    return len(letters) > len([c for c in kept if c.isalnum()])


def _calls(findings_of: list[str]) -> str:
    unique = list(dict.fromkeys(findings_of))
    return ", ".join(unique[:6]) + (" …" if len(unique) > 6 else "")


def _wrap(tag: str, text: str, width: int = 75) -> list[str]:
    lines, current = [], ""
    for word in text.split():
        while len(word) > width:
            lines.append((current + " " + word[:width - len(current) - 1]).strip() if current else word[:width])
            word, current = word[width - len(current) - 1 if current else width:], ""
        if current and len(current) + 1 + len(word) > width:
            lines.append(current)
            current = word
        else:
            current = f"{current} {word}".strip()
    return [f"{tag}: {line}" for line in lines + ([current] if current else [])]


# -- the log -------------------------------------------------------------------
def build(qsos: Iterable[dict[str, Any]], options: Options, created_by: str = "DA6IT QSODesk") -> Result:
    result = Result()

    def note(level: str, de: str, en: str) -> None:
        result.findings.append(Finding(level, de, en))

    contest = options.contest.strip().upper()
    callsign = _token(options.callsign)
    dok = _token(options.dok)
    german = is_german(callsign)
    if not re.fullmatch(r"[A-Z0-9-]{1,32}", contest):
        note("error", "Contest-Kürzel fehlt oder enthält unerlaubte Zeichen (erlaubt: A-Z, 0-9, -).",
             "The contest name is missing or has invalid characters (allowed: A-Z, 0-9, -).")
    if re.search(r"UKW|VHF|UHF|MICROWAVE", contest) and contest.startswith("DARC"):
        note("warning", "UKW-Conteste nimmt der DARC nur im EDI-Format an, nicht als Cabrillo.",
             "DARC accepts VHF contests in EDI format only, not as Cabrillo.")
    if not valid_call(callsign):
        note("error", "Bitte das Rufzeichen eintragen, das im Contest benutzt wurde.",
             "Enter the callsign used in the contest.")
    if is_darc(contest) and german and not dok:
        note("error", "Bitte deinen DOK eintragen. Ohne Mitgliedschaft in DARC oder VFDB: NM.",
             "Enter your DOK. Use NM if you are not a DARC or VFDB member.")
    if dok and not re.fullmatch(r"[A-Z0-9]{2,10}", dok):
        note("error", "Der DOK darf nur Buchstaben und Ziffern enthalten, zum Beispiel L17.",
             "The DOK may contain letters and digits only, for example L17.")
    if dok and not is_darc(contest):
        note("info", "Den DOK schreibt QSODesk nur bei DARC-Contesten in die Datei.",
             "QSODesk writes the DOK for DARC contests only.")
    if not options.power:
        note("error", "Bitte die Leistungsklasse wählen.", "Choose the power category.")
    if not options.assisted:
        note("error", "Bitte angeben, ob du DX-Cluster oder andere Hilfe genutzt hast.",
             "State whether you used a DX cluster or other assistance.")
    operators = [c for c in re.split(r"[\s,;]+", ascii_text(options.operators).upper()) if c]
    if options.operator == "MULTI-OP" and not operators:
        note("error", "Bei mehreren Operatoren bitte alle Rufzeichen eintragen.",
             "List all operator callsigns for a multi operator entry.")
    score = re.sub(r"[\s.,]", "", options.score)
    if score and not score.isascii() or score and not score.isdigit():
        note("error", "Die Punktzahl darf nur Ziffern enthalten. Das Feld kann auch leer bleiben.",
             "The score may contain digits only. The field can also stay empty.")
    if options.email.strip() and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", options.email.strip()):
        note("error", "Die E-Mail-Adresse ist ungültig. Das Feld kann auch leer bleiben.",
             "The e-mail address is invalid. The field can also stay empty.")
    start, end = parse_stamp(options.start), parse_stamp(options.end)
    if not start or not end or end < start:
        note("error", "Bitte Beginn und Ende als JJJJ-MM-TT HH:MM in UTC eintragen.",
             "Enter start and end as YYYY-MM-DD HH:MM in UTC.")
        return result

    parts = exchange_parts(contest, callsign, options)
    fixed_text = dok if needs_dok(contest) and german else _text(options.sent_text)
    grid_length = 4 if contest in SHORT_GRID else 6
    one_token = needs_dok(contest)
    zone = ZONES.get(contest, 0)
    rows: list[tuple[tuple, str]] = []
    used: list[dict[str, Any]] = []
    outside = later = 0
    noted: dict[str, list[str]] = {}
    seen: Counter[tuple[str, str, str]] = Counter()

    def mark(kind: str, value: str) -> None:
        noted.setdefault(kind, []).append(value)

    def side(who: str, report: str, exchange: list[str]) -> str:
        report = "" if contest in WITHOUT_REPORT else f"{report:<3} "
        return f"{who:<13} {report}{' '.join(filter(None, exchange)):<6}"

    for index, qso in enumerate(qsos):
        call = _token(qso.get("call"))
        when = stamp(qso)
        day = re.sub(r"\D", "", str(qso.get("qso_date") or ""))
        day = f"{day[:4]}-{day[4:6]}-{day[6:8]}" if len(day) >= 8 else ""
        if not start <= when <= end if when else day and not start[:10] <= day <= end[:10]:
            outside += 1
            later += (when or day) > end
            continue
        station = _token(qso.get("station_call"))
        if station and callsign and station != callsign:
            mark("other_call", station)
            continue
        if not station:
            mark("no_station", call)
        freq, mode = frequency(qso), mode_code(qso.get("mode"))
        if not when or not freq or not mode or not valid_call(call) or not str(qso.get("call")).strip().isascii():
            mark("unusable", call or "?")
            continue
        if not megahertz(qso):
            mark("no_frequency", call)
        elif not frequency_fits(qso):
            mark("odd_frequency", call)
        if _lost_characters(qso.get("stx_string")) or _lost_characters(qso.get("srx_string")):
            mark("lost_characters", call)
        reports = [_token(qso.get("rst_sent")), _token(qso.get("rst_rcvd"))]
        if contest not in WITHOUT_REPORT and not all(reports):
            mark("no_report", call)
            default = "59" if mode in ("PH", "FM") else "599"
            reports = [r or default for r in reports]

        number, text = _split(qso.get("stx"), qso.get("stx_string"), one_token)
        if "serial" not in parts:  # the same value in both fields is one value
            words = _text(qso.get("stx_string")).split()
            if words and _same_number(words[0], number):
                number, text = "", " ".join(words)
        words = text.split()
        if "serial" in parts and not number and words and words[0].isdigit():
            number, text = words[0], " ".join(words[1:])
        sent: list[str] = []
        if "serial" in parts:
            if not number:
                mark("no_sent_number", call)
            sent.append(number or "000")
        elif number:
            mark("sent_left_out", call)
        if "text" in parts:
            if text and needs_dok(contest) and german and dok and text != dok:
                mark("other_dok", text)
            if not text and fixed_text:
                mark("filled_text", call)
            sent.append(text or fixed_text)
        elif text and "grid" not in parts:
            mark("sent_left_out", call)
        if "grid" in parts:
            logged = next((w for w in text.split() if GRID.fullmatch(w)), "")
            known = _token(qso.get("my_gridsquare")) or _token(options.locator)
            if logged and known and logged[:4] != known[:4]:
                mark("grid_conflict", call)
            sent.append((logged or known)[:grid_length])
        if not all(sent):
            mark("no_sent", call)

        number, text = _split(qso.get("srx"), qso.get("srx_string"), one_token)
        if "grid" in parts:
            logged = next((w for w in text.split() if GRID.fullmatch(w)), "")
            known = _token(qso.get("gridsquare"))
            if logged and known and logged[:4] != known[:4]:
                mark("grid_conflict", call)
            text = " ".join([w for w in text.split() if w != logged] + [(logged or known)[:grid_length]]).strip()
        if zone and number.isdigit():
            number = str(int(number)).zfill(2)
        if contest in SERIAL_AND_DOK and is_german(call) and not (number and text) and (number or text):
            mark("half_received", call)
        received = [part for part in (number, text) if part]
        if not received:
            mark("no_received", call)
            received = ["000"]
        order = re.sub(r"\D", "", str(qso.get("time_on") or "")).ljust(6, "0")[:6]
        stx = _serial(qso.get("stx"))
        rows.append(((when, order, int(stx) if stx.isdigit() else 0, index), (
            f"QSO: {freq:>5} {mode} {when[:10]} {when[11:13]}{when[14:]} "
            f"{side(callsign, reports[0], sent)} {side(call, reports[1], received)} 0")))
        used.append(qso)
        seen[(call, band_name(qso), mode)] += 1

    rows.sort(key=lambda row: row[0])
    result.count = len(rows)
    if not rows:
        note("error", "In diesem Zeitraum gibt es keine passenden QSOs.", "No matching QSOs in this period.")

    def tell(kind: str, level: str, de: str, en: str) -> None:
        calls = noted.get(kind)
        if calls:
            note(level, f"{len(calls)} QSO(s) {de}: {_calls(calls)}", f"{len(calls)} QSO(s) {en}: {_calls(calls)}")

    tell("unusable", "error", "ohne gültiges Rufzeichen, Uhrzeit, Band oder Betriebsart, bitte zuerst im Logbuch korrigieren",
         "without valid callsign, time, band or mode, correct them in the logbook first")
    tell("no_sent", "error", "ohne gesendeten Austausch, bitte DOK, gesendeten Text oder Locator ausfüllen oder den "
         "Austausch anders wählen",
         "without sent exchange, fill in DOK, sent text or locator, or choose a different exchange")
    tell("no_sent_number", "warning", "ohne gesendete Nummer, dort steht 000", "without sent number, written as 000")
    tell("no_received", "warning", "ohne empfangenen Austausch, dort steht 000", "without received exchange, written as 000")
    tell("half_received", "warning", "deutscher Stationen, bei denen Nummer oder DOK fehlt", "with German stations lack number or DOK")
    tell("odd_frequency", "warning", "mit Frequenz außerhalb des geloggten Bandes, dort steht der Bandanfang",
         "with a frequency outside the logged band, written as the band")
    tell("lost_characters", "warning", "mit Zeichen im Austausch, die in der Datei nicht erlaubt sind",
         "with exchange characters that are not allowed in the file")
    tell("no_report", "warning", "ohne Rapport, dort steht 59 oder 599", "without report, written as 59 or 599")
    tell("sent_left_out", "warning", "mit gesendeter Nummer oder Text im Log, die nicht in der Datei stehen",
         "with a logged sent number or text that is not in the file")
    tell("grid_conflict", "warning", "mit zwei verschiedenen Locatoren, der empfangene Austausch gilt",
         "with two different locators, the received exchange is used")
    tell("other_dok", "warning", "mit anderem gesendeten DOK im Log", "logged with a different sent DOK")
    tell("other_call", "warning", "mit anderem Stationsrufzeichen fehlen in der Datei",
         "with a different station callsign are not in the file")
    tell("filled_text", "info", "ohne gesendeten Text im Log, dort steht der Eintrag von oben",
         "without logged sent text, the entry above is used")
    tell("no_station", "info", "ohne Stationsrufzeichen im Log sind enthalten", "without logged station callsign are included")
    tell("no_frequency", "info", "ohne genaue Frequenz, dort steht der Bandanfang", "without exact frequency, written as the band")
    if outside:
        note("warning" if later else "info", f"{outside} QSO(s) dieses Contests liegen außerhalb des Zeitraums"
             + (f", davon {later} danach." if later else "."),
             f"{outside} QSO(s) of this contest are outside the period" + (f", {later} of them after it." if later else "."))
    first_word = (fixed_text.split() or [""])[0]
    if zone and fixed_text and not (first_word.isdigit() and 1 <= int(first_word) <= zone):
        note("warning", f"In diesem Contest wird die Zone gesendet, eine Zahl von 1 bis {zone}.",
             f"Stations send their zone in this contest, a number from 1 to {zone}.")
    rule = known_parts(contest, callsign)
    if rule and set(rule) != set(parts):
        note("warning", "Der gewählte Austausch passt nicht zu den Regeln dieses Contests. Mit „Automatisch“ stimmt er.",
             "The chosen exchange does not match the rules of this contest. “Automatic” does.")
    if options.rebuilt and not rule and options.exchange in ("", "auto"):
        note("info", "Dieses Preset stammt aus älteren QSOs. Bitte prüfen, ob der gesendete Austausch stimmt.",
             "This preset was rebuilt from older QSOs. Check that the sent exchange is right.")
    modes = {MODE_NAMES[mode_code(q.get("mode"))] for q in used}
    if options.mode != "MIXED" and modes - {options.mode}:
        note("warning", f"Gewählt ist {options.mode}, im Log stehen auch andere Betriebsarten: "
             f"{', '.join(sorted(modes - {options.mode}))}",
             f"{options.mode} is chosen, but the log also has: {', '.join(sorted(modes - {options.mode}))}")
    bands = {CATEGORY_NAMES.get(band_name(q), band_name(q).upper()) for q in used}
    if options.band != "ALL" and bands - {options.band}:
        note("warning", f"Gewählt ist nur {options.band}, im Log stehen auch: {', '.join(sorted(bands - {options.band}))}",
             f"Only {options.band} is chosen, but the log also has: {', '.join(sorted(bands - {options.band}))}")
    top = max(map(watts, used), default=0)
    classes = [code for code, _de, _en in POWERS]
    if options.power in classes and power_class(top) and classes.index(power_class(top)) > classes.index(options.power):
        note("warning", f"Im Log stehen bis zu {top:g} W, das ist mehr als die gewählte Leistungsklasse.",
             f"The log has up to {top:g} W, more than the chosen power category.")
    if options.operator == "SINGLE-OP" and len(logged_operators(used)) > 1:
        note("warning", f"Im Log stehen mehrere Operatoren: {', '.join(logged_operators(used))}",
             f"The log has several operators: {', '.join(logged_operators(used))}")
    listed = {c.lstrip("@") for c in operators} | {callsign}
    missing = [c for c in logged_operators(used) if c not in listed]
    if missing:
        note("warning", f"Diese Operatoren stehen im Log, aber nicht im Feld Operator-Rufzeichen: {', '.join(missing)}",
             f"These operators are in the log, but not in the field Operator callsigns: {', '.join(missing)}")
    if options.operator == "SINGLE-OP" and options.transmitter != "ONE" and contest != "WW-DIGI":
        note("warning", "Bei einem Operator ist in der Regel nur ein Sender erlaubt.",
             "A single operator may usually use one transmitter only.")
    if any(map(_lost_characters, (options.name, options.club, options.soapbox, options.location))):
        note("warning", "Die Datei darf nur ASCII enthalten, einige Zeichen aus deinen Eingaben fallen weg.",
             "The file must be plain ASCII, some characters of your entries are left out.")
    duplicates = sum(count - 1 for count in seen.values())
    if duplicates:
        note("info", f"{duplicates} doppelte(s) QSO(s). Sie bleiben im Log, der Veranstalter wertet sie mit 0 Punkten.",
             f"{duplicates} duplicate QSO(s). They stay in the log, the organizer scores them with 0 points.")
    if contest.startswith("DARC-WAEDC"):
        note("warning", "QTCs speichert QSODesk nicht. Bitte vor dem Einreichen in der Datei ergänzen.",
             "QSODesk does not store QTCs. Add them to the file before submitting.")
    if options.operator == "MULTI-OP" and options.transmitter == "TWO":
        note("warning", "Welcher Sender ein QSO gemacht hat, speichert QSODesk nicht. In der letzten Spalte steht immer 0.",
             "QSODesk does not store which transmitter made a QSO. The last column is always 0.")

    header = [
        "START-OF-LOG: 3.0", f"CREATED-BY: {ascii_text(created_by)}", f"CONTEST: {contest}", f"CALLSIGN: {callsign}",
    ]
    if dok and is_darc(contest):
        header.append(f"SPECIFIC: {dok}")
    for tag, value in (
        ("LOCATION", options.location), ("CATEGORY-OPERATOR", options.operator),
        ("CATEGORY-TRANSMITTER", options.transmitter), ("CATEGORY-ASSISTED", options.assisted),
        ("CATEGORY-POWER", options.power), ("CATEGORY-STATION", options.station), ("CATEGORY-BAND", options.band),
        ("CATEGORY-MODE", options.mode), ("CATEGORY-OVERLAY", options.overlay), ("CLAIMED-SCORE", score),
        ("CLUB", options.club), ("GRID-LOCATOR", options.locator.upper()), ("NAME", options.name[:75]),
        ("EMAIL", options.email),
    ):
        if ascii_text(value):
            header.append(f"{tag}: {ascii_text(value)}")
    header += _wrap("OPERATORS", " ".join(operators)) + _wrap("SOAPBOX", ascii_text(options.soapbox))
    result.text = "\r\n".join(header + [row[1].rstrip() for row in rows] + ["END-OF-LOG:", ""])
    return result
