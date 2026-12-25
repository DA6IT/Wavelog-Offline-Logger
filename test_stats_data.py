from __future__ import annotations

import random
import time
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from feature_stats_data import (
    DEFAULT_CONFIRM_SERVICES,
    SIGNAL_BIN_LABELS,
    StatsCancelled,
    WAE_PARENT_ENTITIES,
    _db_report,
    compute_extended_stats,
    dxcc_entity,
    format_confirm_services,
    is_wsjt_mode,
    locator_field,
    mode_group,
    normalize_band,
    parse_confirm_services,
    qso_operator,
    sort_bands,
    valid_locator,
)
from logger_core import CountryDB


ROOT = Path(__file__).resolve().parent


def info(country, cont="EU", cqz="14", ituz="28", prefix="DL"):
    return SimpleNamespace(country=country, cont=cont, cqz=cqz, ituz=ituz, primary_prefix=prefix)


FAKE_CTY = {
    "DL1ABC": info("Fed. Rep. of Germany"),
    "DK5XY": info("Fed. Rep. of Germany"),
    "K1ABC": info("United States", "NA", "5", "8", "K"),
    "W6XYZ": info("United States", "NA", "3", "6", "K"),
    "KH6AA": info("Hawaii", "OC", "31", "61", "KH6"),
    "JA1AAA": info("Japan", "AS", "25", "45", "JA"),
    "VK2XYZ": info("Australia", "OC", "30", "59", "VK"),
}


def fake_lookup(call):
    return FAKE_CTY.get(call)


def qso(call, band="20m", mode="FT8", *, grid="", my_grid="JO31EJ", date="2026-05-04", time_on="120000",
        sent="-10", rcvd="-12", lid=None, country="", cqz="", ituz="", cont="", extra=None):
    return {
        "local_id": lid or f"{call}-{band}-{mode}-{date}-{time_on}",
        "call": call, "band": band, "mode": mode, "gridsquare": grid, "my_gridsquare": my_grid,
        "qso_date": date, "time_on": time_on, "rst_sent": sent, "rst_rcvd": rcvd,
        "country": country, "cqz": cqz, "ituz": ituz, "cont": cont, "adif_extra": extra or {},
    }


class HelperTests(unittest.TestCase):
    def test_confirm_service_setting_round_trip(self):
        self.assertEqual(parse_confirm_services(None), DEFAULT_CONFIRM_SERVICES)
        self.assertNotIn("dcl", DEFAULT_CONFIRM_SERVICES)
        self.assertEqual(parse_confirm_services(""), ())
        self.assertEqual(parse_confirm_services(" LoTW ,dcl,bogus"), ("lotw", "dcl"))
        self.assertEqual(format_confirm_services(["qrz", "lotw", "x"]), "lotw,qrz")

    def test_band_mode_and_locator_helpers(self):
        self.assertEqual(normalize_band("20M"), "20m")
        self.assertEqual(normalize_band("sat"), "SAT")
        self.assertEqual(sort_bands(["10m", "160m", "2m", "xyz", "20m"]), ["160m", "20m", "10m", "2m", "xyz"])
        self.assertEqual(mode_group("ft8"), "DIGI")
        self.assertEqual(mode_group("USB"), "PHONE")
        self.assertEqual(mode_group("CW"), "CW")
        self.assertEqual(locator_field("jo31ej"), "JO31")
        self.assertEqual(locator_field("JO"), "")
        self.assertEqual(locator_field("ZZ99"), "")
        self.assertEqual(locator_field("JO31E"), "JO31")

    def test_odd_length_locators_use_longest_valid_even_prefix(self):
        self.assertEqual(valid_locator("JO31E"), "JO31")
        self.assertEqual(valid_locator("jn58td5"), "JN58TD")
        self.assertEqual(valid_locator("JN58TD25YZ"), "JN58TD25")  # YZ is no valid square
        self.assertEqual(valid_locator("JN58TD25KL"), "JN58TD25KL")
        self.assertEqual(valid_locator("FN4"), "")
        self.assertEqual(valid_locator("JO"), "")
        stats = compute_extended_stats(
            [qso("DL1ABC", grid="JO31E"), qso("DL1ABC", grid="JN58TD5")], home_locator="JO31EJ")
        self.assertEqual(stats["reach"]["with_distance"], 2)
        self.assertEqual(stats["awards"]["fields"]["worked"], 2)
        self.assertEqual({p["grid"] for p in stats["map"]["points"]}, {"JO31", "JN58"})
        self.assertEqual({r["grid"] for r in stats["reach"]["top"]}, {"JO31", "JN58TD"})
        # odd own locator works too
        own = compute_extended_stats([qso("DL1ABC", grid="JN58TD", my_grid="JO31E")])
        self.assertEqual(own["reach"]["with_distance"], 1)

    def test_operator_falls_back_to_station_call(self):
        self.assertEqual(qso_operator({"operator_call": "da6it", "station_call": "DK0GN"}), "DA6IT")
        self.assertEqual(qso_operator({"operator_call": "", "station_call": "dk0gn"}), "DK0GN")
        self.assertEqual(qso_operator({"operator_call": " ", "station_call": None}), "")

    def test_top_n_zero_and_cancel(self):
        stats = compute_extended_stats([qso("DL1ABC", grid="JN58")], top_n=0, home_locator="JO31")
        self.assertEqual(stats["reach"]["top"], [])
        self.assertEqual(stats["reach"]["with_distance"], 1)
        polls = []

        def cancel():
            polls.append(1)
            return len(polls) >= 3

        with self.assertRaises(StatsCancelled):
            compute_extended_stats([qso("DL1ABC")] * 5000, cancel=cancel)
        self.assertEqual(len(polls), 3)  # polled every 1000 QSOs
        done = compute_extended_stats([qso("DL1ABC")] * 2500, cancel=lambda: False)
        self.assertEqual(done["count"], 2500)


