// "Where am I": the browser's location, shown on the map as a blue dot with its accuracy circle.
// Used by the map's locate button and the Route tab's "Use my location".
import L from "leaflet";
import { getMap } from "./map.js";
import { t } from "./i18n.js";

let layer = null;

// In the iOS app the position comes from Capacitor's Geolocation plugin: the web view's own geolocation
// would ask a second time ("localhost would like to use your location") after the app's permission.
const nativeGeo = () => {
  try { return (window.Capacitor?.isNativePlatform?.() && window.Capacitor.Plugins?.Geolocation) || null; } catch { return null; }
};

export function locate() {
  const geo = nativeGeo();
  if (geo) {
    return geo.getCurrentPosition({ enableHighAccuracy: true, timeout: 10_000, maximumAge: 60_000 }).then(
      (p) => ({ lat: p.coords.latitude, lon: p.coords.longitude, accuracy: p.coords.accuracy }),
      (err) => { throw new Error(t(/denied|permission/i.test(String(err?.message)) ? "map.locate.denied" : "map.locate.failed")); },
    );
  }
  return new Promise((resolve, reject) => {
    if (!navigator.geolocation) { reject(new Error(t("map.locate.unsupported"))); return; }
    navigator.geolocation.getCurrentPosition(
      (p) => resolve({ lat: p.coords.latitude, lon: p.coords.longitude, accuracy: p.coords.accuracy }),
      (err) => reject(new Error(t(err.code === err.PERMISSION_DENIED ? "map.locate.denied" : "map.locate.failed"))),
      { enableHighAccuracy: true, timeout: 10_000, maximumAge: 60_000 },
    );
  });
}

// centre: false draws the dot and leaves the view alone (the app centres it above its sheet itself).
export function showLocation({ lat, lon, accuracy }, { centre = true } = {}) {
  const map = getMap();
  if (layer) layer.remove();
  layer = L.layerGroup([
    L.circle([lat, lon], { radius: accuracy, color: "#2f7df6", weight: 1, opacity: 0.5, fillOpacity: 0.08, interactive: false }),
    L.circleMarker([lat, lon], { radius: 7, color: "#ffffff", weight: 2.5, fillColor: "#2f7df6", fillOpacity: 1, interactive: false }),
  ]).addTo(map);
  if (centre) map.setView([lat, lon], Math.max(map.getZoom(), 15));
}
