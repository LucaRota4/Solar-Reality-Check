"""Style commun des graphiques et section « année réelle » (choix de l'année, carte 365 jours × 24 h, journée)."""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from i18n import day_label, kwh, months, t, t_fixed

# Palette des graphiques (mode sombre) : encre, grille, séries
INK, INK2, MUTED, GRID, AXIS = "#f0efec", "#c3c2b7", "#898781", "#2c2c2a", "#383835"
BLUE, ORANGE = "#3987e5", "#d95926"
SOURCE_COLORS = {"PVGIS": BLUE, "Open-Meteo": ORANGE}
# Une seule teinte, du fond de page (rien) au plus clair (beaucoup)
HEAT = ["#14171c", "#0e3d7e", "#1757ac", "#2370cd", "#338ced", "#6aabf1", "#9dc8f7", "#cce3fd"]


def style(fig, title, ytitle, height=320):
    fig.update_layout(
        title=dict(text=title, font=dict(size=15, color=INK)),
        template="plotly_dark",
        height=height,
        margin=dict(l=8, r=8, t=44, b=8),
        font=dict(family="Inter, system-ui, -apple-system, Segoe UI, sans-serif", color=INK2, size=13),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        legend=dict(orientation="h", x=0, y=1.12, font=dict(color=INK2)),
        hoverlabel=dict(bgcolor="#1a1a19", font_color=INK, bordercolor="#383835"),
        bargap=0.3,
        barcornerradius=4,
    )
    fig.update_yaxes(title=ytitle, gridcolor=GRID, zeroline=False, linecolor=AXIS, tickfont_color=MUTED)
    fig.update_xaxes(showgrid=False, linecolor=AXIS, tickfont_color=MUTED)
    return fig


def year_heatmap(s: pd.Series, year: int) -> go.Figure:
    """Une colonne par jour, une ligne par heure."""
    grid = s.groupby([s.index.hour, s.index.date]).mean().unstack()  # moyenne : l'heure doublée en octobre
    days = list(grid.columns)
    labels = [[day_label(d) for d in days]] * len(grid)
    fig = go.Figure(go.Heatmap(
        x=days, y=grid.index, z=grid.values, customdata=labels, colorscale=HEAT, zmin=0,
        hovertemplate="%{customdata}, %{y} h : <b>%{z:.1f} kWh</b><extra></extra>",
        colorbar=dict(title="kWh/h", thickness=10, outlinewidth=0, tickfont_color=MUTED)))
    style(fig, t("c_heatmap", y=year), None, 360)
    fig.update_yaxes(tickvals=[0, 6, 12, 18], ticktext=["0 h", "6 h", "12 h", "18 h"], showgrid=False,
                     autorange="reversed")
    fig.update_xaxes(tickvals=[pd.Timestamp(year, m, 15) for m in range(1, 13)], ticktext=months())
    return fig


def real_year(hourly: pd.Series, sources: dict[int, str]):
    """Section « année réelle » : l'utilisateur choisit l'année, puis une journée de cette année."""
    tr = t_fixed()
    years = sorted(sources, reverse=True)
    st.subheader(t("ry_title"))
    st.markdown(t("ry_intro"))

    c1, c2, c3 = st.columns([1, 1, 1])
    year = c1.selectbox(t("ry_year"), years, key="real_year")
    s = hourly[hourly.index.year == year]
    totals = hourly.groupby(hourly.index.year).sum()
    c2.metric(t("m_year", y=year), f"{kwh(s.sum())} kWh", f"{s.sum() / totals.mean() - 1:+.0%} "
              + t("ry_vs", a=min(years), b=max(years)), delta_color="off")
    c3.metric(t("ry_source"), sources[year])

    st.plotly_chart(year_heatmap(s, year), width="stretch")
    st.caption(t("ry_heat_note"))

    # Une journée : la plus ensoleillée, la médiane ou la plus grise du mois, ou une date précise
    d1, d2 = st.columns([1, 2])
    month = d1.selectbox(t("ry_month"), range(1, 13), index=5, format_func=lambda m, names=months(): names[m - 1],
                         key="real_month")
    kind = d2.segmented_control(t("ry_day"), ["day_sunny", "day_typical", "day_grey", "day_date"], format_func=tr,
                                default="day_typical", key="real_day") or "day_typical"
    in_month = s[s.index.month == month]
    daily = in_month.groupby(in_month.index.date).sum().sort_values()
    if kind == "day_date":
        first, last = min(daily.index), max(daily.index)
        day = d2.date_input(t("day_date"), first, min_value=first, max_value=last, format="DD.MM.YYYY",
                            key=f"real_date-{year}-{month}")
    else:
        day = daily.index[{"day_grey": 0, "day_typical": len(daily) // 2, "day_sunny": -1}[kind]]
    one = s[s.index.date == day]
    fig = go.Figure(go.Bar(x=one.index.hour, y=one.values, marker_color=BLUE,
                           hovertemplate="%{x} h : %{y:.2f} kWh<extra></extra>"))
    style(fig, f"{day_label(day)} {year} · {one.sum():.1f} kWh", t("y_hour"), 280)
    # Même échelle pour tous les jours de l'année : on voit vraiment la différence entre soleil et grisaille
    fig.update_yaxes(range=[0, s.max() * 1.05])
    fig.update_xaxes(tickvals=list(range(0, 24, 3)), ticktext=[f"{h} h" for h in range(0, 24, 3)], range=[-0.5, 23.5])
    st.plotly_chart(fig, width="stretch")

    fig = go.Figure()
    for name in dict.fromkeys(sources.values()):
        ys = [y for y in sorted(sources) if sources[y] == name]
        fig.add_bar(x=[str(y) for y in ys], y=totals[ys], name=name, marker_color=SOURCE_COLORS[name],
                    hovertemplate="%{x} : %{y:,.0f} kWh<extra>" + name + "</extra>")
    style(fig, t("c_yearly"), t("y_year"), 280)
    fig.update_layout(showlegend=len(set(sources.values())) > 1)
    fig.update_xaxes(type="category", categoryorder="category ascending")
    st.plotly_chart(fig, width="stretch")
    if len(set(sources.values())) > 1:
        st.caption(t("ry_mixed"))


def source_help():
    with st.expander(t("src_diff_title"), icon=":material/help:"):
        st.markdown(t("src_diff"))
