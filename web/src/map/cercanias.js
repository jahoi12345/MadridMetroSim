// Cercanías (Renfe commuter rail) on the map: the track of every line and its stations, from the static
// cercanias.json that scripts/build_cercanias_layer.py makes from CRTM's network layers. Lines that share
// track run side by side, like on Renfe's own map, as thin stripes underneath the Metro lines and
// stations so the Metro map still reads first. Runs outside React, like the bus lines.
import L from "leaflet";
import { useStore } from "../store.js";
import { whenMap, quietStyle, quietRadius, quietLatLngs, registerBackLayer, restackBack, BACK_RANK, onLiveZoom, easeByZoom } from "../lib/map.js";
import { chipHtml } from "../lib/chip.jsx";
import { esc, themeColor } from "../lib/format.js";
import { t } from "../lib/i18n.js";

const URL = `${import.meta.env.BASE_URL}cercanias.json`;
const HIT_PX = 5; // how far from a thin stripe still counts as on it
// Stripes thicken as you zoom in; side-by-side stripes sit one stripe apart. Between whole levels (during a
// gesture zoom) sizes ease from one to the next.
const stripeWeight = easeByZoom((z) => (z <= 10 ? 1.2 : z <= 12 ? 1.8 : z <= 14 ? 2.4 : 3));
const stationRadius = easeByZoom((z) => (z <= 10 ? 1.6 : z <= 12 ? 2.2 : z <= 13 ? 2.8 : z <= 14 ? 3.4 : 4.2));

const lineLayer = L.layerGroup();
const stationLayer = L.layerGroup();
const stripes = []; // [{poly, path, slot}]: slot = offset from the track, in stripe widths
const casings = []; // [{poly, n}]: a thin edge round each hop's n stripes, so they read as one track
const dots = [];
let loading = null;

const chip = (data, line) => chipHtml(line, data.lines[line], t("map.cercanias.line", { line }));
const lineTip = (data, lines) => `<b>Cercanías</b><br>` +
  lines.map((l) => `${chip(data, l)} ${esc(data.lines[l].from)} – ${esc(data.lines[l].to)}`).join("<br>");
const stationTip = (data, s) => `<b>${esc(s.name)}</b> · Cercanías<br>${s.lines.map((l) => chip(data, l)).join(" ")}`;

// The path moved `px` screen pixels to the left of its direction of travel at zoom z (mitred corners).
function offsetPath(map, path, px, z) {
  if (!px) return path;
  const pts = path.map((ll) => map.project(ll, z));
  const normal = (a, b) => {
    const dx = b.x - a.x, dy = b.y - a.y, len = Math.hypot(dx, dy);
    return len ? { x: dy / len, y: -dx / len } : null;
  };
  return pts.map((p, i) => {
    const n1 = i > 0 ? normal(pts[i - 1], p) : null, n2 = i < pts.length - 1 ? normal(p, pts[i + 1]) : null;
    const a = n1 || n2, b = n2 || n1;
    if (!a) return path[i];
    let nx = a.x + b.x, ny = a.y + b.y;
    const len = Math.hypot(nx, ny);
    if (len < 1e-6) { nx = a.x; ny = a.y; } else { nx /= len; ny /= len; }
    const miter = Math.min(2, 1 / Math.max(0.5, nx * a.x + ny * a.y)); // longer at a bend, capped
    return map.unproject([p.x + nx * px * miter, p.y + ny * px * miter], z);
  });
}

// Called on zoomend, so it changes the paths quietly: the canvas redraw that follows draws them. Only
// side-by-side stripes need new geometry (their offset is in screen pixels); it's kept per zoom level.
let styledZoom = null;
function restyle(map) {
  const z = map.getZoom(), w = stripeWeight(z), r = stationRadius(z);
  if (z === styledZoom) return;
  styledZoom = z;
  for (const s of stripes) {
    quietStyle(s.poly, { weight: w });
    if (!s.slot) continue;
    s.offsets ||= new Map();
    if (!s.offsets.has(z)) s.offsets.set(z, offsetPath(map, s.path, s.slot * w, z));
    quietLatLngs(s.poly, s.offsets.get(z));
  }
  for (const c of casings) quietStyle(c.poly, { weight: c.n * w + 2 });
  for (const d of dots) quietRadius(d, r);
}

