"""Ombres : course du soleil, murs, arbres, terrain, et effet sur la production."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent.parent))
import pv
import shade

LAT, LON = 46.95, 7.44
POINT = ((0.0, 0.0, 5.0),)


def wall(y, top, half=50):
    """Bâtiment large de 2 x half m et profond de 5 m, dont la façade est à y m au nord (négatif : au sud)."""
    far = y - 5 if y < 0 else y + 5
    return ("bld", top, (((-half, y), (half, y), (half, far), (-half, far)),))


def lst(ob):
    return (ob[0], ob[1], [list(r) for r in ob[2]]) if ob[0] == "bld" else ob


class Sun(unittest.TestCase):
    def test_noon_heights(self):
        for day, ref in (("2025-06-21", 66.5), ("2025-12-21", 19.6), ("2025-03-20", 43.0)):
            t = pd.date_range(day, periods=1440, freq="min", tz="UTC")
            az, el = shade.sun(t, LAT, LON)
            i = el.argmax()
            self.assertAlmostEqual(el[i], ref, delta=0.4)
            self.assertAlmostEqual(az[i], 0, delta=0.6)  # plein sud
            self.assertAlmostEqual(t[i].hour + t[i].minute / 60, 11.55, delta=0.3)
            self.assertLess(az[i - 180], -30)  # à l'est le matin


class Shadows(unittest.TestCase):
    def test_wall_to_the_south(self):
        ob = [lst(wall(-10, 11))]  # 6 m plus haut que le point, à 10 m : cache le soleil sous 31°
        got = shade.passing(POINT, ob, [0, 0, 180], [30, 32, 10], [True] * 3)[:, 0]
        self.assertEqual(got.tolist(), [0, 1, 1])

    def test_tree(self):
        tree = ("tree", 0.0, -20.0, 0.0, 20.0, 10.0, False)  # couronne de 4 à 20 m, centre à 12 m
        az, el = [0, 0, 0, 40], [19.3, 60, 19.3, 19.3]  # vers le centre, au-dessus, sans feuilles, à côté
        got = shade.passing(POINT, [tree], az, el, [True, True, False, True])[:, 0]
        np.testing.assert_allclose(got, [shade.LEAF, 1, shade.BARE, 1])
        pine = (*tree[:-1], True)
        self.assertAlmostEqual(shade.passing(POINT, [pine], [0], [19.3], [False])[0, 0], shade.LEAF)

    def test_shadow_on_the_map(self):
        # Soleil au sud à 45° : l'ombre d'un sommet 6 m plus haut que le toit s'étend de 6 m vers le nord
        ring, = shade.footprint(lst(wall(-10, 11, 5)), 0, 45, 5)
        self.assertAlmostEqual(max(y for _, y in ring), -4)
        self.assertEqual(shade.footprint(lst(wall(-10, 4)), 0, 45, 5), [])  # plus bas que le toit
        tree, = shade.footprint(("tree", 0, 0, 0, 20, 10, False), 90, 45, 5)  # soleil à l'ouest : ombre à l'est
        self.assertGreater(max(x for x, _ in tree), 10)

    def test_north_side_costs_little_and_south_side_a_lot(self):
        def loss(ob):
            beam, sky = shade.profile(POINT, 30, 0, (ob,), LAT, LON)
            return 1 - beam[0].min(), 1 - sky[0]
        north, south = loss(wall(8, 15)), loss(wall(-8, 15))
        self.assertAlmostEqual(north[0], 0, places=3)
        self.assertGreater(south[0], 0.99)
        self.assertGreater(south[1], north[1])


class Production(unittest.TestCase):
    def test_hourly_production_is_reduced(self):
        index = pd.date_range("2025-01-01", "2026-01-01", freq="h", tz=pv.TZ, inclusive="left")
        _, el = shade.sun(index.tz_convert("UTC") + pd.Timedelta(minutes=30), LAT, LON)
        s = pd.Series(np.clip(np.sin(np.radians(el)), 0, None), index=index)
        sky = pd.DataFrame({"dni": np.where(el > 0, 600.0, 0), "dhi": np.where(el > 0, 100.0, 0)}, index=index)
        base = {"tilt": 30, "azimuth": 0, "kwp": 2}
        a = {**base, "shade": (POINT, (wall(-10, 15),))}
        with patch.object(pv, "_sky", lambda *_: sky):
            clear = pv._hourly_sum(lambda *_: s, LAT, LON, [base], 0, 2025, 2025)
            dark = pv._hourly_sum(lambda *_: s, LAT, LON, [a], 0, 2025, 2025)
        self.assertTrue((dark <= clear + 1e-9).all())
        month = dark.groupby(dark.index.month).sum() / clear.groupby(clear.index.month).sum()
        self.assertLess(month[12], 0.45)  # soleil bas : presque tout le direct est caché
        self.assertGreater(month[6], 0.85)


if __name__ == "__main__":
    unittest.main()
