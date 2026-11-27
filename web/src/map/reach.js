// The travel-time map: from one place, the city drawn like a topographic map of the door-to-door time you can count
// on (/api/reach, routing/reach.py). The server sends two rasters of whole minutes per 200 m cell (the median and
// the 90% time); reachContours.js turns one into smoothed "within N min" regions, drawn here as filled bands (pane
// "reach", under the network lines) with a crisp isoline at every step (pane "reachLines") and "15 min" labels on
// the thicker ones (pane "reachLabels"). Plain Leaflet vector layers in their own panes, so a pane transform during
// a zoom scales them like every other overlay. Places not reached within the limit get no colour, and the base map
// turns grey while the map is open (#map.reach-on), so the only colour under the network is the travel time.
// Opened from a station's tab or a right-click / long-press on the map.
import L from "leaflet";
import { create } from "zustand";
import { whenMap } from "../lib/map.js";
import { getJSON } from "../lib/api.js";
import { themeColor } from "../lib/format.js";
import { onLang, t } from "../lib/i18n.js";
import { contours, levelsFor, ramp } from "./reachContours.js";
import "./reach.css";

export const useReach = create(() => ({
  origin: null, // {lat, lon, name, station} or null when the map is off
  depart: null, // timestamp, or null for "leave now"
  max: 45, // minutes
  which: 1, // raster shown: 0 = median ("typical"), 1 = 90% ("can count on")
  data: null, // the /api/reach response for origin/depart/max
  loading: false,
  error: null,
  hover: null, // {p50, p90} minutes under the pointer, or {none: true}
  opened: 0, // bumped each time a map is started (the phone sheet lowers to show it)
  theme: 0, // bumped when the theme changes (the legend's colours are computed)
}));

let seq = 0;

export function openReach(origin) {
  useReach.setState({ origin, hover: null, opened: useReach.getState().opened + 1 });
  loadReach();
}

export function closeReach() {
  seq++;
  useReach.setState({ origin: null, data: null, loading: false, error: null, hover: null });
}

export function setReach(patch) {
  useReach.setState(patch);
  if ("depart" in patch || "max" in patch) loadReach();
}

async function loadReach() {
  const { origin, depart, max } = useReach.getState();
  if (!origin) return;
  const my = ++seq;
  useReach.setState({ loading: true, error: null });
  const at = origin.station ? `station=${encodeURIComponent(origin.station)}` : `lat=${origin.lat.toFixed(5)}&lon=${origin.lon.toFixed(5)}`;
  const when = depart ? `&depart=${Math.round(depart)}` : "";
  try {
    const data = await getJSON(`/api/reach?${at}${when}&max=${max}&confidence=0.9`);
    if (my !== seq) return;
    data.bytes = data.rasters.map((b64) => Uint8Array.from(atob(b64), (c) => c.charCodeAt(0)));
    useReach.setState({ data, loading: false, origin: { ...origin, lat: data.origin.lat, lon: data.origin.lon } });
  } catch (err) {
    if (my === seq) useReach.setState({ loading: false, error: String(err.message || err) });
  }
}

// The minutes at a point of the shown map: {p50, p90}, or null outside it / not reached.
export function minutesAt(data, lat, lon) {
  const g = data && data.grid;
  if (!g) return null;
  const r = Math.floor((lat - g.lat0) / g.dlat), c = Math.floor((lon - g.lon0) / g.dlon);
  if (r < 0 || c < 0 || r >= g.rows || c >= g.cols) return null;
  const i = r * g.cols + c;
  const [a, b] = data.bytes.map((x) => x[i]);
  if (a === data.unreached && b === data.unreached) return null;
  return { p50: a === data.unreached ? null : a, p90: b === data.unreached ? null : b };
}

// Band of a time: 0 (within the first step) .. n-1, or -1 beyond the last.
export function bandOf(minutes, bands) {
  for (let i = 0; i < bands.length; i++) if (minutes <= bands[i]) return i;
  return -1;
}

// The map's steps, from its limit (reachContours.levelsFor), whatever `bands` the server sends.
export const stepsOf = (data) => levelsFor(data.max);

// n fill colours, nearest first, through the theme's anchors (--reach-ramp in reach.css).
export const rampColors = (n) => ramp(themeColor("--reach-ramp").split(/[\s,]+/).filter(Boolean), n);

// The contours of one raster, worked out once per response.
function contoursOf(data, which) {
  data.contours = data.contours || [];
  if (!data.contours[which]) {
    const g = data.grid;
    data.contours[which] = contours(data.bytes[which], g.rows, g.cols, data.unreached, data.max);
  }
  return data.contours[which];
}

