"""Estimation solaire : adresse -> toit -> pans équipés -> production annuelle."""
import datetime as dt
import math
import re

import folium
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from branca.element import MacroElement
from jinja2 import Template
from folium.plugins import Draw
from streamlit_folium import st_folium

from search_box import address_box

import geo
import pv
import roof3d
import shade
from charts import BLUE, real_year, shade_heatmap, source_help, style
from http_cache import ApiError
from i18n import kwh, klass, lang, months, orientation, t, t_fixed

# Carte : pans équipés en bleu, aptitude en rampe chaude (faible -> excellente)
PANEL = "#3987e5"
CLASS_COLORS = {1: "#d9d6cc", 2: "#e9cf8e", 3: "#e0a35a", 4: "#c96f3b", 5: "#9c4424"}
SWISSIMAGE = "https://wmts.geo.admin.ch/1.0.0/ch.swisstopo.swissimage/default/current/3857/{z}/{x}/{y}.jpeg"
OSM_PLAN = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"  # plan avec rues et numéros de maison
MAP_HEIGHT = 580
SWISS_CENTER, SWISS_ZOOM = (46.82, 8.23), 8
OBSTACLE = "#ff8c1a"
CUSTOM = "#a78bfa"  # pans dessinés à la main
TREE, NEIGHBOUR = "#3fae5a", "#c9ccd3"  # arbres et bâtiments voisins
STEP = 0.25  # pas du décalage des panneaux, en m
# Petits formats du commerce : largeur, longueur (m), puissance (Wc). MegaSlate II de 3S (Suisse), module de toiture
# intégré, https://solarchitecture.ch/product-3s-megaslate-ii/
SMALL_PANELS = {"L": (0.875, 1.300, 195), "Q": (0.720, 1.300, 155), "M": (0.875, 0.985, 145), "S": (0.720, 0.985, 115)}
SMALL_GAIN = 1.2  # un petit format ne remplace le panneau choisi que s'il apporte au moins 20 % de puissance en plus
OBSTACLE_PRESETS = {"obst_velux": (0.78, 1.40), "obst_chimney": (0.6, 0.6)}  # largeur, longueur dans la pente


class Compass(MacroElement):
    """Boussole (nord en haut) dans le coin supérieur droit de la carte."""

    _template = Template("""
{% macro script(this, kwargs) %}
var compass = L.control({position: 'topright'});
compass.onAdd = function () {
  var d = L.DomUtil.create('div');
  // Pas de fond : une ombre portée suffit à rester lisible sur la vue aérienne comme sur le plan
  d.style.cssText = 'filter:drop-shadow(0 1px 2px rgba(0,0,0,.85)) drop-shadow(0 0 4px rgba(0,0,0,.5));'
    + 'pointer-events:none;';
  d.innerHTML = '<svg width="58" height="72" viewBox="0 0 34 42" aria-label="N">'
    + '<text x="17" y="10" text-anchor="middle" font-size="11" font-weight="700" fill="#ffffff" '
    + 'font-family="Inter, sans-serif">N</text>'
    + '<polygon points="17,13 23,27 17,24.5 11,27" fill="#e4572e" stroke="#ffffff" stroke-width=".6"/>'
    + '<polygon points="17,41 23,27 17,29.5 11,27" fill="#f0efec" stroke="#ffffff" stroke-width=".6"/></svg>';
  return d;
};
compass.addTo({{ this._parent.get_name() }});
{% endmacro %}
""")


class DragEnd(MacroElement):
    """Marqueurs déplaçables : quand on en lâche un, ou quand on valide la hauteur saisie dans son champ, déclenche
    un « clic » sur le marqueur. streamlit-folium renvoie à Python la position et l'infobulle du dernier objet
    cliqué : on y ajoute un texte caché (« @drag », et « @h:id:valeur » pour une hauteur) pour distinguer ces
    gestes d'un vrai clic, puis on remet l'infobulle d'origine."""

    _template = Template("""
{% macro script(this, kwargs) %}
{{ this._parent.get_name() }}.eachLayer(function (l) {
  if (!(l instanceof L.Marker)) return;
  function emit(m, extra) {
    var tt = m.getTooltip();
    if (!tt) return;
    var orig = tt.getContent();
    m.setTooltipContent(orig + extra + '<span style="display:none">@drag</span>');
    m.fire('click', {latlng: m.getLatLng(), sourceTarget: m, target: m});
    m.setTooltipContent(orig);
  }
  if (l.options.draggable) l.on('dragend', function (e) { emit(e.target, ''); });
  l.on('add', function () {  // champ de hauteur à côté du point
    (l._icon ? l._icon.querySelectorAll('input') : []).forEach(function (inp) {
    ['mousedown', 'touchstart', 'click', 'dblclick', 'keydown', 'keyup', 'wheel'].forEach(function (ev) {
      L.DomEvent.on(inp, ev, L.DomEvent.stopPropagation);  // ni glissement du point ni de la carte en tapant
    });
    inp.addEventListener('keydown', function (e) { if (e.key === 'Enter') inp.blur(); });
    inp.addEventListener('change', function () {
      if (inp.value === '' || isNaN(parseFloat(inp.value))) return;
      var d = inp.dataset;  // côté d'un pan, taille d'un obstacle, ou hauteur d'un point
      var tag = d.side ? '@s:' + d.side : d.ob ? '@b:' + d.ob : '@h:' + d.pid;
      emit(l, '<span style="display:none">' + tag + ':' + parseFloat(inp.value) + '</span>');
    });
    });
  });
});
{% endmacro %}
""")


class HoverReveal(MacroElement):
    """Révèle au survol les marqueurs d'un pan dessiné (points, hauteurs, côtés, poignée) ou d'un obstacle : ils
    existent tous mais restent cachés (classe « hv »). `groups` : identifiant du groupe -> contour [[lat, lng], ...] ;
    les marqueurs du groupe portent la classe « g-<identifiant> ». Le survol est calculé sur la position de la souris
    (le contour n'a pas besoin d'être cliquable, donc le tracé d'un nouveau pan n'est pas gêné). Les marqueurs restent
    visibles tant qu'on les survole, qu'on en déplace un, ou qu'on tape dans un champ de hauteur."""

    _template = Template("""
{% macro script(this, kwargs) %}
(function () {
  var map = {{ this._parent._parent.get_name() }};
  var root = map.getContainer(), doc = root.ownerDocument;
  if (!doc.getElementById('hv-css')) {
    var css = doc.createElement('style'); css.id = 'hv-css';
    css.textContent = '.hv{opacity:0;pointer-events:none!important;transition:opacity .12s}'
      + '.hv.hv-on{opacity:1;pointer-events:auto!important}'
      + '.tt-void{display:none!important}'  // bulle vide des champs de côtés
      + '.leaflet-tooltip{opacity:0!important;transition:opacity .15s}'  // les bulles ne s'affichent qu'après 2 s d'immobilité
      + '.leaflet-tooltip.tt-on{opacity:1!important}';
    doc.head.appendChild(css);
  }
  var old = window.__hv;  // la couche est recréée à chaque mise à jour : on retire les anciens écouteurs
  if (old) {
    map.off('mousemove', old.move); map.off('draw:drawstart', old.ds); map.off('draw:drawstop', old.dp);
    root.removeEventListener('mouseover', old.over, true); root.removeEventListener('mousedown', old.down, true);
    doc.removeEventListener('mouseup', old.up, true); clearTimeout(old.s.timer);
    root.removeEventListener('mousemove', old.tt, true); clearTimeout(old.tts.timer);
  }
  var groups = {{ this.groups|tojson }};
  // un tracé peut être en cours quand la couche est recréée : les poignées doivent rester cachées
  var s = {cur: null, timer: null, busy: false, drawing: !!(old && old.s.drawing)};
  function show(g) {
    s.cur = g;
    root.querySelectorAll('.hv').forEach(function (el) { el.classList.toggle('hv-on', el.classList.contains('g-' + g)); });
  }
  function hide() {
    s.cur = null;
    root.querySelectorAll('.hv-on').forEach(function (el) { el.classList.remove('hv-on'); });
  }
  function inside(ring, lat, lng) {
    var c = false;
    for (var i = 0, j = ring.length - 1; i < ring.length; j = i++) {
      var yi = ring[i][0], xi = ring[i][1], yj = ring[j][0], xj = ring[j][1];
      if (((yi > lat) !== (yj > lat)) && (lng < (xj - xi) * (lat - yi) / (yj - yi) + xi)) c = !c;
    }
    return c;
  }
  function schedule() {
    if (s.timer) return;
    s.timer = setTimeout(function () {
      s.timer = null;
      var a = doc.activeElement;
      if (s.busy || (a && a.closest && a.closest('.hv'))) { schedule(); return; }
      hide();
    }, 400);
  }
  function move(e) {
    if (s.drawing) return;
    var hit = null;
    for (var g in groups) { if (inside(groups[g], e.latlng.lat, e.latlng.lng)) { hit = g; break; } }
    if (hit) { clearTimeout(s.timer); s.timer = null; if (hit !== s.cur) show(hit); }
    else if (s.cur) schedule();
  }
  function over(e) {
    if (s.cur && e.target.closest && e.target.closest('.hv')) { clearTimeout(s.timer); s.timer = null; }
  }
  function down(e) { if (e.target.closest && e.target.closest('.hv')) s.busy = true; }
  function up() { s.busy = false; }
  function ds() { s.drawing = true; hide(); }
  function dp() { s.drawing = false; }
  map.on('mousemove', move); map.on('draw:drawstart', ds); map.on('draw:drawstop', dp);
  root.addEventListener('mouseover', over, true); root.addEventListener('mousedown', down, true);
  doc.addEventListener('mouseup', up, true);
  var tts = {timer: null};  // bulles d'info : cachées dès que la souris bouge, affichées après 2 s sans bouger
  function tt() {
    clearTimeout(tts.timer);
    root.querySelectorAll('.leaflet-tooltip.tt-on').forEach(function (el) { el.classList.remove('tt-on'); });
    tts.timer = setTimeout(function () {
      root.querySelectorAll('.leaflet-tooltip').forEach(function (el) { el.classList.add('tt-on'); });
    }, 2000);
  }
  root.addEventListener('mousemove', tt, true);
  window.__hv = {move: move, ds: ds, dp: dp, over: over, down: down, up: up, s: s, tt: tt, tts: tts};
})();
{% endmacro %}
""")

    def __init__(self, groups):
        super().__init__()
        self._name = "HoverReveal"
        self.groups = groups


class DrawHelper(MacroElement):
    """Mode dessin : gros boutons « Tracer un pan », consignes traduites, et effacement du tracé de l'outil une fois
    que l'application l'a lu (sinon il faudrait recréer la carte à chaque pan)."""

    _template = Template("""
{% macro script(this, kwargs) %}
(function () {
  var map = {{ this._parent._parent.get_name() }}, x = {{ this.texts|tojson }}, root = map.getContainer();
  var seen = {{ this.seen|tojson }};
  map.__traces = (map.__traces || []).filter(function (tr) {
    var c = tr.toGeoJSON().geometry.coordinates[0].slice(0, -1);
    var known = seen.some(function (r) {
      return r.length === c.length && r.every(function (q, i) {
        return Math.abs(q[0] - c[i][0]) < 2e-6 && Math.abs(q[1] - c[i][1]) < 2e-6; });
    });
    if (!known) return true;  // l'application ne l'a pas encore lu : l'effacer maintenant ferait perdre le pan
    map.eachLayer(function (g) { if (g.removeLayer && g.hasLayer && g.hasLayer(tr)) g.removeLayer(tr); });
    map.removeLayer(tr);
    return false;
  });
  if (map.__helper || !L.drawLocal) return;
  map.__helper = true;
  var h = L.drawLocal.draw.handlers;
  h.polygon.tooltip.start = x.start; h.polygon.tooltip.cont = x.cont; h.polygon.tooltip.end = x.end;
  h.rectangle.tooltip.start = x.rect; h.simpleshape.tooltip.end = x.release;
  L.drawLocal.draw.toolbar.actions.text = x.cancel; L.drawLocal.draw.toolbar.undo.text = x.undo;
  L.drawLocal.draw.toolbar.finish.text = x.finish;
  map.on('draw:created', function (e) { map.__traces.push(e.layer); });
  var c = L.control({position: 'topright'});
  c.onAdd = function () {
    var d = L.DomUtil.create('div');
    [['polygon', x.face, '#a78bfa'], ['rectangle', x.rectangle, '#e8e9ec']].forEach(function (b) {
      var el = L.DomUtil.create('button', '', d);
      el.type = 'button'; el.textContent = b[1]; el.dataset.draw = b[0];
      el.style.cssText = 'display:block;width:100%;margin:0 0 6px;padding:9px 14px;border:0;border-radius:7px;cursor:pointer;'
        + 'font:600 13px Inter,system-ui,sans-serif;color:#14171c;box-shadow:0 1px 5px rgba(0,0,0,.6);background:' + b[2];
      el.onclick = function () { var a = root.querySelector('.leaflet-draw-draw-' + b[0]); if (a) a.click(); };
    });
    L.DomEvent.disableClickPropagation(d);
    return d;
  };
  c.addTo(map);
})();
{% endmacro %}
""")

    def __init__(self, seen):
        """seen : contours déjà transformés en pans."""
        super().__init__()
        self._name = "DrawHelper"
        self.seen = [list(map(list, ring)) for ring in sorted(seen)]
        self.texts = {k: t(f"dh_{k}") for k in ("face", "rectangle", "start", "cont", "end", "rect", "release", "cancel",
                                                "undo", "finish")}