class ReachTests(unittest.TestCase):
    def test_distances_odx_classes_and_invalid_locators(self):
        qsos = [
            qso("DK5XY", "80m", grid="JO31FJ"),            # ~ 7 km
            qso("DL1ABC", "20m", grid="JN58TD"),           # ~ 560 km
            qso("JA1AAA", "20m", grid="PM95VQ"),           # ~ 9 000 km
            qso("VK2XYZ", "15m", "SSB", grid="QF56OD"),    # ~ 16 500 km
            qso("K1ABC", "20m", grid=""),                  # missing
            qso("K1ABC", "40m", grid="ZZ99"),              # invalid
            qso("K1ABC", "40m", grid="FN4"),               # invalid length
            qso("K1ABC", "40m", grid="FN"),                # 2 chars: too coarse
            qso("W6XYZ", "40m", grid="CM87", my_grid=""),  # profile locator fallback
        ]
        reach = compute_extended_stats(qsos, country_lookup=fake_lookup, home_locator="JO31EJ")["reach"]
        self.assertEqual(reach["total"], 9)
        self.assertEqual(reach["with_distance"], 5)
        self.assertAlmostEqual(reach["share"], 5 / 9)
        self.assertEqual(reach["odx"]["call"], "VK2XYZ")
        self.assertGreater(reach["odx"]["km"], 15000)
        self.assertEqual(reach["odx"]["grid"], "QF56OD")
        self.assertEqual(reach["odx_band"]["20m"]["call"], "JA1AAA")
        self.assertEqual(reach["odx_group"]["PHONE"]["call"], "VK2XYZ")
        self.assertEqual(reach["odx_group"]["DIGI"]["call"], "JA1AAA")
        counts = [count for _low, _high, count in reach["classes"]]
        self.assertEqual(sum(counts), 5)
        self.assertEqual(counts[0], 1)   # < 500
        self.assertEqual(counts[1], 1)   # 500-1000
        self.assertEqual(counts[4], 2)   # 5000-10000 (JA, W6)
        self.assertEqual(counts[5], 1)   # > 10000
        self.assertEqual(reach["per_band"]["20m"]["count"], 2)
        self.assertAlmostEqual(
            reach["per_band"]["20m"]["median"],
            (reach["per_band"]["20m"]["max"] + min(r["km"] for r in reach["top"] if r["band"] == "20m")) / 2,
        )
        self.assertEqual([r["call"] for r in reach["top"]][:2], ["VK2XYZ", "JA1AAA"])

    def test_no_own_locator_means_no_distance(self):
        reach = compute_extended_stats([qso("DL1ABC", grid="JN58TD", my_grid="")])["reach"]
        self.assertEqual(reach["with_distance"], 0)
        self.assertIsNone(reach["odx"])


