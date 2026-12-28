"""Consommation : le foyer décrit par l'utilisateur, comparé minute par minute à la production de son toit."""
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import household as hh
import load
import pv
import station
from balance import balance, by_hour, shift_gains
from charts import BOUGHT, OWN, SOLD, pick_day, style, net_heatmap
from http_cache import ApiError
from i18n import day_label, kwh, t, t_fixed, weekdays

ss = st.session_state
tr = t_fixed()

st.markdown(f'<div class="eyebrow">{t("nav_analysis")}</div>', unsafe_allow_html=True)
st.title(t("an_title"))
st.markdown(f'<p class="lead">{t("an_lead")}</p>', unsafe_allow_html=True)

system = hh.roof_system()

# ---- Réglages du foyer -------------------------------------------------------------------------
hh.init()
tab_home, tab_dev, tab_big = st.tabs([t("hm_tab_home"), t("hm_tab_dev"), t("hm_tab_big")])

with tab_home:
    c1, c2, c3, c4 = st.columns([2.2, 1.2, 1, 1])
    c1.selectbox(t("hm_dwelling"), list(load.DWELLINGS), format_func=lambda k: tr(f"dw_{k}"), key="hm_dwelling",
                 on_change=hh.dwelling_changed, help=t("hm_dwelling_help"))
    c2.number_input(t("hm_annual"), 100, 100000, step=100, key="hm_annual", help=t("hm_annual_help"))
    c3.time_input(t("hm_wake"), key="hm_wake", step=900)
    c4.time_input(t("hm_sleep"), key="hm_sleep", step=900)
    st.markdown(f"**{t('hm_presence')}**")
    p1, p2, p3 = st.columns(3)
    p1.button(t("pr_work"), on_click=hh.reset_table, args=("presence", hh.presence_table(range(5))), width="stretch")
    p2.button(t("pr_remote"), on_click=hh.reset_table, args=("presence", hh.presence_table((0, 1, 3))), width="stretch")
    p3.button(t("pr_home"), on_click=hh.reset_table, args=("presence", hh.presence_table(())), width="stretch")
    hh.table("presence", hide_index=False,
                        column_config={
                            "_index": st.column_config.SelectboxColumn(t("pr_day"), options=list(range(7)), disabled=True, width="small",
                                                                       format_func=lambda i, n=weekdays(): n[i]),
                            "away": st.column_config.CheckboxColumn(t("pr_away")),
                            "leave": st.column_config.TimeColumn(t("pr_leave"), format="HH:mm", step=300),
                            "back": st.column_config.TimeColumn(t("pr_back"), format="HH:mm", step=300)})

with tab_dev:
    st.caption(t("dev_help"))
    hh.table("devices", num_rows="dynamic", hide_index=True, column_config={
        "on": st.column_config.CheckboxColumn(t("dev_on"), default=True, width="small"),
        "name": st.column_config.TextColumn(t("dev_name"), default=t("dev_new"), width="medium"),
        "kwh": st.column_config.NumberColumn(t("dev_kwh"), min_value=0.0, max_value=50.0, step=0.05, default=1.0, format="%.2f"),
        "minutes": st.column_config.NumberColumn(t("dev_minutes"), min_value=1, max_value=1440, step=1, default=60),
        "every": st.column_config.NumberColumn(t("dev_every"), min_value=1, max_value=365, step=0.1, default=1, format="%.1f"),
        "times": st.column_config.TextColumn(t("dev_times"), default="12:00", help=t("dev_times_help")),
        "icon": None, "phase": None,
        "season": st.column_config.SelectboxColumn(t("dev_season"), options=list(load.SEASONS), default="all",
                                                   format_func=lambda k: tr(f"se_{k}")),
        "home": st.column_config.CheckboxColumn(t("dev_home"), default=False, help=t("dev_home_help")),
        "shape": st.column_config.SelectboxColumn(t("dev_shape"), options=list(load.SHAPES), default="constant",
                                                  format_func=lambda k: tr(f"sh_{k}"), help=t("dev_shape_help"))})
    st.button(t("dev_reset"), icon=":material/restart_alt:", on_click=lambda: hh.reset_table("devices", hh.device_table()))

