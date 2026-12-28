"""Le foyer décrit par l'utilisateur : valeurs par défaut, tableaux et lecture. Partagé par Comprendre et Consommation.

Les clés hm_* sont conservées quand on change de page (voir app.py). Les tableaux le sont ici.
"""
from datetime import time

import numpy as np
import pandas as pd
import streamlit as st

import load
import pv
import station
from http_cache import ApiError
from i18n import TEXT, lang, t

ss = st.session_state
DEFAULTS = {"hm_dwelling": "h4", "hm_annual": 4500, "hm_wake": time(6, 30), "hm_sleep": time(23, 0),
            "hm_boiler": False, "hm_boiler_kwh": 8.0, "hm_boiler_kw": 3.0, "hm_boiler_start": time(23, 0),
            "hm_boiler_inc": True, "hm_hp": False, "hm_hp_kwh": 5500, "hm_hp_inc": True,
            "hm_ev": False, "hm_ev_km": 230, "hm_ev_kwh100": 20.0, "hm_ev_kw": 11.0, "hm_ev_start": time(18, 0),
            "hm_ev_days": [0, 2, 4], "hm_ev_inc": False, "hm_year": pv.LAST_YEAR}
# Appareils proposés : icône (et clé du nom, dev_*), déroulement, kWh par lancement, minutes, tous les n jours, heures,
# seulement si présent, saison. Ordres de grandeur, à corriger selon l'étiquette de l'appareil.
CATALOG = {k: dict(zip(("shape", "kwh", "minutes", "every", "times", "home", "season"), v)) for k, v in {
    "dish": ("heat_twice", 1.0, 150, 3, [20], False, "all"),
    "wash": ("heat_start", 0.8, 120, 3, [18.5], False, "all"),
    "dry": ("constant", 1.5, 100, 3, [20.5], False, "all"),
    "kettle": ("constant", 0.1, 3, 1, [7, 16], True, "all"),
    "cook": ("pulsed", 0.8, 40, 1, [11.75, 18.5], True, "all"),
    "oven": ("pulsed", 1.0, 60, 4, [18], True, "all"),
    "microwave": ("constant", 0.1, 5, 1, [12], True, "all"),
    "coffee": ("constant", 0.05, 3, 1, [7, 13], True, "all"),
    "tv": ("constant", 0.3, 180, 1, [20], True, "all"),
    "computer": ("constant", 0.5, 480, 1.4, [9], False, "all"),
    "vacuum": ("constant", 0.4, 30, 3.5, [18], True, "all"),
    "iron": ("pulsed", 0.8, 60, 7, [19], True, "all"),
    "hair": ("constant", 0.15, 5, 1, [7], True, "all"),
    "ebike": ("constant", 0.5, 240, 3.5, [19], False, "all"),
    "cooling": ("constant", 3.0, 300, 1, [14], False, "summer"),
    "pool": ("constant", 5.0, 480, 1, [9], False, "summer"),
    "heater": ("constant", 3.0, 180, 1, [18], True, "winter"),
    "sauna": ("heat_start", 9.0, 90, 14, [19], True, "all"),
    "other": ("constant", 1.0, 60, 1, [12], False, "all")}.items()}
STARTERS = ("dish", "wash", "dry", "kettle", "cook", "oven")


def init():
    for k, v in DEFAULTS.items():
        ss.setdefault(k, v)
    if ss.setdefault("devices_lang", lang()) != lang():  # les noms proposés suivent la langue, pas ceux tapés par l'utilisateur
        ss.devices_lang = lang()
        rows = device_rows()
        for r in rows:
            if r["name"] in TEXT[f"dev_{r['icon']}"]:
                r["name"] = t(f"dev_{r['icon']}")
        reset_table("devices", device_frame(rows))


def hour(x: time) -> float:
    return x.hour + x.minute / 60