class AwardTests(unittest.TestCase):
    def setUp(self):
        self.meta = {"a": {"wavelog_id": 1}, "b": {"wavelog_id": "2"}, "c": {"wavelog_id": 3}, "d": {}}
        self.qsl = {
            1: {"lotw": "confirmed", "qrz": "none"},
            2: {"qrz": "confirmed", "lotw": "sent"},
            3: {"dcl": "confirmed"},
        }
        self.qsos = [
            qso("DL1ABC", "20m", grid="JN58TD", lid="a", cqz="14", ituz="28"),
            qso("K1ABC", "20m", grid="FN42", lid="b", extra={"STATE": "ma"}, cqz="5"),
            qso("K1ABC", "40m", grid="FN42", lid="x", extra={"STATE": "NY"}),
            qso("KH6AA", "15m", grid="BL11", lid="c", extra={"STATE": "HI", "IOTA": "OC-019"}),
            qso("DL1ABC", "40m", grid="JN58", lid="d", country="FEDERAL REPUBLIC OF GERMANY"),
            qso("XX9XX", "40m", lid="e", country="Somewhere Island", extra={"IOTA": "EU 5"}),
            qso("JA1AAA", "15m", grid="PM95", lid="f", extra={"STATE": "TX"}),  # state only for US
        ]

    def test_cty_first_dxcc_and_confirmed_services(self):
        awards = compute_extended_stats(
            self.qsos, meta_by_id=self.meta, qsl_by_wid=self.qsl, country_lookup=fake_lookup,
            services=("lotw", "qrz", "eqsl", "clublog"),
        )["awards"]
        dxcc = awards["dxcc"]
        names = [row["entity"] for row in dxcc["rows"]]
        # stored spelling of DL is ignored because CTY.DAT knows the call
        self.assertNotIn("FEDERAL REPUBLIC OF GERMANY", names)
        self.assertIn("Somewhere Island", names)  # stored country as fallback
        self.assertEqual(dxcc["worked"], 5)
        self.assertEqual(dxcc["confirmed"], 2)  # DL via LoTW, K via QRZ; KH6 only via DCL
        rows = {row["entity"]: row for row in dxcc["rows"]}
        self.assertEqual(rows["Fed. Rep. of Germany"]["bands"], {"20m": "confirmed", "40m": "worked"})
        self.assertEqual(rows["United States"]["bands"], {"20m": "confirmed", "40m": "worked"})
        self.assertEqual(rows["Hawaii"]["bands"], {"15m": "worked"})
        self.assertEqual(dxcc["bands"], ["40m", "20m", "15m"])
        self.assertEqual(dxcc["per_band"]["20m"], {"worked": 2, "confirmed": 2})
        self.assertEqual(dxcc["per_band"]["40m"], {"worked": 3, "confirmed": 0})
        self.assertEqual(awards["confirmed_qsos"], 2)

        with_dcl = compute_extended_stats(
            self.qsos, meta_by_id=self.meta, qsl_by_wid=self.qsl, country_lookup=fake_lookup,
            services=("dcl",),
        )["awards"]
        self.assertEqual(with_dcl["dxcc"]["confirmed"], 1)
        none = compute_extended_stats(
            self.qsos, meta_by_id=self.meta, qsl_by_wid=self.qsl, country_lookup=fake_lookup, services=(),
        )["awards"]
        self.assertEqual(none["dxcc"]["confirmed"], 0)

    def test_zones_continents_fields_states_iota(self):
        awards = compute_extended_stats(
            self.qsos, meta_by_id=self.meta, qsl_by_wid=self.qsl, country_lookup=fake_lookup,
        )["awards"]
        self.assertEqual(awards["continents"]["worked"], ["EU", "AS", "NA", "OC"])
        self.assertEqual(awards["continents"]["confirmed"], ["EU", "NA"])
        self.assertEqual(awards["continents"]["missing"], ["AF", "SA"])
        # stored CQ zone 5 wins over CTY's 5 for K1ABC (same), CTY fills the rest
        self.assertEqual(awards["cq_zones"]["worked"], [5, 14, 25, 31])
        self.assertEqual(awards["cq_zones"]["confirmed"], [5, 14])
        self.assertEqual(len(awards["cq_zones"]["missing"]), 36)
        self.assertEqual(awards["itu_zones"]["worked"], [8, 28, 45, 61])
        self.assertEqual(awards["fields"], {"worked": 4, "confirmed": 2})
        self.assertEqual(awards["us_states"]["worked"], ["HI", "MA", "NY"])
        self.assertEqual(awards["us_states"]["confirmed"], ["MA"])
        self.assertEqual(len(awards["us_states"]["missing"]), 47)
        self.assertEqual(awards["iota"], {"worked": 2, "confirmed": 0})

    def test_lookup_cached_per_call_and_errors_ignored(self):
        calls = []

        def counting(call):
            calls.append(call)
            if call == "BAD":
                raise RuntimeError("broken")
            return fake_lookup(call)

        stats = compute_extended_stats(
            [qso("DL1ABC"), qso("DL1ABC", "40m"), qso("BAD", country="Fallback"), qso("BAD")],
            country_lookup=counting,
        )
        self.assertEqual(sorted(calls), ["BAD", "DL1ABC"])
        self.assertEqual(stats["entities"]["Fallback"], 1)

    def test_wae_areas_fold_into_dxcc_entity_with_real_cty(self):
        db = CountryDB(ROOT / "cty.dat")
        calls = {
            "IT9ABC": "Italy", "IG9A": "Italy", "I1ABC": "Italy",
            "TA1AA": "Asiatic Turkey", "TA2AA": "Asiatic Turkey",
            "4U1VIC": "Austria", "OE1ABC": "Austria",
            "GB2ELH": "Scotland", "MM0ZET": "Scotland",
            "JW2US": "Svalbard", "JW1ABC": "Svalbard",
            "Z60A": "Kosovo",  # *Z6 in CTY.DAT, but DXCC #522
        }
        # the real CTY.DAT still reports the WAE areas (the reason for the map)
        self.assertEqual(db.lookup("IT9ABC").country, "Sicily")
        self.assertEqual(db.lookup("JW2US").country, "Bear Island")
        meta = {"z": {"wavelog_id": 9}}
        qsl = {9: {"lotw": "confirmed"}}
        qsos = [qso(call, "20m" if i % 2 else "40m", "CW" if call == "IT9ABC" else "FT8", lid=call)
                for i, call in enumerate(calls)]
        qsos[0]["local_id"] = "z"  # IT9ABC (Sicily) confirmed -> Italy confirmed
        stats = compute_extended_stats(qsos, meta_by_id=meta, qsl_by_wid=qsl, country_lookup=db.lookup)
        dxcc = stats["awards"]["dxcc"]
        names = {row["entity"] for row in dxcc["rows"]}
        self.assertEqual(names, set(calls.values()))
        self.assertEqual(dxcc["worked"], 6)
        self.assertTrue(names.isdisjoint(WAE_PARENT_ENTITIES))
        rows = {row["entity"]: row for row in dxcc["rows"]}
        self.assertEqual(rows["Italy"]["count"], 3)
        self.assertEqual((rows["Italy"]["prefix"], rows["Italy"]["cont"]), ("I", "EU"))
        self.assertEqual((rows["Asiatic Turkey"]["prefix"], rows["Asiatic Turkey"]["cont"]), ("TA", "AS"))
        self.assertEqual(rows["Kosovo"]["prefix"], "Z6")
        self.assertTrue(rows["Italy"]["confirmed"])
        self.assertEqual(dxcc["confirmed"], 1)
        self.assertEqual(dxcc["per_group"]["CW"], {"worked": 1, "confirmed": 1})
        self.assertEqual(stats["entities"]["Italy"], 3)  # overview tile/top countries
        self.assertNotIn("Sicily", stats["entities"])
        # zones/continents stay per QSO location: IG9 counts for Africa
        self.assertIn("AF", stats["awards"]["continents"]["worked"])
        # the stored-country fallback is mapped as well
        self.assertEqual(dxcc_entity("SICILY"), "Italy")
        self.assertEqual(dxcc_entity("Kosovo"), "Kosovo")
        fallback = compute_extended_stats([qso("XX1XX", country="Bear Island")])
        self.assertEqual(set(fallback["entities"]), {"Svalbard"})

    def test_antarctica_is_not_a_wac_continent(self):
        qsos = [qso(call, cont=cont) for call, cont in (
            ("DL1ABC", "EU"), ("JA1AAA", "AS"), ("K1ABC", "NA"), ("PY1AA", "SA"),
            ("ZS1AA", "AF"), ("VK2XYZ", "OC"), ("KC4AAA", "AN"),
        )]
        conts = compute_extended_stats(qsos, country_lookup=fake_lookup)["awards"]["continents"]
        self.assertEqual(len(conts["worked"]), 6)
        self.assertNotIn("AN", conts["worked"])
        self.assertEqual(conts["missing"], [])
        self.assertEqual(conts["antarctica"], {"worked": True, "confirmed": False})

    def test_real_cty_slash_calls(self):
        db = CountryDB(ROOT / "cty.dat")
        stats = compute_extended_stats(
            [qso("DA6IT/P", country="FEDERAL REPUBLIC OF GERMANY"), qso("DL1ABC"), qso("K6VHF/HR9")],
            country_lookup=db.lookup,
        )
        names = set(stats["entities"])
        self.assertIn("Fed. Rep. of Germany", names)
        self.assertEqual(stats["entities"]["Fed. Rep. of Germany"], 2)
        self.assertNotIn("FEDERAL REPUBLIC OF GERMANY", names)
        self.assertEqual(len(names), 2)