with tab_big:
    b1, b2, b3 = st.columns(3)
    with b1.container(border=True):
        st.toggle(f"**{t('big_boiler')}**", key="hm_boiler")
        st.number_input(t("big_kwh_day"), 0.1, 50.0, step=0.5, key="hm_boiler_kwh")
        st.number_input(t("big_kw"), 0.5, 20.0, step=0.5, key="hm_boiler_kw")
        st.time_input(t("big_start"), key="hm_boiler_start", step=900)
        st.checkbox(t("big_included"), key="hm_boiler_inc", help=t("big_included_help"))
    with b2.container(border=True):
        st.toggle(f"**{t('big_ev')}**", key="hm_ev")
        st.number_input(t("ev_km"), 1, 5000, step=10, key="hm_ev_km")
        st.number_input(t("ev_kwh100"), 5.0, 60.0, step=0.5, key="hm_ev_kwh100", help=t("ev_kwh100_help"))
        st.number_input(t("big_kw"), 1.0, 22.0, step=0.1, key="hm_ev_kw")
        st.time_input(t("big_start"), key="hm_ev_start", step=900)
        st.pills(t("ev_days"), range(7), selection_mode="multi", key="hm_ev_days",
                 format_func=lambda i, n=weekdays(): n[i][:3])
        st.checkbox(t("big_included"), key="hm_ev_inc", help=t("big_included_help"))
    with b3.container(border=True):
        st.toggle(f"**{t('big_heat_pump')}**", key="hm_hp")
        st.number_input(t("hp_kwh"), 100, 50000, step=100, key="hm_hp_kwh", help=t("hp_help"))
        st.checkbox(t("big_included"), key="hm_hp_inc", help=t("big_included_help"))

home = hh.read()
devices = home["devices"]

# ---- Production de l'année choisie ---------------------------------------------------------------
st.divider()
lat, lon = system["lat"], system["lon"]
y1, y2 = st.columns([1, 2])
year = y1.selectbox(t("ry_year"), range(pv.YEARS[1], pv.YEARS[0] - 1, -1), key="hm_year")
try:
    with st.spinner(t("loading_production")):
        made, source = hh.roof_year(system, year)
        temp = pv.temperature(lat, lon, year).to_numpy() if home["heat_pump"]["on"] else None
except ApiError as e:
    st.error(t("api_error", source=e.source, detail=e.detail), icon=":material/cloud_off:")
    st.stop()
hours = made.index
if source != "PVGIS" and year <= pv.PVGIS_LAST:
    st.warning(t("src_fallback"), icon=":material/cloud_off:")