// Padded grid coordinates (reachContours) -> [lat, lon] rings.
function toLatLngs(g, rings) {
  return rings.map((r) => {
    const out = new Array(r.length / 2);
    for (let i = 0; i < r.length; i += 2) out[i / 2] = [g.lat0 + (r[i + 1] - 0.5) * g.dlat, g.lon0 + (r[i] - 0.5) * g.dlon];
    return out;
  });
}

const LABEL_GAP = 420; // px of contour line between labels on one ring
const LABEL_MIN = 160; // px: a shorter ring gets no label
const LABEL_SPACE = 90; // px between any two labels
const LABEL_MAX = 40;

// Where the labels of the major contours go in the current view: a few along each long ring, upright, apart.
function placeLabels(map, shapes) {
  const size = map.getSize(), out = [];
  const fits = (p) => p.x > 24 && p.y > 12 && p.x < size.x - 24 && p.y < size.y - 12 && out.every((o) => o.p.distanceTo(p) >= LABEL_SPACE);
  for (const { level, major, latlngs } of [...shapes].reverse()) { // the limit's line first
    if (!major) continue;
    for (const ring of latlngs) {
      const pts = ring.map((ll) => map.latLngToContainerPoint(ll));
      pts.push(pts[0]);
      const cum = [0];
      for (let i = 1; i < pts.length; i++) cum.push(cum[i - 1] + pts[i].distanceTo(pts[i - 1]));
      const total = cum[cum.length - 1];
      if (total < LABEL_MIN) continue;
      const at = (s) => {
        let lo = 1, hi = cum.length - 1;
        while (lo < hi) { const mid = (lo + hi) >> 1; if (cum[mid] < s) lo = mid + 1; else hi = mid; }
        const f = (s - cum[lo - 1]) / (cum[lo] - cum[lo - 1] || 1);
        return { i: lo, f, p: pts[lo - 1].add(pts[lo].subtract(pts[lo - 1]).multiplyBy(f)) };
      };
      const n = Math.max(1, Math.floor(total / LABEL_GAP));
      for (let k = 0; k < n && out.length < LABEL_MAX; k++) {
        const s = ((k + 0.5) * total) / n, { i, f, p } = at(s);
        if (!fits(p)) continue;
        const a = at(Math.max(0, s - 18)).p, b = at(Math.min(total, s + 18)).p;
        let deg = (Math.atan2(b.y - a.y, b.x - a.x) * 180) / Math.PI;
        if (deg > 90) deg -= 180;
        else if (deg < -90) deg += 180;
        const l0 = ring[(i - 1) % ring.length], l1 = ring[i % ring.length];
        out.push({ p, deg, level, latlng: [l0[0] + (l1[0] - l0[0]) * f, l0[1] + (l1[1] - l0[1]) * f] });
      }
    }
  }
  return out;
}

let started = false, teardown = null;
// Dev: a hot reload of this module starts a fresh store, so it takes the old drawing away with it.
if (import.meta.hot) import.meta.hot.dispose(() => teardown && teardown());

