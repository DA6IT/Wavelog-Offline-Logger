"""Every fixed German label of the interface needs an English translation."""
from __future__ import annotations

import ast
import re
import unittest
from pathlib import Path

from ui_preferences import translate_text

ROOT = Path(__file__).resolve().parent
GERMAN = re.compile(
    r"[äöüßÄÖÜ]|\b(der|die|das|und|oder|nicht|noch|kein|keine|ist|wird|werden|mit|für|von|zum|zur|auf|aus|alle|"
    r"importieren|exportieren|speichern|starten|stoppen|suchen|laden|senden|anzeigen)\b")
# Own dictionary (online_text / album texts) or German and English side by side.
OWN_TRANSLATION = {"feature_online_services.py", "feature_qsl_album.py", "feature_cabrillo.py"}


def german_labels():
    for path in sorted(ROOT.glob("feature_*.py")):
        if path.name in OWN_TRANSLATION:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            for keyword in node.keywords:
                value = keyword.value
                if keyword.arg == "text" and isinstance(value, ast.Constant) and isinstance(value.value, str) \
                        and GERMAN.search(value.value):
                    yield path.name, value.lineno, value.value


class EnglishInterfaceTests(unittest.TestCase):
    def test_fixed_labels_are_translated(self):
        missing = [f"{name}:{line} {text!r}" for name, line, text in german_labels()
                   if GERMAN.search(translate_text(text, "en"))]
        self.assertEqual(missing, [])

    def test_labels_with_values(self):
        for german, english in (
            ("54 QSOs · 2 WAVELOG · 52 LOCAL ONLY · noch nicht synchronisiert",
             "54 QSOs · 2 WAVELOG · 52 LOCAL ONLY · not synchronized yet"),
            ("3 QSOs löschen", "3 QSOs: delete"),
            ("Rotor: nicht verbunden\nZiel: 209°", "Rotator: not connected\nTarget: 209°"),
            ("Rotor: 12.0°\nZiel: 209°", "Rotor: 12.0°\nTarget: 209°"),
        ):
            self.assertEqual(translate_text(german, "en"), english)
            self.assertEqual(translate_text(german, "de"), german)
            self.assertEqual(translate_text(english, "en"), english)  # the UI translates repeatedly


if __name__ == "__main__":
    unittest.main()
