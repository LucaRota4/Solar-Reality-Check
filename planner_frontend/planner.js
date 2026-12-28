// Composant Streamlit sans build : la maison animée, la frise de la journée et le calendrier du mois.
// Tout se recalcule ici, minute par minute, pour répondre pendant qu'on fait glisser ; Python refait ensuite l'année entière.
// Les règles (cycles, jours de lancement, présence) sont celles de load.py : garder les deux d'accord.
const DAY = 1440, $ = id => document.getElementById(id);
let A = null, D = [], B = {}, M = null, day = 0, now = 780, sel = null, playing = false, rev = 0;
let wantDay = null, undoStack = [], menuOpen = false, drag = null;
const freqMode = {};

const post = (type, extra) => window.parent.postMessage(Object.assign({isStreamlitMessage: true, type}, extra), "*");
const resize = () => post("streamlit:setFrameHeight", {height: Math.ceil(document.body.scrollHeight) + 2});
const T = (k, v = {}) => (A.txt[k] || k).replace(/\{(\w+)\}/g, (_, x) => v[x]);
const esc = s => String(s).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const kw = x => x < 0.05 ? "0" : x < 10 ? x.toFixed(1) : x.toFixed(0);
const kwh = x => x < 10 ? x.toFixed(1) : Math.round(x).toString().replace(/\B(?=(\d{3})+$)/g, "'");
const pct = x => `${Math.round(100 * x)} %`;
const clock = m => `${Math.floor(m / 60) % 24}:${String(Math.round(m % 60)).padStart(2, "0")}`;
const clone = x => JSON.parse(JSON.stringify(x));

// ---- Calcul -----------------------------------------------------------------------------------
function cycle(shape, energy, minutes) {
  const n = Math.max(1, Math.round(minutes)), parts = A.shapes[shape], sum = parts.reduce((s, p) => s + p[0], 0), w = new Float64Array(n);
  let i = 0, end = parts[0][0] / sum, total = 0;
  for (let m = 0; m < n; m++) {
    while (i < parts.length - 1 && (m + .5) / n > end + 1e-12) end += parts[++i][0] / sum;
    total += w[m] = parts[i][1];
  }
  return w.map(x => x / total * energy * 60);
}
function charge(energy, power) {
  const n = energy / power * 60, full = Math.floor(n), out = new Float64Array(full + 1).fill(power);
  out[full] = power * (n - full);
  return out;
}
const weekday = d => ((A.first_wd + d) % 7 + 7) % 7;
function isHome(wd, h) { const p = A.presence[wd]; return !(p.away && p.leave <= h && h < p.back); }
function runDays(dev) {  // jours du mois affiché, plus la veille (un cycle peut passer minuit)
  const every = Math.max(1, dev.every), first = dev.phase % every, out = [];
  if (!A.seasons[dev.season].includes(A.month)) return out;
  for (let k = Math.max(0, Math.floor((A.first_doy - 2 - first) / every)); ; k++) {
    const d = Math.floor(first + k * every) - A.first_doy;
    if (d >= A.days) return out;
    if (d >= -1) out.push(d);
  }
}
function item(key) {
  if (key === "boiler") return {key, name: T("big_boiler"), icon: "boiler", times: [B.boiler.start], power: charge(B.boiler.kwh, B.boiler.kw), days: range(-1, A.days), shift: true};
  if (key === "ev") return {key, name: T("big_ev"), icon: "ev", times: [B.ev.start], power: charge(evKwh(), B.ev.kw), days: range(-1, A.days).filter(d => B.ev.days.includes(weekday(d))), shift: true, athome: true};
  const d = D[key];
  return {key, name: d.name, icon: d.icon, times: d.times, power: cycle(d.shape, d.kwh, d.minutes), days: runDays(d), home: d.home, athome: d.home, shift: !d.home, off: !d.on};
}
const evKwh = () => B.ev.km * B.ev.kwh100 / 100 / Math.max(1, B.ev.days.length);
const range = (a, b) => Array.from({length: b - a}, (_, i) => a + i);
function loadOf(it) {
  const out = new Float32Array(A.days * DAY);
  if (it.off) return out;
  for (const d of it.days) for (const h of it.times) {
    if (it.home && !isHome(weekday(d), h)) continue;
    const s = d * DAY + Math.round(h * 60);
    for (let m = Math.max(0, -s); m < it.power.length && s + m < out.length; m++) out[s + m] += it.power[m];
  }
  return out;
}
function compute(only) {
  const n = A.days * DAY;
  if (!only || !M) {
    M = {pv: new Float32Array(n), base: new Float32Array(n), items: {}, arr: {}, top: 0};
    for (let i = 0; i < n; i++) { M.pv[i] = A.pv[Math.floor(i / 10)]; M.base[i] = A.base[Math.floor(i / 10)]; if (M.pv[i] > M.top) M.top = M.pv[i]; }
    M.clear = Array.from({length: 144}, (_, s) => Math.max(...range(0, A.days).map(d => A.pv[d * 144 + s])));  // meilleur soleil du mois
    M.rise = M.clear.findIndex(x => x > 0.01) * 10; M.set = (144 - [...M.clear].reverse().findIndex(x => x > 0.01)) * 10;
    M.noon = range(0, A.days).reduce((s, d) => s + range(69, 81).reduce((a, i) => a + A.pv[d * 144 + i], 0) / 12, 0) / A.days;
    keys().forEach(k => { M.items[k] = item(k); M.arr[k] = loadOf(M.items[k]); });
  } else { M.items[only] = item(only); M.arr[only] = loadOf(M.items[only]); }
  M.use = Float32Array.from(M.base);
  for (const k in M.arr) { const a = M.arr[k]; for (let i = 0; i < n; i++) M.use[i] += a[i]; }
  M.d = range(0, A.days).map(d => {
    let made = 0, used = 0, own = 0;
    for (let i = d * DAY; i < (d + 1) * DAY; i++) { made += M.pv[i]; used += M.use[i]; own += Math.min(M.pv[i], M.use[i]); }
    return {made: made / 60, used: used / 60, own: own / 60};
  });
}
const keys = () => [...D.keys()].map(String).concat(B.boiler.on ? ["boiler"] : [], B.ev.on ? ["ev"] : []);
// Un lancement à l'heure h du jour affiché : ce que le toit peut lui donner une fois le reste de la maison servi
function launch(k, h, dd = day) {
  const it = M.items[k], own = M.arr[k], s = dd * DAY + Math.round(h * 60), n = M.pv.length;
  let sun = 0, all = 0, top = 0, free = 0, tops = 0;
  for (const p of it.power) if (p > top) top = p;
  for (let m = 0; m < it.power.length; m++) {
    const i = (s + m) % n, f = Math.max(0, M.pv[i] - (M.use[i] - own[i])), p = it.power[m];
    sun += Math.min(p, f); all += p;
    if (p >= .95 * top) { free += f; tops++; }
  }
  return {sun: sun / 60, all: all / 60, share: all ? sun / all : 0, top, free: free / tops};
}
const runs = (k, d = day) => M.items[k].days.includes(d) && !M.items[k].off;
function best(k) {  // parmi les départs presque aussi bons que le meilleur, le plus proche de midi
  const all = range(24, 89).map(q => q / 4).filter(h => !M.items[k].athome || isHome(weekday(day), h)).map(h => ({h, share: launch(k, h).share}));
  const top = Math.max(...all.map(x => x.share));
  return all.filter(x => x.share >= top - .02).sort((x, y) => Math.abs(x.h - 12) - Math.abs(y.h - 12))[0];
}

