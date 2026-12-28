"""Page Consommation : toutes les langues, avec et sans gros consommateurs, avec et sans station météo."""
import unittest

from streamlit.testing.v1 import AppTest


def page(up=True):
    import runpy
    from unittest.mock import patch

    import numpy as np
    import pandas as pd

    import pv
    import station
    from http_cache import ApiError

    hours = pd.date_range("2024-01-01", "2026-01-01", freq="h", tz="Europe/Zurich", inclusive="left")
    made = pd.Series(np.clip(np.sin((hours.hour - 6) / 12 * np.pi), 0, None) * 5, index=hours)
    near = pd.DataFrame({"name": ["A"], "alt": [500.0], "km": [3.0]}, index=["AAA"])

    def sun(abbr, year):
        if not up:
            raise ApiError("x", "y")
        return np.repeat(made[made.index.year == year].to_numpy() * 150, 6)

    with patch.object(pv, "hourly", lambda *a: (made, {2024: "Open-Meteo", 2025: "Open-Meteo"})), \
            patch.object(pv, "temperature", lambda la, lo, y: pd.Series(5.0, index=hours[hours.year == y])), \
            patch.object(station, "nearest", lambda *a: near), patch.object(station, "sun", sun):
        runpy.run_path("views/analysis.py")


class HomePageTest(unittest.TestCase):
    def test_page(self):
        system = {"lat": 47, "lon": 8, "loss": 14, "kwp": 5, "annual": 5000, "arrays": [{"tilt": 30, "azimuth": 0, "kwp": 5}]}
        for lang in ("fr", "de", "it", "en"):
            for year, dwelling, up in ((2025, "h7", True), (2024, "h1", False)):
                at = AppTest.from_function(page, default_timeout=30, kwargs={"up": up})
                at.session_state["system"], at.session_state["lang"], at.session_state["hm_year"] = system, lang, year
                at.run()
                self.assertFalse(at.exception, f"{lang} {at.exception}")
                at.selectbox(key="hm_dwelling").set_value(dwelling).run()
                at.toggle(key="hm_ev").set_value(True).run()
                self.assertFalse(at.exception, f"{lang} {at.exception}")
                self.assertEqual(at.number_input(key="hm_annual").value, {"h7": 13000, "h1": 1600}[dwelling])
                self.assertEqual(at.toggle(key="hm_hp").value, dwelling == "h7")


if __name__ == "__main__":
    unittest.main()
