// Route tab state and actions: choosing start/destination, planning with /api/plan, testing a route of
// your own with /api/evaluate, and drawing the chosen itinerary and the A/B markers on the map.
import { STATIC_DEMO } from "../demo/flag.js";
import { create } from "zustand";
import L from "leaflet";
import { animate } from "animejs";
import { motionEnabled } from "../lib/motion.js";
import { lineColor, routePrefParams, useStore } from "../store.js";
import { getMap, whenMap } from "../lib/map.js";
import { getJSON, withLang } from "../lib/api.js";
import { onLang, t } from "../lib/i18n.js";
import { toast } from "../lib/toast.jsx";
import { rememberTrip } from "./places.js";
import { locate, showLocation } from "../lib/locate.js";
import { themeColor } from "../lib/format.js";

export const useRoute = create(() => ({
  from: null, to: null, // {lat, lon, name}
  text: { from: "", to: "" }, // what the two inputs show
  suggest: null, // {which, loading, results, error} under the inputs
  mode: "now", // "now" | "depart" | "arrive"
  time: "", // datetime-local value
  status: null, // {kind: "empty" | "err", key, vars | text} in place of results (a key is shown in the UI's language)
  result: null, // /api/plan response
  selected: 0, // index of the open option; -1 while your own route is shown
  revealId: 0, // bumped for a fresh plan, so the options come in one by one
  sort: "reliable", // the options' order: "reliable" (the planner's ranking) | "cheapest" (fare, then the ranking)
  // Testing a route of your own.
  customOpen: false,
  rides: [], // [{mode, line, from_stop, to_stop}]
  lines: null, // /api/routing/lines for the chosen day
  stops: {}, // "mode|line" -> stops
  custom: null, // /api/evaluate itinerary
  customAgainst: null, // the plan it was compared with
  customStatus: null, // {kind: "meta" | "err", key, vars | text}
}));
const set = useRoute.setState, get = useRoute.getState;

// ---------- map: A/B markers, picking and the itinerary ----------
const markers = {};
let layer = null;

export async function initRouteLayer() {
  const map = await whenMap();
  if (layer) return;
  layer = L.layerGroup().addTo(map);
  map.on("click", (e) => {
    const which = useStore.getState().pickMode;
    if (!which) return;
    setPoint(which, autoPoint(e.latlng.lat, e.latlng.lng));
    useStore.getState().setPickMode(null); // leave pick mode
    if (get().from && get().to) planRoute({ auto: true });
  });
}

export function setPoint(which, p) {
  set({ [which]: p, text: { ...get().text, [which]: p ? p.name : "" } });
  const map = getMap();
  if (markers[which]) { map.removeLayer(markers[which]); delete markers[which]; }
  if (p) {
    const icon = L.divIcon({ className: `rt-marker ${which === "from" ? "a" : "b"}`, html: which === "from" ? "A" : "B", iconSize: [24, 24] });
    const m = L.marker([p.lat, p.lon], { icon, draggable: true, keyboard: false, zIndexOffset: 1000 }).addTo(map);
    m.on("dragend", () => {
      const ll = m.getLatLng();
      setPoint(which, autoPoint(ll.lat, ll.lng));
      if (get().from && get().to) planRoute({ auto: true });
    });
    markers[which] = m;
  }
}

// A point picked on the map is named after the nearest station within this distance (else its coordinates).
const NEAR_STATION_M = 600;

// lower: "near Sol" to go inside another phrase.
function nearName(lat, lon, lower = false) {
  const map = getMap();
  let best = null, bestD = NEAR_STATION_M;
  for (const s of Object.values(useStore.getState().stations)) {
    const d = map.distance([lat, lon], [s.lat, s.lon]);
    if (d < bestD) { best = s; bestD = d; }
  }
  return best ? t(lower ? "route.form.nearLower" : "route.form.near", { name: best.name })
    : t("route.form.point", { lat: lat.toFixed(4), lon: lon.toFixed(4) });
}

