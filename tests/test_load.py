"""Consommation, bilan et forme infra-horaire, sans réseau."""
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent.parent))
import load
import station
from balance import balance, shift_gains

HOURS = pd.date_range("2025-01-01", "2026-01-01", freq="h", tz="Europe/Zurich", inclusive="left")
CAL = load.Calendar(HOURS)
ALWAYS = [{"away": False, "leave": 8, "back": 17.5}] * 7
WORK = [{"away": i < 5, "leave": 8, "back": 17.5} for i in range(7)]


def device(shape, kwh, minutes, every, times, home):
    return dict(name=shape, shape=shape, kwh=kwh, minutes=minutes, every=every, times=times, home=home)


# Mêmes appareils que device_table() dans views/analysis.py
DEVICES = [device("heat_twice", 1.0, 150, 3, [20], False), device("heat_start", 0.8, 120, 3, [18.5], False),
           device("constant", 1.5, 100, 3, [20.5], False), device("constant", 0.1, 3, 1, [7, 16], True),
           device("pulsed", 0.8, 40, 1, [11.75, 18.5], True), device("pulsed", 1.0, 60, 4, [18], True)]


def household(**kw):
    return {"annual": 4500, "wake": 6.5, "sleep": 23, "presence": ALWAYS, "devices": DEVICES,
            "boiler": {"on": False, "kwh": 8, "kw": 3, "start": 23, "included": True},
            "heat_pump": {"on": False, "kwh": 5500, "included": True},
            "ev": {"on": False, "km": 230, "kwh100": 20, "kw": 11, "start": 18, "days": [0, 2, 4], "included": False}, **kw}


class LoadTest(unittest.TestCase):
    def test_kettle_is_a_real_peak(self):
        c = load.cycle("constant", 0.1, 3)
        self.assertEqual(len(c), 3)
        self.assertAlmostEqual(c.max(), 2.0)  # 0,1 kWh en 3 min = 2 kW, pas 0,1 kW lissé sur l'heure
        for shape in load.SHAPES:
            self.assertAlmostEqual(load.cycle(shape, 1.5, 137).sum() / 60, 1.5)

    def test_total_matches_the_bill(self):
        for presence in (ALWAYS, WORK):
            parts, missing = load.simulate(CAL, household(presence=presence), None)
            self.assertAlmostEqual(sum(parts.values()).sum() / 60, 4500, places=3)
            self.assertEqual(missing, 0)

    def test_big_loads(self):
        h = household(annual=13000)
        h["boiler"]["on"] = h["heat_pump"]["on"] = h["ev"]["on"] = True
        temp = 10 - 12 * np.cos(2 * np.pi * HOURS.dayofyear.to_numpy() / 365)
        parts, _ = load.simulate(CAL, h, temp)
        self.assertAlmostEqual(parts["heat_pump"].sum() / 60, 5500, places=3)
        self.assertAlmostEqual(parts["boiler"].sum() / 60, 8 * 365, delta=8)  # le cycle du 31.12 est coupé à minuit
        ev = parts["ev"].sum() / 60
        self.assertAlmostEqual(ev, 230 * 0.2 * 365 / 7, delta=20)
        self.assertAlmostEqual(sum(parts.values()).sum() / 60, 13000 + ev, places=3)  # la voiture vient en plus

    def test_too_many_appliances(self):
        _, missing = load.simulate(CAL, household(annual=500), None)
        self.assertGreater(missing, 0)

    def test_nobody_cooks_in_an_empty_house(self):
        lunch = device("constant", 1, 30, 1, [12], True)
        self.assertAlmostEqual(load.appliance(CAL, WORK, lunch).sum() / 60, 104)  # 52 week-ends en 2025
        self.assertAlmostEqual(load.appliance(CAL, WORK, {**lunch, "home": False}).sum() / 60, 365)

    def test_default_household_looks_like_elcom_h4(self):
        use = sum(load.simulate(CAL, household(), None)[0].values())
        month, h = np.repeat(HOURS.month.to_numpy(), 60), CAL.minute_hour
        winter = (month <= 3) | (month >= 10)
        slots = [(h >= 6) & (h < 12), (h >= 12) & (h < 18), (h >= 18) & (h < 22), (h >= 22) | (h < 6)]
        got = [use[s & b].sum() / 60 for s in (winter, ~winter) for b in slots]
        for x, ref in zip(got, [690, 630, 600, 500, 600, 540, 500, 440]):  # ElCom, tarifs 2027, § 8.2.1
            self.assertLess(abs(x / ref - 1), 0.20, f"{x:.0f} / {ref}")

    def test_balance(self):
        r = balance(np.array([2.0, 0.0]), np.array([1.0, 1.0]))
        self.assertAlmostEqual(r["own_share"], 0.5)
        self.assertAlmostEqual(r["bought"], 1 / 60)

    def test_noon_boiler_uses_more_sun(self):
        h = household(annual=7500)
        h["boiler"]["on"] = True
        parts, _ = load.simulate(CAL, h, None)
        sun = np.where((CAL.minute_hour >= 9) & (CAL.minute_hour < 17), 5.0, 0.0)
        self.assertAlmostEqual(shift_gains(CAL, h, parts, sun)["boiler"], 8 * 365, delta=600)

    def test_refine_keeps_hourly_totals(self):
        rng = np.random.default_rng(0)
        hourly = rng.random(100) * 5
        sun = rng.random(600) * 900
        sun[:60] = 0
        sun[70] = np.nan
        p = station.refine(hourly, sun)
        np.testing.assert_allclose(p.reshape(-1, 6).mean(axis=1), hourly)
        self.assertLessEqual(p.max(), hourly.max() * 1.2 + 1e-9)
        self.assertGreaterEqual(p.min(), 0)


if __name__ == "__main__":
    unittest.main()
