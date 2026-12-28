"""Page Comprendre : quatre langues, changements faits dans le navigateur, meilleure heure, prix par défaut."""
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd
from streamlit.testing.v1 import AppTest

import load
import planner
import prices
from balance import balance, best_plan

HOURS = pd.date_range("2025-01-01", "2026-01-01", freq="h", tz="Europe/Zurich", inclusive="left")
MADE = pd.Series(np.clip(np.sin((HOURS.hour - 6) / 12 * np.pi), 0, None) * 5, index=HOURS)


def page():
    import runpy
    from unittest.mock import patch

    import prices
    import pv
    import station
    from http_cache import ApiError
    from tests.test_understand import MADE

    def down(*a, **k):
        raise ApiError("x", "y")

    with patch.object(pv, "hourly", lambda *a: (MADE, {2025: "Open-Meteo"})), patch.object(station, "nearest", down), \
            patch.object(prices, "commune", down), patch("streamlit.page_link"):  # pas de navigation dans le test
        runpy.run_path("views/understand.py")


def device(**kw):
    return {"shape": "constant", "kwh": 1.0, "minutes": 60, "every": 1, "times": [20], "home": False, **kw}


def household(*devices, away=True):
    return {"annual": 4500, "wake": 6.5, "sleep": 23, "presence": [{"away": away and i < 5, "leave": 8, "back": 17.5} for i in range(7)],
            "devices": list(devices), "boiler": {"on": False}, "heat_pump": {"on": False}, "ev": {"on": False}}


class Understand(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cal = load.Calendar(HOURS)
        cls.pv = np.repeat(MADE.to_numpy(), 60)

    def test_page_in_every_language(self):
        for lang in ("fr", "de", "it", "en"):
            at = AppTest.from_function(page, default_timeout=30)
            at.session_state["lang"], at.session_state["hm_year"] = lang, 2025
            at.run()
            self.assertFalse(at.exception, f"{lang} {at.exception}")
            before = at.session_state["devices_base"].times.tolist()
            next(b for b in at.button).click().run()  # « Déplacer tout ça »
            self.assertFalse(at.exception, f"{lang} {at.exception}")
            self.assertNotEqual(at.session_state["devices_base"].times.tolist(), before)
            self.assertEqual(at.number_input(key="hm_buy").value, prices.BUY_DEFAULT)
            next(b for b in at.button if b.icon == ":material/undo:").click().run()
            self.assertEqual(at.session_state["devices_base"].times.tolist(), before)

    def test_frequency(self):
        """3 fois par semaine, 1 fois par mois, 3 fois par an."""
        for every, times in ((7 / 3, 156), (365 / 12, 12), (365 / 3, 3), (3, 122), (1, 365)):
            self.assertAlmostEqual(len(load.run_days(self.cal, device(every=every, phase=0))), times, delta=1)
        summer = load.run_days(self.cal, device(season="summer"))
        self.assertEqual({int(m) for m in self.cal.month[summer]}, {5, 6, 7, 8, 9})

    def test_best_plan_adds_up(self):
        home = household(device(kwh=2.0, minutes=90), device(kwh=1.0, minutes=60, every=3), device(home=True, times=[18]))
        parts, _ = load.simulate(self.cal, home, None)
        plan = best_plan(self.cal, home, parts, self.pv)
        self.assertEqual({x["key"] for x in plan}, {("device", 0), ("device", 1)})  # la cuisson ne se déplace pas
        for x in plan:
            self.assertTrue(8 <= x["to"] <= 16)
            home["devices"][x["key"][1]]["times"] = [x["to"]]
        after, _ = load.simulate(self.cal, home, None)
        gain = balance(self.pv, sum(after.values()))["own"] - balance(self.pv, sum(parts.values()))["own"]
        self.assertAlmostEqual(gain, sum(x["gain"] for x in plan), delta=1)

    def test_car_only_when_home(self):
        home = household()
        home["ev"] = {"on": True, "km": 200, "kwh100": 20, "kw": 11, "start": 22, "days": [0, 2], "included": False}
        parts, _ = load.simulate(self.cal, home, None)
        for x in best_plan(self.cal, home, parts, self.pv, least=-1e9):
            self.assertTrue(x["to"] < 8 or x["to"] >= 17.5)

    def test_month_sent_to_the_browser(self):
        """Mars : 31 jours de 144 valeurs, l'heure qui n'existe pas vaut 0, et le total du mois est le bon."""
        home = household()
        parts, _ = load.simulate(self.cal, home, None)
        a = planner.month_args(self.cal, home, parts, self.pv, 2025, 3)
        self.assertEqual((a["days"], len(a["pv"]), a["first_doy"], a["first_wd"]), (31, 31 * 144, 59, 5))
        self.assertEqual(a["base"][29 * 144 + 12], 0)
        self.assertAlmostEqual(sum(a["pv"]) / 6, MADE[MADE.index.month == 3].sum(), delta=1)

    def test_national_price(self):
        self.assertAlmostEqual(prices.national_sell({2: 100}, 8), 6.0)  # le minimum protège les petites installations
        self.assertAlmostEqual(prices.national_sell({2: 100}, 50), 3.9)
        self.assertAlmostEqual(prices.national_sell({1: 100, 3: 100}, 8), (10.27 + 8.54) / 2)

    def test_commune_price(self):
        with patch.object(prices, "get_json", lambda *a, **k: {"results": {"bindings": [{"total": {"value": "33.26"}}]}}):
            self.assertEqual(prices.commune_buy(351), 33.3)
        with patch.object(prices, "get_json", lambda *a, **k: {"results": {"bindings": [{}]}}), self.assertRaises(prices.ApiError):
            prices.commune_buy(1)


if __name__ == "__main__":
    unittest.main()