// ---- Changements ------------------------------------------------------------------------------
function change(fn, redraw = true) {
  undoStack.push(JSON.stringify([D, B])); if (undoStack.length > 60) undoStack.shift();
  fn(); compute(); redraw ? draw() : soft(); send();
}
function send(extra = {}) {
  rev = Date.now();
  post("streamlit:setComponentValue", {value: {rev, devices: D, big: B, ...extra}, dataType: "json"});
}
function goMonth(step, to = null, d = null) {
  let m = to || A.month + step;
  if (m < 1 || m > 12) return;
  if (m === A.month) return;
  wantDay = d; document.body.classList.add("wait"); send({month: m});
}
function goDay(step) {
  const d = day + step;
  if (d < 0) return goMonth(-1, null, "last");
  if (d >= A.days) return goMonth(1, null, "first");
  day = d; draw();
}

// ---- Maison -----------------------------------------------------------------------------------
const SPOTS = [[318, 222], [368, 222], [418, 222], [468, 222], [343, 268], [393, 268], [443, 268], [493, 268]];
function buildScene() {
  const ev = B.ev.on, gears = keys().filter(k => k !== "ev" && !M.items[k].off).slice(0, 8);
  $("scene").innerHTML = `<svg viewBox="0 0 900 340" role="img" aria-label="${esc(T("cp_scene"))}">
  <defs><linearGradient id="sky" x1="0" y1="0" x2="0" y2="1"><stop id="s0"/><stop offset="1" id="s1"/></linearGradient>
    <radialGradient id="halo"><stop stop-color="#ffd970" stop-opacity=".75"/><stop offset="1" stop-color="#ffd970" stop-opacity="0"/></radialGradient></defs>
  <rect width="900" height="340" fill="url(#sky)"/>
  <g id="stars" fill="#fff">${range(0, 26).map(i => `<circle cx="${(i * 197) % 900}" cy="${(i * 71) % 170 + 8}" r="${1 + i % 3 * .4}" opacity="${.4 + i % 4 * .15}"/>`).join("")}</g>
  <g id="sun"><circle r="74" id="glow" fill="url(#halo)"/><circle r="25" fill="#ffcf4a"/></g>
  <g id="cloud" fill="#cfd8e3"><ellipse cx="0" cy="12" rx="46" ry="17"/><circle cx="-16" cy="2" r="18"/><circle cx="13" cy="-4" r="23"/></g>
  <path d="M0 300Q220 270 450 296T900 290V340H0z" fill="#2c4a37" id="ground"/>
  <path d="M112 300v-52" stroke="#6b4c35" stroke-width="9" stroke-linecap="round"/><path d="M112 262l-17-15M112 254l16-18" stroke="#6b4c35" stroke-width="4" stroke-linecap="round"/>
  <g id="crown"><circle cx="92" cy="226" r="27"/><circle cx="130" cy="220" r="30"/><circle cx="111" cy="200" r="28"/></g>
  <path d="M286 190h244v114H286z" fill="#e9e3d6"/><path d="M286 190h244v114H286z" fill="#10131a" id="dim"/>
  <path d="M286 246h244" stroke="#b9b09c" stroke-width="4"/>
  <path d="M262 196 408 98l146 98z" fill="#8d4b3b"/>
  <g transform="matrix(.83 .557 0 1 418 97)"><rect width="150" height="8" y="-7" fill="#1b2f55"/><path d="M0 -7h150" stroke="#7fb0f3" stroke-width="2.500" id="shine"/>${range(1, 5).map(i => `<path d="M${i * 30} -7v8" stroke="#6f8fc4" stroke-width="1.500"/>`).join("")}</g>
  <path d="M770 304V130M738 150h64M746 172h48" stroke="#7b7f88" stroke-width="7" stroke-linecap="round"/>
  <path d="M900 142Q850 164 802 150" stroke="#7b7f88" stroke-width="2" fill="none"/>
  ${ev ? `<g id="car" transform="translate(585 268)"><path d="M0 30V17l12-5 13-17h38l16 17 17 5v13z" fill="#dfe3ea"/><path d="M19 10 29-1h14v11zM48-1h12l10 11H48z" fill="#28303e"/><circle cx="22" cy="31" r="9" fill="#1a1d23" stroke="#aab" stroke-width="3"/><circle cx="74" cy="31" r="9" fill="#1a1d23" stroke="#aab" stroke-width="3"/></g><path d="M530 276q28 26 55 14" fill="none" stroke="#3a3f4a" stroke-width="4"/><path id="fcar" class="flow" d="M530 276q28 26 55 14" stroke="#fff"/>` : ""}
  <path d="M530 158Q650 178 768 151" fill="none" stroke="#11151c" stroke-opacity=".45" stroke-width="4"/><path d="M530 232Q650 246 768 173" fill="none" stroke="#11151c" stroke-opacity=".45" stroke-width="4"/>
  <path id="fown" class="flow" d="M474 146V240" stroke="#19d6b0"/><path id="fsold" class="flow" d="M530 158Q650 178 768 151" stroke="#ff8b50"/><path id="fbought" class="flow" d="M768 173Q650 246 530 232" stroke="#58a6ff"/>
  ${gears.map((k, i) => `<g class="gear" data-k="${k}" transform="translate(${SPOTS[i]})"><circle r="19"/><g transform="translate(-12 -12)">${icon(M.items[k].icon, "").replace("<svg", '<svg width="24" height="24"')}</g></g>`).join("")}
  <text id="troof" x="392" y="172" text-anchor="middle"></text><text id="thouse" x="274" y="290" text-anchor="end"></text>
  <text id="tsold" x="650" y="142" text-anchor="middle"></text><text id="tbought" x="655" y="250" text-anchor="middle"></text>
  <text x="770" y="326" text-anchor="middle" class="small">${esc(T("cp_grid"))}</text></svg>`;
  const m = A.month; $("crown").setAttribute("fill", m > 4 && m < 10 ? "#3f7d46" : m === 4 ? "#6f9d4e" : m > 9 && m < 12 ? "#b0702f" : "#8d9aa8");
  $("crown").setAttribute("opacity", m < 4 || m > 11 ? .25 : 1); $("ground").setAttribute("fill", m < 3 || m > 11 ? "#5d6b74" : "#2c4a37");
}
const mix = (a, b, x) => "rgb(" + a.map((v, i) => Math.round(v + (b[i] - v) * x)).join() + ")";
let lastText = 0;
function scene(t = performance.now()) {
  const i = day * DAY + Math.min(DAY - 1, Math.floor(now)), pv = M.pv[i], use = M.use[i], own = Math.min(pv, use), sold = pv - own, bought = use - own;
  // Hauteur du soleil à midi selon la saison : basse en décembre, haute en juin (latitude 47°)
  const high = (43 + 23.4 * Math.sin(2 * Math.PI * (A.first_doy + day - 80) / 365)) / 67, f = (now - M.rise) / (M.set - M.rise), up = f > 0 && f < 1 ? Math.sin(Math.PI * f) : 0;
  const light = Math.min(1, up * 2.6), sky = M.clear[Math.floor(now / 10) % 144], clear = sky > .08 * M.top ? Math.min(1, pv / sky) : 1;
  const x = 40 + 820 * f, y = 300 - 262 * high * Math.sin(Math.PI * Math.max(0, Math.min(1, f)));
  $("sun").setAttribute("transform", `translate(${x} ${y})`); $("sun").style.opacity = up > 0 ? 1 : 0; $("glow").style.opacity = clear;
  $("cloud").setAttribute("transform", `translate(${x + 6} ${y + 6}) scale(${1.1 + .3 * (1 - clear)})`); $("cloud").style.opacity = up > 0 ? Math.min(.96, (1 - clear) * 1.5) : 0;
  $("stars").style.opacity = 1 - light; $("dim").style.opacity = .72 - .5 * light;
  $("s0").setAttribute("stop-color", mix([9, 13, 30], [52, 116, 184].map(v => v * (.62 + .38 * clear)), light)); $("s1").setAttribute("stop-color", mix([24, 30, 56], [152, 194, 226].map(v => v * (.68 + .32 * clear)), light));
  $("shine").style.opacity = Math.min(1, pv / (M.top || 1) + .15);
  const flow = (id, v) => { const e = $(id); if (e) { e.style.opacity = v > .03 ? 1 : 0; e.style.strokeWidth = 4 + Math.min(9, 2.4 * Math.sqrt(v)); } };
  flow("fown", own); flow("fsold", sold); flow("fbought", bought); flow("fcar", B.ev.on ? M.arr.ev[i] : 0);
  document.querySelectorAll(".gear").forEach(g => g.classList.toggle("on", M.arr[g.dataset.k][i] > .02));
  $("head").style.left = `${now / DAY * 100}%`;
  if (playing && t - lastText < 110) return;  // chiffres lisibles pendant l'animation
  lastText = t;
  $("clock").textContent = clock(Math.floor(now)); $("scrub").value = now;
  const lab = (id, k, v) => $(id).textContent = v > .03 ? `${T(k)} ${kw(v)} kW` : "";
  $("troof").textContent = `${T("cp_roof")} ${kw(pv)} kW`; $("thouse").textContent = `${T("cp_house")} ${kw(use)} kW`; lab("tsold", "cp_leaves", sold); lab("tbought", "cp_comes", bought);
  const v = {p: `<b class="sun">${kw(pv)}\u00a0kW</b>`, u: `<b>${kw(use)}\u00a0kW</b>`, s: `<b class="sold">${kw(sold)}\u00a0kW</b>`, b: `<b class="bought">${kw(bought)}\u00a0kW</b>`};
  const on = keys().filter(k => M.arr[k][i] > .02).map(k => esc(M.items[k].name));
  $("say").innerHTML = T(pv < .03 ? "cp_say_night" : sold > .03 ? "cp_say_more" : "cp_say_less", v) + (on.length ? " " + T("cp_say_on", {list: on.join(", ")}) : "");
}
let raf = 0, last = 0;
function tick(t) {
  if (!playing) return;
  now += Math.min(100, t - last) * DAY / 26000; last = t;  // une journée en 26 secondes
  if (now >= DAY - 1) { now = DAY - 1; playing = false; label(); }
  scene(t); if (playing) raf = requestAnimationFrame(tick);
}
function play(on) { playing = on; if (on) { if (now >= DAY - 2) now = Math.max(0, M.rise - 60); last = performance.now(); raf = requestAnimationFrame(tick); } label(); if (!on) scene(); }
const label = () => $("play").textContent = playing ? `❚❚  ${T("cp_pause")}` : `▶  ${T("cp_play")}`;

