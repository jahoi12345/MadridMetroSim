// The Leaflet map: base tiles, line paths, station dots and interchange links, station exits,
// the line legend and the layer settings. Leaflet is driven imperatively; React only renders the
// controls around it.
import { STATIC_DEMO } from "../demo/flag.js";
import { Fragment, useEffect, useRef, useState } from "react";
import L from "leaflet";
import { useStore } from "../store.js";
import { getMap, setMap, quietRadius, onLiveZoom, easeByZoom } from "../lib/map.js";
import { smoothWheelZoom } from "./smoothZoom.js";
import { addBaseMap } from "./baseMap.js";
import { locate, showLocation } from "../lib/locate.js";
import { toast } from "../lib/toast.jsx";
import TrainPopup from "./TrainPopup.jsx";
import ReachCard from "./ReachCard.jsx";
import { getJSON } from "../lib/api.js";
import { Chip, chipHtml } from "../lib/chip.jsx";
import { boardTimes, esc, lineOrder, themeColor } from "../lib/format.js";
import { popIn } from "../lib/motion.js";
import { CloseIcon } from "../lib/icons.jsx";
import { has, t } from "../lib/i18n.js";
import { useT } from "../lib/useT.js";

const EXITS_MIN_ZOOM = 15;

// Station dots scale with zoom so they don't swamp the lines at city scale; between whole levels (during
// a gesture zoom) they ease from one size to the next.
const baseRadius = easeByZoom((z) => (z <= 11 ? 2 : z <= 12 ? 2.6 : z <= 13 ? 3.4 : z <= 14 ? 4.2 : 5.2));
function stationRadius(map, interchange, z = map.getZoom()) {
  const base = baseRadius(z);
  return interchange ? base + 1.2 : base;
}

function stationTooltip(key) {
  const { stations, boardsByStation } = useStore.getState();
  const s = stations[key];
  const boards = boardsByStation[key] || [];
  const soonest = boards.map((b) => boardTimes(b).first).filter((m) => m != null).sort((a, b) => a - b)[0];
  const tail = soonest == null ? (boards.length ? `<br>${t("map.tip.noLive")}` : "")
    : soonest === 0 ? `<br>${t("map.tip.arriving")}` : `<br>${t("map.tip.nextIn", { n: soonest })}`;
  return `<b>${esc(s.name)}</b><br>${s.lines.map((l) => chipHtml(l)).join(" ")}` + tail;
}

function exitTooltip(e) {
  const st = useStore.getState().stations[e.station_key];
  const hours = e.opens && e.closes ? `${e.opens}–${e.closes}` : t("common.hoursUnknown");
  const access = e.access_code && has(`common.exitAccess.${e.access_code}`) ? t(`common.exitAccess.${e.access_code}`) : e.access;
  return `<b>${esc(t("map.tip.exit", { station: st ? st.name : "", name: e.name }))}</b><br>${esc(e.street)}${e.corner ? ` (${esc(e.corner)})` : ""}` +
    `<br>${esc(hours)} · ${esc(access)}`;
}

function drawNetwork(map, net, layers) {
  const lines = [...net.lines].sort((a, b) => lineOrder(a.name, b.name));
  for (const l of lines) {
    const white = l.color.toUpperCase() === "#FFFFFF";
    for (const path of l.paths) {
      if (white) {
        // Ramal: drawn like Metro's own map, a white line with a blue edge (Line 10 uses the same blue).
        L.polyline(path, { color: l.text_color, weight: 6, opacity: 0.95, interactive: false }).addTo(map);
        L.polyline(path, { color: "#ffffff", weight: 2.5, opacity: 1, interactive: false }).addTo(map);
      } else {
        L.polyline(path, { color: l.color, weight: 3.5, opacity: 0.9, interactive: false }).addTo(map);
      }
    }
  }
  const ink = themeColor("--ink"), paper = themeColor("--surface");
  for (const s of net.stations) {
    // One dot per line, on that line's own track; interchange dots are joined to show they're one station.
    const pts = s.points.length ? s.points : [{ line: null, lat: s.lat, lon: s.lon }];
    const interchange = pts.length > 1;
    if (interchange) {
      for (const p of pts) {
        const link = [[s.lat, s.lon], [p.lat, p.lon]];
        L.polyline(link, { color: ink, weight: 5, opacity: 1, interactive: false }).addTo(layers.links);
        L.polyline(link, { color: paper, weight: 2.5, opacity: 1, interactive: false }).addTo(layers.links);
      }
    }
    layers.markers[s.key] = pts.map((p) => {
      const m = L.circleMarker([p.lat, p.lon], {
        radius: stationRadius(map, interchange), color: ink, weight: interchange ? 1.8 : 1.2,
        fillColor: paper, fillOpacity: 1,
      }).addTo(layers.stations);
      m.bindTooltip(() => stationTooltip(s.key), { direction: "top", offset: [0, -6], className: "station-tip" });
      m.on("click", () => useStore.getState().selectStation(s.key, false));
      return m;
    });
  }
  // Centre on the core network; the full extent (incl. Parla tram) leaves the centre tiny.
  map.setView([40.4300, -3.6950], 12);
}

