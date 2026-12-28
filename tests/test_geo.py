"""Dessin du toit : longueurs, plans, découpe en triangles et maquette, sur un toit en croix."""
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import geo
import roof3d

LON, LAT = 7.44, 46.95
K = math.cos(math.radians(LAT)) * geo.M_PER_DEG_LAT


def at(x, y):
    return [LON + x / K, LAT + y / geo.M_PER_DEG_LAT]


# Toit en croix : ailes de 6 m de large, 8 m du centre au pignon, gouttière à 5 m, faîte à 8 m (pente de 45°)
XY = {0: (0, 0, 8), 1: (8, 0, 8), 2: (0, 8, 8), 3: (-8, 0, 8), 4: (0, -8, 8),
      5: (3, 3, 5), 6: (-3, 3, 5), 7: (-3, -3, 5), 8: (3, -3, 5),
      9: (8, 3, 5), 10: (8, -3, 5), 11: (3, 8, 5), 12: (-3, 8, 5), 13: (-8, 3, 5), 14: (-8, -3, 5), 15: (-3, -8, 5), 16: (3, -8, 5)}
FACES = {"E-nord": ([0, 1, 9, 5], 180), "E-sud": ([0, 8, 10, 1], 0), "N-est": ([0, 5, 11, 2], -90), "N-ouest": ([0, 2, 12, 6], 90),
         "O-nord": ([0, 6, 13, 3], 180), "O-sud": ([0, 3, 14, 7], 0), "S-ouest": ([0, 7, 15, 4], 90), "S-est": ([0, 4, 16, 8], -90)}


class CrossRoof(unittest.TestCase):
    def test_heights_give_tilt_and_orientation(self):
        for name, (ids, azimuth) in FACES.items():
            ring, z = [at(*XY[i][:2]) for i in ids], [XY[i][2] for i in ids]
            tilt, az = geo.plane_tilt_azimuth(ring, z)
            self.assertAlmostEqual(tilt, 45, places=1, msg=name)
            self.assertAlmostEqual(math.cos(math.radians(az - azimuth)), 1, places=5, msg=name)
            self.assertLess(geo.plane_error(ring, z), 0.01)

    def test_real_side_lengths(self):
        ids = FACES["E-sud"][0]
        got = geo.side_lengths([at(*XY[i][:2]) for i in ids], [XY[i][2] for i in ids])
        for x, ref in zip(got, [math.sqrt(27), 5, math.sqrt(18), 8]):  # noue, gouttière, pignon, faîte
            self.assertAlmostEqual(x, ref, places=2)

    def test_wrong_corner_is_reported(self):
        ring = [at(*XY[i][:2]) for i in FACES["E-sud"][0]]
        self.assertGreater(geo.plane_error(ring, [8, 5, 5, 6]), 0.1)

    def test_simplify(self):
        square = [at(0, 0), at(5, 0.02), at(10, 0), at(10, 6), at(0, 6), at(0, 0)]
        self.assertEqual(len(geo.simplify(square)), 4)
        self.assertEqual(len(geo.simplify([at(0, 0), at(5, 0), at(5, 5)])), 3)

    def test_triangles_cover_concave_shapes(self):
        shape = [(0, 0), (6, 0), (6, 2), (2, 2), (2, 6), (0, 6)]
        for pts in (shape, shape[::-1]):
            area = sum(abs((pts[b][0] - pts[a][0]) * (pts[c][1] - pts[a][1]) - (pts[c][0] - pts[a][0]) * (pts[b][1] - pts[a][1])) / 2
                       for a, b, c in geo.triangles(pts))
            self.assertAlmostEqual(area, 20)

    def test_model(self):
        points = {i: [*at(x, y), z] for i, (x, y, z) in XY.items()}
        faces = [{"name": n, "pids": ids, "tilt": 45, "azimuth": az} for n, (ids, az) in FACES.items()]
        fig = roof3d.model(faces, points)
        walls = [d for d in fig.data if d.type == "mesh3d" and d.color == roof3d.WALL]
        self.assertEqual(len(walls), 16)  # 8 gouttières + 8 demi-pignons, aucune paroi sous les faîtes ni les noues


if __name__ == "__main__":
    unittest.main()