class Legend(MacroElement):
    """Légende en bas à gauche : couleur de l'aptitude du toit (cadastre solaire), pans équipés, obstacles."""

    _template = Template("""
{% macro script(this, kwargs) %}
var legend = L.control({position: 'bottomleft'});
legend.onAdd = function () {
  var d = L.DomUtil.create('div');
  d.style.cssText = 'background:rgba(20,23,28,.88);color:#f0efec;padding:8px 11px;border-radius:6px;'
    + 'font:12px/1.55 Inter,system-ui,sans-serif;box-shadow:0 1px 4px rgba(0,0,0,.5);';
  d.innerHTML = {{ this.html|tojson }};
  return d;
};
legend.addTo({{ this._parent.get_name() }});
{% endmacro %}
""")

    def __init__(self, items, title):
        super().__init__()
        self._name = "Legend"
        row = ('<div><span style="display:inline-block;width:12px;height:12px;border-radius:2px;margin-right:7px;'
               'vertical-align:-1px;background:{c};border:1px solid rgba(255,255,255,.6)"></span>{label}</div>')
        self.html = (f'<div style="font-weight:600;margin-bottom:2px">{title}</div>'
                     + "".join(row.format(c=c, label=label) for c, label in items))


def base_map(center, zoom, legend=True, draw=False, bounds=None):
    """Carte limitée à la Suisse : vue aérienne swisstopo (par défaut) ou plan avec rues et numéros,
    au choix dans la carte. Boussole, sans échelle."""
    fmap = folium.Map(location=center, zoom_start=zoom, min_zoom=7, max_zoom=23, tiles=None, control_scale=False,
                      max_bounds=True, min_lat=45.4, max_lat=48.2, min_lon=5.4, max_lon=11.0)
    folium.TileLayer(SWISSIMAGE, attr="© swisstopo", name=t("map_satellite"), max_native_zoom=20,
                     max_zoom=23).add_to(fmap)
    folium.TileLayer(OSM_PLAN, attr="© OpenStreetMap", name=t("map_plan"), max_native_zoom=19,
                     max_zoom=23, show=False).add_to(fmap)
    folium.LayerControl(position="topleft", collapsed=False).add_to(fmap)
    Compass().add_to(fmap)
    if draw:  # polygones et rectangles seulement, sans les boutons d'édition ni de suppression
        Draw(draw_options={"polyline": False, "circle": False, "marker": False, "circlemarker": False,
                           "polygon": {"shapeOptions": {"color": CUSTOM}, "showLength": True, "metric": True}, "rectangle": {"shapeOptions": {"color": CUSTOM}}},
             edit_options={"edit": False, "remove": False}).add_to(fmap)
    if bounds:
        fmap.fit_bounds(bounds, padding=(30, 30))
    if legend:
        items = [(CLASS_COLORS[k], klass(k)) for k in range(1, 6)]
        Legend(items + [(PANEL, t("legend_panels")), (OBSTACLE, t("legend_obstacle"))],
               t("col_class")).add_to(fmap)
    return fmap


@st.cache_data(show_spinner=False)
def search(text):
    return geo.search_address(text)


@st.cache_data(show_spinner=False)
def roofs(lat, lon, radius=50):
    return geo.roofs_around(lat, lon, radius)


def fail(e: ApiError):
    st.error(t("api_error", source=e.source, detail=e.detail), icon=":material/cloud_off:")
    st.stop()


def fit_panels(width, length, pw, pl, margin, gap=0.02):
    """Nombre de panneaux sur un pan rectangulaire, en portrait ou en paysage (le meilleur des deux)."""
    w, l = width - 2 * margin, length - 2 * margin
    if w <= 0 or l <= 0:
        return 0
    n = lambda a, b: math.floor((w + gap) / (a + gap)) * math.floor((l + gap) / (b + gap))  # noqa: E731
    return max(n(pw, pl), n(pl, pw))


# ---- En-tête et adresse -----------------------------------------------------------------------
st.markdown(f'<div class="eyebrow">{t("nav_estimate")}</div>', unsafe_allow_html=True)
st.title(t("est_title"))
st.markdown(f'<p class="lead">{t("est_intro")}</p>', unsafe_allow_html=True)


CUSTOM_ID0 = 10**9  # identifiants des pans dessinés (les pans du cadastre sont bien plus petits)
store = st.session_state.setdefault("face_store", {})  # tous les pans chargés depuis le début (id -> pan)
custom = st.session_state.setdefault("custom_faces", [])  # pans dessinés à la main
seen_drawings = st.session_state.setdefault("seen_drawings", set())
st.session_state.setdefault("sel_faces", [])  # pans choisis (ids), dans l'ordre du choix
st.session_state.setdefault("cells_loaded", set())  # cases de 100 m dont les toits sont chargés
st.session_state.setdefault("show_panels", False)  # les panneaux ne sont posés qu'après « Suivant »
st.session_state.setdefault("obstacles", [])  # {lon, lat, w, l, face_id, kind}
st.session_state.setdefault("epoch", 0)  # change quand il faut recréer la carte (efface le tracé en cours)
st.session_state.setdefault("custom_n", 0)
st.session_state.setdefault("obst_n", 0)
st.session_state.setdefault("around", [])  # arbres et bâtiments voisins {uid, kind, lon, lat, h, dz, ...}
st.session_state.setdefault("around_n", 0)
st.session_state.setdefault("active_face", None)  # pan dessiné en cours de modification : lui seul a ses poignées
st.session_state.setdefault("active_obst", None)  # obstacle en cours de modification
st.session_state.setdefault("manual", {})  # pan -> panneaux posés à la main [{id, lon, lat, land}]
st.session_state.setdefault("manual_n", 0)
st.session_state.setdefault("manual_fmt", {})  # pan à la main -> format de ses panneaux
st.session_state.setdefault("manual_pending", set())  # pans à passer à la main au prochain calcul
st.session_state.setdefault("new_orient", "same")
st.session_state.setdefault("points", {})  # points partagés des pans dessinés : id -> [lon, lat, hauteur]
st.session_state.setdefault("point_n", 0)
st.session_state.setdefault("z_ver", 0)  # change quand le programme (et non l'utilisateur) modifie des hauteurs
st.session_state.setdefault("shifts", {})  # face_id -> décalage (s, d) en m du champ de panneaux


def valid_bounds(b) -> bool:
    """Vue de la carte renvoyée par le composant : vide ou à None tant que la carte n'est pas affichée."""
    try:
        return all(isinstance(b[k][c], (int, float)) for k in ("_southWest", "_northEast") for c in ("lat", "lng"))
    except (TypeError, KeyError):
        return False


def load_cells(bounds, limit=4) -> int:
    """Charge les toits des cases de 100 m qui recouvrent la vue de la carte (au plus `limit` par tour).
    Renvoie le nombre de cases chargées."""
    sw, ne = bounds["_southWest"], bounds["_northEast"]
    todo = [c for c in geo.cells_in_view(sw["lat"], sw["lng"], ne["lat"], ne["lng"])
            if c not in st.session_state.cells_loaded][:limit]
    for c in todo:
        try:
            store.update({f["id"]: f for f in roofs(*geo.cell_center(c), 55)})
        except ApiError as e:
            fail(e)
        st.session_state.cells_loaded.add(c)
    return len(todo)


def handle_click(out, tool) -> bool:
    """Clic sur la carte, selon l'outil : ajouter/retirer un pan (de n'importe quel bâtiment), poser ou
    supprimer un obstacle. True si quelque chose a changé."""
    click = (out or {}).get("last_clicked")
    if not click or tool == "draw":  # en mode dessin, les clics sont les sommets du polygone
        return False
    pos = (round(click["lat"], 7), round(click["lng"], 7))
    if st.session_state.get("last_click") == pos:  # clic déjà traité lors d'une exécution précédente
        return False
    st.session_state.last_click = pos
    c_lat, c_lon = pos
    find = lambda: next((f for f in store.values() if geo.contains(f["ring"], c_lon, c_lat)), None)  # noqa: E731
    hit = find()
    if tool == "faces":
        if hit is None:  # toit pas encore chargé : on charge les toits autour du clic
            try:
                store.update({f["id"]: f for f in roofs(c_lat, c_lon)})
            except ApiError as e:
                fail(e)
            hit = find()
            if hit is None:
                st.toast(t("click_no_roof"), icon=":material/roofing:")
                return False
            if not st.session_state.get("loc"):
                st.session_state.loc = {"lat": c_lat, "lon": c_lon}
        if hit["building_id"] == -1:  # pan dessiné : géré dans le panneau de dessin
            return False
        sel = st.session_state.sel_faces
        if hit["id"] in sel:  # un second clic retire le pan
            sel.remove(hit["id"])
        else:
            sel.append(hit["id"])
        return True
    if tool == "panels":  # ajoute un panneau à l'endroit cliqué (le pan passe à la main au besoin)
        if hit is None or hit["id"] not in fe_by_id:
            st.toast(t("click_no_panel_face"), icon=":material/solar_power:")
            return False
        fid = hit["id"]
        if fid not in st.session_state.manual:
            make_manual(fid)
        have = st.session_state.manual[fid]
        mode = st.session_state.new_orient  # « comme les voisins » : l'orientation la plus fréquente sur ce pan
        land = (sum(p["land"] for p in have) * 2 > len(have)) if mode == "same" and have else mode == "landscape"
        pos = panel_position(fid, c_lon, c_lat, land)
        if pos is None:
            st.toast(t("panel_invalid"), icon=":material/block:")
            return True  # le pan est passé à la main : on redessine
        st.session_state.manual_n += 1
        st.session_state.manual[fid].append({"id": st.session_state.manual_n, "lon": pos[0], "lat": pos[1], "land": land})
        return True
    if tool in ("tree", "bld"):
        return add_around(tool, c_lon, c_lat, hit)
    if tool == "add":
        for ob in reversed(st.session_state.obstacles):  # clic sur un obstacle existant : il devient l'actif
            if ob["face_id"] in store and geo.contains(geo.obstacle_rect(store[ob["face_id"]], ob), c_lon, c_lat):
                st.session_state.active_obst = ob["uid"]
                return True
        if hit is None:
            st.toast(t("click_no_face"), icon=":material/roofing:")
            return False
        st.session_state.active_obst = st.session_state.obst_n + 1
        st.session_state.obstacles.append({"lon": c_lon, "lat": c_lat, "w": st.session_state.obst_w,
                                           "l": st.session_state.obst_l, "face_id": hit["id"],
                                           "kind": st.session_state.obst_kind, "uid": st.session_state.obst_n + 1})
        st.session_state.obst_n += 1
        return True
    if tool != "del":
        return False
    obstacles = st.session_state.obstacles  # le dernier posé qui contient le clic
    for ob in reversed(obstacles):
        if geo.contains(geo.obstacle_rect(store[ob["face_id"]], ob), c_lon, c_lat):
            obstacles.remove(ob)
            return True
    for o in st.session_state.around:  # arbre sous le clic
        if o["kind"] == "tree" and geo.dist_m(o["lon"], o["lat"], c_lon, c_lat) <= o["d"] / 2:
            remove_around(o["uid"])
            return True
    st.toast(t("click_no_obstacle"), icon=":material/roofing:")
    return False


def add_around(kind, lon, lat, hit) -> bool:
    """Pose un arbre à l'endroit cliqué, ou ajoute le bâtiment voisin cliqué (son contour vient du cadastre)."""
    new = {"kind": kind, "lon": lon, "lat": lat}
    if kind == "tree":
        new |= {"h": 15.0, "d": 8.0, "evergreen": False}
    else:
        if hit is None:  # toit pas encore chargé
            try:
                store.update({f["id"]: f for f in roofs(lat, lon)})
            except ApiError as e:
                fail(e)
            hit = next((f for f in store.values() if geo.contains(f["ring"], lon, lat)), None)
        new |= {"h": 8.0, "w": 10.0, "l": 10.0, "rot": 0, "rings": None}
        if hit is not None:
            b = hit["building_id"]
            if b == -1 or any(f["building_id"] == b for f in bfaces):
                st.toast(t("ar_own"), icon=":material/home:")
                return False
            if any(o.get("building") == b for o in st.session_state.around):
                return False
            rings = [geo.simplify(f["ring"]) for f in store.values() if f["building_id"] == b]
            pts = [p for r in rings for p in r]
            new |= {"rings": rings, "building": b, "lon": sum(p[0] for p in pts) / len(pts), "lat": sum(p[1] for p in pts) / len(pts)}
    st.session_state.around_n += 1
    here, home = shade.ground_height(new["lat"], new["lon"]), shade.ground_height(loc["lat"], loc["lon"])
    new |= {"uid": st.session_state.around_n, "dz": round(here - home, 1) if here is not None and home is not None else 0.0}
    st.session_state.around.append(new)
    return True


