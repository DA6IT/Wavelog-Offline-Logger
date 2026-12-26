from __future__ import annotations

import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import cabrillo
import feature_cabrillo as feature
from cabrillo import Options, build
from feature_contest import default_report
from logger_core import MetadataDB


def qso(call, time="174500", **values):
    return {"local_id": call + time, "call": call, "qso_date": "2026-10-17", "time_on": time, "band": "20m", "freq": "14.0256",
            "mode": "CW", "rst_sent": "599", "rst_rcvd": "599", "station_call": "DA6IT", "operator_call": "DA6IT",
            "contest_id": "DARC-WAG", **values}


def wag(**values):
    return Options(**{**dict(contest="WAG", callsign="DA6IT", dok="L17", start="2026-10-17 15:00", end="2026-10-18 14:59",
                             power="LOW", assisted="NON-ASSISTED", preset_parts=("text",)), **values})


def lines(result, tag="QSO"):
    return [line for line in result.text.split("\r\n") if line.startswith(tag + ":")]


def levels(result, level):
    return [f.de for f in result.findings if f.level == level]


class CabrilloFormatTests(unittest.TestCase):
    def test_wag_from_germany_matches_the_darc_sample(self):
        result = build([
            qso("DB6MC", "175000", mode="SSB", freq="14.250", rst_sent="59", rst_rcvd="59", srx_string="nm"),
            qso("UR7NY", stx_string="L17", srx_string="082"),
        ], wag())
        self.assertTrue(result.ok, result.findings)
        self.assertEqual(lines(result), [  # chronological, own DOK sent, number or DOK received
            "QSO: 14025 CW 2026-10-17 1745 DA6IT         599 L17    UR7NY         599 082    0",
            "QSO: 14250 PH 2026-10-17 1750 DA6IT         59  L17    DB6MC         59  NM     0"])
        head = result.text.split("\r\n")
        self.assertEqual((head[0], head[2:5], head[-2:]), (
            "START-OF-LOG: 3.0", ["CONTEST: WAG", "CALLSIGN: DA6IT", "SPECIFIC: L17"], ["END-OF-LOG:", ""]))
        self.assertIn("CATEGORY-POWER: LOW", head)

    def test_dok_is_required_for_german_stations_in_darc_contests_only(self):
        self.assertTrue(any("DOK" in t for t in levels(build([qso("UR7NY", srx="82")], wag(dok="")), "error")))
        self.assertTrue(build([qso("UR7NY", srx="82")], wag(dok="NM")).ok)
        abroad = build([qso("DL1ABC", stx="7", srx_string="B10", station_call="OE/DA6IT")], wag(dok="", callsign="OE/DA6IT"))
        self.assertTrue(abroad.ok, abroad.findings)
        self.assertIn("599 007    DL1ABC        599 B10", lines(abroad)[0])
        other = build([qso("K1ABC", stx="1", srx="4")], wag(contest="CQ-WPX-CW", preset_parts=("serial",)))
        self.assertTrue(other.ok)
        self.assertEqual(lines(other, "SPECIFIC"), [])

    def test_dok_in_every_darc_contest_header(self):
        result = build([qso("K1ABC", stx="1", srx="4")], wag(contest="DARC-WAEDC-CW", preset_parts=("serial",)))
        self.assertEqual(lines(result, "SPECIFIC"), ["SPECIFIC: L17"])
        self.assertTrue(any("QTC" in t for t in levels(result, "warning")))

    def test_ten_metre_contest_sends_number_and_dok(self):
        rows = lines(build([qso("DL1ABC", stx="1", srx="12", srx_string="B10"), qso("G4ABC", "174600", stx="2", srx="9")],
                           wag(contest="DARC-10", preset_parts=("serial", "text"))))
        self.assertIn("599 001 L17 DL1ABC        599 012 B10 0", rows[0])
        self.assertIn("599 002 L17 G4ABC         599 009    0", rows[1])

    def test_grid_contests(self):
        q = qso("K1ABC", mode="FT8", gridsquare="FN42ab", my_gridsquare="JO31EJ", rst_sent="", rst_rcvd="")
        self.assertEqual(lines(build([q], wag(contest="WW-DIGI")))[0],
                         "QSO: 14025 DG 2026-10-17 1745 DA6IT         JO31   K1ABC         FN42   0")
        q.update(rst_sent="-10", rst_rcvd="+05")
        self.assertIn("-10 JO31   K1ABC         +05 FN42", lines(build([q], wag(contest="FT4")))[0])

    def test_fixed_zone_and_double_fields(self):
        q = qso("K1ABC", srx="5", srx_string="05")
        result = build([q], wag(contest="CQ-WW-CW", sent_text="14", preset_parts=("text",)))
        self.assertIn("599 14     K1ABC         599 05     0", lines(result)[0])
        self.assertFalse(build([q], wag(contest="CQ-WW-CW", preset_parts=("text",))).ok)

    def test_nothing_is_dropped_or_filled_silently(self):
        result = build([
            qso("UR7NY", srx="1"), qso("UR7NY", "174600", srx="1"), qso("G4ABC", "174700", rst_sent=""),
            qso("F5ABC", "174800", srx="3", station_call="DK0GN"), qso("I2ABC", "174900", srx="4", freq=""),
            qso("EA1ABC", srx="5", qso_date="2025-10-18"),
        ], wag())
        self.assertEqual(result.count, 4)  # duplicates stay
        warnings, infos = " ".join(levels(result, "warning")), " ".join(levels(result, "info"))
        for text in ("G4ABC", "DK0GN", "000", "59 oder 599"):
            self.assertIn(text, warnings)
        for text in ("1 doppelte", "1 QSO(s) dieses Contests", "Bandanfang"):
            self.assertIn(text, infos)
        self.assertIn("QSO: 14000 CW", lines(result)[3])

    def test_unusable_qso_and_missing_choices_stop_the_export(self):
        self.assertFalse(build([qso("UR7NY", srx="1", band="SAT", freq="")], wag()).ok)
        self.assertFalse(build([qso("UR7NY", "", srx="1")], wag()).ok)
        for bad in ({"power": ""}, {"assisted": ""}, {"callsign": "DAIT"}, {"score": "12a"}, {"score": "²"}, {"end": "x"},
                    {"operator": "MULTI-OP"}, {"contest": "WAG 26"}, {"email": "x"}, {"dok": "L-17"}):
            self.assertFalse(build([qso("UR7NY", srx="1")], wag(**bad)).ok, bad)

    def test_plain_ascii_and_wrapped_lines(self):
        result = build([qso("UR7NY", srx="1")], wag(name="Jürgen Groß", club="Übersee „DX“", score="110.250",
                                                   soapbox="schön " * 40, operators="DA6IT, DL1ABC"))
        result.text.encode("ascii")
        self.assertIn("NAME: Juergen Gross\r\n", result.text)
        self.assertIn("CLAIMED-SCORE: 110250\r\n", result.text)
        self.assertIn("OPERATORS: DA6IT DL1ABC\r\n", result.text)
        soap = lines(result, "SOAPBOX")
        self.assertEqual(" ".join(s[9:] for s in soap), ("schoen " * 40).strip())
        self.assertTrue(all(len(s) <= 84 for s in soap))
        self.assertEqual("".join(s[9:] for s in cabrillo._wrap("SOAPBOX", "x" * 200)), "x" * 200)

    def test_vhf_bands_and_edi_hint(self):
        q = qso("DL1ABC", band="2m", freq="144.3", mode="FM", stx="1", srx="2")
        result = build([q], wag(contest="DARC-UKW-SPRING", preset_parts=("serial",)))
        self.assertIn("QSO:   144 FM ", result.text)
        self.assertTrue(any("EDI" in t for t in levels(result, "warning")))

    def test_country_of_the_station(self):
        for call, german in (("DA6IT", True), ("DN1ABC", True), ("DA6IT/P", True), ("DL/OE1ABC", True), ("OE/DA6IT", False),
                             ("DS1ABC", False), ("K1ABC", False), ("D4C", False), ("", False)):
            self.assertEqual(cabrillo.is_german(call), german, call)

    def test_latest_event_is_preselected(self):
        old, new = qso("A1A", qso_date="2025-10-18"), [qso("B1B"), qso("C1C", "143000", qso_date="2026-10-18")]
        self.assertEqual(cabrillo.last_event([old, *new]), ("2026-10-17 17:45", "2026-10-18 14:30"))
        self.assertEqual(cabrillo.last_event([]), ("", ""))

    def test_preset_period_selects_the_year(self):
        rows = [qso("A1A", qso_date="2025-10-18"), qso("B1B")]
        self.assertEqual(cabrillo.last_event(rows, "2025-10-18 15:00:00", "2025-10-19 14:59:00")[0], "2025-10-18 17:45")
        self.assertEqual(cabrillo.last_event(rows, "2024-10-18 15:00", "2024-10-19 14:59")[0], "2026-10-17 17:45")

    def test_exchange_words_stay_separate(self):
        def row(q, **options):
            return " ".join(lines(build([q], wag(**options)))[0].split()[5:])
        rtty = dict(contest="CQ-WW-RTTY", sent_text="14", preset_parts=("text",))
        self.assertEqual(row(qso("K1ABC", srx_string="05 MA"), **rtty), "DA6IT 599 14 K1ABC 599 05 MA 0")
        self.assertEqual(row(qso("DL1ABC", stx="3", srx="12", srx_string="012 B10"), contest="DARC-10"),
                         "DA6IT 599 003 L17 DL1ABC 599 012 B10 0")
        self.assertEqual(row(qso("DL1ABC", srx="0", srx_string="b 10")), "DA6IT 599 L17 DL1ABC 599 B10 0")
        iota = dict(contest="RSGB-IOTA", preset_parts=("serial", "text"))
        self.assertEqual(row(qso("G4ABC", stx_string="001 EU115", srx="7", srx_string="EU005"), **iota),
                         "DA6IT 599 001 EU115 G4ABC 599 007 EU005 0")

    def test_logged_exchange_is_never_lost_silently(self):
        result = build([qso("G4ABC", stx="1", stx_string="EU115", srx="7")], wag(contest="RSGB-IOTA", preset_parts=("serial",)))
        self.assertTrue(any("nicht in der Datei" in t for t in levels(result, "warning")))
        result = build([qso("K1ABC", mode="FT4", gridsquare="EM10", srx_string="FN42ab", my_gridsquare="JO31EJ")], wag(contest="FT4"))
        self.assertIn("599 FN42", lines(result)[0])
        self.assertTrue(any("Locatoren" in t for t in levels(result, "warning")))
        manual = build([qso("UR7NY", stx="4", srx="5")], wag(exchange="serial"))
        self.assertTrue(any("Regeln dieses Contests" in t for t in levels(manual, "warning")))

    def test_zone_contests(self):
        default = dict(contest="CQ-WW-CW", preset_parts=("serial",))
        rows = [qso("K1ABC", stx="1", srx="5")]
        self.assertFalse(build(rows, wag(**default)).ok)  # a preset with serial numbers must not send 001
        result = build(rows, wag(sent_text="14", **default))
        self.assertIn("DA6IT         599 14     K1ABC         599 05     0", lines(result)[0])
        self.assertTrue(any("nicht in der Datei" in t for t in levels(result, "warning")))
        both = build([qso("K1ABC", stx="14", stx_string="14", srx="5", srx_string="05")], wag(**default))
        self.assertEqual((both.ok, levels(both, "warning")), (True, []))
        self.assertTrue(any("1 bis 40" in t for t in levels(build(rows, wag(sent_text="L17", **default)), "warning")))

    def test_sent_locator_of_the_log_wins(self):
        result = build([qso("K1ABC", mode="FT8", stx_string="JO41", my_gridsquare="JO31EJ", gridsquare="FN42AB12")], wag(contest="WW-DIGI"))
        self.assertIn("DA6IT         JO41   K1ABC         FN42 ", lines(result)[0])
        self.assertTrue(any("Locatoren" in t for t in levels(result, "warning")))

    def test_dok_with_blanks_and_missing_half(self):
        rows = [qso("DL1ABC", stx="1", stx_string="L 17", srx_string="012 B 10"), qso("DK1ABC", "174600", stx="2", srx="3")]
        result = build(rows, wag(contest="DARC-10"))
        self.assertIn("599 001 L17 DL1ABC        599 012 B10", lines(result)[0])
        self.assertEqual([t for t in levels(result, "warning")], ["1 QSO(s) deutscher Stationen, bei denen Nummer oder DOK fehlt: DK1ABC"])

    def test_frequency_must_fit_the_band(self):
        for freq in ("14025.6", "7.010", "0.014"):
            result = build([qso("K1ABC", srx="1", freq=freq)], wag())
            self.assertIn("QSO: 14000 ", result.text)
            self.assertTrue(any("außerhalb des geloggten Bandes" in t for t in levels(result, "warning")), freq)

    def test_old_and_later_qsos(self):
        broken = qso("A1A", "", qso_date="2019-10-19")
        self.assertTrue(build([broken, qso("K1ABC", srx="1")], wag()).ok)
        later = build([qso("K1ABC", srx="1"), qso("K1ABC", srx="1", qso_date="2027-10-16")], wag())
        self.assertTrue(any("davon 1 danach" in t for t in levels(later, "warning")))

    def test_operators_and_transmitters(self):
        rows = [qso("A1A", srx="1", station_call="DK0GN", operator_call="DG1XYZ")]
        text = " ".join(levels(build(rows, wag(callsign="DK0GN", operators="DA6IT", transmitter="UNLIMITED")), "warning"))
        self.assertIn("DG1XYZ", text)
        self.assertIn("nur ein Sender", text)

    def test_foreign_letters_in_a_call(self):
        self.assertFalse(build([qso("\u041aA1ABC", srx="1")], wag()).ok)

    def test_order_within_a_minute(self):
        same = lines(build([qso(c, "1745", srx="1") for c in ("A1A", "B1B", "C1C")], wag()))
        self.assertEqual([r.split()[8] for r in same], ["A1A", "B1B", "C1C"])
        rows = lines(build([qso("B1B", "174530", srx="2"), qso("A1A", "174510", srx="1")], wag()))
        self.assertEqual([r.split()[8] for r in rows], ["A1A", "B1B"])

    def test_modes_and_frequencies(self):
        self.assertEqual([cabrillo.mode_code(m) for m in ("PCW", "asci", "FREEDV", "FT8", "")], ["CW", "RY", "PH", "DG", ""])
        self.assertFalse(build([qso("UR7NY", srx="1", mode="")], wag()).ok)
        for freq in ("0", "abc"):
            result = build([qso("UR7NY", srx="1", freq=freq)], wag())
            self.assertTrue(any("Bandanfang" in t for t in levels(result, "info")), freq)
        self.assertEqual(cabrillo.frequency({"freq": "144.3"}), "144")

    def test_categories_that_contradict_the_log(self):
        rows = [qso("A1A", srx="1", tx_pwr="500"), qso("B1B", "174600", srx="2", mode="SSB", band="40m", freq="7.1",
                                                      operator_call="DL1ABC")]
        text = " ".join(levels(build(rows, wag(mode="CW", band="20M")), "warning"))
        for part in ("SSB", "40M", "500 W", "DL1ABC"):
            self.assertIn(part, text)
        self.assertEqual(levels(build(rows, wag(mode="MIXED", power="HIGH", operator="MULTI-OP", operators="DA6IT DL1ABC")), "warning"), [])

    def test_characters_outside_ascii(self):
        self.assertTrue(any("ASCII" in t for t in levels(build([qso("A1A", srx="1")], wag(name="Юрий")), "warning")))
        self.assertEqual(levels(build([qso("A1A", srx="1")], wag(name="Jürgen Groß")), "warning"), [])

    def test_optional_dok_of_foreign_stations(self):
        self.assertTrue(cabrillo.dok_received_is_optional("DARC-10", "G4ABC"))
        self.assertFalse(cabrillo.dok_received_is_optional("DARC-10", "DL1ABC"))
        self.assertFalse(cabrillo.dok_received_is_optional("DARC-WAG", "G4ABC"))

    def test_default_reports(self):
        self.assertEqual([default_report(m) for m in ("SSB", "CW", "RTTY", "FT8")], ["59", "599", "599", ""])


class CabrilloSettingsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.db = MetadataDB(self.folder / "m.db")
        self.addCleanup(self.db.close)
        self.preset = {"name": "WAG", "contest_id": "DARC-WAG", "use_text": True, "sent_exchange": "l17", "local_qso_ids": ["x"]}
        self.profile = {"station_call": "DA6IT", "operator_call": "DA6IT", "my_gridsquare": "JO31EJ"}

    def test_dok_comes_from_log_or_preset_and_is_remembered(self):
        qsos = [qso("UR7NY", tx_pwr="100")]
        options = feature.initial_options(self.preset, qsos, {}, self.profile)
        self.assertEqual((options.dok, options.contest, options.power, options.mode, options.assisted), ("L17", "WAG", "LOW", "CW", ""))
        options.assisted, options.score, options.name = "ASSISTED", "500", "Daniel"
        feature.remember(self.db, options, options.start)
        saved = feature.load_settings(self.db)
        again = feature.initial_options(self.preset, qsos, saved, self.profile)
        self.assertEqual((again.assisted, again.score, again.name), ("ASSISTED", "500", "Daniel"))
        later = feature.initial_options(self.preset, [qso("UR7NY", qso_date="2027-10-16")], saved, self.profile)
        self.assertEqual((later.assisted, later.score), ("ASSISTED", ""))  # a new year starts without the old score
        other = feature.initial_options({"contest_id": "DARC-WAEDC-CW", "use_serial": True}, qsos, saved, self.profile)
        self.assertEqual((other.dok, other.assisted), ("L17", ""))

    def test_new_log_decides_its_categories(self):
        saved = {"contests": {"WAG": {"start": "2025-10-18 17:45", "mode": "CW", "power": "LOW", "band": "20M", "operator": "SINGLE-OP",
                                      "exchange": "serial", "assisted": "ASSISTED"}}}
        rows = [qso("A1A", tx_pwr="500"), qso("B1B", "174600", mode="SSB", operator_call="DL1ABC"),
                qso("C1C", "174700", mode="FT8", station_call="DK0GN", operator_call="DG1ABC", tx_pwr="900")]
        options = feature.initial_options(self.preset, rows, saved, self.profile)
        self.assertEqual((options.mode, options.power, options.band, options.operator, options.exchange, options.assisted),
                         ("MIXED", "HIGH", "ALL", "MULTI-OP", "auto", "ASSISTED"))
        self.assertEqual(options.operators, "DA6IT DL1ABC")  # the club station's QSO does not count

    def test_history_preset_does_not_invent_a_locator_exchange(self):
        preset = {"contest_id": "CQ-WW-CW", "use_grid": True, "session_source": "qso_history"}
        options = feature.initial_options(preset, [qso("K1ABC", contest_id="CQ-WW-CW", srx="5", gridsquare="FN31PR")], {}, self.profile)
        self.assertEqual((options.preset_parts, options.rebuilt), (("serial",), True))
        self.assertIn("599 05 ", lines(build([qso("K1ABC", srx="5", gridsquare="FN31PR")], options))[0])

    def test_settings_belong_to_the_exported_event(self):
        rows = [qso("A1A", qso_date="2025-10-18"), qso("B1B")]
        options = feature.initial_options(self.preset, rows, {}, self.profile)
        options.start, options.end, options.score = "2025-10-18 00:00", "2025-10-19 23:59", "99999"
        feature.remember(self.db, options, cabrillo.last_event(rows, options.start, options.end)[0])
        self.assertEqual(feature.initial_options(self.preset, rows, feature.load_settings(self.db), self.profile).score, "")

    def test_preset_of_an_earlier_year(self):
        rows = [qso("A1A", qso_date="2025-10-18"), qso("B1B")]
        preset = {**self.preset, "time_start": "2025-10-18 15:00:00", "time_end": "2025-10-19 14:59:00"}
        self.assertEqual(feature.initial_options(preset, rows, {}, self.profile).start, "2025-10-18 17:45")

    def test_damaged_settings_are_ignored(self):
        for value in ("[]", "x", '{"personal": 3, "contests": {"WAG": 4}}',
                      '{"contests": {"WAG": {"start": "2026-10-17 17:45", "exchange": null, "mode": "X"}}}'):
            self.db.set_setting(feature.SETTING, value)
            options = feature.initial_options(self.preset, [qso("UR7NY")], feature.load_settings(self.db), self.profile)
            self.assertEqual((options.exchange, options.mode), ("auto", "CW"))

    def test_report_follows_mode_changes_only(self):
        class Var:
            def __init__(self, value): self.value = value
            def get(self): return self.value
            def set(self, value): self.value = value
        from feature_contest import ContestFeatureMixin
        page = SimpleNamespace(contest_mode_var=Var("CW"), contest_rst_sent_var=Var("599"), contest_rst_rcvd_var=Var(""),
                               _contest_report_mode="CW")
        def mode(name):
            page.contest_mode_var.set(name)
            ContestFeatureMixin._contest_mode_changed(page)
            return page.contest_rst_sent_var.get(), page.contest_rst_rcvd_var.get()
        self.assertEqual(mode("CW"), ("599", ""))      # CAT polling while the user retypes the report
        self.assertEqual(mode("SSB"), ("59", ""))
        page.contest_rst_rcvd_var.set("57")
        self.assertEqual(mode("CW"), ("599", "57"))
        self.assertEqual(mode("FT8"), ("", "57"))

    def test_selection_uses_links_and_contest_id(self):
        rows = [qso("A1A"), qso("B1B", contest_id="CQ-WW-CW"), {**qso("C1C", contest_id=""), "local_id": "x"}, qso("D1D", contest_id="wag")]
        self.assertEqual([q["call"] for q in feature.contest_qsos(self.preset, rows)], ["A1A", "C1C", "D1D"])
        self.assertEqual(feature.contest_qsos({"contest_id": ""}, rows), [])

    def test_dialog_blocks_until_complete_and_writes_the_file(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        for language in ("de", "en"):
            root.language, root.db, root.status_var = language, self.db, tk.StringVar(root)
            root._profile_values = lambda: self.profile
            self.db.set_setting(feature.SETTING, "{}")
            dialog = feature.CabrilloDialog(root, self.preset, [qso("UR7NY", srx="82")])
            root.update()
            self.assertTrue(dialog.save_button.instate(["disabled"]))
            dialog.vars["power"].set(cabrillo.POWERS[1][1 if language == "de" else 2])
            dialog.vars["assisted"].set(cabrillo.ASSISTED[0][1 if language == "de" else 2])
            dialog.refresh()
            self.assertTrue(dialog.save_button.instate(["!disabled"]), dialog.result.findings)
            target = self.folder / f"{language}.log"
            with mock.patch.object(feature.filedialog, "asksaveasfilename", return_value=str(target)) as ask, \
                    mock.patch.object(feature.messagebox, "showinfo"):
                dialog.save()
            self.assertEqual(ask.call_args.kwargs["initialfile"], "DA6IT.log")
            data = target.read_bytes()
            self.assertIn(b"SPECIFIC: L17\r\n", data)
            self.assertTrue(data.endswith(b"END-OF-LOG:\r\n"))
            self.assertNotIn(b"\r\r", data)

    def test_export_without_preset_or_qsos_only_explains(self):
        app = SimpleNamespace(language="de", _contest_session=lambda: {}, store=SimpleNamespace(scan=lambda: []), _selected_contest_preset=lambda: None)
        with mock.patch.object(feature.messagebox, "showinfo") as info, mock.patch.object(feature, "CabrilloDialog") as dialog:
            feature.CabrilloFeatureMixin.export_cabrillo(app)
            app._selected_contest_preset = lambda: self.preset
            feature.CabrilloFeatureMixin.export_cabrillo(app)
        self.assertEqual(info.call_count, 2)
        dialog.assert_not_called()


if __name__ == "__main__":
    unittest.main()
