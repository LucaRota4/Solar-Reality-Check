"""Comprendre : une journée à la maison, les appareils sous le soleil, l'été contre l'hiver et ce qu'on peut changer."""
from base64 import b64encode
from html import escape

import numpy as np
import plotly.graph_objects as go
import streamlit as st

import household as hh
import load
import prices
import pv
from balance import balance, best_plan
from charts import BOUGHT, OWN, SOLD, style
from http_cache import ApiError
from i18n import kwh, months, months_long, t, t_fixed
from planner import planner

ss = st.session_state
tr = t_fixed()
PRESENCE = {"pr_work": range(5), "pr_remote": (0, 1, 3), "pr_home": ()}

st.markdown(f'<div class="eyebrow">{t("nav_understand")}</div>', unsafe_allow_html=True)
st.title(t("un_title"))
st.markdown(f'<p class="lead">{t("un_lead")}</p>', unsafe_allow_html=True)

hh.init()
system = hh.roof_system()

# ---- Trois mots à connaître ------------------------------------------------------------------------
DRAWINGS = {
    "kw": '<path d="M8 22h34a12 12 0 0 1 12 12v6H42v-6H8z" fill="#8a8f99"/><path d="M22 22v-8M14 12h16" stroke="#8a8f99" stroke-width="5"/>'
          '<path class="drip" d="M48 44v44" stroke="#f2b632" stroke-width="7"/>',
    "kwh": '<path class="drip" d="M48 4v40" stroke="#f2b632" stroke-width="7"/><path d="M24 40h48l-6 48H30z" fill="#1d2129"/>'
           '<clipPath id="pail"><path d="M24 40h48l-6 48H30z"/></clipPath><rect class="fill" clip-path="url(#pail)" x="20" y="54" width="56" height="36" fill="#f2b632"/>'
           '<path d="M24 40h48l-6 48H30z" fill="none" stroke="#8a8f99" stroke-width="4"/>',
    "grid": '<path d="M8 50 30 30l22 20v34H8z" fill="#8d4b3b"/><path d="M30 30 52 50" stroke="#7fb0f3" stroke-width="5"/>'
            '<path d="M84 86V28M72 38h24M76 50h16" stroke="#8a8f99" stroke-width="4"/>'
            '<path class="drip" d="M54 52Q66 58 78 46" stroke="#e76624" stroke-width="5"/><path class="drip" d="M80 66Q66 80 54 74" stroke="#338ced" stroke-width="5"/>'}
MOTION = ("<style>.drip{stroke-dasharray:2 12;animation:d .9s linear infinite}@keyframes d{to{stroke-dashoffset:-28}}"
          ".fill{animation:f 5s ease-in-out infinite;transform-origin:48px 90px}@keyframes f{0%{transform:scaleY(.1)}80%,100%{transform:scaleY(1)}}"
          "@media(prefers-reduced-motion:reduce){.drip,.fill{animation:none}}</style>")


def drawing(d: str) -> str:  # en image : Streamlit retire les SVG écrits directement dans la page
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 92" fill="none" stroke-linecap="round">{MOTION}{d}</svg>'
    return f'<img alt="" src="data:image/svg+xml;base64,{b64encode(svg.encode()).decode()}">'


cards = "".join(f'<div class="word">{drawing(d)}<div><b>{t(f"un_{k}_t")}</b><p>{t(f"un_{k}")}</p></div></div>' for k, d in DRAWINGS.items())
st.html("""<style>
.words { display: grid; grid-template-columns: repeat(auto-fit, minmax(270px, 1fr)); gap: 14px; margin: 4px 0 10px; }
.word { display: flex; gap: 16px; align-items: flex-start; background: #14171c; border: 1px solid #2a2e36; border-radius: 14px; padding: 16px 18px; }
.word img { width: 72px; flex: none; } .word p { margin: 4px 0 0; color: #b9bcc4; font-size: .95rem; line-height: 1.5; }
</style>""" + f'<div class="words">{cards}</div>')

# ---- Le foyer, en une ligne ------------------------------------------------------------------------
st.header(t("un_day"))


def set_presence(key):
    if ss[key] in PRESENCE:
        hh.reset_table("presence", hh.presence_table(PRESENCE[ss[key]]))