// ---- Frise ------------------------------------------------------------------------------------
function chart() {
  const a = day * DAY, top = Math.max(M.top, ...M.use.subarray(a, a + DAY)) * 1.06 || 1, H = 210, y = v => (H - v / top * H).toFixed(1);
  let own = "", use = "", pv = "";
  for (let m = 0; m < DAY; m++) {
    const p = M.pv[a + m], u = M.use[a + m];
    own += `L${m} ${y(Math.min(p, u))}L${m + 1} ${y(Math.min(p, u))}`; use += `L${m} ${y(u)}L${m + 1} ${y(u)}`; pv += `L${m} ${y(p)}L${m + 1} ${y(p)}`;
  }
  const area = p => `M0 ${H}${p}L${DAY} ${H}z`, step = [.5, 1, 2, 5, 10, 20, 50].find(s => top / s <= 4.5) || 100;
  // Du fond vers l'avant : production (orange là où personne n'en veut), consommation (bleu), puis la part commune en vert
  $("chart").innerHTML = range(1, Math.floor(top / step) + 1).map(i => `<div class="g" style="top:${y(i * step)}px"><span>${i * step} kW</span></div>`).join("")
    + `<svg viewBox="0 0 ${DAY} ${H}" preserveAspectRatio="none"><path d="${area(pv)}" fill="var(--sold)" opacity=".88"/><path d="${area(use)}" fill="var(--bought)"/><path d="${area(own)}" fill="var(--own)"/><path d="M0 ${H}${pv}" fill="none" stroke="var(--sun)" stroke-width="2.500" vector-effect="non-scaling-stroke"/></svg>`;
}
function strip(k) {  // plus c'est vert, plus le toit peut alimenter un départ à cette heure
  const stops = range(0, 48).map(q => `rgba(0,168,136,${(launch(k, q / 2).share * .62).toFixed(2)}) ${(q / 48 * 100).toFixed(1)}%`);
  return `linear-gradient(90deg, ${stops.join()})`;
}
function shareChip(k) {
  const it = M.items[k]; if (it.off || !runs(k)) return "—";
  const l = it.times.filter(h => !it.home || isHome(weekday(day), h)).map(h => launch(k, h)), all = l.reduce((s, x) => s + x.all, 0);
  return all ? `☀ ${pct(l.reduce((s, x) => s + x.sun, 0) / all)}` : "—";
}
function lanes() {
  const rest = A.base.slice(day * 144, (day + 1) * 144).reduce((s, x) => s + x, 0) / 6;
  $("lanes").innerHTML = keys().map(k => {
    const it = M.items[k], ghost = it.off || !runs(k);
    return `<div class="lane${sel === k ? " sel" : ""}${it.off ? " off" : ""}" data-k="${k}"><div class="row"><button class="lab" aria-expanded="${sel === k}">${icon(it.icon)}<span class="nm">${esc(it.name)}</span><span class="chip">${shareChip(k)}</span></button>
      <div class="plot" style="background-image:${it.off ? "none" : strip(k)}">${it.times.map((h, i) => {
        const gone = it.home && !isHome(weekday(day), h), w = Math.min(it.power.length, DAY - h * 60) / DAY * 100;
        return `<button class="block${ghost || gone ? " ghost" : ""}${late(k, h) ? " late" : ""}" data-i="${i}" style="left:${h / 24 * 100}%;width:${w}%" aria-label="${esc(it.name)} ${clock(h * 60)}" title="${esc(it.off ? "" : gone ? T("cp_nobody") : ghost ? T("cp_not_today") : T("cp_drag"))}"><span class="tm">${clock(h * 60)}</span></button>`;
      }).join("")}</div></div>${sel === k ? `<div class="edit" id="edit"></div>` : ""}</div>`;
  }).join("") + (B.heat_pump.on ? `<div class="lane" data-k="heat_pump"><div class="row"><button class="lab">${icon("heat_pump")}<span class="nm">${esc(T("big_heat_pump"))}</span></button><div class="plot free">${esc(T("cp_hp"))}</div></div>${sel === "heat_pump" ? `<div class="edit" id="edit"></div>` : ""}</div>` : "")
    + `<div class="lane"><div class="row"><div class="lab">${icon("rest")}<span class="nm">${esc(T("cp_rest"))}</span></div><div class="plot free">${esc(T(B.heat_pump.on ? "cp_rest_hp" : "cp_rest_info", {kwh: kwh(rest)}))}</div></div></div>`;
  if (sel) editor();
}
// L'heure s'écrit à gauche du bloc quand il ne reste plus la place à droite
const late = (k, h) => { const w = $("chart").clientWidth; return h / 24 * w + Math.max(14, M.items[k].power.length / DAY * w) + 50 > w; };
const snap = h => Math.max(0, Math.min(23.75, Math.round(h * 4) / 4));
function setTime(k, i, h) {
  if (k === "boiler") B.boiler.start = h; else if (k === "ev") B.ev.start = h; else D[k].times[i] = h;
}
$("lanes").addEventListener("pointerdown", e => {
  const b = e.target.closest(".block"); if (!b || e.button) return;
  const k = b.closest(".lane").dataset.k, plot = b.parentElement.getBoundingClientRect(), i = +b.dataset.i;
  drag = {b, k, i, plot, x: e.clientX, h0: M.items[k].times[i], h: M.items[k].times[i], before: JSON.stringify([D, B]), moved: false};
  b.setPointerCapture(e.pointerId); if (playing) play(false);
});
$("lanes").addEventListener("pointermove", e => {
  if (!drag) return;
  if (!drag.moved && Math.abs(e.clientX - drag.x) < 4) return;
  if (!drag.moved) { drag.moved = true; drag.b.classList.add("drag"); drag.b.insertAdjacentHTML("beforeend", '<span class="bubble"></span>'); }
  const h = snap(drag.h0 + (e.clientX - drag.x) / drag.plot.width * 24);
  if (h !== drag.h || !drag.drawn) { drag.h = h; drag.drawn = true; if (!drag.raf) drag.raf = requestAnimationFrame(dragDraw); }
});
function dragDraw() {
  if (!drag) return;
  drag.raf = 0; setTime(drag.k, drag.i, drag.h); compute(drag.k);
  drag.b.style.left = `${drag.h / 24 * 100}%`; drag.b.classList.toggle("late", late(drag.k, drag.h)); drag.b.querySelector(".tm").textContent = clock(drag.h * 60);
  drag.b.querySelector(".bubble").textContent = `☀ ${pct(launch(drag.k, drag.h).share)} · ${clock(drag.h * 60)}`;
  now = Math.min(DAY - 1, drag.h * 60 + 1); chart(); scene(); calendar(); chips(); if (sel === drag.k) derived();
}
const chips = () => document.querySelectorAll(".lane[data-k]").forEach(l => { const c = l.querySelector(".chip"); if (c) c.textContent = shareChip(l.dataset.k); });
function drop(e) {
  if (!drag) return;
  const g = drag; drag = null; if (g.raf) cancelAnimationFrame(g.raf);
  if (!g.moved) { if (e.type === "pointerup") select(g.k); return; }
  if (e.type === "pointercancel") { [D, B] = JSON.parse(g.before); compute(); draw(); return; }
  setTime(g.k, g.i, g.h); compute(); draw();
  if (g.h !== g.h0) { undoStack.push(g.before); $("undo").disabled = false; send(); }
}
$("lanes").addEventListener("pointerup", drop); $("lanes").addEventListener("pointercancel", drop);
$("lanes").addEventListener("click", e => { const l = e.target.closest("button.lab"); if (l) select(l.closest(".lane").dataset.k); });
$("lanes").addEventListener("keydown", e => {
  const b = e.target.closest(".block"), s = {ArrowLeft: -.25, ArrowRight: .25}[e.key];
  if (b && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); return select(b.closest(".lane").dataset.k); }
  if (!b || !s) return;
  e.preventDefault(); const k = b.closest(".lane").dataset.k, i = +b.dataset.i;
  change(() => setTime(k, i, snap(M.items[k].times[i] + s))); document.querySelector(`.lane[data-k="${k}"] .block[data-i="${i}"]`).focus();
});
function select(k) { sel = sel === k ? null : k; lanes(); resize(); }