async function loadExits(layer) {
  try {
    const { exits } = await getJSON("/api/exits");
    const byStation = {};
    for (const e of exits) {
      (byStation[e.station_key] ||= []).push(e);
      const icon = L.divIcon({ className: `exit-icon${e.access.startsWith("step-free") ? " free" : ""}`, iconSize: [11, 11] });
      L.marker([e.lat, e.lon], { icon, keyboard: false })
        .bindTooltip(() => exitTooltip(e), { direction: "top", offset: [0, -6] })
        .on("click", () => useStore.getState().selectStation(e.station_key, false))
        .addTo(layer);
    }
    useStore.setState({ exitsByStation: byStation });
  } catch (err) {
    console.warn("exits unavailable", err);
  }
}

function toggleLayer(map, layer, on) {
  if (on && !map.hasLayer(layer)) layer.addTo(map);
  if (!on && map.hasLayer(layer)) map.removeLayer(layer);
}

function Settings() {
  const t = useT();
  const settings = useStore((s) => s.settings);
  const setSetting = useStore((s) => s.setSetting);
  const [open, setOpen] = useState(false);
  const panel = useRef(null);
  const zoom = useZoom();

  // Close when clicking anywhere else.
  useEffect(() => {
    const close = (e) => { if (!e.target.closest("#settings, #settings-btn")) setOpen(false); };
    document.addEventListener("click", close);
    return () => document.removeEventListener("click", close);
  }, []);
  useEffect(() => { if (open) popIn(panel.current); }, [open]);

  const box = (key, label) => (
    <label><input type="checkbox" checked={settings[key]} onChange={(e) => setSetting(key, e.target.checked)} /> {label}</label>
  );
  return (
    <>
      <button className="stack-btn" id="settings-btn" aria-label={t("map.layers.title")} aria-expanded={open} title={t("map.layers.title")}
        onClick={() => setOpen((o) => !o)}><Icon d={ICONS.layers} /></button>
      <div className="settings" id="settings" ref={panel} hidden={!open}>
        <h3>{t("map.layers.title")}</h3>
        {["trains", "buses", "busLines", "cercanias", "stations", "links", "exits"].filter((k) => !(STATIC_DEMO && k === "buses")).map((k) => <Fragment key={k}>{box(k, t(`map.layers.${k}`))}</Fragment>)}
        <span className="meta" id="exits-hint" hidden={!settings.exits || zoom >= EXITS_MIN_ZOOM}>{t("map.layers.exitsHint")}</span>
        {box("legend", t("map.layers.legend"))}
      </div>
    </>
  );
}

// The map's zoom level as React state (for the exits hint).
const zoomListeners = new Set();
let currentZoom = 12;
function useZoom() {
  const [z, setZ] = useState(currentZoom);
  useEffect(() => { zoomListeners.add(setZ); return () => zoomListeners.delete(setZ); }, []);
  return z;
}

// Stroke icons for the map buttons (24-unit grid).
const ICONS = {
  plus: "M12 5v14M5 12h14",
  minus: "M5 12h14",
  locate: "M12 3v3M12 18v3M3 12h3M18 12h3M12 8a4 4 0 1 0 0 8a4 4 0 1 0 0-8",
  layers: "M12 3l9 5-9 5-9-5 9-5zM3 13l9 5 9-5",
  lines: "M4 6h2M10 6h10M4 12h2M10 12h10M4 18h2M10 18h10",
};
const Icon = ({ d }) => <svg viewBox="0 0 24 24" aria-hidden="true"><path d={d} /></svg>;

