// App state shared by React components and the imperative map code (which reads it with
// useStore.getState() and reacts to changes with useStore.subscribe()).
import { create } from "zustand";
import { getMap } from "./lib/map.js";
import { LANGS, browserLang, setLang } from "./lib/i18n.js";
import { APP } from "./phone/appMode.js";

const SETTINGS_KEY = "madridsim.settings";
const DEFAULT_SETTINGS = { trains: true, buses: true, busLines: true, cercanias: true, stations: true, links: true, exits: false, legend: true };
// The app (phone/appMode.js) has no buses or legend on its map, and its language always follows the phone.
if (APP) Object.assign(DEFAULT_SETTINGS, { buses: false, busLines: false, legend: false });

// The language ("es" | "en") follows the browser's until it's chosen with the switch in the top bar;
// only a chosen one is remembered.
let langChosen = false;

function loadSettings() {
  let out = { ...DEFAULT_SETTINGS, lang: browserLang() };
  try {
    const saved = JSON.parse(localStorage.getItem(SETTINGS_KEY) || "{}");
    for (const k of Object.keys(DEFAULT_SETTINGS)) if (typeof saved[k] === "boolean") out[k] = saved[k];
    if (LANGS.includes(saved.lang) && !APP) { out.lang = saved.lang; langChosen = true; }
  } catch {
    out = { ...DEFAULT_SETTINGS, lang: browserLang() }; // storage unavailable
  }
  applyLang(out.lang);
  return out;
}

function applyLang(lang) {
  setLang(lang);
  try { document.documentElement.lang = lang; } catch { /* no document */ }
}

// Route preferences (the Route tab's "Preferences" panel, route/RoutePrefs.jsx), kept like the settings. The
// defaults plan exactly as without them; routePrefParams sends only what differs (/api/plan, /api/evaluate).
const ROUTE_PREFS_KEY = "madridsim.routePrefs";
export const WALK_SPEED_DEFAULT = 1.3; // m/s, the model's (routing/prefs.py)
export const DEFAULT_ROUTE_PREFS = { walkSpeed: WALK_SPEED_DEFAULT, fewerChanges: false, lessWalking: false, avoidBus: false, avoidCercanias: false, stepFree: false, bicimad: false };

function loadRoutePrefs() {
  try {
    const saved = JSON.parse(localStorage.getItem(ROUTE_PREFS_KEY) || "{}");
    const out = { ...DEFAULT_ROUTE_PREFS };
    for (const k of Object.keys(out)) if (typeof saved[k] === typeof out[k]) out[k] = saved[k];
    if (!(out.walkSpeed >= 0.5 && out.walkSpeed <= 2.2)) out.walkSpeed = WALK_SPEED_DEFAULT;
    return out;
  } catch {
    return { ...DEFAULT_ROUTE_PREFS }; // storage unavailable
  }
}

export function routePrefParams(p) {
  const out = {};
  if (Math.abs(p.walkSpeed - WALK_SPEED_DEFAULT) > 0.001) out.walk_speed = p.walkSpeed.toFixed(2);
  if (p.fewerChanges) out.fewer_changes = "true";
  if (p.lessWalking) out.less_walking = "true";
  const avoid = [p.avoidBus && "bus", p.avoidCercanias && "cercanias"].filter(Boolean);
  if (avoid.length) out.avoid = avoid.join(",");
  if (p.stepFree) out.step_free = "true";
  if (p.bicimad) out.bicimad = "true"; // BiciMAD bike legs (routing/bicimad.py)
  return out;
}

export const useStore = create((set, get) => ({
  network: null, // /api/network
  networkError: null,
  lines: {}, // name -> line
  stations: {}, // key -> station
  exitsByStation: {}, // key -> [exit]
  live: null, // last /api/live response
  liveError: null,
  boardsByStation: {},
  selected: null, // station key shown in the Station tab
  tab: APP ? "home" : "route", // the app opens on its home sheet (phone/HomeSheet.jsx)
  gapLine: null, // line shown in the Reliability tab (null: all lines); gapMode says which kind of line
  gapMode: "metro", // "metro" | "cercanias" | "buses" | "scorecard"
  gapHours: 24,
  settings: loadSettings(),
  routePrefs: loadRoutePrefs(),
  diagramLine: null, // line whose diagram is open under the map
  pickMode: null, // "from" | "to" while the Route tab is choosing a point on the map

  setNetwork(network) {
    const lines = {}, stations = {};
    for (const l of network.lines) lines[l.name] = l;
    for (const s of network.stations) stations[s.key] = s;
    set({ network, lines, stations });
  },
  setLive(live) {
    const boardsByStation = {};
    for (const b of live.boards) (boardsByStation[b.station_key] ||= []).push(b);
    set({ live, boardsByStation, liveError: null });
  },
  setTab: (tab) => set({ tab }),
  // Station dots and exits call this; while the Route tab is picking a point on the map it's ignored.
  selectStation(key, pan = true) {
    if (get().pickMode) return;
    set({ selected: key, tab: "station" });
    const s = get().stations[key], map = getMap();
    if (pan && s && map) map.setView([s.lat, s.lon], Math.max(map.getZoom(), 15));
  },
  // Station chips and the train diagram open a Metro line; the other modes pick their lines in the tab itself.
  openGapLine: (line) => set({ gapLine: line, gapMode: "metro", tab: "gaps" }),
  setGapLine: (line) => set({ gapLine: line }),
  setGapMode: (gapMode) => set({ gapMode, gapLine: null }),
  setGapHours: (gapHours) => set({ gapHours }),
  setSetting(key, value) {
    const settings = { ...get().settings, [key]: value };
    if (key === "lang") { langChosen = true; applyLang(value); }
    const { lang, ...rest } = settings;
    try { localStorage.setItem(SETTINGS_KEY, JSON.stringify(langChosen ? settings : rest)); } catch { /* ignore */ }
    set({ settings });
  },
  setRoutePref(key, value) {
    const routePrefs = { ...get().routePrefs, [key]: value };
    try { localStorage.setItem(ROUTE_PREFS_KEY, JSON.stringify(routePrefs)); } catch { /* ignore */ }
    set({ routePrefs });
  },
  openDiagram: (line) => set({ diagramLine: line }),
  closeDiagram: () => set({ diagramLine: null }),
  setPickMode: (pickMode) => set({ pickMode }),
}));

// Lines whose brand colour is white (Ramal) are drawn in their text colour so they stay visible.
export const chartColor = (color, textColor) => (color.toUpperCase() === "#FFFFFF" ? textColor : color);

export function lineColor(name) {
  const l = useStore.getState().lines[name];
  if (!l) return "#888";
  return chartColor(l.color, l.text_color);
}