def to_time(h: float) -> time:
    m = round(h * 60) % 1440
    return time(m // 60, m % 60)


def clock(h: float) -> str:
    m = round(h * 60)
    return f"{m // 60}:{m % 60:02d}"


def dwelling_changed():
    d = load.DWELLINGS[ss.hm_dwelling]
    ss.hm_annual, ss.hm_boiler, ss.hm_hp = d["annual"], d["boiler"], d["hp"]


def presence_table(away_days=range(5)) -> pd.DataFrame:
    return pd.DataFrame({"away": [i in away_days for i in range(7)], "leave": time(8, 0), "back": time(17, 30)},
                        index=pd.RangeIndex(7))


COLUMNS = ["on", "name", "kwh", "minutes", "every", "times", "home", "season", "shape", "icon", "phase"]


def device_frame(rows: list[dict]) -> pd.DataFrame:
    """Lignes (times en heures décimales) -> tableau de la page Consommation (times en texte)."""
    df = pd.DataFrame([{**r, "times": ", ".join(clock(h) for h in r["times"])} for r in rows], columns=COLUMNS)
    return df.astype({"on": bool, "kwh": float, "minutes": float, "every": float, "home": bool, "phase": float})


def device_table() -> pd.DataFrame:
    return device_frame([{"on": True, "name": t(f"dev_{k}"), "icon": k, "phase": i, **CATALOG[k]} for i, k in enumerate(STARTERS)])


TABLES = {"presence": presence_table, "devices": device_table}


def current(name: str) -> pd.DataFrame:
    """Tableau tel que l'utilisateur l'a laissé, quelle que soit la page."""
    if f"{name}_base" not in ss:
        ss[f"{name}_base"] = TABLES[name]()
    return ss.get(f"{name}_now", ss[f"{name}_base"])


def table(name: str, **kw) -> pd.DataFrame:
    """Tableau modifiable qui garde ses valeurs quand on change de page (Streamlit oublie alors le widget)."""
    key = f"{name}_ed-{ss.setdefault(f'{name}_ver', 0)}"
    now = current(name)
    if key not in ss:
        ss[f"{name}_base"] = now
    ss[f"{name}_now"] = st.data_editor(ss[f"{name}_base"], key=key, width="stretch", **kw)
    return ss[f"{name}_now"]


def reset_table(name: str, value: pd.DataFrame):
    ss[f"{name}_base"] = value
    ss.pop(f"{name}_now", None)
    ss[f"{name}_ver"] = ss.get(f"{name}_ver", 0) + 1


def parse_times(text) -> list[float]:
    """« 7:00, 16h30 » -> [7.0, 16.5] ; ce qui n'est pas une heure est ignoré."""
    out = []
    for x in str(text or "").lower().replace("h", ":").replace(";", ",").split(","):
        h, _, m = x.strip().partition(":")
        if h.isdigit() and int(h) < 24 and (not m or (m.isdigit() and int(m) < 60)):
            out.append(int(h) + int(m or 0) / 60)
    return out


def device_rows() -> list[dict]:
    """Tous les appareils valables, même éteints. Une ligne ajoutée à la main n'a ni icône ni jour de départ."""
    df = current("devices").dropna(subset=["shape", "kwh", "minutes", "every"])
    return [{"on": bool(r["on"]) and r["kwh"] > 0, "name": r["name"] or t("dev_new"), "shape": r["shape"], "kwh": float(r["kwh"]),
             "minutes": float(r["minutes"]), "every": float(r["every"]), "times": parse_times(r["times"]), "home": bool(r["home"]),
             "season": r["season"] if r["season"] in load.SEASONS else "all",
             "icon": r["icon"] if r["icon"] in CATALOG else "other", "phase": float(i if pd.isna(r["phase"]) else r["phase"])}
            for i, r in enumerate(df.to_dict("records"))]


def read() -> dict:
    """Le foyer, au format attendu par load.simulate."""
    presence = [{"away": bool(r["away"]) and r["leave"] is not None and r["back"] is not None,
                 "leave": hour(r["leave"] or time(0)), "back": hour(r["back"] or time(0))}
                for r in current("presence").to_dict("records")]
    return {"annual": ss.hm_annual, "wake": hour(ss.hm_wake), "sleep": hour(ss.hm_sleep) or 24, "presence": presence,
            "devices": [d for d in device_rows() if d["on"]],
            "boiler": {"on": ss.hm_boiler, "kwh": ss.hm_boiler_kwh, "kw": ss.hm_boiler_kw, "start": hour(ss.hm_boiler_start),
                       "included": ss.hm_boiler_inc},
            "heat_pump": {"on": ss.hm_hp, "kwh": ss.hm_hp_kwh, "included": ss.hm_hp_inc},
            "ev": {"on": ss.hm_ev and bool(ss.hm_ev_days), "km": ss.hm_ev_km, "kwh100": ss.hm_ev_kwh100, "kw": ss.hm_ev_kw,
                   "start": hour(ss.hm_ev_start), "days": list(ss.hm_ev_days or []), "included": ss.hm_ev_inc}}


# Toit montré tant que l'utilisateur n'a pas choisi le sien (adresse publique : Palais fédéral)
EXAMPLE = {"lat": 46.9466, "lon": 7.4442, "loss": 14, "kwp": 8.0, "arrays": [{"tilt": 30, "azimuth": 0, "kwp": 8.0}]}


def roof_system() -> dict:
    """L'installation de la page Estimation, sinon le toit d'exemple, annoncé comme tel."""
    if ss.get("system"):
        return ss.system
    with st.container(border=True, horizontal=True, vertical_alignment="center"):
        st.markdown(t("un_example", kwp=f"{EXAMPLE['kwp']:.0f}"))
        st.page_link("views/estimate.py", label=t("un_my_roof"), icon=":material/solar_power:")
    return EXAMPLE


def roof_year(system: dict, year: int) -> tuple[pd.Series, str]:
    """Production horaire de l'année choisie et sa source. Lève ApiError."""
    hourly, sources = pv.hourly(system["lat"], system["lon"], [a for a in system["arrays"] if a["kwp"] > 0], system["loss"])
    return hourly[hourly.index.year == year], sources[year]


def roof_minutes(system: dict, made: pd.Series, year: int, abbr: str | None = None) -> np.ndarray:
    """Production par minute : nuages mesurés à la station `abbr` (la plus proche par défaut), sinon l'heure telle quelle."""
    try:
        abbr = abbr or ss.get(station_key(system)) or station.nearest(system["lat"], system["lon"], year).index[0]
        return np.repeat(station.refine(made.to_numpy(), station.sun(abbr, year)), 60 // station.STEPS)
    except (ApiError, IndexError):
        return np.repeat(made.to_numpy(), 60)


def station_key(system: dict) -> str:
    return f"hm_station-{system['lat']:.3f}-{system['lon']:.3f}"