def remove_around(uid):
    st.session_state.around[:] = [o for o in st.session_state.around if o["uid"] != uid]


def around_rings(o):
    """Contours (lon, lat) d'un bâtiment voisin : ceux du cadastre, ou un rectangle réglé à la main."""
    if o["rings"]:
        return o["rings"]
    a, (_, back) = math.radians(o["rot"]), shade.local(o["lon"], o["lat"])
    return [[list(back(x * math.cos(a) + y * math.sin(a), y * math.cos(a) - x * math.sin(a)))
             for x, y in ((-o["w"] / 2, -o["l"] / 2), (o["w"] / 2, -o["l"] / 2), (o["w"] / 2, o["l"] / 2), (-o["w"] / 2, o["l"] / 2))]]


SNAP_M = 0.6  # rayon d'aimantation des coins entre pans dessinés, en m


def new_point(lon, lat, z) -> int:
    st.session_state.point_n += 1
    st.session_state.points[st.session_state.point_n] = [lon, lat, round(float(z), 2)]
    return st.session_state.point_n


def sync_custom():
    """Contour, hauteurs, inclinaison et orientation des pans dessinés, relus depuis leurs points : un point
    partagé entre deux pans n'a qu'une position et qu'une hauteur."""
    pts = st.session_state.points
    for f in custom:
        if "pids" not in f:  # pan d'une ancienne session : on crée ses points
            f["pids"] = [new_point(x, y, z) for (x, y), z in zip(f["ring"], f["z"])]
        f["ring"] = [[pts[p][0], pts[p][1]] for p in f["pids"]]
        f["z"] = [pts[p][2] for p in f["pids"]]
        f["tilt"], az = geo.plane_tilt_azimuth(f["ring"], f["z"])
        if az is not None:
            f["azimuth"] = az
        f["area"] = geo.ring_area(f["ring"]) / max(math.cos(math.radians(f["tilt"])), 0.2)


def nearest_point(lon, lat, exclude=()):
    """Point existant à moins de SNAP_M (le plus proche), hors `exclude`."""
    best = None
    for pid, (x, y, _) in st.session_state.points.items():
        d = geo.dist_m(lon, lat, x, y)
        if pid not in exclude and d <= SNAP_M and (best is None or d < best[0]):
            best = (d, pid)
    return best[1] if best else None


def neighbor_z(lon, lat, exclude=(), main=None, drawn_only=False):
    """Hauteur du toit voisin au point (lon, lat) : les pans dessinés d'abord (hauteurs réglées à la main), puis le
    pan du cadastre sous le tracé, puis les autres. None s'il n'y a pas de toit à cet endroit."""
    for f in custom:
        if f["id"] not in exclude and geo.contains(f["ring"], lon, lat):
            return geo.fit_plane_z(f["ring"], f["z"], lon, lat)
    if drawn_only:
        return None
    for f in ([main] if main else []) + [f for f in store.values() if not f.get("custom") and f is not main]:
        if geo.contains(f["ring"], lon, lat):
            return geo.plane_z(f["ring"], f["tilt"], f["azimuth"], lon, lat)
    return None


def side_length(a, b) -> float:
    """Longueur réelle (3D, hauteurs comprises) du côté entre les points a et b."""
    pts = st.session_state.points
    h = geo.dist_m(pts[a][0], pts[a][1], pts[b][0], pts[b][1])
    return math.hypot(h, pts[b][2] - pts[a][2])


def resize_side(f, i, length):
    """Donne au côté i (du point i au point i+1) du pan dessiné f la longueur réelle `length` : les hauteurs restent
    fixes, le côté s'allonge ou se raccourcit à l'horizontale et tous les points de son côté du pan suivent
    (un rectangle reste un rectangle). Les points partagés entraînent les pans voisins."""
    pts, ids = st.session_state.points, f["pids"]
    a, b = ids[i], ids[(i + 1) % len(ids)]
    k = math.cos(math.radians(pts[a][1])) * geo.M_PER_DEG_LAT
    vx, vy = (pts[b][0] - pts[a][0]) * k, (pts[b][1] - pts[a][1]) * geo.M_PER_DEG_LAT
    h = math.hypot(vx, vy)
    if h < 1e-6:
        return
    h_new = math.sqrt(max(length ** 2 - (pts[b][2] - pts[a][2]) ** 2, 0.04))  # au moins 20 cm à l'horizontale
    ux, uy = vx / h, vy / h
    proj = lambda p: (pts[p][0] - pts[a][0]) * k * ux + (pts[p][1] - pts[a][1]) * geo.M_PER_DEG_LAT * uy  # noqa: E731
    centre = sum(proj(p) for p in ids) / len(ids)
    for p in {b} | {p for p in ids if p != a and proj(p) > centre}:
        pts[p][0] += ux * (h_new - h) / k
        pts[p][1] += uy * (h_new - h) / geo.M_PER_DEG_LAT


def resize_face(f, ks, kd):
    """Étire le pan dessiné f de ks le long du faîte et de kd dans la pente, autour de son centre. Les hauteurs
    restent fixes (l'inclinaison peut donc changer). Les points partagés entraînent les pans voisins."""
    pts, ids = st.session_state.points, f["pids"]
    cx, cy = sum(pts[p][0] for p in ids) / len(ids), sum(pts[p][1] for p in ids) / len(ids)
    k = math.cos(math.radians(cy)) * geo.M_PER_DEG_LAT
    a = math.radians(f["azimuth"])
    u, v = (math.cos(a), -math.sin(a)), (-math.sin(a), -math.cos(a))  # le long du faîte, dans la pente
    for p in ids:
        dx, dy = (pts[p][0] - cx) * k, (pts[p][1] - cy) * geo.M_PER_DEG_LAT
        s, d = (dx * u[0] + dy * u[1]) * ks, (dx * v[0] + dy * v[1]) * kd
        pts[p][0] = cx + (s * u[0] + d * v[0]) / k
        pts[p][1] = cy + (s * u[1] + d * v[1]) / geo.M_PER_DEG_LAT


def slide_face(f, dlon, dlat):
    """Fait glisser tout le pan dessiné f de (dlon, dlat) : les hauteurs de ses points ne changent pas. Ses points
    partagés avec un autre pan sont détachés (l'autre pan ne bouge pas) ; à la dépose, un coin proche d'un coin
    d'un autre pan fusionne avec lui."""
    pts, ids = st.session_state.points, f["pids"]
    others = {p for g in custom if g is not f for p in g["pids"]}
    for i, p in enumerate(ids):
        if p in others:
            ids[i] = new_point(pts[p][0], pts[p][1], pts[p][2])
    for p in ids:
        pts[p][0] += dlon
        pts[p][1] += dlat
    for i, p in enumerate(list(ids)):
        target = nearest_point(pts[p][0], pts[p][1], exclude=set(ids))
        if target is not None:
            ids[i] = target
            del pts[p]


def clear_all():
    """Efface tout : pans choisis, pans dessinés (sans rétablir les pans qu'ils remplaçaient), obstacles, positions."""
    st.session_state.sel_faces.clear()
    for f in custom:
        store.pop(f["id"], None)
    custom.clear()
    st.session_state.points = {}
    st.session_state.active_face = st.session_state.active_obst = None
    st.session_state.manual.clear()
    st.session_state.manual_pending.clear()
    st.session_state.obstacles.clear()
    st.session_state.around.clear()
    st.session_state.shifts.clear()
    st.session_state.show_panels = False
    st.session_state.epoch += 1
    st.session_state.z_ver += 1


def set_manual(fid):
    """Interrupteur « à la main » d'un pan : on part de la disposition automatique (au prochain calcul) ou on la rétablit."""
    if st.session_state[f"man-{fid}"]:
        st.session_state.manual_pending.add(fid)
    else:
        st.session_state.manual.pop(fid, None)
        st.session_state.manual_pending.discard(fid)


def make_manual(fid):
    """Le pan fid passe à la main : ses panneaux actuels deviennent des panneaux déplaçables."""
    pans = geo.layout_to_panels(fe_by_id[fid], layout_by_id[fid], *fmt_by_id[fid][1:3])
    st.session_state.manual_fmt[fid] = fmt_by_id[fid][0]  # la taille ne change plus toute seule
    out = []
    for lon, lat, land in pans:
        st.session_state.manual_n += 1
        out.append({"id": st.session_state.manual_n, "lon": lon, "lat": lat, "land": land})
    st.session_state.manual[fid] = out


def panel_position(fid, lon, lat, land, skip=None):
    """Position (aimantée) d'un panneau sur le pan fid, ou None si elle est impossible."""
    others = [(p["lon"], p["lat"], p["land"]) for p in st.session_state.manual.get(fid, []) if p["id"] != skip]
    # À la main, un panneau peut aller sur un obstacle (c'est vous qui décidez) : seuls le contour du pan et les
    # autres panneaux limitent
    return geo.snap_panel(fe_by_id[fid], lon, lat, *fmt_by_id[fid][1:3], land, others, margin)


def handle_panel_click(out, tool) -> bool:
    """Clic simple sur la poignée d'un panneau (outil « Panneaux à la main ») : le panneau est retiré."""
    tip = (out or {}).get("last_object_clicked_tooltip") or ""
    m = re.search(r"@p:(\d+):0", tip)
    if tool != "panels" or not m or "@drag" in tip:
        return False
    key = (st.session_state.get("map_state"), out.get("last_object_clicked_count"), "p")
    if st.session_state.get("last_pclick") == key:
        return False
    st.session_state.last_pclick = key
    for lst in st.session_state.manual.values():
        for p in lst:
            if p["id"] == int(m.group(1)):
                lst.remove(p)
                return True
    return False


def set_obstacle_size(ob, w=None, l=None):  # noqa: E741
    """Taille changée ailleurs que dans la liste de l'étape 2 : ses champs sont recréés avec ces valeurs, sinon
    l'ancienne saisie écraserait la nouvelle."""
    ob["w"], ob["l"] = float(w or ob["w"]), float(l or ob["l"])
    ob["start"], ob["ver"] = (ob["w"], ob["l"]), ob.get("ver", 0) + 1


def handle_drag(out) -> bool:
    """Coin d'un pan dessiné ou obstacle déplacé à la main (poignée lâchée ailleurs). True si on a bougé quelque
    chose. Un coin lâché près d'un coin d'un autre pan fusionne avec lui (aimantation) : un seul point, une seule
    hauteur."""
    tip = (out or {}).get("last_object_clicked_tooltip") or ""
    pos = (out or {}).get("last_object_clicked")
    m = re.search(r"@([cohfpt]):(\d+):(-?[\d.]+)\s*@drag", tip)
    side = re.search(r"@s:(\d+):(\d+):(-?[\d.]+)\s*@drag", tip)
    size = re.search(r"@b:(\d+):([wl]):(-?[\d.]+)\s*@drag", tip)
    if not (m or side or size) or not pos:
        return False
    key = (st.session_state.get("map_state"), out.get("last_object_clicked_count"), round(pos["lat"], 7),
           round(pos["lng"], 7))
    if st.session_state.get("last_drag") == key:  # déjà traité lors d'une exécution précédente
        return False
    st.session_state.last_drag = key
    lon, lat = pos["lng"], pos["lat"]
    if size:  # largeur ou longueur d'un obstacle saisie sur la carte
        ob = next((o for o in st.session_state.obstacles if o.get("uid") == int(size.group(1))), None)
        if ob is None:
            return False
        set_obstacle_size(ob, **{size.group(2): min(max(float(size.group(3)), 0.1), 10.0)})
        return True
    if side:  # longueur d'un côté saisie sur la carte : le pan s'étire
        face = next((f for f in custom if f["id"] == int(side.group(1))), None)
        if face is None or int(side.group(2)) >= len(face["pids"]):
            return False
        resize_side(face, int(side.group(2)), max(float(side.group(3)), 0.2))
        st.session_state.z_ver += 1
        sync_custom()
        return True
    kind, a = m.group(1), int(m.group(2))
    if kind == "h":  # hauteur saisie dans le champ à côté du point a
        if a not in st.session_state.points:
            return False
        st.session_state.points[a][2] = float(m.group(3))
        st.session_state.z_ver += 1
        sync_custom()
        return True
    if kind == "t":  # arbre ou bâtiment voisin a, déposé ailleurs
        o = next((o for o in st.session_state.around if o["uid"] == a), None)
        if o is None:
            return False
        o.update(lon=lon, lat=lat)
        return True
    if kind == "p":  # panneau a de la disposition à la main : déposé ailleurs
        for fid, lst in st.session_state.manual.items():
            for p in lst:
                if p["id"] == a and fid in fe_by_id:
                    pos = panel_position(fid, lon, lat, p["land"], skip=a)
                    if pos is None:
                        st.toast(t("panel_invalid"), icon=":material/block:")
                    else:
                        p["lon"], p["lat"] = pos
                    return True  # la carte est redessinée à la position retenue
        return False
    if kind == "f":  # pan dessiné a : glissé d'un bloc, hauteurs inchangées
        face = next((f for f in custom if f["id"] == a), None)
        if face is None:
            return False
        pts = st.session_state.points
        cx = sum(pts[p][0] for p in face["pids"]) / len(face["pids"])
        cy = sum(pts[p][1] for p in face["pids"]) / len(face["pids"])
        slide_face(face, lon - cx, lat - cy)
        st.session_state.z_ver += 1
        sync_custom()
        return True
    if kind == "c":  # point a
        pts = st.session_state.points
        if a not in pts:
            return False
        mine = [f for f in custom if a in f["pids"]]
        target = nearest_point(lon, lat, exclude={p for f in mine for p in f["pids"]})  # jamais un coin du même pan
        if target is not None:
            for f in custom:
                f["pids"] = [target if p == a else p for p in f["pids"]]
            del pts[a]
        else:
            # Hauteur : le point reste dans le plan formé par les autres points de son pan (de chaque pan, s'il
            # est partagé : moyenne) ; un triangle n'a que deux autres points, on garde alors son plan d'avant
            zs = []
            for f in mine:
                rest = [p for p in f["pids"] if p != a]
                src = rest if len(rest) >= 3 else f["pids"]
                zs.append(geo.fit_plane_z([[pts[p][0], pts[p][1]] for p in src], [pts[p][2] for p in src], lon, lat))
            pts[a][0], pts[a][1] = lon, lat
            if zs:
                pts[a][2] = round(sum(zs) / len(zs), 2)
        st.session_state.z_ver += 1
        sync_custom()
        return True
    obstacles = st.session_state.obstacles  # obstacle d'indice a : il passe sur le pan sous la nouvelle position
    if a >= len(obstacles):
        return False
    hit = next((f for f in store.values() if geo.contains(f["ring"], lon, lat)), None)
    if hit is None:
        st.toast(t("obstacle_moved_off"), icon=":material/roofing:")
        return True  # la carte est redessinée avec l'ancienne position
    obstacles[a].update(lon=lon, lat=lat, face_id=hit["id"])
    return True


