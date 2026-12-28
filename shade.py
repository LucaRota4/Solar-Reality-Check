"""Ombre portée sur les panneaux par ce qui entoure la maison : arbres et bâtiments voisins.

Repère : mètres autour d'une origine, x vers l'est, y vers le nord, z au-dessus du sol de la maison.
Orientation : 0° = sud, 90° = ouest (comme partout dans l'application).

Hypothèses :
  - arbre : couronne en ellipsoïde, de 20 % de sa hauteur jusqu'au sommet ; le tronc est ignoré ;
  - la couronne laisse passer 15 % du soleil direct avec les feuilles et 55 % sans (novembre à avril). Ordres de
    grandeur tirés de Heisler (1986) : ensoleillement réduit d'environ 80 % en feuilles, 40 % sans feuilles ;
  - bâtiment : toit plat à la hauteur indiquée ;
  - perte proportionnelle à la surface à l'ombre. Avec des panneaux en série sans optimiseurs, elle peut être plus forte.
"""
import math
from functools import lru_cache

import numpy as np
import pandas as pd

import geo
from http_cache import ApiError, get_json

LEAF, BARE = 0.15, 0.55  # part du soleil direct qui traverse la couronne
LEAF_MONTHS = range(5, 11)
STEP = 3  # jours : la course du soleil change peu d'un jour à l'autre
MINUTES = (10, 30, 50)


def sun(times: pd.DatetimeIndex, lat: float, lon: float):
    """(orientation, hauteur) du soleil en degrés aux instants UTC donnés. Précision de l'ordre de 0,3°."""
    day = times.dayofyear.to_numpy() - 1 + (times.hour.to_numpy() + times.minute.to_numpy() / 60) / 24
    g = 2 * np.pi * day / 365.25
    decl = (0.006918 - 0.399912 * np.cos(g) + 0.070257 * np.sin(g) - 0.006758 * np.cos(2 * g) + 0.000907 * np.sin(2 * g)
            - 0.002697 * np.cos(3 * g) + 0.00148 * np.sin(3 * g))
    eot = 229.18 * (0.000075 + 0.001868 * np.cos(g) - 0.032077 * np.sin(g) - 0.014615 * np.cos(2 * g) - 0.040849 * np.sin(2 * g))
    minutes = times.hour.to_numpy() * 60 + times.minute.to_numpy() + eot + 4 * lon
    ha, phi = np.radians(minutes / 4 - 180), math.radians(lat)
    el = np.arcsin(np.sin(phi) * np.sin(decl) + np.cos(phi) * np.cos(decl) * np.cos(ha))
    az = np.arctan2(np.sin(ha), np.cos(ha) * np.sin(phi) - np.tan(decl) * np.cos(phi))
    return np.degrees(az), np.degrees(el)


def cos_incidence(az, el, tilt: float, azimuth: float):
    """Cosinus de l'angle entre le soleil et la normale au panneau (0 si le soleil est derrière)."""
    az, el, tl = np.radians(az), np.radians(el), math.radians(tilt)
    return np.clip(np.sin(el) * math.cos(tl) + np.cos(el) * math.sin(tl) * np.cos(az - math.radians(azimuth)), 0, None)


def passing(points, objects, az, el, leafy) -> np.ndarray:
    """Part du soleil direct qui arrive à chaque point : tableau (directions, points).

    objects : ("tree", x, y, z du pied, hauteur, diamètre, persistant) ou ("bld", z du sommet, contours).
    leafy : arbres caducs en feuilles, pour chaque direction."""
    p = np.asarray(points, float)
    az, el = np.radians(np.atleast_1d(az))[:, None], np.radians(np.atleast_1d(el))[:, None]
    dx, dy = -np.sin(az), -np.cos(az)  # vers le soleil
    out = np.ones((len(az), len(p)))
    for ob in objects:
        if ob[0] == "tree":
            _, x, y, z, h, d, evergreen = ob
            r, half = d / 2, 0.4 * h
            ox, oy, oz = (p[:, 0] - x) / r, (p[:, 1] - y) / r, (p[:, 2] - z - 0.6 * h) / half
            vx, vy, vz = dx * np.cos(el) / r, dy * np.cos(el) / r, np.sin(el) / half
            a, b, c = vx**2 + vy**2 + vz**2, ox * vx + oy * vy + oz * vz, ox**2 + oy**2 + oz**2 - 1
            disc = b**2 - a * c
            hit = (disc > 0) & (-b + np.sqrt(np.clip(disc, 0, None)) > 0)
            through = np.where(evergreen | np.atleast_1d(leafy), LEAF, BARE)[:, None]
            out *= np.where(hit, through, 1)
        else:
            _, top, rings = ob
            blocked = np.zeros_like(out, bool)
            for ring in rings:
                first = np.full_like(out, np.inf)  # distance au sol jusqu'au premier mur dans la direction du soleil
                for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
                    ex, ey = x2 - x1, y2 - y1
                    det = dx * ey - dy * ex
                    with np.errstate(divide="ignore", invalid="ignore"):
                        t = ((x1 - p[:, 0]) * ey - (y1 - p[:, 1]) * ex) / det
                        u = ((x1 - p[:, 0]) * dy - (y1 - p[:, 1]) * dx) / det
                    first = np.where((t > 0) & (u >= 0) & (u <= 1) & (t < first), t, first)
                with np.errstate(invalid="ignore"):
                    blocked |= np.isfinite(first) & (p[:, 2] + np.where(np.isfinite(first), first, 0) * np.tan(el) < top)
            out[blocked] = 0
    return out