export function startReachLayer() {
  if (started) return;
  started = true;
  whenMap().then((map) => {
    // Fills under the lines and stations (overlayPane 400, markers 600), over the base tiles (200); the whole
    // pane is see-through (--reach-alpha) so the stacked fills don't add up. Isolines just above the fills, and
    // the labels over the network lines (they are small) but under the trains (450) and stations.
    const pane = (name, z) => {
      const el = map.getPane(name) || map.createPane(name);
      el.style.zIndex = z;
      el.style.pointerEvents = "none";
      return el;
    };
    pane("reach", 350); pane("reachLines", 360); pane("reachLabels", 420);
    const fillRenderer = L.svg({ pane: "reach", padding: 0.5 });
    const lineRenderer = L.svg({ pane: "reachLines", padding: 0.5 });
    const fills = L.layerGroup().addTo(map), lines = L.layerGroup().addTo(map), labels = L.layerGroup().addTo(map);
    let marker = null, drawn = null, shapes = [];

    const relabel = () => {
      labels.clearLayers();
      if (!shapes.length) return;
      const text = (m) => t("map.reach.minutes", { n: m });
      for (const l of placeLabels(map, shapes)) {
        const html = `<span style="transform:translate(-50%,-50%) rotate(${l.deg.toFixed(1)}deg)">${text(l.level)}</span>`;
        L.marker(l.latlng, { pane: "reachLabels", interactive: false, keyboard: false,
          icon: L.divIcon({ className: "reach-label", html, iconSize: [0, 0] }) }).addTo(labels);
      }
    };

    const draw = () => {
      const { data, which, origin } = useReach.getState();
      const key = data && `${data.depart}|${data.max}|${data.origin.lat}|${data.origin.lon}|${which}|${useReach.getState().theme}`;
      map.getContainer().classList.toggle("reach-on", !!origin);
      if (!origin || !data || !data.grid) {
        fills.clearLayers(); lines.clearLayers(); labels.clearLayers();
        shapes = [];
        if (marker && !origin) { marker.remove(); marker = null; }
        drawn = null;
      } else if (key !== drawn) {
        const g = data.grid, cs = contoursOf(data, which), colors = rampColors(cs.length);
        const line = themeColor("--reach-line"), lineMajor = themeColor("--reach-line-major");
        fills.clearLayers(); lines.clearLayers();
        shapes = cs.map((c) => ({ ...c, latlngs: toLatLngs(g, c.rings) }));
        // Stacked from the farthest: each "within N" region covers the farther ones' middles.
        for (let i = shapes.length - 1; i >= 0; i--) {
          if (!shapes[i].latlngs.length) continue;
          L.polygon(shapes[i].latlngs, { renderer: fillRenderer, interactive: false, stroke: false, fillColor: colors[i],
            fillOpacity: 1, fillRule: "evenodd", smoothFactor: 0.5 }).addTo(fills);
        }
        shapes.forEach((s, i) => {
          if (!s.latlngs.length) return;
          const last = i === shapes.length - 1;
          L.polygon(s.latlngs, { renderer: lineRenderer, interactive: false, fill: false, color: s.major ? lineMajor : line,
            weight: last ? 2.2 : s.major ? 1.6 : 0.9, opacity: 1, smoothFactor: 0.5, lineJoin: "round" }).addTo(lines);
        });
        drawn = key;
        relabel();
      }
      if (origin) {
        const ll = [origin.lat, origin.lon];
        if (!marker) {
          marker = L.marker(ll, { icon: L.divIcon({ className: "reach-origin", iconSize: [16, 16] }), keyboard: false, interactive: false }).addTo(map);
        } else marker.setLatLng(ll);
      }
    };
    const unsubscribe = useReach.subscribe(draw);
    map.on("zoomend moveend", relabel);
    onLang(relabel);
    // Theme switches recolour it (and the legend).
    const retheme = () => useReach.setState({ theme: useReach.getState().theme + 1 });
    matchMedia("(prefers-color-scheme: dark)").addEventListener("change", retheme);
    new MutationObserver(retheme).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

    // The time under the pointer, once a frame at most.
    let raf = 0, last = null;
    const readout = () => {
      raf = 0;
      const { data } = useReach.getState();
      if (!data || !last) return;
      const m = minutesAt(data, last.lat, last.lng);
      const cur = useReach.getState().hover;
      const next = m || { none: true };
      if (!cur || cur.p50 !== next.p50 || cur.p90 !== next.p90 || cur.none !== next.none) useReach.setState({ hover: next });
    };
    const track = (e) => {
      if (!useReach.getState().data) return;
      last = e.latlng;
      if (!raf) raf = requestAnimationFrame(readout);
    };
    map.on("mousemove", track);
    map.on("click", track); // a tap on a phone
    map.on("mouseout", () => { if (useReach.getState().hover) useReach.setState({ hover: null }); });

    // Right-click (a long press on a phone): offer the map from that point.
    const offer = (e) => {
      const el = document.createElement("button");
      el.className = "reach-start";
      el.type = "button";
      el.textContent = t("map.reach.fromHere");
      const popup = L.popup({ closeButton: false, className: "reach-popup", offset: [0, -2] }).setLatLng(e.latlng).setContent(el).openOn(map);
      el.addEventListener("click", () => {
        map.closePopup(popup);
        openReach({ lat: e.latlng.lat, lon: e.latlng.lng, name: null, station: null });
      });
    };
    map.on("contextmenu", offer);
    teardown = () => {
      unsubscribe();
      try {
        for (const l of [fills, lines, labels, marker]) if (l) l.remove();
        map.off("zoomend moveend", relabel).off("mousemove click", track).off("contextmenu", offer);
      } catch { /* the map is already gone */ }
      map.getContainer().classList.remove("reach-on");
    };
    // If MapView makes a new map (a hot reload in development), the next startReachLayer draws on that one.
    map.once("unload", () => { teardown(); teardown = null; started = false; });
  });
}