def handle_delete_click(out) -> bool:
    """Clic simple sur le ✕ d'un pan dessiné ou d'un obstacle : il est supprimé."""
    tip = (out or {}).get("last_object_clicked_tooltip") or ""
    m = re.search(r"@([xyz]):(\d+):0", tip)
    if not m or "@drag" in tip:
        return False
    key = (st.session_state.get("map_state"), out.get("last_object_clicked_count"), "x")
    if st.session_state.get("last_xclick") == key:
        return False
    st.session_state.last_xclick = key
    target = int(m.group(2))
    if m.group(1) == "x":
        if not any(f["id"] == target for f in custom):  # déjà supprimé : rien à faire (évite de boucler)
            return False
        delete_drawn(target)
    elif m.group(1) == "z":
        if not any(o["uid"] == target for o in st.session_state.around):
            return False
        remove_around(target)
    else:
        if not any(o.get("uid") == target for o in st.session_state.obstacles):
            return False
        remove_obstacle(target)
    return True


def add_face(ring, source=None):
    """Nouveau pan dessiné à partir d'un contour. source : pan du cadastre à corriger, repris tel quel."""
    st.session_state.custom_n += 1
    n = st.session_state.custom_n
    # Pans du cadastre sous le tracé : le plus recouvert donne l'inclinaison et l'orientation de départ ;
    # ceux déjà choisis sont remplacés par le pan dessiné (restaurés si on supprime celui-ci)
    under = [(1.0, source)] if source else []
    for f in [] if source else store.values():
        if f.get("custom"):
            continue
        c_drawn, c_face = geo.coverage(ring, f["ring"]), geo.coverage(f["ring"], ring)
        if c_drawn >= 0.2 or c_face >= 0.5:
            under.append((c_drawn, f))
    main = max(under, key=lambda u: u[0])[1] if under else None
    tilt0, az0 = (main["tilt"], main["azimuth"]) if main else (30.0, 0.0)
    sel = st.session_state.sel_faces
    replaced = [f["id"] for _, f in under if f["id"] in sel]
    for i in replaced:
        sel.remove(i)
    # Coins : un point existant à moins de SNAP_M est réutilisé (aimantation), sinon un nouveau point
    pids = []
    for x, y in ring:
        pids.append(nearest_point(x, y, exclude=[p for p in pids if p is not None]))
    # Hauteurs : le plan déduit du pan remplacé, recalé pour passer par les points partagés et par les toits
    # voisins (un bas de toit qui s'arrête plus haut qu'un toit voisin descendant à 0 m n'est pas à 0 m)
    z_def = geo.plane_heights(ring, tilt0, az0)
    pts, diffs = st.session_state.points, []
    for i, (x, y) in enumerate(ring):
        zn = pts[pids[i]][2] if pids[i] is not None else neighbor_z(x, y, main=main)
        if zn is not None:
            diffs.append(zn - z_def[i])
    shift = sum(diffs) / len(diffs) if diffs else 0.0
    pids = [p if p is not None else new_point(x, y, z_def[i] + shift) for i, (p, (x, y)) in enumerate(zip(pids, ring))]
    custom.append({"id": CUSTOM_ID0 + n, "building_id": -1, "ring": ring, "z": [0.0] * len(ring), "pids": pids,
                   "tilt": tilt0, "azimuth": az0, "klasse": 0, "area": 0.0, "custom": True,
                   "irradiation": main["irradiation"] if main else 0.0, "replaced": replaced,
                   "name": f"{t('drawn_face')} {n}"})
    st.session_state.active_face = CUSTOM_ID0 + n
    sync_custom()
    for ob in st.session_state.obstacles:  # les obstacles des pans remplacés suivent
        if ob["face_id"] in replaced and geo.contains(ring, ob["lon"], ob["lat"]):
            ob["face_id"] = CUSTOM_ID0 + n
    st.session_state.z_ver += 1
    if replaced and not source:
        st.toast(t("drawn_replaced", n=len(replaced), tilt=f"{tilt0:.0f}"), icon=":material/draw:")


def correct_selected():
    """Les pans du cadastre choisis deviennent des pans dessinés : mêmes contours et hauteurs, mais modifiables."""
    for f in [store[i] for i in list(st.session_state.sel_faces) if i in store]:
        add_face(geo.simplify(f["ring"]), f)
    st.session_state.tool_sel = "draw"


def set_tool(name):
    st.session_state.tool_sel = name


def handle_drawings(out) -> bool:
    """Polygones tracés avec l'outil de dessin -> nouveaux pans (une seule fois par tracé). Le tracé de l'outil
    est effacé par DrawHelper : la carte n'est pas recréée, elle ne clignote pas."""
    new = False
    for feat in (out or {}).get("all_drawings") or []:
        geom = feat.get("geometry", {})
        if geom.get("type") != "Polygon":
            continue
        ring = [list(p[:2]) for p in geom["coordinates"][0]]
        if ring[0] == ring[-1]:
            ring = ring[:-1]
        sig = tuple((round(x, 6), round(y, 6)) for x, y in ring)
        if len(ring) < 3 or sig in seen_drawings:
            continue
        seen_drawings.add(sig)
        add_face(ring)
        new = True
    return new


def delete_drawn(fid=None):
    """Supprime un pan dessiné (ou tous) et recrée la carte pour effacer son tracé."""
    sel = st.session_state.sel_faces
    for f in custom:  # les pans du cadastre qu'il remplaçait redeviennent choisis
        if fid is None or f["id"] == fid:
            sel += [i for i in f.get("replaced", []) if i not in sel and i in store]
    gone = {f["id"] for f in custom if fid is None or f["id"] == fid}
    if st.session_state.active_face in gone:
        st.session_state.active_face = None
    custom[:] = [f for f in custom if f["id"] not in gone]
    st.session_state.obstacles[:] = [o for o in st.session_state.obstacles if o["face_id"] not in gone]
    for i in gone:
        store.pop(i, None)
        st.session_state.shifts.pop(i, None)
    used = {p for f in custom for p in f["pids"]}  # les points qui ne servent plus disparaissent
    st.session_state.points = {k: v for k, v in st.session_state.points.items() if k in used}
    st.session_state.epoch += 1
    st.session_state.z_ver += 1


def reset_roof():
    """Nouveau toit : on efface les choix du précédent (pans, obstacles, positions, pans dessinés)."""
    st.session_state.sel_faces = []
    st.session_state.obstacles.clear()
    st.session_state.around.clear()
    st.session_state.shifts.clear()
    st.session_state.custom_faces.clear()
    st.session_state.points = {}
    st.session_state.active_face = st.session_state.active_obst = None
    st.session_state.manual.clear()
    st.session_state.manual_pending.clear()
    st.session_state.epoch += 1
    st.session_state.show_panels = False
    st.session_state.cells_loaded = set()


# Le lieu sélectionné vient de l'adresse choisie dans les suggestions ou d'un clic sur un toit de la carte
addr = address_box(t("address_ph"), t("address_none"), key="address")
if addr and st.session_state.get("addr_sig") != (addr["label"], addr["t"]):  # nouvelle adresse : on s'y place
    st.session_state.addr_sig = (addr["label"], addr["t"])
    st.session_state.loc = {"lat": addr["lat"], "lon": addr["lon"]}
    reset_roof()

loc = st.session_state.get("loc")
if not loc:
    st.info(t("address_start"), icon=":material/home_pin:")
    out = st_folium(base_map(SWISS_CENTER, SWISS_ZOOM), height=MAP_HEIGHT, use_container_width=True,
                    returned_objects=["last_clicked"], key="swissmap")
    if handle_click(out, "faces"):
        st.rerun()
    st.stop()

tr = t_fixed()
# Barre latérale : les réglages (outil, panneaux, à la main, pans dessinés, carte). Les conteneurs sont
# créés ici pour fixer l'ordre ; on les remplit plus bas, quand les données nécessaires sont connues.
sb = st.sidebar
sb_tool, sb_params, sb_manual, sb_drawn, sb_map = (sb.container() for _ in range(5))
draw_slot, map_c = st.container(), st.container()
TOOLS = ["faces", "draw", "panels", "add", "tree", "bld", "del"]
if st.session_state.get("tool_sel") not in TOOLS:  # valeur d'une ancienne session
    st.session_state.tool_sel = "faces"
with sb_tool:
    st.markdown(f"**{t('tool')}**")
    tool = st.radio(t("tool"), TOOLS, format_func=lambda k: tr(f"tool_{k}"), key="tool_sel",
                    label_visibility="collapsed", help=t("tool_help") + " " + t("draw_help"))
with draw_slot:  # au-dessus de la carte : bien visible, le toit est souvent mal détecté
    d1, d2, d3 = st.columns([1.3, 1.6, 1.3], vertical_alignment="center")
    if tool == "draw":
        d1.button(t("draw_done"), icon=":material/check:", type="primary", on_click=set_tool, args=("faces",), width="stretch")
    else:
        d1.button(t("draw_open"), icon=":material/draw:", on_click=set_tool, args=("draw",), width="stretch",
                  help=t("draw_open_help"))
    n_sel = len(st.session_state.sel_faces)
    d2.button(t("draw_correct", n=n_sel), icon=":material/edit:", on_click=correct_selected, disabled=not n_sel,
              width="stretch", help=t("draw_correct_help"))
    lengths = d3.toggle(t("show_lengths"), True, key="show_lengths")
    if tool == "draw":
        st.info(t("draw_guide"), icon=":material/draw:")
sync_custom()  # inclinaison et orientation déduites des hauteurs des coins

try:
    near = roofs(loc["lat"], loc["lon"])  # tous les toits dans le périmètre autour du lieu sélectionné
except ApiError as e:
    fail(e)
store.update({f["id"]: f for f in near})
store.update({f["id"]: f for f in custom})
faces = list(store.values())
buildings = geo.buildings_by_distance(near, loc["lat"], loc["lon"])

# Bâtiments concernés : ceux des pans choisis (peu importe lesquels) et celui sous l'adresse
sel_ids = [i for i in st.session_state.sel_faces if i in store]
st.session_state.sel_faces = sel_ids
ctx = buildings[0] if buildings else None  # sert à cadrer la carte au départ
shown = list(dict.fromkeys([store[i]["building_id"] for i in sel_ids] + ([ctx] if ctx is not None else [])))
sel_key = "-".join(map(str, sel_ids))

bfaces = []  # pans choisis puis pans dessinés ; « Pan 2 » ou « Pan 1.2 » s'il y a plusieurs bâtiments
all_labels = {}
for bi, b in enumerate(shown, 1):
    for i, f in enumerate([f for f in faces if f["building_id"] == b], 1):
        label = f"{t('col_face')} {bi}.{i}" if len(shown) > 1 else f"{t('col_face')} {i}"
        all_labels[f["id"]] = label
