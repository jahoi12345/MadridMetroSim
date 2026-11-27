// The base map: OpenStreetMap's standard raster tiles, muted (and inverted for dark mode) by the CSS
// filter on .base-tiles in styles.css.
//
// Why these tiles: they need no account or key and their usage policy allows interactive maps like this
// one with visible attribution (https://operations.osmfoundation.org/policies/tiles/). The pre-styled
// light/dark alternatives that used to be keyless (CARTO's light_all/dark_all) now need an API key and
// serve "API key required" tiles without one (checked 2026-10-27).
import L from "leaflet";
import { onLang, t } from "../lib/i18n.js";

const OSM = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
const attribution = () => `&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> · ${t("map.attribution")}`;

export function addBaseMap(map) {
  // The attribution names the data sources in the UI's language: swapped when the language changes.
  let shown = attribution();
  onLang(() => {
    const next = attribution();
    map.attributionControl?.removeAttribution(shown).addAttribution(next);
    shown = next;
  });
  return L.tileLayer(OSM, {
    maxZoom: 19,
    className: "base-tiles",
    attribution: shown,
    // smoothWheelZoom tells the layer when to fetch a new level (once a gesture stays on it), so it
    // doesn't fetch every level a zoom passes through.
    updateWhenZooming: false,
    // Keep more of the tiles just off screen, so panning back and forth doesn't fetch them again.
    keepBuffer: 4,
  }).addTo(map);
}