// A point named by the app ("Near Sol", "My location (near Sol)"), not by a search: renamed when the language
// changes (auto: "near" | "my").
function autoPoint(lat, lon, auto = "near") {
  return { lat, lon, auto, name: auto === "my" ? t("route.form.myLocation", { where: nearName(lat, lon, true) }) : nearName(lat, lon) };
}

export function drawItinerary(it) {
  if (!layer) return;
  layer.clearLayers();
  if (!it) return;
  const ink = themeColor("--ink");
  const bounds = [], drawn = []; // [{line, path}] in travel order
  for (const l of it.legs) {
    if (!l.path || l.path.length < 2) continue;
    bounds.push(...l.path);
    const add = (opts) => drawn.push({ line: L.polyline([], { interactive: false, ...opts }).addTo(layer), path: l.path });
    if (l.type === "ride") {
      const white = (l.color || "").toUpperCase() === "#FFFFFF";
      const color = l.mode === "metro" && useStore.getState().lines[l.line] ? lineColor(l.line) : white ? l.text_color : l.color;
      add({ color: ink, weight: 9, opacity: 0.55 });
      add({ color, weight: 6, opacity: 1 });
    } else if (l.kind === "bike") { // BiciMAD (routing/bicimad.py)
      add({ color: ink, weight: 7, opacity: 0.45 });
      add({ color: "#1a9e5a", weight: 4.5, opacity: 1 });
    } else {
      add({ color: ink, weight: 3.5, opacity: 0.9, dashArray: "2 7", lineCap: "round" });
    }
  }
  if (bounds.length) getMap().fitBounds(bounds, { padding: [40, 40], maxZoom: 16, animate: false });
  drawIn(drawn);
}

// The route draws itself from start to end in 300 ms (long enough to see, as asked): each leg's line grows
// along its path in travel order. The map is canvas-drawn, so this grows the point list rather than
// animating a stroke.
const DRAW_MS = 300;
function drawIn(drawn) {
  const total = drawn.reduce((n, d) => n + d.path.length, 0);
  if (!motionEnabled() || !total) { for (const d of drawn) d.line.setLatLngs(d.path); return; }
  const p = { f: 0 };
  animate(p, {
    f: 1, duration: DRAW_MS, ease: "linear",
    onUpdate: () => {
      let left = p.f * total;
      for (const d of drawn) {
        const n = Math.min(d.path.length, Math.max(0, Math.ceil(left)));
        d.line.setLatLngs(d.path.slice(0, n));
        left -= d.path.length;
      }
    },
    onComplete: () => { for (const d of drawn) d.line.setLatLngs(d.path); },
  });
}

// ---------- choosing places ----------
export function togglePick(which) {
  const { pickMode, setPickMode } = useStore.getState();
  setPickMode(pickMode === which ? null : which);
}

export async function search(which) {
  const q = get().text[which].trim();
  if (q.length < 2) { set({ suggest: null }); return; }
  set({ suggest: { which, loading: true } });
  try {
    const { results } = await getJSON(`/api/places?q=${encodeURIComponent(q)}`);
    set({ suggest: { which, results } });
  } catch (err) {
    set({ suggest: { which, error: String(err) } });
  }
}

export function chooseSuggestion(r) {
  const { which } = get().suggest;
  setPoint(which, { lat: r.lat, lon: r.lon, name: r.name });
  set({ suggest: null });
  const map = getMap();
  map.setView([r.lat, r.lon], Math.max(map.getZoom(), 14));
  if (get().from && get().to) planRoute({ auto: true });
}

export function swap() {
  const { from, to } = get();
  setPoint("from", to);
  setPoint("to", from);
  if (get().from && get().to) planRoute({ auto: true });
}