for fid in sel_ids:
    f = store[fid]
    bfaces.append({**f, "label": all_labels[fid], "on": True,
                   "row": f"{all_labels[fid]} · {klass(f['klasse'])} · {f['area']:.0f} m²"})
for f in custom:
    bfaces.append({**f, "label": f["name"], "on": True, "row": f"{f['name']} · {f['area']:.0f} m²"})
# Lieu de calcul de la production : centre des pans choisis
if bfaces:
    pts = [p for f in bfaces for p in f["ring"]]
    lon, lat = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
else:
    lat, lon = loc["lat"], loc["lon"]

# Panneau : la puissance suit la taille (densité de référence 430 Wc pour 1,72 × 1,13 m),
# mais changer la puissance ne change pas la taille. Ces réglages restent quand on change de pan.
REF_DENSITY = 430 / (1.72 * 1.13)  # Wc par m²
for k, v in (("panel_wp", 430), ("panel_l", 1.72), ("panel_w", 1.13), ("obst_w", 0.78), ("obst_l", 1.40),
             ("obst_kind", "obst_velux")):
    st.session_state.setdefault(k, v)


def size_changed():
    wp = REF_DENSITY * st.session_state.panel_l * st.session_state.panel_w
    st.session_state.panel_wp = int(min(800, max(100, round(wp / 5) * 5)))


def obstacle_changed():
    if st.session_state.obst_kind in OBSTACLE_PRESETS:
        st.session_state.obst_w, st.session_state.obst_l = OBSTACLE_PRESETS[st.session_state.obst_kind]


def obstacle_kind_changed(uid):
    kind = st.session_state[f"ok-{uid}"]
    if kind in OBSTACLE_PRESETS:  # un type connu reprend sa taille standard
        for ob in (o for o in st.session_state.obstacles if o.get("uid") == uid):
            set_obstacle_size(ob, *OBSTACLE_PRESETS[kind])


def remove_obstacle(uid):
    st.session_state.obstacles[:] = [o for o in st.session_state.obstacles if o.get("uid") != uid]
    if st.session_state.active_obst == uid:
        st.session_state.active_obst = None


def edit_face(fid):
    """Bouton « Modifier » d'un pan dessiné : ses points, hauteurs et côtés apparaissent, avec l'outil de dessin."""
    st.session_state.active_face = fid
    st.session_state.tool_sel = "draw"


def edit_obstacle(uid):
    """Bouton « Déplacer » d'un obstacle : sa poignée apparaît sur la carte (outil « Ajouter un obstacle »)."""
    st.session_state.active_obst = uid
    st.session_state.tool_sel = "add"


def nudge(fid, ds, dd):
    cur = st.session_state.shifts.get(fid, (0.0, 0.0))
    st.session_state.shifts[fid] = (cur[0] + ds, cur[1] + dd)


STEP_KEY = f"steps-{lang()}"


OBSTACLE_TOOLS = ("add", "tree", "bld", "del")


def step_opened():
    """Étape ouverte (onglet ou « Suivant ») : l'outil de la carte suit, et les panneaux se posent à partir de l'étape 3."""
    step = next((i for i in range(1, 5) if st.session_state.get(STEP_KEY) == t(f"step_{i}")), 1)
    if step == 2 and st.session_state.tool_sel not in OBSTACLE_TOOLS:
        st.session_state.tool_sel = "add"
    elif step != 2 and st.session_state.tool_sel in OBSTACLE_TOOLS:
        st.session_state.tool_sel = "faces"
    if step >= 3 and bfaces:
        st.session_state.show_panels = True


def goto(step):
    st.session_state[STEP_KEY] = t(f"step_{step}")
    step_opened()


def next_button(step, disabled=False):
    st.button(t("next"), icon=":material/arrow_forward:", type="primary", on_click=goto, args=(step,),
              disabled=disabled, key=f"next-{step}")


def preselect_best():
    """Coche les pans d'aptitude bonne ou mieux du bâtiment sous l'adresse, sinon ses meilleurs."""
    fs = [f for f in faces if f["building_id"] == ctx and f["id"] not in st.session_state.sel_faces]
    best = min(3, max((f["klasse"] for f in fs), default=0))
    st.session_state.sel_faces += [f["id"] for f in fs if f["klasse"] >= best > 0]


# Page : carte, puis les étapes en onglets. Les onglets sont tous exécutés, donc les réglages d'une étape
# restent quand on en regarde une autre ; « Suivant » ouvre l'onglet suivant.
map_slot = map_c
tab_faces, tab_obst, tab_panels, tab_prod = st.tabs([t(f"step_{i}") for i in range(1, 5)], key=STEP_KEY, on_change=step_opened)

with sb_params:
    st.markdown(f"**{t('sb_panels')}**")
    loss = st.number_input(t("loss"), 0, 40, 14, help=t("loss_help"), key="loss")
    panel_wp = st.number_input(t("panel_wp"), 100, 800, step=5, key="panel_wp", help=t("panel_wp_help"))
    pc1, pc2 = st.columns(2)
    panel_l = pc1.number_input(t("panel_l"), 0.5, 3.0, step=0.01, key="panel_l", on_change=size_changed)
    panel_w = pc2.number_input(t("panel_w"), 0.5, 2.0, step=0.01, key="panel_w", on_change=size_changed)
    margin = st.number_input(t("margin"), 0.0, 2.0, 0.3, step=0.1, help=t("margin_help"), key="margin")
    auto = st.checkbox(t("fill_auto"), True, key="fill_auto")
    target = st.number_input(t("n_wanted"), 1, 5000, 20, key="n_target", disabled=auto, help=t("n_wanted_help"))
    st.selectbox(t("new_orient"), ["same", "portrait", "landscape"], format_func=tr, key="new_orient")

# ---- Étape 2 : obstacles, avant les panneaux : ils décident de la place qui reste -------------
with tab_obst:
    st.markdown(f"#### {t('obst_roof')}")
    st.caption(t("obst_note"))
    if tool != "add":
        st.button(t("obst_start"), icon=":material/add_location_alt:", on_click=set_tool, args=("add",))
    kinds = [*OBSTACLE_PRESETS, "obst_custom"]
    st.markdown(f"**{t('obst_new')}**")
    n0, n1, n2, _ = st.columns([2, 1.3, 1.3, 1])
    n0.selectbox(t("obst_type"), kinds, format_func=tr, key="obst_kind", on_change=obstacle_changed)
    n1.number_input(t("obst_w"), 0.1, 10.0, step=0.05, key="obst_w")
    n2.number_input(t("obst_l"), 0.1, 10.0, step=0.05, key="obst_l")
    obs_list = st.session_state.obstacles
    for ob in obs_list:  # obstacle d'une ancienne session : on lui donne un identifiant
        if "uid" not in ob:
            st.session_state.obst_n += 1
            ob["uid"] = st.session_state.obst_n
    if obs_list:
        st.markdown(f"**{t('obst_placed')}**")
        for ob in obs_list:
            uid = ob["uid"]
            k, (w0, l0) = f"{uid}-{ob.get('ver', 0)}", ob.setdefault("start", (float(ob["w"]), float(ob["l"])))
            e0, e1, e2, e3 = st.columns([2, 1.3, 1.3, 1], vertical_alignment="bottom")
            ob["kind"] = e0.selectbox(t("obst_type"), kinds, index=kinds.index(ob["kind"]) if ob["kind"] in kinds else 0,
                                      format_func=tr, key=f"ok-{uid}", on_change=obstacle_kind_changed, args=(uid,))
            ob["w"] = e1.number_input(t("obst_w"), 0.1, 10.0, w0, 0.05, key=f"ow-{k}")
            ob["l"] = e2.number_input(t("obst_l"), 0.1, 10.0, l0, 0.05, key=f"ol-{k}")
            e3.button(t("delete"), icon=":material/delete:", key=f"od-{uid}", on_click=remove_obstacle, args=(uid,),
                      width="stretch", help=t("obst_delete"))
        if len(obs_list) > 1:
            st.button(t("obst_clear", n=len(obs_list)), icon=":material/delete_sweep:", on_click=obs_list.clear)

    # Ce qui fait de l'ombre depuis l'extérieur du toit
    st.markdown(f"#### {t('ar_title')}")
    st.caption(t("ar_note"))
    a1, a2, _ = st.columns([1.3, 1.6, 2])
    a1.button(t("tool_tree"), icon=":material/park:", on_click=set_tool, args=("tree",), width="stretch",
              type="primary" if tool == "tree" else "secondary")
    a2.button(t("tool_bld"), icon=":material/apartment:", on_click=set_tool, args=("bld",), width="stretch",
              type="primary" if tool == "bld" else "secondary")
    if tool in ("tree", "bld"):
        st.info(t(f"ar_click_{tool}"), icon=":material/ads_click:")
    around = st.session_state.around
    eave = 5.0
    if around:
        eave = st.number_input(t("ar_eave"), 0.0, 60.0, 5.0, 0.5, key="eave", help=t("ar_eave_help"), width=280)
    counts = {"tree": 0, "bld": 0}
    for o in around:
        uid, tree = o["uid"], o["kind"] == "tree"
        counts[o["kind"]] += 1
        o["name"] = f"{t('ar_' + o['kind'])} {counts[o['kind']]}"
        o.setdefault("start", {k: o[k] for k in ("h", "d", "dz", "w", "l", "rot") if k in o})  # valeur de départ des champs
        dx, dy = shade.local(lon, lat)[0](o["lon"], o["lat"])
        away = t("ar_away", m=f"{math.hypot(dx, dy):.0f}", dir=orientation(math.degrees(math.atan2(-dx, -dy))).split(" (")[0])
        st.markdown(f"**{o['name']}** · {away}")
        cols = st.columns([1.2, 1.2, 1.2, 1.5, 1.1] if tree or o["rings"] else [1, 1, 1, 1, 1.2, 1.1], vertical_alignment="bottom")
        field = lambda col, k, lo, hi, step: col.number_input(  # noqa: E731
            t(f"ar_{k}"), lo, hi, o["start"][k], step, key=f"ar-{k}-{uid}", help=t("ar_dz_help") if k == "dz" else None)
        o["h"] = field(cols[0], "h", 1.0, 150.0, 0.5)
        if tree:
            o["d"] = field(cols[1], "d", 0.5, 40.0, 0.5)
            o["evergreen"] = cols[3].selectbox(t("ar_leaves"), [False, True], format_func=lambda e: tr("ar_ever" if e else "ar_decid"),
                                               key=f"ar-ever-{uid}")
        elif not o["rings"]:
            o["w"], o["l"] = field(cols[1], "w", 1.0, 200.0, 0.5), field(cols[2], "l", 1.0, 200.0, 0.5)
            o["rot"] = field(cols[3], "rot", -90, 90, 5)
        o["dz"] = field(cols[2 if tree else 1 if o["rings"] else 4], "dz", -200.0, 200.0, 0.5)
        cols[-1].button(t("delete"), icon=":material/delete:", key=f"ar-del-{uid}", on_click=remove_around, args=(uid,), width="stretch")
    sun_at = None
    if around:
        s1, s2 = st.columns(2)
        month = s1.select_slider(t("ar_day"), range(1, 13), 12, format_func=lambda m, names=months(): f"21 {names[m - 1]}", key="sun_month")
        clock = s2.slider(t("ar_hour"), dt.time(5), dt.time(21, 45), dt.time(12), dt.timedelta(minutes=15), format="HH:mm", key="sun_hour")
        when = pd.Timestamp(year=pv.LAST_YEAR, month=month, day=21, hour=clock.hour, minute=clock.minute, tz=pv.TZ)
        (az_s,), (el_s,) = shade.sun(pd.DatetimeIndex([when]).tz_convert("UTC"), lat, lon)
        sun_at = (az_s, el_s)
        st.caption(t("ar_sun_down") if el_s <= 0 else t("ar_sun", el=f"{el_s:.0f}", dir=orientation(az_s).split(" (")[0]))
    shade_box = st.container()  # perte sur l'année, remplie quand les panneaux sont connus
    next_button(3)
obs_by_face = {}
for ob in st.session_state.obstacles:
    obs_by_face.setdefault(ob["face_id"], []).append(ob)

def recenter():
    """Recentre la carte sur les pans choisis (ou sur la maison sous l'adresse) : elle est recréée à cet endroit."""
    st.session_state.recenter = True
    st.session_state.map_state = None
    st.session_state.epoch += 1