// On each frame of a gesture zoom: sizes only. The live canvas frame draws side-by-side stripes from
// their track (`_liveBase`), `_liveSlot` stripe widths aside, so they need no new geometry until zoomend.
function restyleLive(z) {
  if (!stripes.length) return;
  styledZoom = null; // zoomend restyles, even back on the level it started from
  const w = stripeWeight(z), r = stationRadius(z);
  for (const s of stripes) quietStyle(s.poly, { weight: w });
  for (const c of casings) quietStyle(c.poly, { weight: c.n * w + 2 });
  for (const d of dots) quietRadius(d, r);
}

// Under the Metro lines, the stations and the planned route, above the bus lines (the order is kept by
// restackBack in lib/map.js): the casings lowest, then the stripes, then their stations.
registerBackLayer(BACK_RANK.cercanias, () => {
  for (const d of dots) d.bringToBack();
  for (const s of stripes) s.poly.bringToBack();
  for (const c of casings) c.poly.bringToBack();
});

function draw(map, data) {
  const z = map.getZoom(), ink = themeColor("--ink-2"), paper = themeColor("--surface");
  for (const seg of data.segments) {
    // Lines with the same colour (C4a/C4b, C8a/C8b) share one stripe.
    const byColor = new Map();
    for (const l of seg.lines) {
      const c = data.lines[l].color;
      byColor.set(c, [...(byColor.get(c) || []), l]);
    }
    const groups = [...byColor.entries()];
    const casing = L.polyline(seg.path, { color: paper, opacity: 0.85, interactive: false, lineCap: "butt", lineJoin: "round" });
    lineLayer.addLayer(casing);
    casings.push({ poly: casing, n: groups.length });
    groups.forEach(([color, lines], i) => {
      const poly = L.polyline(seg.path, { color, weight: stripeWeight(z), opacity: 0.9, lineCap: "butt", lineJoin: "round" });
      poly._clickTolerance = () => HIT_PX; // Leaflet's own would be half the thin stroke: too fine to point at
      poly.bindTooltip(() => lineTip(data, lines), { sticky: true, direction: "top", offset: [0, -4] });
      lineLayer.addLayer(poly);
      const slot = i - (groups.length - 1) / 2;
      if (slot) { poly._liveBase = seg.path; poly._liveSlot = slot; } // see restyleLive
      stripes.push({ poly, path: seg.path, slot });
    });
  }
  for (const s of data.stations) {
    const m = L.circleMarker([s.lat, s.lon], {
      radius: stationRadius(z), color: ink, weight: 1.2, fillColor: paper, fillOpacity: 1,
    });
    m.bindTooltip(() => stationTip(data, s), { direction: "top", offset: [0, -5], className: "station-tip" });
    stationLayer.addLayer(m);
    dots.push(m);
  }
  restyle(map); // before the layers go on the map, so adding them draws the styled paths
}

function load(map) {
  loading ??= fetch(URL)
    .then((r) => { if (!r.ok) throw new Error(`${URL}: ${r.status}`); return r.json(); })
    .then((data) => draw(map, data))
    .catch((err) => { loading = null; console.warn("Cercanías layer unavailable", err); });
  return loading;
}

function apply(map) {
  const { cercanias, stations } = useStore.getState().settings;
  let added = false;
  const toggle = (layer, on) => {
    if (on && !map.hasLayer(layer)) { layer.addTo(map); added = true; }
    if (!on && map.hasLayer(layer)) map.removeLayer(layer);
  };
  toggle(lineLayer, cercanias);
  toggle(stationLayer, cercanias && stations);
  if (added) restackBack();
}

export async function startCercanias() {
  const map = await whenMap();
  map.on("zoomend", () => restyle(map));
  onLiveZoom(restyleLive);
  const wanted = (s) => s.settings.cercanias;
  let was = useStore.getState().settings;
  useStore.subscribe((s) => {
    if (s.settings === was) return;
    was = s.settings;
    if (wanted(s)) load(map).then(() => apply(map));
    else apply(map);
  });
  if (wanted(useStore.getState())) await load(map);
  apply(map);
}