// ---- Réglage d'un appareil --------------------------------------------------------------------
function mode(d, k) {  // rythme affiché : ce que l'utilisateur a choisi, sinon le plus parlant
  const near = x => Math.abs(x - Math.round(x)) < .011 && x > .9;
  if (freqMode[k]) return freqMode[k];
  if (d.every <= 1) return "day";
  if (near(7 / d.every)) return "week";
  if (near(d.every)) return "every";
  return near(365 / 12 / d.every) ? "month" : "year";
}
const SPAN = {week: 7, month: 365 / 12, year: 365};
const count = (d, m) => m === "day" ? d.times.length : m === "every" ? Math.round(d.every) : Math.round(SPAN[m] / d.every);
function setFreq(d, m, n) {
  n = Math.max(1, Math.round(n) || 1);
  if (m === "day") {
    n = Math.min(n, 12); d.every = 1;
    while (d.times.length < n) d.times.push(d.times[d.times.length - 1] + (d.times[d.times.length - 1] <= 18 ? 5 : -5 * d.times.length));
    d.times.length = n; d.times.sort((a, b) => a - b);
  } else d.every = m === "every" ? Math.min(365, n) : Math.max(1, SPAN[m] / n);
}
const num = (f, lab, v, min, max, step, unit = "") => `<label class="f">${esc(lab)}<span class="in"><input type="number" data-f="${f}" value="${+(+v).toFixed(3)}" min="${min}" max="${max}" step="${step}">${unit}</span></label>`;
const timeBox = (f, h) => `<input type="time" data-f="${f}" value="${clock(h * 60).padStart(5, "0")}">`;
function editor() {
  const box = $("edit"), k = sel; if (!box) return;
  let html;
  if (k === "heat_pump") html = num("hp_kwh", T("hp_kwh"), B.heat_pump.kwh, 100, 50000, 100);
  else if (k === "boiler") html = num("b_kwh", T("big_kwh_day"), B.boiler.kwh, .1, 50, .5) + num("b_kw", T("big_kw"), B.boiler.kw, .5, 20, .5) + `<label class="f">${esc(T("big_start"))}${timeBox("t0", B.boiler.start)}</label>`;
  else if (k === "ev") html = num("e_km", T("ev_km"), B.ev.km, 1, 5000, 10) + num("e_kwh100", T("ev_kwh100"), B.ev.kwh100, 5, 60, .5) + num("e_kw", T("big_kw"), B.ev.kw, 1, 22, .1) + `<label class="f">${esc(T("big_start"))}${timeBox("t0", B.ev.start)}</label>
    <div class="f">${esc(T("ev_days"))}<span class="in">${range(0, 7).map(i => `<button class="day${B.ev.days.includes(i) ? " on" : ""}" data-d="${i}" aria-pressed="${B.ev.days.includes(i)}">${esc(A.weekdays[i].slice(0, 2))}</button>`).join("")}</span></div>`;
  else {
    const d = D[k], m = mode(d, k), opt = (list, v) => list.map(([a, b]) => `<option value="${a}"${a === v ? " selected" : ""}>${esc(b)}</option>`).join("");
    const pre = m === "every" ? T("cp_every") : "";
    html = `<label class="f">${esc(T("dev_name"))}<input type="text" data-f="name" value="${esc(d.name)}" maxlength="40"></label>`
      + num("kwh", T("cp_energy"), d.kwh, .01, 50, .1, "kWh") + num("minutes", T("cp_length"), d.minutes, 1, 1440, 5, "min")
      + `<div class="f">${esc(T("cp_howoften"))}<span class="in">${esc(pre)}<input type="number" data-f="n" aria-label="${esc(T("cp_howoften"))}" value="${count(d, m)}" min="1" max="365" step="1"><select data-f="mode" aria-label="${esc(T("cp_howoften"))}">${opt([["day", T("cp_per_day")], ["week", T("cp_per_week")], ["month", T("cp_per_month")], ["year", T("cp_per_year")], ["every", T(m === "every" ? "cp_days" : "cp_per_every")]], m)}</select></span></div>`
      + `<div class="f">${esc(T("cp_at"))}<span class="in">${d.times.map((h, i) => timeBox("t" + i, h)).join("")}</span></div>`
      + `<label class="f">${esc(T("dev_season"))}<select data-f="season">${opt(["all", "summer", "winter"].map(s => [s, T("se_" + s)]), d.season)}</select></label>`
      + `<label class="f check"><input type="checkbox" data-f="home"${d.home ? " checked" : ""}>${esc(T("cp_home"))}</label>`
      + `<details><summary>${esc(T("cp_tech"))}</summary><label class="f">${esc(T("dev_shape"))}<select data-f="shape">${opt(Object.keys(A.shapes).map(s => [s, T("sh_" + s)]), d.shape)}</select></label><p>${esc(T("dev_shape_help"))}</p></details>`
      + `<label class="f check"><input type="checkbox" data-f="on"${d.on ? " checked" : ""}>${esc(T("cp_on"))}</label>`;
  }
  box.innerHTML = `<div class="fields">${html}<button class="danger" data-a="del">${esc(T("cp_remove"))}</button></div><div class="verdict" id="verdict"></div>`;
  derived();
}
function derived() {
  const v = $("verdict"), k = sel; if (!v) return;
  if (k === "heat_pump") { v.innerHTML = `<p>${esc(T("hp_help"))}</p>`; return; }
  const it = M.items[k], h = it.times[0], l = launch(k, h), b = best(k), lack = Math.max(0, l.top - l.free), out = [];
  if (!it.off && !runs(k)) out.push(`<p>${esc(T("cp_not_today"))}${k !== "ev" && A.seasons[D[k].season].includes(A.month) ? ` <button data-a="today">${esc(T("cp_run_today"))}</button>` : ""}</p>`);
  if (it.athome && !isHome(weekday(day), h)) out.push(`<p>${esc(T(k === "ev" ? "cp_car_away" : "cp_nobody"))}</p>`);
  out.push(`<p>${T("cp_peak", {h: clock(h * 60), p: `<b>${kw(l.top)}\u00a0kW</b>`, f: `<b>${kw(l.free)}\u00a0kW</b>`})} ${T(lack < .05 ? "cp_enough" : "cp_lack", {b: `<b>${kw(lack)}\u00a0kW</b>`})}</p>`);
  const s = Math.round(100 * l.share);
  out.push(`<div class="split"><div style="flex:${s} 0 0;background:var(--own)">${s > 14 ? `☀ ${s} %` : ""}</div><div style="flex:${100 - s} 0 0;background:var(--bought)">${s < 86 ? `${esc(T("cp_grid"))} ${100 - s} %` : ""}</div></div>`);
  if (b && it.times.length === 1 && b.share > l.share + .03) out.push(`<p>${T("cp_best", {h: `<b>${clock(b.h * 60)}</b>`, s: `<b>${pct(b.share)}</b>`})}</p><p><button class="main" data-a="best" data-h="${b.h}">${esc(T("cp_set", {h: clock(b.h * 60)}))}</button></p>`);
  else if (it.times.length === 1 && l.share > .03) out.push(`<p>${esc(T("cp_isbest"))}</p>`);
  if (M.noon > .05) out.push(`<p>${T("cp_sunmin", {n: `<b>${Math.max(1, Math.round(l.all / M.noon * 60))}</b>`})}</p>`);
  if (k !== "boiler" && k !== "ev") {
    const d = D[k], n = 365 / Math.max(1, d.every) * d.times.length * A.seasons[d.season].length / 12;
    out.push(`<p class="note" style="margin:0">${T("cp_year", {n: Math.round(n), kwh: kwh(n * d.kwh)})}</p>`);
  }
  v.innerHTML = out.join("");
}
$("lanes").addEventListener("change", e => {
  const el = e.target, f = el.dataset.f, k = sel, d = D[k]; if (!f) return;
  let v = el.type === "checkbox" ? el.checked : el.type === "number" ? parseFloat(el.value) : el.value;
  if (el.type === "number") { if (!isFinite(v)) { editor(); return; } v = Math.min(+el.max, Math.max(+el.min, v)); el.value = v; }
  if (/^t\d+$/.test(f)) { if (!v) { editor(); return; } const [h, m] = v.split(":"); change(() => setTime(k, +f.slice(1), +h + m / 60), false); return; }
  if (f === "n" || f === "mode") {
    const m = f === "mode" ? v : mode(d, k);
    change(() => { if (f === "mode") freqMode[k] = m; setFreq(d, m, f === "n" ? v : m === "every" ? 2 : Math.max(1, m === "day" ? d.times.length : SPAN[m] / d.every)); });
    const again = document.querySelector(`#edit [data-f=${f}]`); if (again) again.focus();
    return;
  }
  const big = {hp_kwh: ["heat_pump", "kwh"], b_kwh: ["boiler", "kwh"], b_kw: ["boiler", "kw"], e_km: ["ev", "km"], e_kwh100: ["ev", "kwh100"], e_kw: ["ev", "kw"]}[f];
  change(() => { if (big) B[big[0]][big[1]] = v; else if (f === "name") d.name = v.trim() || T("dev_new"); else d[f] = v; }, false);
});
$("lanes").addEventListener("click", e => {
  const el = e.target.closest("[data-a],[data-d]"), k = sel; if (!el || !k) return;
  if (el.dataset.d) { const i = +el.dataset.d, on = B.ev.days.includes(i); if (on && B.ev.days.length === 1) return; return change(() => B.ev.days = on ? B.ev.days.filter(x => x !== i) : [...B.ev.days, i].sort()); }
  if (el.dataset.a === "best") change(() => setTime(k, 0, +el.dataset.h));
  if (el.dataset.a === "today") change(() => { const d = D[k]; d.phase = (A.first_doy + day) % Math.max(1, d.every); });
  if (el.dataset.a === "del") change(() => { sel = null; for (const x in freqMode) delete freqMode[x]; if (B[k]) B[k].on = false; else D.splice(+k, 1); });
});

