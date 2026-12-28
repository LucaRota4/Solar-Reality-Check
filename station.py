"""Soleil mesuré toutes les 10 minutes par la station MétéoSuisse la plus proche (données ouvertes, CC BY).

Les sources de production sont horaires. La station donne la forme DANS l'heure (passages nuageux) ;
le total de chaque heure reste celui calculé pour le toit.
"""
import io
from functools import lru_cache

import numpy as np
import pandas as pd

import http_cache
from http_cache import ApiError, fetch, get_json
from pv import TZ

BASE = "https://data.geo.admin.ch/ch.meteoschweiz.ogd-smn"
SOURCE = "MétéoSuisse"
COOLDOWN = 300
STEPS = 6  # mesures par heure


def _csv(path: str, **kw) -> pd.DataFrame:
    r = fetch(f"{BASE}/{path}", source=SOURCE, cooldown=COOLDOWN)
    try:
        return pd.read_csv(io.BytesIO(r.content), sep=";", encoding="latin-1", **kw)
    except (ValueError, KeyError) as e:
        raise ApiError(SOURCE, "format") from e


@lru_cache(maxsize=1)
def stations() -> pd.DataFrame:
    """Stations qui mesurent le rayonnement global (gre000z0)."""
    inv = _csv("ogd-smn_meta_datainventory.csv")
    inv = inv[(inv.parameter_shortname == "gre000z0") & inv.data_till.isna()]
    since = pd.to_datetime(inv.data_since, format="%d.%m.%Y %H:%M").dt.year
    s = _csv("ogd-smn_meta_stations.csv").set_index("station_abbr")
    s = s.join(pd.Series(since.values, index=inv.station_abbr, name="since").groupby(level=0).min(), how="inner")
    return s.rename(columns={"station_name": "name", "station_height_masl": "alt", "station_coordinates_wgs84_lat": "lat",
                             "station_coordinates_wgs84_lon": "lon"})[["name", "alt", "lat", "lon", "since"]]


def nearest(lat: float, lon: float, year: int, n: int = 5) -> pd.DataFrame:
    """Stations les plus représentatives, avec leur distance (km). 100 m de dénivelé comptent comme 5 km :
    une station au-dessus du brouillard ne dit rien du soleil en plaine."""
    s = stations()
    s = s[s.since < year].copy()
    s["km"] = np.hypot((s.lat - lat) * 111.2, (s.lon - lon) * 111.2 * np.cos(np.radians(lat)))
    try:
        alt = get_json("https://api.open-meteo.com/v1/elevation", {"latitude": round(lat, 4), "longitude": round(lon, 4)},
                       source="Open-Meteo (altitude)", cooldown=COOLDOWN)["elevation"][0]
    except ApiError:
        alt = None
    score = s.km + ((s.alt - alt).abs() / 20 if alt is not None else 0)
    return s.loc[score.sort_values().index[:n]]


@lru_cache(maxsize=16)
def sun(abbr: str, year: int) -> np.ndarray:
    """Rayonnement mesuré (W/m²), un point par 10 minutes de l'année suisse ; NaN si la mesure manque."""
    path = http_cache.CACHE_DIR / f"sun-{abbr}-{year}.npy"
    if path.exists():
        return np.load(path)
    decade = year // 10 * 10
    code = abbr.lower()
    d = _csv(f"{code}/ogd-smn_{code}_t_historical_{decade}-{decade + 9}.csv", usecols=["reference_timestamp", "gre000z0"])
    # L'étiquette marque la FIN de l'intervalle
    end = pd.to_datetime(d.reference_timestamp, format="%d.%m.%Y %H:%M", utc=True)
    s = pd.Series(d.gre000z0.values, index=end - pd.Timedelta(minutes=10), dtype=float)
    full = pd.date_range(f"{year}-01-01", f"{year + 1}-01-01", freq="10min", tz=TZ, inclusive="left")
    out = s[~s.index.duplicated()].tz_convert(TZ).reindex(full).to_numpy()
    if np.isnan(out).mean() > 0.1:  # année pas encore publiée ou station en panne
        raise ApiError(SOURCE, f"{abbr} {year}")
    http_cache.CACHE_DIR.mkdir(exist_ok=True)
    np.save(path, out)
    return out


def refine(hourly: np.ndarray, sun10: np.ndarray) -> np.ndarray:
    """Puissance (kW) par pas de 10 minutes. Le total de chaque heure ne change pas."""
    g = sun10.reshape(-1, STEPS)
    mean = g.mean(axis=1)
    ok = mean > 20  # nuit, crépuscule ou mesure manquante (NaN) : heure laissée constante
    w = np.ones_like(g)
    w[ok] = g[ok] / mean[ok, None]
    # Heure claire selon la source mais nuageuse à la station : on limite les pics à ce que le toit peut produire
    cap, top = hourly.max() * 1.2, hourly * w.max(axis=1)
    squeeze = np.ones_like(hourly)
    high = top > cap
    squeeze[high] = (cap - hourly[high]) / (top[high] - hourly[high])
    return (hourly[:, None] * (1 + (w - 1) * squeeze[:, None])).ravel()
