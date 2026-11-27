// Live EMT buses on the map: real GPS positions, from /api/buses (the server logs EMT arrival
// predictions for a set of stops; each prediction carries the bus's position). Only buses heading to
// one of the polled stops are known, so coverage is partial. Runs outside React, like trainLayer.
import L from "leaflet";
import { useStore } from "../store.js";
import { whenMap, isZooming, isLiveZooming } from "../lib/map.js";
import { getJSON } from "../lib/api.js";
import { esc } from "../lib/format.js";
import { t } from "../lib/i18n.js";
import { busLineAlerts, focusBusLine } from "./busLines.js";

const FETCH_MS = 20_000;
const GLIDE_MS = 1500; // move to a new GPS fix over this long instead of jumping
const STALE_S = 90; // fade a bus not reported for this long (it's dropped server-side after 180 s)
const STOPS_MIN_ZOOM = 14;

const layer = L.layerGroup();
const stopLayer = L.layerGroup();
const buses = new Map(); // bus id -> {marker, data, from, to, t0}
let lastNow = 0;

const ago = (s) => (s < 60 ? t("buses.seconds", { n: Math.round(s) }) : t("buses.minutes", { n: Math.round(s / 60) }));
const etaText = (s) => (s < 60 ? t("buses.arriving") : t("buses.minutes", { n: Math.round(s / 60) }));

function busTip(b) {
  return `<b>${esc(t("buses.bus", { line: b.line }))}</b> → ${esc(b.destination || "")}<br>` +
    `${esc(t("buses.nextPolled", { stop: b.stop_name || b.stop_id, eta: etaText(b.eta_s) }))}${b.distance_m ? ` · ${b.distance_m} m` : ""}<br>` +
    `<span style="opacity:.75">${esc(t("buses.gpsAge", { age: ago(lastNow - b.seen_at) }))}</span>` +
    busLineAlerts(b.line).slice(0, 2).map((a) => `<br><span class="bus-alert">${esc(t("buses.notice", { text: a.summary }))}</span>`).join("");
}

function stopTip(s) {
  const rows = s.arrivals.slice(0, 6).map((a) => `${esc(a.line)} → ${esc(a.destination || "")}: <b>${etaText(a.eta_s)}</b>`);
  return `<b>${esc(s.name)}</b> ${esc(t("buses.stopId", { id: s.id }))}<br>${rows.join("<br>") || esc(t("buses.noneDue"))}`;
}

function icon(line, stale) {
  return L.divIcon({ className: `bus-icon${stale ? " stale" : ""}`, html: esc(line), iconSize: null, iconAnchor: [14, 9] });
}

async function refresh() {
  const { settings } = useStore.getState();
  if (!settings.buses) return;
  let data;
  try {
    data = await getJSON("/api/buses");
  } catch {
    return; // keep the last positions; the next fetch may succeed
  }
  lastNow = data.now;
  const seen = new Set();
  for (const b of data.buses) {
    seen.add(b.bus);
    const stale = data.now - b.seen_at > STALE_S;
    const cur = buses.get(b.bus);
    if (!cur) {
      const marker = L.marker([b.lat, b.lon], { icon: icon(b.line, stale), keyboard: false, zIndexOffset: -100 })
        .bindTooltip(() => busTip(buses.get(b.bus).data), { direction: "top", offset: [0, -8] })
        .on("click", () => focusBusLine(buses.get(b.bus).data.line))
        .addTo(layer);
      buses.set(b.bus, { marker, data: b, from: [b.lat, b.lon], to: [b.lat, b.lon], t0: 0, stale });
    } else {
      const ll = cur.marker.getLatLng();
      Object.assign(cur, { data: b, from: [ll.lat, ll.lng], to: [b.lat, b.lon], t0: performance.now() });
      if (cur.stale !== stale) { cur.marker.setIcon(icon(b.line, stale)); cur.stale = stale; }
    }
  }
  for (const [id, cur] of buses) {
    if (!seen.has(id)) { layer.removeLayer(cur.marker); buses.delete(id); }
  }
  stopLayer.clearLayers();
  for (const s of data.stops) {
    L.marker([s.lat, s.lon], { icon: L.divIcon({ className: "bus-stop-icon", iconSize: [10, 10] }), keyboard: false })
      .bindTooltip(() => stopTip(s), { direction: "top", offset: [0, -6] })
      .addTo(stopLayer);
  }
}

function glide(now) {
  // Hold still during Leaflet's zoom animation (it animates the markers to their new places itself);
  // a gesture zoom moves them on every frame, so they can carry on gliding.
  if (!isZooming() || isLiveZooming()) for (const cur of buses.values()) {
    if (!cur.t0) continue;
    const f = Math.min(1, (now - cur.t0) / GLIDE_MS);
    const e = f < 0.5 ? 2 * f * f : 1 - (-2 * f + 2) ** 2 / 2; // ease in-out
    cur.marker.setLatLng([cur.from[0] + (cur.to[0] - cur.from[0]) * e, cur.from[1] + (cur.to[1] - cur.from[1]) * e]);
    if (f >= 1) cur.t0 = 0;
  }
  requestAnimationFrame(glide);
}

function apply(map) {
  const on = useStore.getState().settings.buses;
  const toggle = (l, show) => {
    if (show && !map.hasLayer(l)) l.addTo(map);
    if (!show && map.hasLayer(l)) map.removeLayer(l);
  };
  toggle(layer, on);
  toggle(stopLayer, on && map.getZoom() >= STOPS_MIN_ZOOM);
}

export async function startBusLayer() {
  const map = await whenMap();
  apply(map);
  map.on("zoomend", () => apply(map));
  let wasOn = useStore.getState().settings.buses;
  useStore.subscribe((s) => {
    if (s.settings.buses === wasOn) return;
    wasOn = s.settings.buses;
    apply(map);
    if (wasOn) refresh();
  });
  await refresh();
  setInterval(refresh, FETCH_MS);
  requestAnimationFrame(glide);
}