class TimeTests(unittest.TestCase):
    def test_months_weekdays_hours_and_extremes(self):
        qsos = [
            qso("DL1ABC", "20m", date="2026-01-05", time_on="063000"),  # Monday
            qso("DL1ABC", "40m", date="2026-01-05", time_on="064500"),
            qso("DK5XY", "20m", date="2026-03-08", time_on="2359"),     # Sunday, HHMM
            qso("JA1AAA", "20m", date="2025-12-31", time_on="000000"),
            qso("K1ABC", "20m", date="", time_on="xx"),                 # broken values
        ]
        data = compute_extended_stats(qsos)["time"]
        self.assertEqual(data["months"], [("2025-12", 1), ("2026-01", 2), ("2026-02", 0), ("2026-03", 1)])
        self.assertEqual(data["years"], [("2025", 1), ("2026", 3)])
        self.assertEqual(data["weekdays"][0], 2)
        self.assertEqual(data["weekdays"][6], 1)
        self.assertEqual(data["weekdays"][2], 1)  # 2025-12-31 Wednesday
        self.assertEqual(data["hours"][6], 2)
        self.assertEqual(data["hours"][23], 1)
        self.assertEqual(data["hour_band"]["20m"][6], 1)
        self.assertEqual(list(data["hour_band"]), ["40m", "20m"])
        self.assertEqual(data["active_days"], 3)
        self.assertEqual(data["busiest_day"], {"date": "2026-01-05", "count": 2})
        self.assertEqual(data["first"]["call"], "JA1AAA")
        self.assertEqual(data["last"]["call"], "DK5XY")

    def test_implausible_years_are_ignored(self):
        future = f"{date.today().year + 3}-01-01"
        qsos = [qso("DL1ABC", date="1900-01-01"), qso("DL1ABC", date="2026-05-01"),
                qso("DL1ABC", date="2026-07-02"), qso("DL1ABC", date=future), qso("DL1ABC", date="1930-01-01")]
        data = compute_extended_stats(qsos)["time"]
        self.assertEqual(data["months"][0], ("1930-01", 1))
        self.assertIn(("2026-05", 1), data["months"])
        self.assertEqual(data["months"][-1], ("2026-07", 1))
        self.assertEqual([y for y, _c in data["years"]], ["1930", "2026"])
        self.assertEqual(data["active_days"], 3)
        self.assertEqual(data["first"]["date"], "1930-01-01")
        self.assertEqual(data["last"]["date"], "2026-07-02")
        self.assertEqual(sum(data["hours"]), 5)  # the time of day still counts