@lru_cache(maxsize=128)
def profile(points: tuple, tilt: float, azimuth: float, objects: tuple, lat: float, lon: float):
    """Part du soleil direct reçue (jours par pas de STEP, 24 heures UTC) et part du ciel diffus reçue (par jour)."""
    days = pd.date_range("2024-01-01", "2024-12-31", freq=f"{STEP}D", tz="UTC")
    times = pd.DatetimeIndex([d + pd.Timedelta(hours=h, minutes=m) for d in days for h in range(24) for m in MINUTES])
    az, el = sun(times, lat, lon)
    leafy = np.isin(times.month, LEAF_MONTHS)
    weight = np.where(el > 0, cos_incidence(az, el, tilt, azimuth), 0)
    on = weight > 0
    got = np.ones(len(times))
    if on.any():
        got[on] = passing(points, objects, az[on], el[on], leafy[on]).mean(axis=1)
    shape = (len(days), 24, len(MINUTES))
    got, weight = got.reshape(shape), weight.reshape(shape)
    total = weight.sum(axis=2)
    beam = np.where(total > 0, (got * weight).sum(axis=2) / np.where(total > 0, total, 1), 1)

    # Ciel diffus : supposé uniforme, chaque direction pèse sa surface de ciel et son angle avec le panneau
    e, a = [q.ravel() for q in np.meshgrid(np.arange(5, 90, 10), np.arange(-175, 180, 10))]
    w = np.cos(np.radians(e)) * cos_incidence(a, e, tilt, azimuth)
    sky = {k: float((passing(points, objects, a, e, np.full(len(a), k)).mean(axis=1) * w).sum() / w.sum()) for k in (True, False)}
    return beam, np.array([sky[d.month in LEAF_MONTHS] for d in days])


def at_hours(index: pd.DatetimeIndex, points, tilt, azimuth, objects, lat, lon):
    """(soleil direct reçu, ciel diffus reçu) pour chaque heure de index."""
    beam, sky = profile(points, tilt, azimuth, objects, round(lat, 3), round(lon, 3))
    utc = index.tz_convert("UTC")
    day = np.minimum((utc.dayofyear.to_numpy() - 1) // STEP, len(beam) - 1)
    return beam[day, utc.hour.to_numpy()], sky[day]


def _hull(pts):
    """Enveloppe convexe, dans le sens inverse des aiguilles d'une montre."""
    pts = sorted(set(map(tuple, pts)))
    if len(pts) < 3:
        return pts

    def half(seq):
        out = []
        for q in seq:
            while len(out) >= 2 and ((out[-1][0] - out[-2][0]) * (q[1] - out[-2][1])
                                     - (out[-1][1] - out[-2][1]) * (q[0] - out[-2][0])) <= 0:
                out.pop()
            out.append(q)
        return out[:-1]
    return half(pts) + half(pts[::-1])


def footprint(ob, az: float, el: float, level: float, longest: float = 300) -> list[list[tuple]]:
    """Contours de l'ombre d'un objet sur un plan horizontal à la hauteur `level` (celle du toit)."""
    if el <= 0:
        return []
    a, k = math.radians(az), 1 / math.tan(math.radians(el))

    def cast(x, y, z):
        d = min((z - level) * k, longest)
        return x + d * math.sin(a), y + d * math.cos(a)  # à l'opposé du soleil

    if ob[0] == "tree":
        _, x, y, z, h, d, _ = ob
        pts = []
        for i in range(13):
            v = math.pi * (i / 12 - 0.5)
            top = z + 0.6 * h + 0.4 * h * math.sin(v)
            if top >= level:
                r = d / 2 * math.cos(v)
                pts += [cast(x + r * math.cos(b), y + r * math.sin(b), top) for b in np.linspace(0, 2 * math.pi, 24, endpoint=False)]
        return [_hull(pts)] if len(pts) >= 3 else []
    _, top, rings = ob
    return [_hull([p for x, y in ring for p in (cast(x, y, level), cast(x, y, top))]) for ring in rings] if top > level else []


def ground_height(lat: float, lon: float) -> float | None:
    """Altitude du terrain (m, swisstopo), ou None si le service ne répond pas ou hors de Suisse."""
    p, q = (lat * 3600 - 169028.66) / 10000, (lon * 3600 - 26782.5) / 10000  # formules approchées de swisstopo, ~1 m
    east = 2600072.37 + 211455.93 * q - 10938.51 * q * p - 0.36 * q * p**2 - 44.54 * q**3
    north = 1200147.07 + 308807.95 * p + 3745.25 * q**2 + 76.63 * p**2 - 194.56 * q**2 * p + 119.79 * p**3
    try:
        return float(get_json("https://api3.geo.admin.ch/rest/services/height",
                              {"easting": round(east), "northing": round(north)}, source="swisstopo", cooldown=120)["height"])
    except (ApiError, KeyError, ValueError, TypeError):
        return None


def local(lon0: float, lat0: float):
    """Fonction (lon, lat) -> mètres autour de (lon0, lat0), et son inverse."""
    k = math.cos(math.radians(lat0)) * geo.M_PER_DEG_LAT
    return (lambda lon, lat: ((lon - lon0) * k, (lat - lat0) * geo.M_PER_DEG_LAT),
            lambda x, y: (lon0 + x / k, lat0 + y / geo.M_PER_DEG_LAT))
