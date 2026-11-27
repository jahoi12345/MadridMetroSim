// EMT bus lines on the map: the real route of every line in each direction, from /api/bus-lines (the
// EMT GTFS shapes). They're drawn thin and pale underneath the Metro lines and stations, so the
// network reads first; hovering (or tapping) a line lifts it out and dims the rest. Runs outside
// React, like busLayer.js, which shows the live buses on top of these.
import L from "leaflet";
import { useStore } from "../store.js";
import { whenMap, quietStyle, registerBackLayer, restackBack, BACK_RANK, onLiveZoom, easeByZoom } from "../lib/map.js";
import { getJSON } from "../lib/api.js";
import { esc } from "../lib/format.js";
import { fmtDay, has, t } from "../lib/i18n.js";

const MIN_ZOOM = 12; // below this the 235 lines would just be a blue mat
const HIT_PX = 5; // how far from a thin line still counts as on it
const LIFTED = { weight: 4, opacity: 0.95 };
// Fainter and thinner when zoomed out, where 235 lines overlap, firmer as streets open up (like the station dots).
const BASE = [{ weight: 1.2, opacity: 0.3 }, { weight: 1.5, opacity: 0.4 }, { weight: 2, opacity: 0.5 }];
const baseStyle = (zoom) => BASE[zoom < 12.5 ? 0 : zoom < 13.5 ? 1 : 2];
// Between whole levels (during a gesture zoom) the base look eases from one level's to the next.
const liveWeight = easeByZoom((z) => baseStyle(z).weight);
const liveOpacity = easeByZoom((z) => baseStyle(z).opacity);

const layer = L.layerGroup();
const lines = new Map(); // line number -> {name, polys, state}
let loading = null;
let zoom = 12; // the map's zoom, for the base look
let styledBase = null; // the base look the lines have
let hovered = null; // line under the pointer
let pinned = null; // line chosen by a click/tap, until the next click on the map or Escape
let lastClick = null; // the DOM click that pinned, so the map's own click handler doesn't undo it

// EMT service alerts in effect now, by line (/api/alerts; routing/alerts.py), shown in the line's tooltip.
const ALERTS_MS = 5 * 60_000;
let alertsByLine = new Map();
const verb = (effect) => t(has(`buses.effect.${effect}`) ? `buses.effect.${effect}` : "buses.effect.other");
const until = (ts) => fmtDay(ts);
function alertLines(line) {
  const list = alertsByLine.get(line) || [];
  const rows = list.slice(0, 3).map((a) => `<span class="bus-alert">${esc(verb(a.effect))}: ${esc(a.summary)}${
    a.end ? ` ${esc(t("buses.until", { date: until(a.end) }))}` : ""}</span>`);
  if (list.length > 3) rows.push(`<span class="bus-alert">${esc(t("buses.more", { n: list.length - 3 }))}</span>`);
  return rows.length ? `<br>${rows.join("<br>")}` : "";
}
async function loadAlerts() {
  try {
    const { emt } = await getJSON("/api/alerts");
    const next = new Map();
    for (const a of emt) for (const line of a.lines || []) next.set(line, [...(next.get(line) || []), a]);
    alertsByLine = next;
  } catch { /* no alerts endpoint or logger data: tooltips without them */ }
}
export const busLineAlerts = (line) => alertsByLine.get(line) || [];

const tip = (l, d) => `<b>${esc(t("buses.bus", { line: l.line }))}</b> → ${esc(d.to)}<br><span style="opacity:.75">${esc(l.name)}</span>${alertLines(l.line)}`;

// The focused line is lifted, every other line dims; with nothing focused all return to base. `zoomed`:
// the zoom changed, so restyle every line if the base look did, quietly (it's zoomend: the canvas
// redraw that follows draws them).
function restyle(zoomed = false) {
  const focus = hovered ?? pinned;
  const base = baseStyle(zoom);
  const baseChanged = base !== styledBase;
  styledBase = base;
  for (const [line, l] of lines) {
    const state = focus == null ? "base" : line === focus ? "lifted" : "dimmed";
    if (state === l.state && !(zoomed && baseChanged && state !== "lifted")) continue;
    l.state = state;
    const style = state === "lifted" ? LIFTED : state === "dimmed" ? { ...base, opacity: 0.1 } : base;
    for (const p of l.polys) zoomed ? quietStyle(p, style) : p.setStyle(style);
  }
}

// On each frame of a gesture zoom: the base look at the fractional zoom (lifted lines keep theirs).
function restyleLive(z) {
  if (!lines.size) return;
  styledBase = null; // zoomend sets the whole level's look, even back on the level it started from
  const weight = liveWeight(z), opacity = liveOpacity(z);
  for (const l of lines.values()) {
    if (l.state === "lifted") continue;
    const style = { weight, opacity: l.state === "dimmed" ? 0.1 : opacity };
    for (const p of l.polys) quietStyle(p, style);
  }
}

// At the very back of the shared canvas: under Cercanías, the Metro lines, the stations and the route
// you're planning (the order is kept by restackBack in lib/map.js).
registerBackLayer(BACK_RANK.busLines, () => {
  for (const l of lines.values()) for (const p of l.polys) p.bringToBack();
});

function load() {
  loading ??= getJSON("/api/bus-lines").then(({ lines: data }) => {
    for (const l of data) {
      const polys = l.dirs.map((d) => {
        const p = L.polyline(d.path, { ...baseStyle(zoom), color: l.color, lineCap: "round", lineJoin: "round" });
        p._clickTolerance = () => HIT_PX; // Leaflet's own would be half the 1.5 px stroke: too thin to point at
        p.bindTooltip(() => tip(l, d), { sticky: true, direction: "top", offset: [0, -4] })
          .on("mouseover", () => { hovered = l.line; restyle(); })
          .on("mouseout", () => { hovered = null; restyle(); })
          .on("click", (e) => { lastClick = e.originalEvent; pinned = pinned === l.line ? null : l.line; restyle(); });
        layer.addLayer(p);
        return p;
      });
      lines.set(l.line, { name: l.name, polys, state: "base" });
    }
  }).catch(() => { loading = null; }); // not available (no EMT feed, or the server is older): try again next time it's switched on
  return loading;
}

function apply(map) {
  const show = useStore.getState().settings.busLines && map.getZoom() >= MIN_ZOOM;
  if (show && !map.hasLayer(layer)) { layer.addTo(map); restackBack(); }
  if (!show && map.hasLayer(layer)) map.removeLayer(layer);
}

// Lift one line from outside (a live bus was clicked); clicking the same bus again lets go.
export function focusBusLine(line) {
  if (!lines.has(line)) return;
  pinned = pinned === line ? null : line;
  restyle();
}

export async function startBusLines() {
  const map = await whenMap();
  const clear = () => { if (pinned != null) { pinned = null; restyle(); } };
  zoom = map.getZoom();
  map.on("zoomend", () => { zoom = map.getZoom(); apply(map); restyle(true); });
  onLiveZoom(restyleLive);
  map.on("click", (e) => { if (e.originalEvent !== lastClick) clear(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") clear(); });
  let was = useStore.getState().settings.busLines;
  useStore.subscribe((s) => {
    if (s.settings.busLines === was) return;
    was = s.settings.busLines;
    if (was) load().then(() => apply(map));
    else apply(map);
  });
  if (was) await load();
  apply(map);
  loadAlerts();
  setInterval(() => { if (useStore.getState().settings.busLines || useStore.getState().settings.buses) loadAlerts(); }, ALERTS_MS);
}