with sb_drawn:
    if tool == "draw":
        st.caption(t("draw_short"))
    if custom:
        st.markdown(f"**{t('sb_drawn')}**")
        for f in custom:
            with st.expander(f"{f['name']} · {f['area']:.0f} m² · {f['tilt']:.0f}° · {orientation(f['azimuth'])}"):
                w0, l0 = geo.face_dimensions(f)  # largeur le long du faîte, longueur dans la pente
                sig = f"{w0:.2f}-{l0:.2f}"  # la clé suit la géométrie : après un déplacement, la saisie repart de la valeur réelle
                w_new = st.number_input(t("col_width"), 0.3, 300.0, round(w0, 1), 0.1, key=f"fw-{f['id']}-{lang()}-{sig}")
                l_new = st.number_input(t("col_length"), 0.3, 300.0, round(l0, 1), 0.1, key=f"fl-{f['id']}-{lang()}-{sig}")
                if abs(w_new - round(w0, 1)) > 0.04 or abs(l_new - round(l0, 1)) > 0.04:
                    resize_face(f, w_new / w0, l_new / l0)
                    sync_custom()
                    st.session_state.z_ver += 1
                st.button(t("drawn_delete"), icon=":material/delete:", key=f"sbdel-{f['id']}", on_click=delete_drawn,
                          args=(f["id"],), width="stretch")
        st.button(t("drawn_clear", n=len(custom)), icon=":material/delete_sweep:", key="sb-drawn-clear",
                  on_click=delete_drawn, width="stretch")
with sb_map:
    st.markdown(f"**{t('sb_map')}**")
    st.button(t("recenter"), icon=":material/center_focus_strong:", on_click=recenter, width="stretch")
    st.button(t("clear_sel"), icon=":material/delete_sweep:", key="sb-clear-all", width="stretch",
              disabled=not (bfaces or st.session_state.obstacles or custom or st.session_state.around), help=t("clear_sel_help"),
              on_click=clear_all)

with tab_panels:
    st.caption(t("panels_tab_note"))
    small_ok = st.toggle(t("small_ok"), True, key="small_ok", help=t("small_ok_help"))


def panel_format(key):
    """(clé, largeur, longueur, puissance) d'un format de panneau ; « std » : celui réglé dans la barre latérale."""
    return (key, *SMALL_PANELS[key]) if key in SMALL_PANELS else ("std", panel_w, panel_l, panel_wp)


def fmt_label(key):
    if key == "auto":
        return t("fmt_auto")
    _, w, l, wp = panel_format(key)
    return f"{l * 100:.0f} × {w * 100:.0f} cm · {wp} W"


def place(f, dims=None):
    """Panneaux d'un pan avec décalage et obstacles, au format choisi pour ce pan (« auto » : le panneau réglé, ou un
    petit format s'il apporte nettement plus). dims : (largeur, longueur) saisies à la main ; le nombre en est déduit,
    moins les panneaux perdus à cause des obstacles et du décalage. Sans dims, c'est la disposition réelle dans le
    contour. Renvoie (panneaux, nombre, format)."""
    fid = f["id"]
    shift = st.session_state.shifts.get(fid, (0.0, 0.0))

    def attempt(key):
        fmt = panel_format(key)
        layout, eff = geo.panel_layout(f, *fmt[1:3], margin, shift=shift, obstacles=obs_by_face.get(fid, ()))
        n = len(layout)
        if dims:
            lost = len(geo.panel_layout(f, *fmt[1:3], margin)[0]) - n
            n = max(fit_panels(*dims, *fmt[1:3], margin) - lost, 0)
        return layout[:n], n, fmt, eff

    choice = st.session_state.get(f"fmt-{fid}", "auto")
    if choice == "auto" and fid in st.session_state.manual:
        choice = st.session_state.manual_fmt.get(fid, "std")
    best = attempt("std" if choice == "auto" else choice)
    if choice == "auto" and small_ok:
        small = max((attempt(k) for k in SMALL_PANELS), key=lambda r: r[1] * r[2][3])  # à égalité, le plus grand format
        if small[1] and small[1] * small[2][3] >= SMALL_GAIN * best[1] * best[2][3]:
            best = small
    layout, n, fmt, eff = best
    st.session_state.shifts[fid] = eff  # la valeur aimantée/bornée devient la référence
    return layout, n, fmt


# ---- Étape 1 : pans (un seul tableau, valeurs du cadastre modifiables) ------------------------
fe_by_id, layout_by_id = {}, {}  # pan -> pan avec l'inclinaison/orientation retenues, disposition automatique
fmt_by_id = {}  # pan -> format de ses panneaux (clé, largeur, longueur, puissance)
arrays = []  # un dict par pan équipé : tilt, azimuth, kwp, panels, face_id, layout, label, quality
with tab_faces:
    st.caption(f"{t('step2_note')} {t('faces_picked', n=len(bfaces))}")
    b1, _ = st.columns([2, 5])
    b1.button(t("best_faces"), icon=":material/auto_awesome:", on_click=preselect_best, width="stretch")
    inc, wid, lng, tilt, ori, hb, ht = (t(c) for c in ("col_include", "col_width", "col_length", "col_tilt_deg",
                                                       "col_orient_deg", "col_hb", "col_ht"))
    dims0, heights0, rows, index = {}, {}, [], []
    for f in bfaces:
        dims0[f["id"]] = geo.face_dimensions(f)
        run = dims0[f["id"]][1] * math.cos(math.radians(round(f["tilt"])))  # profondeur horizontale du pan
        if f.get("custom"):  # pan dessiné : les hauteurs se règlent coin par coin, au-dessus de la carte
            heights0[f["id"]] = (None, None)
        else:
            heights0[f["id"]] = (0.0, round(run * math.tan(math.radians(round(f["tilt"]))), 2))
        rows.append({inc: f["on"], wid: dims0[f["id"]][0], lng: dims0[f["id"]][1], tilt: round(f["tilt"]),
                     ori: round(f["azimuth"]), hb: heights0[f["id"]][0], ht: heights0[f["id"]][1],
                     "face_id": f["id"]})
        index.append(f["row"])
    if not rows and not any(f["building_id"] in shown for f in faces):  # rien de détecté : un pan à la main, sans position sur la carte
        rows.append({inc: True, wid: 10.0, lng: 6.0, tilt: 30, ori: 0, hb: 0.0, ht: 3.2, "face_id": None})
        index.append(f"{t('col_face')} 1")
    edited = st.data_editor(
        pd.DataFrame(rows, index=index, columns=[inc, wid, lng, tilt, ori, hb, ht, "face_id"]), width="stretch", num_rows="dynamic", key=f"faces-{sel_key}-{lang()}",
        column_config={
            inc: st.column_config.CheckboxColumn(default=True),
            wid: st.column_config.NumberColumn(min_value=0.5, max_value=200, step=0.1, default=8.0),
            lng: st.column_config.NumberColumn(min_value=0.5, max_value=100, step=0.1, default=5.0),
            tilt: st.column_config.NumberColumn(min_value=0, max_value=90, step=1, default=30),
            ori: st.column_config.NumberColumn(min_value=-180, max_value=180, step=1, default=0),
            hb: st.column_config.NumberColumn(min_value=-50, max_value=200, step=0.1, default=0.0,
                                              help=t("heights_help")),
            ht: st.column_config.NumberColumn(min_value=-50, max_value=200, step=0.1, default=3.2,
                                              help=t("heights_help")),
            "face_id": None,
        },
    )
    by_heights = []  # pans dont l'inclinaison vient des hauteurs saisies
    next_button(2, disabled=not bfaces)
    by_id = {f["id"]: f for f in bfaces}
    for name, r in edited.dropna(subset=[wid, lng, tilt, ori]).iterrows():
        if not r[inc]:
            continue
        f = by_id.get(r["face_id"])
        if f is None:  # pan saisi à la main : pas de contour, le nombre vient des dimensions
            n = fit_panels(r[wid], r[lng], panel_w, panel_l, margin)
            arrays.append({"tilt": r[tilt], "azimuth": r[ori], "kwp": n * panel_wp / 1000, "panels": n, "fmt": "std", "wp": panel_wp,
                           "face_id": None, "layout": [], "label": str(name), "quality": 0})
            continue
        tilt_eff = r[tilt]
        hb0, ht0 = heights0[f["id"]]
        if hb0 is not None and pd.notna(r[hb]) and pd.notna(r[ht]) and (abs(r[hb] - hb0) > 0.005
                                                                         or abs(r[ht] - ht0) > 0.005):
            run = max(r[lng] * math.cos(math.radians(r[tilt])), 0.1)  # profondeur horizontale du pan
            tilt_eff = min(math.degrees(math.atan2(max(r[ht] - r[hb], 0), run)), 90)
            by_heights.append(f"{f['label']} {tilt_eff:.0f}°")
        fe = {**f, "tilt": tilt_eff, "azimuth": r[ori]}  # la grille suit l'inclinaison et l'orientation
        w0, l0 = dims0[f["id"]]
        edited_dims = (abs(r[wid] - w0) > 0.05 or abs(r[lng] - l0) > 0.05) and not f.get("custom")
        # Dimensions inchangées : disposition réelle dans le contour ; modifiées : on recalcule le nombre
        layout, n, fmt = place(fe, (r[wid], r[lng]) if edited_dims else None)
        fmt_by_id[f["id"]] = fmt
        fe_by_id[f["id"]], layout_by_id[f["id"]] = fe, layout
        if f["id"] in st.session_state.manual_pending:  # passage « à la main » demandé : on part de l'automatique
            st.session_state.manual_pending.discard(f["id"])
            make_manual(f["id"])
        if f["id"] in st.session_state.manual:  # disposition à la main : les panneaux posés, rien d'autre
            layout = [geo.panel_rect(fe, p["lon"], p["lat"], *fmt[1:3], p["land"])
                      for p in st.session_state.manual[f["id"]]]
            n = len(layout)
        arrays.append({"tilt": tilt_eff, "azimuth": r[ori], "kwp": n * fmt[3] / 1000, "panels": n, "fmt": fmt[0], "wp": fmt[3],
                       "face_id": f["id"], "layout": layout, "label": f["label"], "quality": f["irradiation"]})

if by_heights:
    with tab_faces:
        st.caption(t("tilt_from_heights", rows=", ".join(by_heights)))

# Nombre de panneaux voulu : on remplit d'abord les pans les mieux ensoleillés
capacity = sum(a["panels"] for a in arrays)

# Ombres : chaque pan reçoit les points de ses panneaux et ce qui l'entoure, pv.py en déduit la production
to_xy, to_lonlat = shade.local(lon, lat)
xy = lambda p: tuple(round(q, 2) for q in to_xy(*p[:2]))  # noqa: E731
objects = tuple(("tree", *xy((o["lon"], o["lat"])), o["dz"], o["h"], o["d"], o["evergreen"]) if o["kind"] == "tree" else
                ("bld", o["dz"] + o["h"], tuple(tuple(map(xy, ring)) for ring in around_rings(o))) for o in around)


def roof_height(f):
    """Hauteur du pan au-dessus du sol en un point. Les hauteurs dessinées comptent depuis le sol si le plus bas des
    coins est à 2 m ou plus ; sinon le bas du pan est à la hauteur de gouttière indiquée."""
    if f.get("custom"):
        base = 0.0 if min(f["z"]) >= 2 else eave - min(f["z"])
        return lambda p: geo.fit_plane_z(f["ring"], f["z"], *p[:2]) + base
    return lambda p: geo.plane_z(f["ring"], f["tilt"], f["azimuth"], *p[:2]) + eave


for a in arrays if objects else []:
    if a["face_id"] is None:
        continue
    height = roof_height(fe_by_id[a["face_id"]])
    spots = [[sum(p[i] for p in r) / len(r) for i in (0, 1)] for r in a["layout"] or [fe_by_id[a["face_id"]]["ring"]]]
    spots = spots[::max(1, math.ceil(len(spots) / 16))]  # 16 points par pan suffisent
    a["shade"] = (tuple((*xy(p), round(height(p), 2)) for p in spots), objects)
manual_ids = set(st.session_state.manual)  # les pans à la main gardent leurs panneaux
if not auto:
    left = max(target - sum(a["panels"] for a in arrays if a["face_id"] in manual_ids), 0)
    for a in sorted((a for a in arrays if a["face_id"] not in manual_ids), key=lambda a: -a["quality"]):
        take = min(a["panels"], left)
        left -= take
        a["layout"], a["panels"], a["kwp"] = a["layout"][:take], take, take * a["wp"] / 1000
with tab_panels:
    st.caption(t("n_capacity", n=capacity))
    if any(a["fmt"] in SMALL_PANELS for a in arrays):
        st.info(t("small_used"), icon=":material/grid_view:")
    # Une ligne par pan : taille des panneaux, puis position (aimantée)
    for a in arrays:
        if a["face_id"] is None:
            continue
        fid = a["face_id"]
        row = st.columns([3, 2.4, 0.7, 0.7, 0.7, 0.7, 1.7], vertical_alignment="center")
        row[0].markdown(f"**{a['label']}** · " + (f"{t('panels_count', n=a['panels'])} · {a['kwp']:.1f} {t('unit_kwp')}"
                                                  if a["panels"] else t("none_fits")))
        row[1].selectbox(t("fmt"), ["auto", "std", *SMALL_PANELS], format_func=fmt_label, key=f"fmt-{fid}",
                         label_visibility="collapsed", help=t("fmt_help"))
        for col, key, icon, d in ((row[2], "shift_left", "arrow_back", (-STEP, 0)),
                                  (row[3], "shift_right", "arrow_forward", (STEP, 0)),
                                  (row[4], "shift_up", "arrow_upward", (0, -STEP)),
                                  (row[5], "shift_down", "arrow_downward", (0, STEP))):
            col.button(" ", icon=f":material/{icon}:", help=t(key), key=f"{key}-{fid}", on_click=nudge,
                       args=(fid, *d), width="stretch")
        row[6].button(t("shift_reset"), key=f"reset-{fid}", width="stretch",
                      on_click=lambda i=fid: st.session_state.shifts.pop(i, None))

