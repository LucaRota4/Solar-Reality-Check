"""Production photovoltaïque d'un pan de toit, pour 1 kWc installé.

Deux sources :
  - PVGIS (Commission européenne, base SARAH3) : mesures satellite 2005-2023, ombre du relief incluse.
    Toujours utilisée en premier.
  - Open-Meteo (modèles météo) : jusqu'à l'année dernière. Utilisée pour les années que PVGIS n'a pas,
    et pour tout quand PVGIS est indisponible.

Tout est calculé pour 1 kWc puis multiplié par la puissance du pan : un seul appel
par pan et par source, et le cache sert quand on change le nombre de panneaux.

Les séries horaires sont en heure suisse, chaque valeur couvrant l'heure qui commence à son étiquette.
"""
from datetime import date
from functools import lru_cache

import numpy as np
import pandas as pd

import shade
from http_cache import ApiError, get_json

PVGIS = "https://re.jrc.ec.europa.eu/api/v5_3"
OPEN_METEO = "https://archive-api.open-meteo.com/v1/archive"
PVGIS_LAST = 2023
LAST_YEAR = date.today().year - 1  # dernière année complète
YEARS = (LAST_YEAR - 9, LAST_YEAR)  # années réelles proposées
PVGIS_COOLDOWN = 300  # s sans nouvel essai après une panne : la page se recalcule à chaque clic
TZ = "Europe/Zurich"

# Modèle simple pour Open-Meteo (PVGIS a son propre modèle) :
TEMP_COEF = -0.004  # perte de puissance par °C au-dessus de 25 °C (silicium cristallin)
NOCT_FACTOR = (45 - 20) / 800  # échauffement du module par W/m² (NOCT 45 °C)
# Référence de l'évaluation sans PVGIS : proche de l'optimum en Suisse, sans multiplier les appels pour le chercher
DEFAULT_BEST = {"tilt": 35, "azimuth": 0}


def _pvgis(endpoint: str, lat: float, lon: float, shrink=None, **params) -> dict:
    return get_json(f"{PVGIS}/{endpoint}",
                    {"lat": round(lat, 4), "lon": round(lon, 4), "peakpower": 1, **params, "outputformat": "json"},
                    source="PVGIS", cooldown=PVGIS_COOLDOWN, shrink=shrink)


def pvgis_monthly(lat: float, lon: float, tilt: float, azimuth: float, loss: float) -> pd.Series:
    """Production mensuelle moyenne 2005-2023 (kWh par kWc), index 1..12."""
    data = _pvgis("PVcalc", lat, lon, loss=loss, angle=round(tilt), aspect=round(azimuth))
    months = data["outputs"]["monthly"]["fixed"]
    return pd.Series({m["month"]: m["E_m"] for m in months}, name="kWh")


def pvgis_optimal(lat: float, lon: float, loss: float) -> dict:
    """Meilleur cas à cet endroit selon PVGIS (inclinaison et orientation optimales, pans fixes, sans ombrage) :
    rendement annuel en kWh par kWc, inclinaison et orientation (0 = sud). Sert de référence à l'évaluation."""
    data = _pvgis("PVcalc", lat, lon, loss=loss, optimalangles=1)
    mount = data["inputs"]["mounting_system"]["fixed"]
    return {"yield": data["outputs"]["totals"]["fixed"]["E_y"], "tilt": mount["slope"]["value"],
            "azimuth": mount["azimuth"]["value"]}


def _local_years(utc: pd.Series, start: int, end: int) -> pd.Series:
    """Série UTC -> toutes les heures suisses de start à end (les heures absentes, de nuit, valent 0)."""
    hours = pd.date_range(f"{start}-01-01", f"{end + 1}-01-01", freq="h", tz=TZ, inclusive="left")
    return utc.tz_convert(TZ).reindex(hours).fillna(0).clip(lower=0).rename("kWh")


@lru_cache(maxsize=32)
def _pvgis_hourly(lat, lon, tilt, azimuth, start, end) -> pd.Series:
    """Sans pertes système : elles s'appliquent après, pour ne pas retélécharger quand on change le réglage."""
    data = _pvgis("seriescalc", lat, lon, loss=0, angle=tilt, aspect=azimuth, pvcalculation=1,
                  startyear=start, endyear=end,
                  shrink=lambda d: {"time": [h["time"] for h in d["outputs"]["hourly"]],  # réponse très volumineuse
                                    "P": [h["P"] for h in d["outputs"]["hourly"]]})
    # PVGIS donne la puissance à une minute fixe de chaque heure (ex. 12:10) : elle représente l'heure entière
    index = pd.to_datetime(data["time"], format="%Y%m%d:%H%M", utc=True).floor("h")
    return _local_years(pd.Series(data["P"], index=index) / 1000, start, end)