class SignalTests(unittest.TestCase):
    def test_digital_db_bins_averages_and_other_reports(self):
        qsos = [
            qso("A1", "20m", "FT8", sent="-24", rcvd="+05"),
            qso("A2", "20m", "FT4", sent="-15", rcvd="-03"),
            qso("A3", "40m", "FT8", sent="0", rcvd="-10"),
            qso("A4", "40m", "FT8", sent="", rcvd="599"),    # not a dB report
            qso("A5", "20m", "USB", sent="59", rcvd="57"),
            qso("A6", "20m", "CW", sent="599", rcvd="579"),
            qso("A7", "20m", "RTTY", sent="599", rcvd="599"),  # digital RST
        ]
        signal = compute_extended_stats(qsos)["signal"]
        self.assertEqual(signal["bins"], SIGNAL_BIN_LABELS)
        self.assertEqual(signal["digital_qsos"], 3)
        self.assertEqual(signal["all"]["sent"], [1, 1, 0, 0, 1, 0])
        self.assertEqual(signal["all"]["rcvd"], [0, 0, 1, 0, 1, 1])
        self.assertAlmostEqual(signal["all"]["avg_sent"], -13.0)
        self.assertAlmostEqual(signal["all"]["avg_rcvd"], -8 / 3)
        self.assertEqual(signal["per_band"]["20m"]["n_rcvd"], 2)
        self.assertAlmostEqual(signal["per_band"]["20m"]["avg_rcvd"], 1.0)
        self.assertEqual(signal["per_band"]["40m"]["min_rcvd"], -10)
        self.assertEqual(list(signal["per_band"]), ["40m", "20m"])
        self.assertEqual(signal["weakest_rcvd"]["call"], "A3")
        self.assertEqual(signal["weakest_sent"]["db"], -24)
        self.assertEqual(signal["other_sent"]["59"], 1)
        self.assertEqual(signal["other_sent"]["599"], 1)  # CW only, not RTTY
        # digital reports that are no dB values never land in the Phone/CW card
        self.assertEqual(signal["other_rcvd"]["599"], 0)
        self.assertEqual(signal["other_rcvd"]["579"], 1)
        self.assertEqual(signal["digi_other"], 2)  # FT8 "599", RTTY 599

    def test_report_parsing(self):
        self.assertEqual(_db_report("R-03"), -3)
        self.assertEqual(_db_report("r+05"), 5)
        self.assertEqual(_db_report("-10 dB"), -10)
        self.assertEqual(_db_report("-10dB"), -10)
        self.assertEqual(_db_report("+45"), 45)   # explicit sign: a dB value
        self.assertIsNone(_db_report("45"))      # 2-digit RST, not +45 dB
        self.assertIsNone(_db_report("59"))
        self.assertEqual(_db_report("12"), 12)
        self.assertIsNone(_db_report("599"))
        self.assertIsNone(_db_report("+94"))
        self.assertIsNone(_db_report(""))

    def test_db_evaluation_only_for_wsjt_family(self):
        self.assertTrue(is_wsjt_mode("FT8"))
        self.assertTrue(is_wsjt_mode("MFSK", "FT4"))
        self.assertTrue(is_wsjt_mode("MFSK", "js8"))
        for mode in ("JT65", "JT9", "Q65", "FST4", "MSK144"):
            self.assertTrue(is_wsjt_mode(mode), mode)
        self.assertFalse(is_wsjt_mode("RTTY"))
        self.assertFalse(is_wsjt_mode("PSK31"))
        qsos = [
            qso("A1", mode="FT8", sent="R-07", rcvd="-12 dB"),
            qso("A2", mode="MFSK", sent="-01", rcvd="-02", extra={"SUBMODE": "FT4"}),
            qso("A3", mode="FT8", sent="45", rcvd="+03"),   # "45" is RST, ignored
            qso("A4", mode="PSK31", sent="-10", rcvd="-10"),  # no dB evaluation
        ]
        signal = compute_extended_stats(qsos)["signal"]
        self.assertEqual(signal["digital_qsos"], 3)
        self.assertEqual(signal["all"]["n_sent"], 2)
        self.assertAlmostEqual(signal["all"]["avg_sent"], -4.0)
        self.assertEqual(signal["all"]["n_rcvd"], 3)
        self.assertEqual(signal["digi_other"], 1)
        self.assertFalse(signal["other_sent"])
        self.assertFalse(signal["other_rcvd"])