c1, c2, c3, c4 = st.columns([2, 1.3, 1.7, 1])
c1.selectbox(t("hm_dwelling"), list(load.DWELLINGS), format_func=lambda k: tr(f"dw_{k}"), key="hm_dwelling",
             on_change=hh.dwelling_changed, help=t("hm_dwelling_help"))
c2.number_input(t("hm_annual"), 100, 100000, step=100, key="hm_annual", help=t("hm_annual_help"))
who = next((k for k, days in PRESENCE.items() if hh.current("presence").equals(hh.presence_table(days))), "un_custom")
who_key = f"cp_who-{ss.get('presence_ver', 0)}-{ss.lang}"
c3.selectbox(t("un_presence_now"), [*PRESENCE] + (["un_custom"] if who == "un_custom" else []), format_func=tr,
             index=[*PRESENCE, "un_custom"].index(who) if who != "un_custom" else 3, key=who_key, on_change=set_presence, args=(who_key,))
year = c4.selectbox(t("ry_year"), range(pv.YEARS[1], pv.YEARS[0] - 1, -1), key="hm_year")

home = hh.read()
try:
    with st.spinner(t("loading_production")):
        made, source = hh.roof_year(system, year)
        temp = pv.temperature(system["lat"], system["lon"], year).to_numpy() if home["heat_pump"]["on"] else None
        roof = hh.roof_minutes(system, made, year)
except ApiError as e:
    st.error(t("api_error", source=e.source, detail=e.detail), icon=":material/cloud_off:")
    st.stop()
cal = load.Calendar(made.index)
parts, missing = load.simulate(cal, home, temp)
if missing > 1:
    st.warning(t("res_too_much", kwh=kwh(missing)), icon=":material/warning:")

planner(cal, home, parts, roof, year)

# ---- Été contre hiver ------------------------------------------------------------------------------
use = sum(parts.values())
r = balance(roof, use)
month = cal.month[cal.minute_day]


def monthly(x):
    return np.bincount(month, x, 13)[1:] / 60


m_made, m_use, m_own = monthly(roof), monthly(use), monthly(np.minimum(roof, use))
hi, lo = int(m_made.argmax()), int(m_made.argmin())
summer, winter = m_use[4:9].mean(), m_use[[0, 1, 9, 10, 11]].mean()
names = months_long()
st.header(t("un_season"))
trend = "un_use_same" if abs(winter / summer - 1) < 0.2 else "un_use_winter" if winter > summer else "un_use_summer"
st.markdown(t("un_season_say", hi=names[hi], lo=names[lo], x=f"{m_made[hi] / max(m_made[lo], 1):.0f}", u=t(trend)))
machine = next((d for d in home["devices"] if d["icon"] == "wash"), max(home["devices"], key=lambda d: d["kwh"], default=None))
if machine:
    at_noon = (cal.minute_hour >= 11.5) & (cal.minute_hour < 13.5)
    a, b = (machine["kwh"] / max(roof[at_noon & (month == m + 1)].mean(), 0.01) * 60 for m in (hi, lo))
    st.markdown(t("un_wash_say", name=machine["name"], kwh=f"{machine['kwh']:.1f}", a=f"{a:.0f}", b=f"{b:.0f}", hi=names[hi], lo=names[lo]))
fig = go.Figure()
for name, color, v in ((t("cp_l_own"), OWN, m_own), (t("cp_l_bought"), BOUGHT, m_use - m_own), (t("cp_l_sold"), SOLD, m_own - m_made)):
    fig.add_bar(x=months(), y=v, name=name, customdata=np.abs(v), marker=dict(color=color, line=dict(color="#0f1115", width=2)),
                hovertemplate="%{customdata:,.0f} kWh")
style(fig, t("un_season_chart", y=year), "kWh", 380)
fig.update_layout(barmode="relative", hovermode="x unified", margin_t=80, legend=dict(y=1.02, yanchor="bottom", traceorder="normal"),
                  title=dict(y=0.98, yanchor="top"))