@lru_cache(maxsize=32)
def _open_meteo_hourly(lat, lon, tilt, azimuth, start, end) -> pd.Series:
    """Sans pertes système, comme _pvgis_hourly."""
    data = get_json(
        OPEN_METEO,
        {
            "latitude": lat,
            "longitude": lon,
            "start_date": f"{start - 1}-12-31",  # l'année suisse commence le 31.12 à 23 h UTC
            "end_date": f"{end}-12-31",
            "hourly": "global_tilted_irradiance,temperature_2m",
            "tilt": tilt,
            "azimuth": azimuth,
            "timezone": "GMT",
        },
        source="Open-Meteo",
    )
    h = data["hourly"]
    # Le rayonnement d'Open-Meteo est la moyenne de l'heure qui PRÉCÈDE l'étiquette
    index = pd.to_datetime(h["time"], utc=True) - pd.Timedelta(hours=1)
    df = pd.DataFrame({"gti": h["global_tilted_irradiance"], "t": h["temperature_2m"]}, index=index, dtype=float)
    t_cell = df["t"] + df["gti"] * NOCT_FACTOR
    return _local_years(df["gti"] / 1000 * (1 + TEMP_COEF * (t_cell - 25)), start, end)


@lru_cache(maxsize=8)
def _sky(lat, lon, start, end) -> pd.DataFrame:
    """Soleil direct (face au soleil) et ciel diffus, W/m² : l'ombre d'un arbre n'enlève pas la même part des deux."""
    h = get_json(OPEN_METEO, {"latitude": lat, "longitude": lon, "start_date": f"{start - 1}-12-31", "end_date": f"{end}-12-31",
                              "hourly": "direct_normal_irradiance,diffuse_radiation", "timezone": "GMT"},
                 source="Open-Meteo")["hourly"]
    index = pd.to_datetime(h["time"], utc=True) - pd.Timedelta(hours=1)  # moyenne de l'heure qui précède, comme plus haut
    return pd.DataFrame({k: _local_years(pd.Series(h[c], index=index, dtype=float), start, end)
                         for k, c in (("dni", "direct_normal_irradiance"), ("dhi", "diffuse_radiation"))})


def _plane(lat, lon, a, start, end):
    """Rayonnement reçu par le pan a, sans et avec les ombres (W/m², deux séries horaires)."""
    sky, points_objects = _sky(lat, lon, start, end), a["shade"]
    tilt, azimuth = round(a["tilt"]), round(a["azimuth"])
    az, el = shade.sun(sky.index.tz_convert("UTC") + pd.Timedelta(minutes=30), lat, lon)
    direct = sky["dni"].to_numpy() * np.where(el > 0, shade.cos_incidence(az, el, tilt, azimuth), 0)
    c = np.cos(np.radians(tilt))
    diffuse = sky["dhi"].to_numpy() * (1 + c) / 2
    ground = 0.2 * (sky["dni"].to_numpy() * np.clip(np.sin(np.radians(el)), 0, None) + sky["dhi"].to_numpy()) * (1 - c) / 2
    b, d = shade.at_hours(sky.index, points_objects[0], tilt, azimuth, points_objects[1], lat, lon)
    return (pd.Series(direct + diffuse + ground, index=sky.index), pd.Series(direct * b + diffuse * d + ground, index=sky.index))


def shaded(lat, lon, a, start, end):
    """Part de la production qui reste avec les ombres, heure par heure. 1 si rien ne fait d'ombre sur ce pan."""
    if not a.get("shade"):
        return 1.0
    clear, dark = _plane(lat, lon, a, start, end)
    return (dark / clear.where(clear > 0)).fillna(1.0)


def _hourly_sum(source, lat, lon, arrays, loss, start, end) -> pd.Series:
    lat, lon = round(lat, 4), round(lon, 4)
    return sum(source(lat, lon, round(a["tilt"]), round(a["azimuth"]), start, end) * a["kwp"] * shaded(lat, lon, a, start, end)
               for a in arrays) * (1 - loss / 100)