class MapTests(unittest.TestCase):
    def test_points_per_field_with_home(self):
        meta = {"c1": {"wavelog_id": 7}}
        qsl = {7: {"clublog": "confirmed"}}
        qsos = [
            qso("DL1ABC", "20m", grid="JN58TD", lid="c1"),
            qso("DL2ABC", "20m", grid="JN58AA"),
            qso("DL3ABC", "40m", grid="JN58"),
            qso("DL3ABC", "40m", grid="JN58"),
            qso("DL4ABC", "40m", grid="JN58"),
            qso("K1ABC", "20m", grid="FN42"),
            qso("K1ABC", "20m", grid="bogus"),
        ]
        data = compute_extended_stats(qsos, meta_by_id=meta, qsl_by_wid=qsl)["map"]
        points = {p["grid"]: p for p in data["points"]}
        self.assertEqual(set(points), {"JN58", "FN42"})
        jn58 = points["JN58"]
        self.assertEqual(jn58["count"], 5)
        self.assertEqual(jn58["bands"], {"20m": 2, "40m": 3})
        self.assertEqual(jn58["band"], "40m")
        self.assertEqual(jn58["calls"], ["DL1ABC", "DL2ABC", "DL3ABC", "DL4ABC"])
        self.assertTrue(jn58["confirmed"])
        self.assertFalse(points["FN42"]["confirmed"])
        self.assertAlmostEqual(jn58["lat"], 48.5)
        self.assertAlmostEqual(jn58["lon"], 11.0)
        self.assertEqual(data["points"][0]["grid"], "JN58")  # biggest first
        self.assertEqual(data["home"]["grid"], "JO31EJ")

    def test_calls_capped_and_home_from_profile(self):
        qsos = [qso(f"DL{i}AA", grid="JN58", my_grid="") for i in range(9)]
        data = compute_extended_stats(qsos, home_locator="jo31")["map"]
        self.assertEqual(len(data["points"][0]["calls"]), 5)
        self.assertEqual(data["home"]["grid"], "JO31")
        self.assertIsNone(compute_extended_stats(qsos)["map"]["home"])