near = None
try:
    with st.spinner(t("loading_station")):
        near = station.nearest(lat, lon, year)
        abbr = y2.selectbox(t("st_station"), list(near.index), key=hh.station_key(system), help=t("st_help"),
                            format_func=lambda a, n=near: f"{n.name[a]} · {n.km[a]:.0f} km · {n.alt[a]:.0f} m")
        pv_min = np.repeat(station.refine(made.to_numpy(), station.sun(abbr, year)), 60 // station.STEPS)
except ApiError:  # pas de mesure fine : on reste sur l'heure
    st.info(t("st_none"), icon=":material/schedule:")
    near = None
    pv_min = np.repeat(made.to_numpy(), 60)

# ---- Résultat ------------------------------------------------------------------------------------
cal = load.Calendar(hours)
parts, missing = load.simulate(cal, home, temp)
use = sum(parts.values())
r = balance(pv_min, use)
if missing > 1:
    st.warning(t("res_too_much", kwh=kwh(missing)), icon=":material/warning:")

st.markdown(f"### {t('res_headline', y=year, own=f'{r['own_share']:.0%}', sold=f'{1 - r['own_share']:.0%}')}")
m = st.columns(4)
m[0].metric(t("res_own"), f"{kwh(r['own'])} kWh")
m[1].metric(t("res_sold"), f"{kwh(r['sold'])} kWh")
m[2].metric(t("res_bought"), f"{kwh(r['bought'])} kWh")
m[3].metric(t("res_cover"), f"{r['cover']:.0%}", help=t("res_cover_help"))

fig = go.Figure()
bars = [t("res_bar_made", kwh=kwh(r["made"])), t("res_bar_used", kwh=kwh(r["used"]))]
for name, color, xs in ((t("res_own"), OWN, [r["own"], r["own"]]), (t("res_sold"), SOLD, [r["sold"], None]),
                        (t("res_bought"), BOUGHT, [None, r["bought"]])):
    fig.add_bar(y=bars, x=xs, name=name, orientation="h", marker=dict(color=color, line=dict(color="#0f1115", width=2)),
                hovertemplate=name + " : %{x:,.0f} kWh<extra></extra>")
style(fig, t("res_split"), None, 250)
fig.update_layout(barmode="stack", margin_t=80, legend=dict(y=1.02, yanchor="bottom", traceorder="normal"),
                  title=dict(y=0.97, yanchor="top"))
fig.update_yaxes(autorange="reversed", showgrid=False)
fig.update_xaxes(title="kWh")
st.plotly_chart(fig, width="stretch")

# Une journée, minute par minute
st.subheader(t("day_title"))
day = pick_day(made, year, "home")
i0 = np.flatnonzero(hours.date == day)
sl = slice(i0[0] * 60, (i0[-1] + 1) * 60)
p, u = pv_min[sl], use[sl]
x = pd.date_range(pd.Timestamp(day), periods=len(p), freq="min") if len(p) == 1440 else (
    hours[i0].tz_localize(None).repeat(60) + pd.to_timedelta(np.tile(np.arange(60), len(i0)), unit="min"))
own = np.minimum(p, u)
fig = go.Figure()
for name, color, v in ((t("res_own"), OWN, own), (t("res_sold"), SOLD, p - own), (t("res_bought"), BOUGHT, u - own)):
    fig.add_scatter(x=x, y=v, name=name, stackgroup="s", mode="lines", line=dict(width=0, shape="hv"), fillcolor=color,
                    hovertemplate="%{y:.2f} kW")
style(fig, t("day_chart", d=f"{day_label(day)} {year}", made=f"{p.sum() / 60:.1f}", used=f"{u.sum() / 60:.1f}"), "kW", 380)
fig.update_layout(hovermode="x unified", margin_t=80, legend=dict(y=1.02, yanchor="bottom", traceorder="normal"),
                  title=dict(y=0.98, yanchor="top"))
fig.update_xaxes(tickformat="%H:%M", dtick=3 * 3600 * 1000)
st.plotly_chart(fig, width="stretch")
st.caption(t("day_note"))

st.plotly_chart(net_heatmap(pd.Series(by_hour(pv_min) - by_hour(use), index=hours), year), width="stretch")

# Déplacer les gros postes à midi
labels = {"boiler": t("big_boiler"), "ev": t("big_ev"), **{("device", i): d["name"] for i, d in enumerate(devices)}}
gains = sorted(((v, k) for k, v in shift_gains(cal, home, parts, pv_min).items() if v >= 5), key=lambda g: -g[0])
if gains:
    st.subheader(t("sh_title"))
    st.markdown("\n".join("- " + t("sh_line", name=labels[k], kwh=kwh(v)) for v, k in gains[:5]))
    st.caption(t("sh_note"))

coarse = balance(np.repeat(made.to_numpy(), 60), np.repeat(by_hour(use), 60))["own_share"]
with st.expander(t("hyp_title"), icon=":material/fact_check:"):
    st.markdown(t("hyp_text", src=source, coarse=f"{coarse:.1%}", fine=f"{r['own_share']:.1%}")
                + ("\n" + t("hyp_station", name=near.name[abbr], km=f"{near.km[abbr]:.0f}") if near is not None else ""))