// The map's controls in one column on the right: zoom, find me, layers, and the line legend.
function MapStack() {
  const t = useT();
  const legend = useStore((s) => s.settings.legend);
  const [locating, setLocating] = useState(false);
  const findMe = async () => {
    setLocating(true);
    try { showLocation(await locate()); }
    catch (err) { toast(err.message, { tone: "warn" }); }
    finally { setLocating(false); }
  };
  return (
    <div className="map-stack">
      <div className="stack-group">
        <button className="stack-btn" aria-label={t("map.stack.zoomIn")} title={t("map.stack.zoomIn")} onClick={() => getMap().zoomIn()}><Icon d={ICONS.plus} /></button>
        <button className="stack-btn" aria-label={t("map.stack.zoomOut")} title={t("map.stack.zoomOut")} onClick={() => getMap().zoomOut()}><Icon d={ICONS.minus} /></button>
      </div>
      <div className="stack-group">
        <button className={`stack-btn${locating ? " busy" : ""}`} aria-label={t("map.stack.locate")} title={t("map.stack.locate")} onClick={findMe}><Icon d={ICONS.locate} /></button>
      </div>
      <div className="stack-group settings-anchor"><Settings /></div>
      <div className="stack-group">
        <button className="stack-btn" aria-label={t(legend ? "map.stack.hideLegend" : "map.stack.showLegend")} aria-pressed={legend}
          title={t("map.layers.legend")} onClick={() => useStore.getState().setSetting("legend", !legend)}><Icon d={ICONS.lines} /></button>
      </div>
    </div>
  );
}

export default function MapView({ network }) {
  const t = useT();
  const el = useRef(null);
  const layers = useRef(null);
  const settings = useStore((s) => s.settings);
  const pickMode = useStore((s) => s.pickMode);
  const lines = network ? [...network.lines].sort((a, b) => lineOrder(a.name, b.name)) : [];

  // Create the map once.
  useEffect(() => {
    // Wheel/trackpad zoom is smoothWheelZoom's (see there); Leaflet's own stays for buttons and keys.
    const map = L.map(el.current, { zoomControl: false, preferCanvas: true, scrollWheelZoom: false }).setView([40.4168, -3.7038], 12);
    addBaseMap(map);
    const stopWheel = smoothWheelZoom(map);
    layers.current = { map, links: L.layerGroup(), stations: L.layerGroup(), exits: L.layerGroup(), markers: {} };
    // Dot sizes follow the zoom: on each frame of a gesture zoom (drawn by the live canvas frame that
    // follows) and at zoomend (drawn by the canvas redraw after it).
    const sizeDots = (z) => {
      const { stations } = useStore.getState();
      for (const [key, ms] of Object.entries(layers.current.markers)) {
        const r = stationRadius(map, stations[key].points.length > 1, z);
        for (const m of ms) quietRadius(m, r);
      }
    };
    const stopLive = onLiveZoom(sizeDots);
    map.on("zoomend", () => {
      currentZoom = map.getZoom();
      for (const f of zoomListeners) f(currentZoom);
      sizeDots(currentZoom);
    });
    // Once a tooltip has shown, neighbours appear without the first-hover delay (see .tips-warm in
    // styles.css) until the pointer has been off the stations for a moment.
    let warm = null, cool = null;
    map.on("tooltipopen", () => {
      clearTimeout(cool);
      if (!warm) warm = setTimeout(() => map.getContainer().classList.add("tips-warm"), 300);
    });
    map.on("tooltipclose", () => {
      cool = setTimeout(() => {
        clearTimeout(warm); warm = null;
        map.getContainer().classList.remove("tips-warm");
      }, 400);
    });
    setMap(map);
    return () => { stopWheel(); stopLive(); map.remove(); };
  }, []);

  // Draw the network when it arrives.
  useEffect(() => {
    if (!network || !layers.current) return;
    drawNetwork(layers.current.map, network, layers.current);
    loadExits(layers.current.exits);
  }, [network]);

  // Layer settings (and exits only when zoomed in far enough to read them).
  const zoom = useZoom();
  useEffect(() => {
    const ly = layers.current;
    if (!ly) return;
    toggleLayer(ly.map, ly.links, settings.links);
    toggleLayer(ly.map, ly.stations, settings.stations);
    toggleLayer(ly.map, ly.exits, settings.exits && zoom >= EXITS_MIN_ZOOM);
  }, [settings, zoom, network]);

  // Leaflet owns the map element's classes, so toggle this one directly rather than via className.
  useEffect(() => { el.current.classList.toggle("picking", !!pickMode); }, [pickMode]);

  return (
    <div className="map-area">
      <div id="map" ref={el} aria-label={t("map.label")} />
      <div className="map-legend" id="map-legend" title={t("map.legendHint")} hidden={!settings.legend}>
        {lines.map((l) => <Chip key={l.name} line={l.name} onClick={() => useStore.getState().openDiagram(l.name)} />)}
        <button className="legend-x" aria-label={t("map.stack.hideLegend")} onClick={() => useStore.getState().setSetting("legend", false)}><CloseIcon /></button>
      </div>
      <MapStack />
      <TrainPopup />
      <ReachCard />
    </div>
  );
}