class PerformanceSmokeTest(unittest.TestCase):
    def test_30k_qsos_are_fast(self):
        rnd = random.Random(3)
        db = CountryDB(ROOT / "cty.dat")
        prefixes = ["DL", "G", "F", "I", "EA", "K", "W", "JA", "VK", "PY", "ZS", "UA", "UA9", "SP", "OH", "LU"]
        bands = ["160m", "80m", "40m", "30m", "20m", "17m", "15m", "12m", "10m", "6m", "2m"]
        modes = ["FT8", "FT8", "FT4", "CW", "USB", "LSB"]
        letters = "ABCDEFGHIJKLMNOPQR"
        # Realistic repetition: a 30k logbook has a few thousand distinct
        # calls and locator squares, not 30k of each.
        call_pool = [
            f"{rnd.choice(prefixes)}{rnd.randint(1, 9)}{rnd.choice(letters)}{rnd.choice(letters)}{rnd.choice(letters)}"
            for _ in range(8000)
        ]
        grid_pool = [
            f"{rnd.choice(letters)}{rnd.choice(letters)}{rnd.randint(0, 9)}{rnd.randint(0, 9)}"
            f"{rnd.choice('ABCDEFGHIJKLMNOPQRSTUVWX')}{rnd.choice('ABCDEFGHIJKLMNOPQRSTUVWX')}"
            for _ in range(5000)
        ]
        qsos = []
        meta, qsl = {}, {}
        for i in range(30000):
            lid = f"q{i}"
            qsos.append(qso(
                rnd.choice(call_pool), rnd.choice(bands), rnd.choice(modes), grid=rnd.choice(grid_pool),
                date=f"{rnd.randint(2015, 2026)}-{rnd.randint(1, 12):02d}-{rnd.randint(1, 28):02d}",
                time_on=f"{rnd.randint(0, 23):02d}{rnd.randint(0, 59):02d}00",
                sent=f"{rnd.randint(-24, 10):+d}", rcvd=f"{rnd.randint(-24, 10):+d}", lid=lid,
                extra={"STATE": "CA"} if i % 13 == 0 else None,
            ))
            meta[lid] = {"wavelog_id": i}
            qsl[i] = {"lotw": "confirmed" if i % 4 == 0 else "none"}
        start = time.perf_counter()
        stats = compute_extended_stats(qsos, meta_by_id=meta, qsl_by_wid=qsl, country_lookup=db.lookup,
                                       home_locator="JO31EJ")
        elapsed = time.perf_counter() - start
        self.assertEqual(stats["count"], 30000)
        self.assertGreater(stats["awards"]["dxcc"]["confirmed"], 5)
        self.assertLess(elapsed, 2.0, f"extended stats took {elapsed:.2f} s for 30k QSOs")


if __name__ == "__main__":
    unittest.main()
