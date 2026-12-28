"""Maison animée, frise de la journée et calendrier : composant Streamlit sans build (dossier planner_frontend).

Le navigateur calcule le mois affiché pendant qu'on fait glisser un appareil ; ici on lui donne le soleil et le reste de la
maison, et on enregistre ses changements dans le même foyer que la page Consommation.
"""
from pathlib import Path

import numpy as np
import streamlit as st
import streamlit.components.v1 as components

import household as hh
import load
from i18n import LANGS, TEXT, lang, months_long, t, weekdays

ss = st.session_state
_component = components.declare_component("planner", path=str(Path(__file__).parent / "planner_frontend"))
KEYS = ("dev_name", "dev_new", "dev_season", "dev_shape", "dev_shape_help", "big_boiler", "big_ev", "big_heat_pump", "big_kwh_day",
        "big_kw", "big_start", "ev_km", "ev_kwh100", "ev_days", "hp_kwh", "hp_help")


def ten_minutes(x: np.ndarray, cal: load.Calendar, days: np.ndarray) -> np.ndarray:
    """Puissance moyenne par 10 min des jours donnés, sur 24 h d'horloge (l'heure absente en mars vaut 0)."""
    pos = cal.pos[days][:, :, None] + np.arange(0, 60, 10)
    out = x.reshape(-1, 10).mean(axis=1)[np.maximum(pos, 0) // 10]
    return np.where(cal.pos[days][:, :, None] >= 0, out, 0).reshape(-1)


def _apply():
    """Changement fait dans le navigateur : même foyer pour toutes les pages."""
    v = ss.get("planner")
    if not v:
        return
    ss.planner_ack = v["rev"]
    if v.get("month"):
        ss.hm_month = v["month"]
    if v["devices"] != hh.device_rows():
        hh.reset_table("devices", hh.device_frame(v["devices"]))
    b = v["big"]
    ss.hm_boiler, ss.hm_boiler_kwh, ss.hm_boiler_kw = b["boiler"]["on"], float(b["boiler"]["kwh"]), float(b["boiler"]["kw"])
    ss.hm_boiler_start = hh.to_time(b["boiler"]["start"])
    ss.hm_ev, ss.hm_ev_km, ss.hm_ev_kwh100 = b["ev"]["on"], int(b["ev"]["km"]), float(b["ev"]["kwh100"])
    ss.hm_ev_kw, ss.hm_ev_start, ss.hm_ev_days = float(b["ev"]["kw"]), hh.to_time(b["ev"]["start"]), b["ev"]["days"]
    ss.hm_hp, ss.hm_hp_kwh = b["heat_pump"]["on"], int(b["heat_pump"]["kwh"])


def month_args(cal: load.Calendar, home: dict, parts: dict, pv: np.ndarray, year: int, month: int) -> dict:
    """Ce que le navigateur doit savoir du mois affiché. `base` : tout ce qui n'a pas de piste à lui (frigo, veille, chauffage)."""
    days = np.flatnonzero(cal.month == month)
    base = parts["rest"] + parts.get("heat_pump", 0)
    sun = ten_minutes(pv, cal, days)
    made = sun.reshape(len(days), -1).sum(axis=1)
    return {"year": year, "month": month, "days": len(days), "first_doy": int(days[0]), "first_wd": int(cal.weekday[days[0]]),
            "pv": sun.round(3).tolist(), "base": ten_minutes(base, cal, days).round(3).tolist(),
            "day0": int(np.argsort(made)[len(days) // 2]),  # une journée ordinaire
            "day_max": float(pv[:cal.n // 1440 * 1440].reshape(-1, 1440).sum(axis=1).max() / 60), "presence": home["presence"]}


def planner(cal, home, parts, pv, year: int):
    ss.setdefault("hm_month", 6)
    ev = {**home["ev"], "days": home["ev"]["days"] or [0, 2, 4]}
    txt = {k: v[LANGS.index(lang())] for k, v in TEXT.items() if k.startswith(("cp_", "se_", "sh_")) or k in KEYS}
    _component(**month_args(cal, home, parts, pv, year, ss.hm_month), devices=hh.device_rows(),
               big={"boiler": home["boiler"], "ev": ev, "heat_pump": home["heat_pump"]},
               shapes=load.SHAPES, seasons={k: list(v) for k, v in load.SEASONS.items()},
               catalog={k: {"name": t(f"dev_{k}"), **c} for k, c in hh.CATALOG.items()},
               txt=txt, lang=lang(), months=months_long(), weekdays=weekdays(), ack=ss.get("planner_ack", 0),
               key="planner", on_change=_apply, default=None)