with tab_panels:
    st.caption(t("shift_note"))
    next_button(4)

with sb_manual:
    if bfaces:
        st.markdown(f"**{t('sb_manual')}**")
        st.caption(t("manual_help"))
        count = {a["face_id"]: a["panels"] for a in arrays}
        for f in bfaces:
            fid = f["id"]
            if count.get(fid, 0) == 0 and fid not in st.session_state.manual:
                continue  # un pan sans panneau passe à la main d'un clic sur lui (outil « Panneaux à la main »)
            st.session_state[f"man-{fid}"] = fid in st.session_state.manual or fid in st.session_state.manual_pending
            n_txt = f" ({t('panels_count', n=count.get(fid, 0))})" if fid in st.session_state.manual else ""
            st.toggle(f"{f['label']} · {t('by_hand')}{n_txt}", key=f"man-{fid}", on_change=set_manual, args=(fid,))

if objects and any(a["kwp"] > 0 for a in arrays):
    with shade_box:
        try:
            with st.spinner(t("loading_production")):
                lost, table = pv.shade_summary(lat, lon, [a for a in arrays if a["kwp"] > 0])
            c1, c2 = st.columns([1, 2.6], vertical_alignment="center")
            c1.metric(t("ar_loss"), f"−{lost:.1%}".replace("−0.0%", "0%"), help=t("ar_loss_help"))
            c2.plotly_chart(shade_heatmap(table), width="stretch", key="shade-heat")
            st.caption(t("ar_hyp"))
        except ApiError as e:
            st.warning(t("api_error", source=e.source, detail=e.detail), icon=":material/cloud_off:")


def model_panel():
    """Maquette 3D des pans dessinés et tableau des hauteurs, sous la carte."""
    pts = st.session_state.points
    used = sorted({p for f in custom for p in f["pids"]})
    st.markdown(f"#### {t('model_title')}")
    left, right = st.columns([1.7, 1])
    left.plotly_chart(roof3d.model(custom, pts), width="stretch", key="roof3d")
    left.caption(t("model_note"))
    with right:
        st.markdown(f"**{t('heights_title')}**", help=t("corner_heights"))
        table = pd.DataFrame({"point": used, "z": [pts[p][2] for p in used],
                              "faces": [", ".join(f["name"] for f in custom if p in f["pids"]) for p in used]})
        new = st.data_editor(table, hide_index=True, width="stretch", key=f"heights-{st.session_state.z_ver}", column_config={
            "point": st.column_config.NumberColumn(t("corner"), disabled=True, width="small"),
            "z": st.column_config.NumberColumn(t("col_height"), min_value=-50, max_value=200, step=0.1, format="%.2f", width=110),
            "faces": st.column_config.TextColumn(t("faces"), disabled=True)})
        moved = {int(p): float(z) for p, z, old in zip(new["point"], new["z"], table["z"]) if pd.notna(z) and z != old}
        with (st.popover(t("same_height"), icon=":material/align_vertical_top:", width="stretch"),
              st.form("same_height", clear_on_submit=True, border=False)):  # rien n'est recalculé avant « Appliquer »
            chosen = st.multiselect(t("same_points"), used)
            z_all = st.number_input(t("col_height"), -50.0, 200.0, 6.0, 0.1)
            if st.form_submit_button(t("same_apply"), type="primary"):
                moved |= {p: z_all for p in chosen}
        if moved:
            for p, z in moved.items():
                pts[p][2] = z
            st.session_state.z_ver += 1
            sync_custom()
            st.rerun()
        for f in custom:
            st.markdown(f"**{f['name']}** · {f['tilt']:.0f}° · {orientation(f['azimuth']) if f['tilt'] >= 1 else t('flat')} · {f['area']:.0f} m²")
            err = geo.plane_error(f["ring"], f["z"])
            if err > 0.2:  # en dessous : imprécision normale d'un tracé ou d'une mesure
                st.warning(t("not_flat", name=f["name"], pts=", ".join(map(str, f["pids"])), err=f"{err:.2f}"),
                           icon=":material/warning:")