// ---- Ajouter ----------------------------------------------------------------------------------
function menu() {
  const bigs = ["ev", "boiler", "heat_pump"].filter(k => !B[k].on);
  $("add").textContent = menuOpen ? T("cp_close") : `+  ${T("cp_add")}`; $("menu").hidden = !menuOpen;
  $("menu").innerHTML = !menuOpen ? "" : bigs.map(k => `<button data-big="${k}">${icon(k, "")}<span>${esc(T("big_" + k))}</span></button>`).join("")
    + Object.entries(A.catalog).map(([k, c]) => `<button data-c="${k}">${icon(k, "")}<span>${esc(c.name)}<small>${c.kwh} kWh</small></span></button>`).join("");
}
$("add").onclick = () => { menuOpen = !menuOpen; menu(); resize(); };
$("menu").onclick = e => {
  const b = e.target.closest("button"); if (!b) return;
  menuOpen = false;
  change(() => {
    if (b.dataset.big) { B[b.dataset.big].on = true; sel = b.dataset.big; return; }
    const c = clone(A.catalog[b.dataset.c]);
    D.push({...c, on: true, icon: b.dataset.c, phase: (A.first_doy + day) % Math.max(1, c.every)}); sel = String(D.length - 1);
  });
};
$("undo").onclick = () => { const s = undoStack.pop(); if (!s) return; [D, B] = JSON.parse(s); sel = null; for (const x in freqMode) delete freqMode[x]; compute(); draw(); send(); };

