"""Tests du moteur de production, sans réseau.  Lancer : python -m unittest discover tests"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent.parent))
import http_cache
import pv

ROOF = [{"tilt": 30, "azimuth": 0, "kwp": 2}, {"tilt": 20, "azimuth": 90, "kwp": 3}]


class Response:
    def __init__(self, data=None, status=200):
        self.data, self.status_code, self.ok, self.text = data, status, status < 400, "<html>"

    def json(self):
        if self.data is None:
            raise ValueError
        return self.data


def fake_api(pvgis_up, log):
    """PVGIS : 1000 W à 12:10 UTC chaque jour. Open-Meteo : 1000 W/m² à 25 °C de cellule sur l'heure 12-13 UTC."""
    def get(url, params, timeout, headers=None):
        log.append(url)
        if "jrc" in url:
            if not pvgis_up:
                return Response()
            if "PVcalc" in url:
                return Response({"inputs": {"mounting_system": {"fixed": {"slope": {"value": 37}, "azimuth": {"value": 1}}}},
                                 "outputs": {"totals": {"fixed": {"E_y": 1200}},
                                             "monthly": {"fixed": [{"month": m, "E_m": 100} for m in range(1, 13)]}}})
            hours = pd.date_range(f"{params['startyear']}-01-01 00:10", f"{params['endyear']}-12-31 23:10", freq="h")
            return Response({"outputs": {"hourly": [{"time": h.strftime("%Y%m%d:%H%M"), "P": 1000.0 * (h.hour == 12)}
                                                    for h in hours]}})
        hours = pd.date_range(params["start_date"], params["end_date"] + " 23:00", freq="h")
        return Response({"hourly": {"time": [h.strftime("%Y-%m-%dT%H:%M") for h in hours],
                                    "global_tilted_irradiance": [1000.0 * (h.hour == 13) for h in hours],
                                    "temperature_2m": [25 - 1000 * pv.NOCT_FACTOR] * len(hours)}})
    return get


class PvTest(unittest.TestCase):
    def run_with(self, pvgis_up, f):
        log = []
        http_cache._down.clear()
        pv._pvgis_hourly.cache_clear()
        pv._open_meteo_hourly.cache_clear()
        with tempfile.TemporaryDirectory() as d, patch.object(http_cache, "CACHE_DIR", Path(d)), \
                patch.object(pv, "YEARS", (2022, 2025)), patch("http_cache.requests.get", fake_api(pvgis_up, log)):
            return f(), log

    def check_hours(self, s):
        self.assertEqual(len(s), (365 * 4 + 1) * 24)  # 2024 bissextile, changements d'heure compensés
        self.assertFalse(s.index.has_duplicates)
        for y in range(2022, 2026):
            self.assertEqual(s[f"{y}-01-15"].idxmax().hour, 13)  # 12 h UTC = 13 h en hiver, 14 h en été
            self.assertEqual(s[f"{y}-07-15"].idxmax().hour, 14)
            self.assertAlmostEqual(s[str(y)].sum(), 5 * 0.9 * (366 if y == 2024 else 365), places=3)

    def test_pvgis_first(self):
        (s, sources), _ = self.run_with(True, lambda: pv.hourly(47, 8, ROOF, 10))
        self.check_hours(s)
        self.assertEqual(sources, {2022: "PVGIS", 2023: "PVGIS", 2024: "Open-Meteo", 2025: "Open-Meteo"})

    def test_fallback_when_pvgis_is_down(self):
        (s, sources), log = self.run_with(False, lambda: pv.hourly(47, 8, ROOF, 10))
        self.check_hours(s)
        self.assertEqual(set(sources.values()), {"Open-Meteo"})
        self.assertEqual(sum("jrc" in u for u in log), 1)  # une seule tentative, pas une par pan

    def test_average(self):
        avg, _ = self.run_with(True, lambda: pv.average(47, 8, ROOF, 10))
        self.assertEqual((avg["source"], avg["best"]["yield"]), ("PVGIS", 1200))
        self.assertAlmostEqual(sum(avg["per_face"]).sum(), 6000)
        avg, _ = self.run_with(False, lambda: pv.average(47, 8, ROOF, 10))
        self.assertEqual((avg["source"], avg["best"]["tilt"]), ("Open-Meteo", 35))
        self.assertAlmostEqual(sum(avg["per_face"]).sum(), 5 * 0.9 * 365.25, places=3)


if __name__ == "__main__":
    unittest.main()