fig.add_hline(y=0, line_color="#c3c2b7", line_width=1)
top = max(m_use.max(), (m_made - m_own).max())
step = next((s for s in (50, 100, 200, 500, 1000, 2000, 5000) if top / s <= 4), 10000)
ticks = np.arange(-int(top // step) - 1, int(top // step) + 2) * step
fig.update_yaxes(tickvals=ticks, ticktext=[kwh(abs(x)) for x in ticks])
st.plotly_chart(fig, width="stretch")
st.caption(t("un_season_note"))

# ---- Ce qu'on peut changer --------------------------------------------------------------------------
st.header(t("un_change"))
plan = best_plan(cal, home, parts, roof)
gain = sum(x["gain"] for x in plan)
labels = {"boiler": t("big_boiler"), "ev": t("big_ev"), **{("device", i): d["name"] for i, d in enumerate(home["devices"])}}


def apply_plan():
    ss.cp_before = hh.current("devices"), ss.hm_boiler_start, ss.hm_ev_start
    rows = hh.device_rows()
    active = [x for x in rows if x["on"]]  # mêmes positions que home["devices"]
    for x in plan:
        if x["key"] == "boiler":
            ss.hm_boiler_start = hh.to_time(x["to"])
        elif x["key"] == "ev":
            ss.hm_ev_start = hh.to_time(x["to"])
        else:
            active[x["key"][1]]["times"] = [x["to"]]
    hh.reset_table("devices", hh.device_frame(rows))


def go_back():
    table, ss.hm_boiler_start, ss.hm_ev_start = ss.pop("cp_before")
    hh.reset_table("devices", table)


st.markdown(t("un_now", own=f"{r['cover']:.0%}"))
if plan:
    st.html('<div class="plan">' + "".join(
        f'<div><b>{escape(labels[x["key"]])}</b><span>{hh.clock(x["from"])} → <b>{hh.clock(x["to"])}</b></span>'
        f'<span class="up">{t("un_gain", kwh=kwh(x["gain"]))}</span></div>' for x in plan) + """</div><style>
.plan > div { display: grid; grid-template-columns: minmax(120px, 1.2fr) minmax(110px, 1fr) 2fr; gap: 12px; padding: 10px 14px; border-bottom: 1px solid #2a2e36; }
.plan .up { color: #2fcdae; font-weight: 600; } .plan { max-width: 760px; }</style>""")
    st.markdown(t("un_could", new=f"{(r['own'] + gain) / r['used']:.0%}", kwh=kwh(gain)))
    st.caption(t("un_apply_note"))
else:
    st.markdown(t("un_none"))
with st.container(horizontal=True):
    if plan:
        st.button(t("un_apply"), type="primary", icon=":material/wb_sunny:", on_click=apply_plan)
    if "cp_before" in ss:
        st.button(t("un_back"), icon=":material/undo:", on_click=go_back)

# ---- En francs, pour ceux qui veulent ---------------------------------------------------------------
with st.expander(t("un_money"), icon=":material/payments:"):
    try:
        ofs, place = prices.commune(system["lat"], system["lon"])
        buy, buy_help = prices.commune_buy(ofs), t("un_buy_commune", name=place)
    except ApiError:
        buy, buy_help = prices.BUY_DEFAULT, t("un_buy_swiss")
    sold = monthly(roof - np.minimum(roof, use))
    sell = round(prices.national_sell({q + 1: sold[q * 3:q * 3 + 3].sum() for q in range(4)}, system["kwp"]), 1)
    for k, v in (("hm_buy", buy), ("hm_sell", sell)):  # le prix par défaut suit la situation tant qu'on ne l'a pas corrigé
        if k not in ss or ss[k] == ss.get(f"{k}_auto"):
            ss[k] = v
        ss[f"{k}_auto"] = v
    p1, p2 = st.columns(2)
    p1.number_input(t("un_buy"), 0.0, 200.0, step=0.1, format="%.1f", key="hm_buy")
    p1.caption(buy_help)
    p2.number_input(t("un_sell"), 0.0, 200.0, step=0.1, format="%.1f", key="hm_sell")
    p2.caption(t("un_sell_help"))
    st.markdown(t("un_money_say", buy=f"{ss.hm_buy:.1f}", sell=f"{ss.hm_sell:.1f}"))
    saved, earned = r["own"] * ss.hm_buy / 100, r["sold"] * ss.hm_sell / 100
    for col, k, v in zip(st.columns(3), ("un_saved", "un_earned", "un_total"), (saved, earned, saved + earned)):
        col.metric(t(k), f"{kwh(v)} CHF")
    st.caption(t("un_money_note", y=year))

with st.expander(t("un_more"), icon=":material/fact_check:"):
    st.markdown(t("un_more_text", y=year, src=source))
    st.page_link("views/analysis.py", label=t("un_tech"), icon=":material/query_stats:")
