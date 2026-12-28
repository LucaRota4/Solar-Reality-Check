"""Pose des panneaux : position qui en loge le plus, obstacles évités, petits formats sur un pan étroit."""
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import geo

LON, LAT = 7.44, 46.95
K = math.cos(math.radians(LAT)) * geo.M_PER_DEG_LAT


def face(xy, tilt=0):
    return {"ring": [[LON + x / K, LAT + y / geo.M_PER_DEG_LAT] for x, y in xy], "tilt": tilt, "azimuth": 0}


def count(f, w=1.13, l=1.72, margin=0.3, **kw):  # noqa: E741
    return len(geo.panel_layout(f, w, l, margin, **kw)[0])


class Layout(unittest.TestCase):
    def test_rectangle(self):
        # 6 x 4 m, marge 0,3 : 5,4 x 3,4 m utiles ; 4 portraits de 1,13 m + 3 jeux = 4,58, sur 1 rangée (1,72 x 2 > 3,4),
        # ou 3 paysages de 1,72 m (5,20) sur 2 rangées de 1,13 m : 6
        self.assertEqual(count(face([(0, 0), (6, 0), (6, 4), (0, 4)])), 6)

    def test_grid_slides_on_irregular_faces(self):
        # Pan en L : une grille centrée tombe à cheval sur le décrochement
        f = face([(0, 0), (7, 0), (7, 2.0), (2.6, 2.0), (2.6, 7), (0, 7)])
        pans, shift = geo.panel_layout(f, 1.13, 1.72, 0.3)
        self.assertGreaterEqual(len(pans), 5)
        self.assertEqual(shift, (0.0, 0.0))
        for r in pans:
            self.assertTrue(all(geo.contains(f["ring"], *p) for p in r))

    def test_panels_avoid_obstacles(self):
        f = face([(0, 0), (8, 0), (8, 5), (0, 5)])
        lon, lat = [sum(p[i] for p in f["ring"]) / 4 for i in (0, 1)]
        ob = {"lon": lon, "lat": lat, "w": 0.78, "l": 1.4}
        pans = geo.panel_layout(f, 1.13, 1.72, 0.3, obstacles=[ob])[0]
        self.assertLess(len(pans), count(f))
        self.assertGreater(len(pans), 0)
        for r in pans:
            self.assertFalse(geo.contains(r, lon, lat))

    def test_small_panel_fits_where_standard_does_not(self):
        f = face([(0, 0), (3, 0), (3, 1.5), (0, 1.5)])  # 0,9 m utiles
        self.assertEqual(count(f), 0)
        self.assertEqual(count(f, 0.875, 1.3), 1)


if __name__ == "__main__":
    unittest.main()
