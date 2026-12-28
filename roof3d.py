"""Maquette 3D des pans dessinés, pour vérifier d'un coup d'œil les hauteurs et les pentes."""
import math

import plotly.graph_objects as go

import geo
from charts import INK, INK2
from i18n import orientation, t

ROOF, WALL = "#a78bfa", "#4a4f5a"


def model(faces: list[dict], points: dict) -> go.Figure:
    """faces : pans dessinés (name, pids, tilt, azimuth) ; points : id -> [lon, lat, hauteur]."""
    used = sorted({p for f in faces for p in f["pids"]})
    lon0, lat0 = points[used[0]][:2]
    k = math.cos(math.radians(lat0)) * geo.M_PER_DEG_LAT
    xyz = {p: ((points[p][0] - lon0) * k, (points[p][1] - lat0) * geo.M_PER_DEG_LAT, points[p][2]) for p in used}
    fig, owners = go.Figure(), {}
    for f in faces:
        pts = [xyz[p] for p in f["pids"]]
        tri = geo.triangles([p[:2] for p in pts])
        x, y, z = zip(*pts)
        i, j, m = zip(*tri) if tri else ((), (), ())
        fig.add_mesh3d(x=x, y=y, z=z, i=i, j=j, k=m, color=ROOF, opacity=0.9, flatshading=True, hoverinfo="text",
                       text=f"<b>{f['name']}</b><br>{f['tilt']:.0f}° · {orientation(f['azimuth'])}",
                       lighting=dict(ambient=0.55, diffuse=0.8, specular=0.05), lightposition=dict(x=2000, y=-4000, z=6000))
        x, y, z = zip(*pts, pts[0])
        fig.add_scatter3d(x=x, y=y, z=z, mode="lines", line=dict(color="#ffffff", width=4), hoverinfo="skip")
        for a, b in zip(f["pids"], f["pids"][1:] + f["pids"][:1]):
            owners.setdefault(frozenset((a, b)), []).append((a, b))
    if min(p[2] for p in xyz.values()) > 0.3:  # hauteurs comptées depuis le sol : on dessine les murs
        for sides in owners.values():
            if len(sides) == 1 and sides[0][0] != sides[0][1]:  # bord extérieur, pas une arête entre deux pans
                (xa, ya, za), (xb, yb, zb) = (xyz[p] for p in sides[0])
                fig.add_mesh3d(x=[xa, xb, xb, xa], y=[ya, yb, yb, ya], z=[za, zb, 0, 0], i=[0, 0], j=[1, 2], k=[2, 3],
                               color=WALL, opacity=0.35, hoverinfo="skip")
    x, y, z = zip(*xyz.values())
    fig.add_scatter3d(x=x, y=y, z=z, mode="markers+text", text=[f"<b>{p}</b> · {points[p][2]:.1f} m" for p in used],
                      textposition="top center", textfont=dict(color=INK, size=12), marker=dict(size=4, color="#ffffff"),
                      hoverinfo="skip")
    fig.add_scatter3d(x=[(min(x) + max(x)) / 2], y=[max(y) + 0.25 * max(max(x) - min(x), max(y) - min(y))], z=[min(z)], mode="text", text=[f"<b>{t('north')} ↑</b>"],
                      textfont=dict(color=INK2, size=13), hoverinfo="skip")
    hidden = dict(visible=False)
    fig.update_layout(height=430, margin=dict(l=0, r=0, t=0, b=0), showlegend=False, paper_bgcolor="rgba(0,0,0,0)",
                      uirevision="roof",  # garde l'angle de vue quand on change une hauteur
                      scene=dict(aspectmode="data", xaxis=hidden, yaxis=hidden, zaxis=hidden,
                                 camera=dict(eye=dict(x=0.6, y=-1.75, z=1.3), center=dict(x=0, y=0, z=-0.1))))
    return fig