// ---- Calendrier -------------------------------------------------------------------------------
function calendar() {
  const often = keys().filter(k => !M.items[k].off && k !== "boiler" && (k === "ev" || D[k].every > 1));
  $("cal").innerHTML = A.weekdays.map(w => `<div class="wd">${esc(w.slice(0, A.lang === "de" ? 2 : 3))}</div>`).join("") + "<div></div>".repeat(A.first_wd) + M.d.map((x, d) => {
    const ics = often.filter(k => runs(k, d)), share = x.used ? Math.round(100 * x.own / x.used) : 0;
    return `<button class="cell${d === day ? " sel" : ""}" data-day="${d}" style="background:rgba(242,182,50,${(.03 + .3 * Math.min(1, x.made / (A.day_max || 1))).toFixed(3)})" title="${esc(T("cp_cell", {made: kwh(x.made), used: kwh(x.used), own: kwh(x.own)}))}">
      <span class="t"><span>${d + 1}</span><span>${kwh(x.made)} kWh</span></span><span class="ics">${ics.map(k => icon(M.items[k].icon, "")).join("")}</span>
      <span class="b"><div style="flex:${share} 0 0;background:var(--own)"></div><div style="flex:${100 - share} 0 0;background:var(--bought)"></div></span></button>`;
  }).join("");
  const s = M.d.reduce((a, x) => ({made: a.made + x.made, used: a.used + x.used, own: a.own + x.own}));
  $("msum").innerHTML = T("cp_msum", {m: A.months[A.month - 1], made: `<b>${kwh(s.made)} kWh</b>`, used: `<b>${kwh(s.used)} kWh</b>`, own: `<b>${kwh(s.own)} kWh</b>`, p: `<b>${pct(s.used ? s.own / s.used : 0)}</b>`, sold: `<b>${kwh(s.made - s.own)} kWh</b>`, bought: `<b>${kwh(s.used - s.own)} kWh</b>`});
}
$("cal").onclick = e => { const c = e.target.closest(".cell"); if (c) { day = +c.dataset.day; draw(); } };