export function setMode(mode) {
  let time = get().time;
  if (mode !== "now" && !time) {
    const d = new Date(Date.now() + 15 * 60_000);
    time = new Date(d.getTime() - d.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
  }
  set({ mode, time });
}

function whenParams() {
  const { mode, time } = get();
  return { mode, ts: mode !== "now" && time ? new Date(time).getTime() / 1000 : null };
}

// ---------- planning ----------
// `auto`: re-planned because a point moved (drag, swap, map pick, suggestion) rather than the Plan
// button, so a toast says the results changed.
// `quiet`: the same request again (the language changed, so the server's sentences come back in the new
// one): the options stay showing, the open one stays open, nothing is drawn again.
export async function planRoute({ auto = false, quiet = false } = {}) {
  const seq = ++planSeq;
  const { from, to } = get();
  if (!from || !to) { set({ status: { kind: "empty", key: "route.results.chooseBoth" } }); return; }
  const { mode, ts } = whenParams();
  const params = new URLSearchParams({ from_lat: from.lat, from_lon: from.lon, to_lat: to.lat, to_lon: to.lon });
  if (ts) params.set(mode === "arrive" ? "arrive_by" : "depart", ts);
  for (const [k, v] of Object.entries(routePrefParams(useStore.getState().routePrefs))) params.set(k, v); // RoutePrefs.jsx
  if (!quiet) set({ status: { kind: "planning", arriveBy: mode === "arrive" && !!ts } });
  try {
    const result = await getJSON(`/api/plan?${params}`);
    if (seq !== planSeq) return; // reset (or planned again) while this was on its way
    if (quiet) {
      const sel = get().selected, was = get().result?.itineraries[sel];
      set({ result, selected: sel < result.itineraries.length ? sel : 0 });
      const now = result.itineraries[get().selected];
      if (sel >= 0 && now && was?.summary !== now.summary) drawItinerary(now);
      return;
    }
    const first = optionOrder(result.itineraries, get().sort)[0] ?? 0;
    set({ result, selected: first, status: null, revealId: get().revealId + 1 });
    rememberTrip(from, to);
    if (auto) toast(t("route.results.updated"), { tone: "good" });
    drawItinerary(result.itineraries[first] || null);
  } catch (err) {
    if (!quiet && seq === planSeq) set({ status: STATIC_DEMO ? { kind: "err", key: "demo.examplesOther" } : { kind: "err", text: String(err) } });
  }
}
let planSeq = 0, evalSeq = 0; // the latest request: an answer to an older one (or one sent before a reset) is dropped

// The Reset button: start and destination (inputs and map pins), the options, your own route, the route on
// the map, the when back to Leave now, and a route given in the address bar. Travel preferences stay.
export function resetRoute() {
  planSeq++; evalSeq++;
  setPoint("from", null);
  setPoint("to", null);
  drawItinerary(null);
  useStore.getState().setPickMode(null);
  set({
    text: { from: "", to: "" }, suggest: null, mode: "now", time: "", status: null, result: null, selected: 0,
    customOpen: false, rides: [], custom: null, customAgainst: null, customStatus: null,
  });
  const q = new URLSearchParams(location.search);
  if (["from", "to", "fromName", "toName"].some((k) => q.has(k))) {
    for (const k of ["from", "to", "fromName", "toName"]) q.delete(k);
    const s = q.toString();
    history.replaceState(history.state, "", `${location.pathname}${s ? `?${s}` : ""}${location.hash}`);
  }
}

// The options' indexes in the order shown: the planner's ranking, or (cheapest) by fare with ties kept in the
// ranking's order. An option without a fare (an older server) sorts last.
export function optionOrder(its, sort) {
  const idx = its.map((_, i) => i);
  if (sort !== "cheapest") return idx;
  const cost = (it) => (it.fare && it.fare.total != null ? it.fare.total : Infinity);
  return idx.sort((a, b) => cost(its[a]) - cost(its[b]) || a - b);
}

// Switch the order; the option now first opens.
export function setSort(sort) {
  if (sort === get().sort) return;
  set({ sort });
  const res = get().result;
  if (res && res.itineraries.length && get().selected >= 0) selectOption(optionOrder(res.itineraries, sort)[0]);
}

export function selectOption(i) {
  set({ selected: i });
  drawItinerary(get().result.itineraries[i]);
}

// ---------- testing a route of your own ----------
async function ensureLines() {
  const { ts } = whenParams();
  const key = ts ? new Date(ts * 1000).toDateString() : "now";
  if (get().lines && linesKey === key) return;
  const { lines } = await getJSON(`/api/routing/lines${ts ? `?at=${ts}` : ""}`);
  linesKey = key;
  set({ lines });
}
let linesKey = null;

export async function lineStops(mode, line) {
  const k = `${mode}|${line}`;
  if (!get().stops[k]) {
    const { ts } = whenParams();
    const q = new URLSearchParams({ mode, line, ...(ts ? { at: ts } : {}) });
    const { stops } = await getJSON(`/api/routing/line?${q}`);
    set({ stops: { ...get().stops, [k]: stops } });
  }
  return get().stops[k];
}

// Opening the section: at least one (empty) ride, the line list, and the stops of rides already chosen.
export async function openCustom(open) {
  set({ customOpen: open });
  if (!open) return;
  if (!get().rides.length) set({ rides: [{ mode: "", line: "", from_stop: "", to_stop: "" }] });
  await ensureLines();
  await Promise.all(get().rides.filter((r) => r.mode).map((r) => lineStops(r.mode, r.line)));
}

const updateRide = (i, patch) => set({ rides: get().rides.map((r, j) => (j === i ? { ...r, ...patch } : r)) });

export async function setRideLine(i, value) {
  const [mode, line] = value.split("|");
  updateRide(i, { mode: mode || "", line: line || "", from_stop: "", to_stop: "" });
  if (!mode) return;
  const stops = await lineStops(mode, line);
  // Changing at the same station: pre-select the stop where the previous ride ends, if this line serves it.
  const prev = get().rides[i - 1];
  if (prev && prev.to_stop) {
    const station = prev.to_stop.startsWith("M:") ? prev.to_stop.split("|")[0] : null;
    const same = stops.find((s) => s.id === prev.to_stop || (station && s.id.split("|")[0] === station));
    if (same) updateRide(i, { from_stop: same.id });
  }
}

export const setRideStop = (i, which, id) => updateRide(i, { [which]: id });
export const removeRide = (i) => set({ rides: get().rides.filter((_, j) => j !== i) });
export const addRide = () => set({ rides: [...get().rides, { mode: "", line: "", from_stop: "", to_stop: "" }] });

export async function loadRides(it) {
  set({ rides: it.legs.filter((l) => l.type === "ride").map((l) => ({ mode: l.mode, line: l.line, from_stop: l.from_stop, to_stop: l.to_stop })) });
  await openCustom(true);
  document.getElementById("rt-custom")?.scrollIntoView({ behavior: "smooth", block: "start" });
}

// `quiet`: as planRoute's (the language changed): the route shown is tested again in place.
export async function evaluate({ quiet = false } = {}) {
  const { from, to, rides, result } = get();
  if (!from || !to) { set({ customStatus: { kind: "err", key: "route.custom.needPoints" } }); return; }
  const incomplete = rides.findIndex((r) => !r.mode || !r.from_stop || !r.to_stop);
  if (incomplete >= 0) { set({ customStatus: { kind: "err", key: "route.custom.incomplete", vars: { n: incomplete + 1 } } }); return; }
  const { mode, ts } = whenParams();
  const body = { from, to, rides: rides.map(({ mode, line, from_stop, to_stop }) => ({ mode, line, from_stop, to_stop })) };
  if (mode === "arrive" && ts) {
    body.arrive_by = ts;
    if (result && result.arrive_by === ts) body.leave_by = result.depart; // compare like for like
  } else if (mode === "depart" && ts) body.depart = ts;
  else if (result && !result.arrive_by) body.depart = result.depart;
  if (!quiet) set({ customStatus: { kind: "planning" } });
  const seq = ++evalSeq;
  try {
    const pq = new URLSearchParams(routePrefParams(useStore.getState().routePrefs)); // walk speed, step-free
    const r = await fetch(withLang(`/api/evaluate${pq.toString() ? `?${pq}` : ""}`), { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const data = await r.json();
    if (!r.ok) throw new Error(data.detail || r.status);
    if (seq !== evalSeq) return; // reset while this was on its way
    if (quiet) { set({ custom: data.itinerary, customAgainst: get().result }); return; }
    // The comparison is with the plan as it stands now; a later plan (say, from another start) doesn't change it.
    set({ custom: data.itinerary, customAgainst: get().result, customStatus: null, selected: -1 });
    drawItinerary(data.itinerary);
  } catch (err) {
    if (!quiet && seq === evalSeq) set({ customStatus: { kind: "err", text: err.message || String(err) } });
  }
}

// The server writes some of a plan's sentences (notes, alert and step-free texts) in the UI's language: when
// it changes, ask again for what's showing.
onLang(() => {
  for (const which of ["from", "to"]) {
    const p = get()[which];
    if (p && p.auto) {
      const q = autoPoint(p.lat, p.lon, p.auto);
      set({ [which]: q, text: { ...get().text, [which]: q.name } });
    }
  }
  const { result, status, custom, customStatus, from, to } = get();
  if (result && !status && from && to) planRoute({ quiet: true });
  if (custom && !customStatus) evaluate({ quiet: true });
});

// "Use my location" for the start: the browser's position, named after the nearest station.
export async function startFromMyLocation() {
  set({ text: { ...get().text, from: t("route.form.findingYou") } });
  try {
    const p = await locate();
    setPoint("from", autoPoint(p.lat, p.lon, "my"));
    showLocation(p);
    if (get().to) planRoute({ auto: true });
  } catch (err) {
    set({ text: { ...get().text, from: get().from ? get().from.name : "" } });
    toast(err.message, { tone: "warn" });
  }
}

// A route in the address bar plans itself: ?from=lat,lon&to=lat,lon (names optional, as fromName/toName).
// Lets a route be shared, and opens the Route tab with its options already showing.
export async function planFromLink() {
  const q = new URLSearchParams(location.search);
  const pt = (key) => {
    const [lat, lon] = (q.get(key) || "").split(",").map(Number);
    return Number.isFinite(lat) && Number.isFinite(lon) ? { lat, lon } : null;
  };
  const from = pt("from"), to = pt("to");
  if (!from || !to) return;
  await whenMap();
  setPoint("from", q.get("fromName") ? { ...from, name: q.get("fromName") } : autoPoint(from.lat, from.lon));
  setPoint("to", q.get("toName") ? { ...to, name: q.get("toName") } : autoPoint(to.lat, to.lon));
  useStore.getState().setTab("route");
  planRoute();
}

// Open a trip from Reliability › Scorecard in the Route tab, at its next time, so you can tick a route you'd take
// or build your own (scorecard/AddToScorecard.jsx PinRoute). at: Unix seconds; mode: "depart" | "arrive".
export function openTripInRoute({ from, to, at, mode }) {
  setPoint("from", from);
  setPoint("to", to);
  if (at) {
    const d = new Date(at * 1000);
    set({ mode: mode === "arrive" ? "arrive" : "depart", time: new Date(d.getTime() - d.getTimezoneOffset() * 60_000).toISOString().slice(0, 16) });
  }
  useStore.getState().setTab("route");
  planRoute();
}

// Plan again leaving at `ts` (unix seconds): the "No connection" card's "Plan for 05:40".
export function planAt(ts) {
  const d = new Date(ts * 1000);
  set({ mode: "depart", time: new Date(d.getTime() - d.getTimezoneOffset() * 60_000).toISOString().slice(0, 16) });
  planRoute();
}