# ---- Carte : vue aérienne swisstopo --------------------------------------------------------------
with map_slot:
    show = st.session_state.show_panels
    equipped = {a["face_id"] for a in arrays if a["kwp"] > 0} if show else set(sel_ids)
    # Les couches qui bougent (pans, panneaux, obstacles) vont dans un groupe ajouté à la carte sans la
    # recréer : la vue ne bouge plus. La carte n'est recréée que si la maison change, ou pour effacer un
    # tracé (epoch) ; la vue courante est alors conservée.
    fit_sig = (round(loc["lat"], 5), round(loc["lon"], 5), ctx)  # la maison affichée, pas les pans choisis
    state = (lang(), fit_sig, st.session_state.epoch, tool == "draw")
    prev = st.session_state.get("map_state")
    if prev != state:
        st.session_state.map_state = state
        st.session_state.base_view = st.session_state.get("live_view") if prev and prev[1] == fit_sig else None
    view = st.session_state.get("base_view")
    recentre = st.session_state.pop("recenter", False)  # « Recentrer » : on cadre les pans choisis
    pts = [(y, x) for f in (bfaces if recentre and bfaces else [f for f in faces if f["building_id"] == ctx])
           for x, y in f["ring"]]
    bounds = [[min(p[0] for p in pts), min(p[1] for p in pts)],
              [max(p[0] for p in pts), max(p[1] for p in pts)]] if pts else None
    center = [(bounds[0][0] + bounds[1][0]) / 2, (bounds[0][1] + bounds[1][1]) / 2] if bounds else [lat, lon]
    fmap = base_map(view["center"] if view else center, view["zoom"] if view else 20, draw=tool == "draw",
                    bounds=None if view else bounds)
    dyn = folium.FeatureGroup(name="dyn", control=False)
    vb = st.session_state.get("live_bounds")
    vb = vb if valid_bounds(vb) else None  # on ne dessine que les pans dans la vue (et ceux choisis)

    def visible(f, m=0.0005):
        if not vb or f.get("custom") or f["id"] in equipped:
            return True
        xs, ys = [p[0] for p in f["ring"]], [p[1] for p in f["ring"]]
        (s_, w_), (n_, e_) = (vb["_southWest"]["lat"], vb["_southWest"]["lng"]), (vb["_northEast"]["lat"],
                                                                                  vb["_northEast"]["lng"])
        return not (max(ys) < s_ - m or min(ys) > n_ + m or max(xs) < w_ - m or min(xs) > e_ + m)

    for f in filter(visible, faces):
        is_custom = f.get("custom", False)
        fill = PANEL if f["id"] in equipped else CUSTOM if is_custom else CLASS_COLORS[f["klasse"]]
        tip = (f"{f['name']} · {f['area']:.0f} m² · {f['tilt']:.0f}°" if is_custom else
               f"{orientation(f['azimuth'])} · {f['tilt']:.0f}° · {f['area']:.0f} m² · {klass(f['klasse'])}")
        folium.Polygon(
            [(y, x) for x, y in f["ring"]],
            color=CUSTOM if is_custom else "#9cc3f5" if f["id"] in equipped else "#ffffff",
            weight=2 if f["id"] in equipped else 1.1, fill=True, fill_color=fill,
            # pendant le dessin, le cadastre s'efface pour laisser voir le vrai toit
            fill_opacity=0.3 if f["id"] in equipped or (is_custom and tool == "draw") else 0.0 if tool == "draw" else 0.55,
            dash_array="4 5" if tool == "draw" and not is_custom else None, tooltip=tip, interactive=tool != "draw",
        ).add_to(dyn)
    labelled = set()  # côtés déjà mesurés : une arête commune à deux pans n'est écrite qu'une fois
    for f in (f for f in bfaces if lengths):  # longueur de chaque côté, toujours visible
        ring = f["ring"] if f.get("custom") else geo.simplify(f["ring"])
        zs = f["z"] if f.get("custom") else geo.plane_heights(ring, f["tilt"], f["azimuth"])
        for i, size in enumerate(geo.side_lengths(ring, zs)):
            (x1, y1), (x2, y2) = ring[i][:2], ring[(i + 1) % len(ring)][:2]
            mid = ((y1 + y2) / 2, (x1 + x2) / 2)
            if size < 0.8 or any(geo.dist_m(mid[1], mid[0], q[1], q[0]) < 0.4 for q in labelled):
                continue
            labelled.add(mid)
            folium.Marker(mid, interactive=False, icon=folium.DivIcon(icon_size=(60, 16), icon_anchor=(30, 8), class_name="len", html=(
                '<div style="text-align:center"><span style="background:rgba(20,23,28,.78);color:#fff;border-radius:4px;'
                f'padding:1px 5px;font:600 11px Inter,sans-serif;white-space:nowrap">{size:.1f} m</span></div>'))).add_to(dyn)
    hover = {}  # groupe -> contour [[lat, lng], ...] : les marqueurs du groupe n'apparaissent qu'au survol de ce contour
    if tool == "draw":  # pans dessinés : points numérotés (hauteur modifiable), poignée, longueur des côtés
        used_pts = {p for f in custom for p in f["pids"]}
        for f in custom:
            hover[str(f["id"])] = [[y, x] for x, y in f["ring"]]
        for pid in sorted(used_pts):
            x, y, z = st.session_state.points[pid]
            groups = " ".join(f"g-{f['id']}" for f in custom if pid in f["pids"])
            folium.Marker([y, x], interactive=False, icon=folium.DivIcon(  # numéro toujours visible, comme sur la maquette
                icon_size=(16, 16), icon_anchor=(8, 8), class_name="num", html=(
                    f'<div style="width:16px;height:16px;border-radius:50%;background:{CUSTOM};color:#14171c;'
                    f'font:700 10px/16px Inter,sans-serif;text-align:center">{pid}</div>'))).add_to(dyn)
            folium.Marker(
                [y, x], draggable=True, z_index_offset=1000,
                tooltip=(f"{t('corner')} {pid} · {z:.2f} m ({t('drag_hint')})"
                         f'<span style="display:none">@c:{pid}:0</span>'),
                icon=folium.DivIcon(icon_size=(96, 22), icon_anchor=(11, 11), class_name=f"hv {groups}", html=(
                    '<div style="display:flex;align-items:center;gap:4px">'
                    f'<div style="flex:none;width:20px;height:20px;border-radius:50%;background:{CUSTOM};color:#14171c;'
                    f'font:700 11px/20px Inter,sans-serif;text-align:center;border:1.5px solid #fff;cursor:grab">{pid}</div>'
                    f'<input type="number" step="0.1" value="{z:.2f}" data-pid="{pid}" title="{t("col_height")}" '
                    'style="width:50px;height:20px;box-sizing:border-box;padding:0 3px;border-radius:4px;'
                    'border:1.5px solid #a78bfa;background:rgba(20,23,28,.9);color:#f0efec;font:600 11px Inter,sans-serif">'
                    '</div>')),
            ).add_to(dyn)
        for f in custom:
            pp = [st.session_state.points[p] for p in f["pids"]]
            cy, cx = sum(q[1] for q in pp) / len(pp), sum(q[0] for q in pp) / len(pp)
            folium.Marker(  # ✥ : glisser tout le pan
                [cy, cx], draggable=True,
                tooltip=(f"{f['name']} ({t('slide_hint')})" f'<span style="display:none">@f:{f["id"]}:0</span>'),
                icon=folium.DivIcon(icon_size=(26, 26), icon_anchor=(13, 13), class_name=f"hv g-{f['id']}", html=(
                    f'<div style="width:26px;height:26px;border-radius:50%;background:{CUSTOM};color:#14171c;'
                    'font:700 16px/24px Inter,sans-serif;text-align:center;border:2px solid #fff;cursor:grab;'
                    'box-shadow:0 0 4px rgba(0,0,0,.7)">✥</div>')),
            ).add_to(dyn)
            folium.Marker(  # ✕ : supprimer le pan (un simple clic)
                [cy, cx],
                tooltip=(f"{t('drawn_delete')}" f'<span style="display:none">@x:{f["id"]}:0</span>'),
                icon=folium.DivIcon(icon_size=(26, 26), icon_anchor=(-8, 13), class_name=f"hv g-{f['id']}", html=(
                    '<div style="width:26px;height:26px;border-radius:50%;background:#d9534f;color:#fff;'
                    'font:700 14px/24px Inter,sans-serif;text-align:center;border:2px solid #fff;cursor:pointer;'
                    'box-shadow:0 0 4px rgba(0,0,0,.7)">✕</div>')),
            ).add_to(dyn)
            for i, p in enumerate(f["pids"]):  # longueur réelle de chaque côté, modifiable, au milieu du côté
                q = f["pids"][(i + 1) % len(f["pids"])]
                (x1, y1, _), (x2, y2, _) = st.session_state.points[p], st.session_state.points[q]
                folium.Marker(
                    [(y1 + y2) / 2, (x1 + x2) / 2],
                    tooltip=folium.Tooltip("", className="tt-void"), z_index_offset=900,
                    icon=folium.DivIcon(icon_size=(84, 20), icon_anchor=(42, 10), class_name=f"hv g-{f['id']}", html=(
                        f'<input type="number" step="0.05" min="0.2" value="{side_length(p, q):.2f}" '
                        f'data-side="{f["id"]}:{i}" title="{t("side_len")}" '
                        'style="width:70px;height:18px;box-sizing:border-box;padding:0 3px;border-radius:4px;'
                        'border:1px solid #fff;background:#14171c;color:#f0efec;font:600 11px Inter,sans-serif">'
                        '<span style="font:600 11px Inter,sans-serif;color:#fff;text-shadow:0 0 3px #000"> m</span>')),
                ).add_to(dyn)
    for fid, lst in (st.session_state.manual.items() if show and tool == "panels" else []):  # poignées des panneaux
        for p in (lst if fid in fe_by_id else []):
            folium.Marker(
                [p["lat"], p["lon"]], draggable=True,
                tooltip=f'{t("panel_handle")}<span style="display:none">@p:{p["id"]}:0</span>',
                icon=folium.DivIcon(icon_size=(16, 16), icon_anchor=(8, 8), html=(
                    '<div style="width:16px;height:16px;border-radius:50%;background:#fff;border:3px solid #3987e5;'
                    'box-shadow:0 0 3px rgba(0,0,0,.7);cursor:grab"></div>')),
            ).add_to(dyn)
    for a in arrays if show else []:  # les panneaux, un rectangle chacun, posés après « Suivant »
        for rect in a["layout"]:
            folium.Polygon([(y, x) for x, y in rect], color="#9cc3f5", weight=0.6, fill=True,
                           fill_color="#16233a", fill_opacity=0.92, interactive=False).add_to(dyn)
    for k, ob in enumerate(st.session_state.obstacles):
        folium.Polygon([(y, x) for x, y in geo.obstacle_rect(store[ob["face_id"]], ob)], color="#ffffff",
                       weight=1, fill=True, fill_color=OBSTACLE, fill_opacity=0.9, interactive=False).add_to(dyn)
        if tool != "add":
            continue  # pas de poignée avec un autre outil
        hover[f"o{ob['uid']}"] = [[y, x] for x, y in geo.obstacle_rect(store[ob["face_id"]], ob)]
        folium.Marker(  # poignée au centre, à glisser pour déplacer l'obstacle ; visible au survol de l'obstacle
            [ob["lat"], ob["lon"]], draggable=True,
            tooltip=(f"{tr(ob['kind'])} · {ob['w']:.2f} × {ob['l']:.2f} m ({t('drag_hint')})"
                     f'<span style="display:none">@o:{k}:0</span>'),
            icon=folium.DivIcon(icon_size=(18, 18), icon_anchor=(9, 9), class_name=f"hv g-o{ob['uid']}", html=(
                f'<div style="width:18px;height:18px;border-radius:50%;background:{OBSTACLE};border:2px solid #fff;'
                'box-shadow:0 0 3px rgba(0,0,0,.7);cursor:grab"></div>')),
        ).add_to(dyn)
        field = ('<input type="number" step="0.05" min="0.1" max="10" value="{v:.2f}" data-ob="{uid}:{k}" title="{title}" '
                 'style="width:52px;height:20px;box-sizing:border-box;padding:0 3px;border-radius:4px;'
                 'border:1.5px solid #ff8c1a;background:rgba(20,23,28,.92);color:#f0efec;font:600 11px Inter,sans-serif">')
        folium.Marker(  # largeur × longueur, modifiables sur place
            [ob["lat"], ob["lon"]], tooltip=folium.Tooltip("", className="tt-void"), z_index_offset=900,
            icon=folium.DivIcon(icon_size=(130, 22), icon_anchor=(65, -14), class_name=f"hv g-o{ob['uid']}", html=(
                '<div style="display:flex;align-items:center;gap:4px;font:600 11px Inter,sans-serif;color:#fff;'
                'text-shadow:0 0 3px #000">' + field.format(v=ob["w"], uid=ob["uid"], k="w", title=t("obst_w")) + "×"
                + field.format(v=ob["l"], uid=ob["uid"], k="l", title=t("obst_l")) + "m</div>")),
        ).add_to(dyn)
        folium.Marker(  # ✕ : supprimer l'obstacle (un simple clic)
            [ob["lat"], ob["lon"]],
            tooltip=(f"{t('obst_delete')}" f'<span style="display:none">@y:{ob["uid"]}:0</span>'),
            icon=folium.DivIcon(icon_size=(22, 22), icon_anchor=(-8, 11), class_name=f"hv g-o{ob['uid']}", html=(
                '<div style="width:22px;height:22px;border-radius:50%;background:#d9534f;color:#fff;'
                'font:700 12px/20px Inter,sans-serif;text-align:center;border:2px solid #fff;cursor:pointer;'
                'box-shadow:0 0 3px rgba(0,0,0,.7)">✕</div>')),
        ).add_to(dyn)
    if sun_at and objects and sun_at[1] > 0:  # ombre au sol à la hauteur du toit, au moment choisi à l'étape 2
        bases = [min(map(roof_height(f), f["ring"])) for f in fe_by_id.values()]
        shadow = [[to_lonlat(x, y)[::-1] for x, y in ring] for ob in objects
                  for ring in shade.footprint(ob, *sun_at, sum(bases) / len(bases) if bases else eave) if len(ring) >= 3]
        if shadow:
            folium.Polygon(shadow, stroke=False, fill=True, fill_color="#05070d", fill_opacity=0.55, fill_rule="nonzero",
                           interactive=False).add_to(dyn)
    for o in st.session_state.around:
        tree, icon = o["kind"] == "tree", "🌳" if o["kind"] == "tree" else "🏢"
        if tree:
            folium.Circle([o["lat"], o["lon"]], radius=o["d"] / 2, color=TREE, weight=2, fill=True, fill_color=TREE,
                          fill_opacity=0.35, interactive=False).add_to(dyn)
        else:
            for ring in around_rings(o):
                folium.Polygon([(y, x) for x, y in ring], color=NEIGHBOUR, weight=1.5, fill=True, fill_color=NEIGHBOUR,
                               fill_opacity=0.35, interactive=False).add_to(dyn)
        movable = tool in OBSTACLE_TOOLS and (tree or not o["rings"])  # un bâtiment du cadastre reste à sa place
        folium.Marker(
            [o["lat"], o["lon"]], draggable=movable, z_index_offset=800,
            tooltip=f"{o.get('name', '')} · {o['h']:.0f} m" + (f" ({t('drag_hint')})" if movable else "")
                    + f'<span style="display:none">@t:{o["uid"]}:0</span>',
            icon=folium.DivIcon(icon_size=(74, 24), icon_anchor=(37, 12), html=(
                f'<div style="text-align:center;font:600 12px/22px Inter,sans-serif;color:#fff;background:rgba(20,23,28,.8);'
                f'border:1.5px solid {TREE if tree else NEIGHBOUR};border-radius:12px;white-space:nowrap">{icon} {o["h"]:.0f} m</div>')),
        ).add_to(dyn)
    dyn.add_child(DragEnd())  # en dernier : les marqueurs doivent déjà exister
    if tool == "draw":
        dyn.add_child(DrawHelper(seen_drawings))
    dyn.add_child(HoverReveal(hover))  # cache les poignées, numéros et mesures tant qu'on ne survole pas le pan
    out = st_folium(fmap, feature_group_to_add=dyn, height=MAP_HEIGHT, use_container_width=True,
                    returned_objects=["last_clicked", "all_drawings", "center", "zoom", "bounds", "last_object_clicked",
                                      "last_object_clicked_tooltip", "last_object_clicked_count"],
                    key=f"roofmap-{st.session_state.epoch}-{lang()}-{tool == 'draw'}")
    if out and out.get("center") and out.get("zoom"):  # vue actuelle, pour recréer la carte au même endroit
        st.session_state.live_view = {"center": [out["center"]["lat"], out["center"]["lng"]], "zoom": out["zoom"]}
    st.caption(t("map_note"))
    if custom:
        model_panel()
    changed = handle_drawings(out) or handle_drag(out) or handle_panel_click(out, tool) or handle_delete_click(out)         or handle_click(out, tool)
    if out and valid_bounds(out.get("bounds")):  # les toits se chargent autour de la vue, sans cliquer
        st.session_state.live_bounds = out["bounds"]
        if (out.get("zoom") or 0) >= 17:
            with st.spinner(t("loading_roofs")):
                changed = load_cells(out["bounds"]) > 0 or changed
        else:
            st.caption(t("zoom_more"))
    if changed:
        st.rerun()

# ---- Étape 5 : production ---------------------------------------------------------------------
RATING_STEPS = ((0.95, 5), (0.90, 4), (0.80, 3), (0.65, 2))  # part du rendement optimal -> classe (5 = excellente)


def rating(ratio: float) -> int:
    return next((k for limit, k in RATING_STEPS if ratio >= limit), 1)


with tab_prod:
    kwp = sum(a["kwp"] for a in arrays)
    if not st.session_state.show_panels:
        st.session_state.pop("system", None)
        st.info(t("show_first"), icon=":material/solar_power:")
    elif kwp <= 0:
        st.session_state.pop("system", None)
        st.info(t("pick_face"), icon=":material/solar_power:")
    else:
        active = [a for a in arrays if a["kwp"] > 0]
        try:
            with st.spinner(t("loading_production")):
                avg = pv.average(lat, lon, active, loss)
                hourly, sources = pv.hourly(lat, lon, active, loss)
        except ApiError as e:
            fail(e)
        per_face, best = avg["per_face"], avg["best"]
        if avg["source"] != "PVGIS" or set(sources.values()) == {"Open-Meteo"}:
            st.warning(t("src_fallback"), icon=":material/cloud_off:")
        monthly = sum(per_face)
        annual = monthly.sum()
        panels = sum(a["panels"] for a in arrays)
        st.session_state.system = {"lat": lat, "lon": lon, "loss": loss, "kwp": kwp, "annual": annual,
                                   "arrays": arrays}
        m = st.columns(4)
        m[0].metric(t("m_annual"), f"{kwh(annual)} kWh")
        m[1].metric(t("m_power"), f"{kwp:.1f} {t('unit_kwp')}")
        m[2].metric(t("m_specific"), f"{kwh(annual / kwp)} kWh/{t('unit_kwp')}")
        m[3].metric(t("m_panels"), f"≈ {panels}")

        # Évaluation : rendement (kWh par kWc) comparé au meilleur cas possible à cet endroit
        ratio = annual / (kwp * best["yield"])
        grade = rating(ratio)
        verdict = (f"**{t('eval_title')} : {klass(grade)}** · "
                   + t("eval_text", pct=f"{ratio:.0%}", y=kwh(best["yield"]), tilt=best["tilt"],
                       orient=orientation(best["azimuth"])))
        (st.success if grade >= 4 else st.info if grade == 3 else st.warning)(verdict, icon=":material/star:")
        rows = []
        for a, series in zip(active, per_face):
            spec = series.sum() / a["kwp"]
            rows.append({t("col_face"): a["label"], t("col_orient"): orientation(a["azimuth"]),
                         t("col_tilt"): f"{a['tilt']:.0f}°", t("m_panels"): a["panels"],
                         t("m_power"): round(a["kwp"], 2), t("col_kwh"): round(series.sum()),
                         t("col_spec"): round(spec), t("col_pct"): round(100 * spec / best["yield"]),
                         t("col_eval"): klass(rating(spec / best["yield"]))})
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch",
                     column_config={t("col_pct"): st.column_config.NumberColumn(format="%d %%"),
                                    t("col_kwh"): st.column_config.NumberColumn(format="%d"),
                                    t("col_spec"): st.column_config.NumberColumn(format="%d")})
        st.caption(t("eval_note", src=avg["source"], lim=" · ".join(f"{klass(k)} ≥ {lim:.0%}" for lim, k in RATING_STEPS)))

        fig = go.Figure(go.Bar(x=months(), y=monthly.values, marker_color=BLUE,
                               hovertemplate="%{x} : %{y:,.0f} kWh<extra></extra>"))
        st.plotly_chart(style(fig, t("c_monthly_avg"), t("y_month")), width="stretch")
        note = "note_basic" if avg["source"] == "PVGIS" else "note_fallback"
        st.caption(t(note, loss=loss, wp=panel_wp, l=panel_l, w=panel_w, a=pv.YEARS[0], b=pv.YEARS[1]))

        real_year(hourly, sources)
        source_help()