// ---- Affichage --------------------------------------------------------------------------------
function soft() {  // tout sauf le formulaire ouvert : on ne perd pas le champ en cours
  heads(); chart(); buildScene(); scene(); calendar(); menu(); chips(); derived();
  document.querySelectorAll("#lanes .lane[data-k]").forEach(l => {
    const it = M.items[l.dataset.k]; if (!it) return;
    l.classList.toggle("off", !!it.off); l.querySelector(".nm").textContent = it.name; l.querySelector(".plot").style.backgroundImage = it.off ? "none" : strip(l.dataset.k);
    l.querySelectorAll(".block").forEach((b, i) => { const h = it.times[i]; b.style.left = `${h / 24 * 100}%`; b.style.width = `${Math.min(it.power.length, DAY - h * 60) / DAY * 100}%`; b.querySelector(".tm").textContent = clock(h * 60);
      b.classList.toggle("late", late(l.dataset.k, h)); b.classList.toggle("ghost", !!it.off || !runs(l.dataset.k) || (!!it.home && !isHome(weekday(day), h))); });
  });
  resize();
}
function heads() {
  const wd = A.weekdays[weekday(day)], m = A.months[A.month - 1];
  $("dname").textContent = T("cp_date", {wd: wd.toLowerCase() === wd || A.lang === "de" || A.lang === "en" ? wd : wd.toLowerCase(), d: day + 1, m}); $("mname").textContent = `${m} ${A.year}`;
  $("mprev").disabled = A.month === 1; $("mnext").disabled = A.month === 12;
  $("dprev").disabled = A.month === 1 && day === 0; $("dnext").disabled = A.month === 12 && day === A.days - 1;
  $("undo").disabled = !undoStack.length;
}
function draw() { heads(); buildScene(); chart(); lanes(); scene(); calendar(); menu(); label(); resize(); }
function texts() {
  for (const [id, k] of [["h-lanes", "cp_h_lanes"], ["n-lanes", "cp_n_lanes"], ["h-cal", "cp_h_cal"], ["n-cal", "cp_n_cal"], ["summer", "cp_summer"], ["winter", "cp_winter"], ["ylab", "cp_ylab"]]) $(id).textContent = T(k);
  $("undo").innerHTML = `${icon("undo", "").replace("<svg", '<svg width="16" height="16" style="vertical-align:-3px;margin-right:6px"')}${esc(T("cp_undo"))}`;
  for (const [id, i, k] of [["dprev", "left", "cp_prev"], ["dnext", "right", "cp_next"], ["mprev", "left", "cp_prev"], ["mnext", "right", "cp_next"]]) { $(id).innerHTML = icon(i, "").replace("<svg", '<svg width="18" height="18"'); $(id).setAttribute("aria-label", T(k)); }
  $("scrub").setAttribute("aria-label", T("cp_scrub"));
  $("legend").innerHTML = [["own", "cp_l_own"], ["sold", "cp_l_sold"], ["bought", "cp_l_bought"], ["sun", "cp_l_sun"]].map(([c, k]) => `<span><i class="${c === "sun" ? "l" : ""}" style="background:var(--${c})"></i>${esc(T(k))}</span>`).join("") + `<span><i class="dash"></i>${esc(T("cp_l_ghost"))}</span>`;
  $("hours").innerHTML = range(0, 9).map(i => `<span style="left:${i / 8 * 100}%">${i * 3} h</span>`).join("");
}
$("play").onclick = () => play(!playing);
$("scrub").oninput = e => { playing = false; label(); now = +e.target.value; scene(); };
const scrubAt = e => { if (drag) return; const r = $("chart").getBoundingClientRect(); if (playing) play(false); now = Math.max(0, Math.min(DAY - 1, (e.clientX - r.left) / r.width * DAY)); scene(); };
$("chart").addEventListener("pointermove", e => { if (e.pointerType === "mouse" && (e.buttons || !playing)) scrubAt(e); }); $("chart").addEventListener("pointerdown", scrubAt);
$("dprev").onclick = () => goDay(-1); $("dnext").onclick = () => goDay(1);
$("mprev").onclick = () => goMonth(-1); $("mnext").onclick = () => goMonth(1);
$("summer").onclick = () => goMonth(0, 6); $("winter").onclick = () => goMonth(0, 12);

window.addEventListener("message", e => {
  if (e.data.type !== "streamlit:render") return;
  const a = e.data.args, fresh = !A, moved = !fresh && (a.month !== A.month || a.year !== A.year), text = fresh || a.lang !== A.lang;
  if (rev && a.ack < rev && !fresh) return;  // réponse à un état plus ancien que le nôtre : la suivante arrive
  if (drag) return;
  const same = !fresh && !text && JSON.stringify([a.devices, a.big]) === JSON.stringify([D, B]);
  A = a; D = clone(a.devices); B = clone(a.big);
  if (fresh || moved) { day = wantDay === "first" ? 0 : wantDay === "last" ? A.days - 1 : A.day0; wantDay = null; }
  day = Math.min(day, A.days - 1);
  if (sel !== null && !(B[sel] ? B[sel].on : D[sel])) sel = null;
  document.body.classList.remove("wait"); $("app").hidden = false;
  if (text) texts();
  compute(); same && !moved ? soft() : draw();
});
let width = 0;
new ResizeObserver(() => { const w = $("chart").clientWidth; if (A && w && w !== width && !drag) { width = w; soft(); } resize(); }).observe(document.body);
post("streamlit:componentReady", {apiVersion: 1});