def shaded_months(lat, lon, a):
    """Part de la production qui reste avec les ombres, par mois (1..12), en moyenne sur YEARS."""
    if not a.get("shade"):
        return 1.0
    clear, dark = (s.groupby(s.index.month).sum() for s in _plane(round(lat, 4), round(lon, 4), a, *YEARS))
    return dark / clear


def shade_summary(lat: float, lon: float, arrays: list[dict]) -> tuple[float, pd.DataFrame]:
    """Part de la production perdue à cause des ombres (année moyenne sur YEARS), et part du soleil direct cachée aux
    panneaux par heure suisse (lignes) et par mois (colonnes ; vide la nuit)."""
    lat, lon = round(lat, 4), round(lon, 4)
    clear = dark = 0
    for a in arrays:
        if a.get("shade"):
            c, d = _plane(lat, lon, a, *YEARS)
            clear, dark = clear + a["kwp"] * c.sum(), dark + a["kwp"] * d.sum()
    index = pd.date_range(f"{LAST_YEAR}-01-01", f"{LAST_YEAR + 1}-01-01", freq="h", tz=TZ, inclusive="left")
    az, el = shade.sun(index.tz_convert("UTC") + pd.Timedelta(minutes=30), lat, lon)
    full = hidden = 0
    for a in arrays:
        if a.get("shade"):
            tilt, azimuth = round(a["tilt"]), round(a["azimuth"])
            w = a["kwp"] * np.where(el > 0, shade.cos_incidence(az, el, tilt, azimuth), 0)
            full, hidden = full + w, hidden + w * (1 - shade.at_hours(index, a["shade"][0], tilt, azimuth, a["shade"][1], lat, lon)[0])
    by = [index.hour, index.month]
    f, h = (pd.Series(x, index=index).groupby(by).sum().unstack() for x in (full, hidden))
    table = (h / f.where(f > 0)).dropna(how="all")
    return (1 - dark / clear if clear else 0.0), table


def average(lat: float, lon: float, arrays: list[dict], loss: float) -> dict:
    """Année moyenne : production mensuelle de chaque pan (kWh), meilleur cas à cet endroit et source."""
    try:
        return {"per_face": [pvgis_monthly(lat, lon, a["tilt"], a["azimuth"], loss) * a["kwp"]
                             * shaded_months(lat, lon, a) for a in arrays],
                "best": pvgis_optimal(lat, lon, loss), "source": "PVGIS"}
    except ApiError:
        def monthly(a):
            s = _hourly_sum(_open_meteo_hourly, lat, lon, [a], loss, *YEARS)
            return (s.groupby(s.index.month).sum() / (YEARS[1] - YEARS[0] + 1)).rename("kWh")

        return {"per_face": [monthly(a) for a in arrays],
                "best": {**DEFAULT_BEST, "yield": monthly({**DEFAULT_BEST, "kwp": 1}).sum()}, "source": "Open-Meteo"}


def hourly(lat: float, lon: float, arrays: list[dict], loss: float) -> tuple[pd.Series, dict[int, str]]:
    """Production horaire de l'installation (kWh) sur YEARS, et source de chaque année.

    Tous les pans d'une même année viennent de la même source."""
    start, end = YEARS
    parts, sources, first = [], {}, start
    if start <= PVGIS_LAST:
        try:
            parts.append(_hourly_sum(_pvgis_hourly, lat, lon, arrays, loss, start, PVGIS_LAST))
            sources = {y: "PVGIS" for y in range(start, PVGIS_LAST + 1)}
            first = PVGIS_LAST + 1
        except ApiError:
            pass
    parts.append(_hourly_sum(_open_meteo_hourly, lat, lon, arrays, loss, first, end))
    sources |= {y: "Open-Meteo" for y in range(first, end + 1)}
    return pd.concat(parts), sources


@lru_cache(maxsize=16)
def temperature(lat: float, lon: float, year: int) -> pd.Series:
    """Température extérieure horaire (°C) d'une année suisse."""
    h = get_json(OPEN_METEO, {"latitude": round(lat, 4), "longitude": round(lon, 4), "start_date": f"{year - 1}-12-31",
                              "end_date": f"{year}-12-31", "hourly": "temperature_2m", "timezone": "GMT"},
                 source="Open-Meteo")["hourly"]
    s = pd.Series(h["temperature_2m"], index=pd.to_datetime(h["time"], utc=True), dtype=float).tz_convert(TZ)
    return s[s.index.year == year].interpolate(limit_direction="both")
