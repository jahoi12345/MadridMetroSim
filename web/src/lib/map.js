// The one Leaflet map, created by MapView. Imperative modules (trains, route drawing) get it from here.
let map = null;
const waiting = [];
let zooming = false;
let live = false;

export function setMap(m) {
  map = m;
  // zoomstart..zoomend covers Leaflet's animated zoom, touch pinch and the smooth wheel zoom.
  m.on("zoomstart", () => { zooming = true; });
  m.on("zoomanim", () => { live = false; }); // the end of a touch pinch, animated by Leaflet
  m.on("zoomend moveend", () => { zooming = false; live = false; });
  while (waiting.length) waiting.shift()(m);
}

export const getMap = () => map;

// Resolves with the map once MapView has created it.
export const whenMap = () => (map ? Promise.resolve(map) : new Promise((r) => waiting.push(r)));

// True while a zoom is in progress.
export const isZooming = () => zooming;

// True while the zoom follows a gesture frame by frame (smoothWheelZoom, touch pinch, flyTo): the canvas
// layers are redrawn on every frame of it (map/liveCanvas.js), so animated layers can keep moving. During
// Leaflet's own CSS zoom animation (buttons, keys, double click) canvases are only scaled and Leaflet
// re-projects everything at zoomend: a path moved then is drawn in the wrong place, so animated layers
// hold still while isZooming() && !isLiveZooming().
export const isLiveZooming = () => live;

// Zoom-dependent styles that should change smoothly during a live zoom rather than snap at zoomend:
// fn(z) runs on each live frame with the fractional zoom, right before the canvases are drawn. Change
// paths quietly there (quietStyle/quietRadius). Returns an unsubscribe.
const liveHooks = new Set();
export function onLiveZoom(fn) {
  liveHooks.add(fn);
  return () => liveHooks.delete(fn);
}
export function runLiveZoom(z) {
  live = true;
  for (const fn of liveHooks) fn(z);
}

// A style that steps by whole zoom levels, f(z) for integer z, eased linearly in between: the same at
// every whole level (where the map comes to rest) and without a jump while a gesture passes one.
export const easeByZoom = (f) => (z) => {
  const a = Math.floor(z), t = z - a;
  return t < 1e-6 ? f(a) : f(a) + (f(a + 1) - f(a)) * t;
};

// Zoom-dependent restyling of canvas paths, done on zoomend without each path asking for a redraw:
// Leaflet's canvas renderer redraws the whole canvas on the moveend that follows every zoomend, so
// setStyle/setRadius/setLatLngs there would paint it a second time. These change the path in place
// and keep its bounds right; the coming full redraw draws it.
export function quietStyle(path, style) {
  Object.assign(path.options, style);
  if (path._rawPxBounds || path._point) path._updateBounds();
}

export function quietRadius(marker, radius) {
  if (marker._radius === radius) return;
  marker.options.radius = marker._radius = radius;
  if (marker._point) marker._updateBounds();
}

export function quietLatLngs(path, latlngs) {
  path._setLatLngs(latlngs);
  if (path._map) path._project();
}

// The bottom of the shared canvas, in a fixed order whichever layer was switched on last: bus lines at
// the very back, then Cercanías, then everything else (Metro, stations, the planned route). Each layer
// registers how to send itself to the back; restackBack() runs them top-first, so each lands under the
// one before. Call it when one of them is added to the map (not per zoom: bringToBack asks for a redraw).
const backLayers = []; // [{rank, toBack}]: higher rank sits higher
export function registerBackLayer(rank, toBack) {
  backLayers.push({ rank, toBack });
  backLayers.sort((a, b) => b.rank - a.rank);
}
export function restackBack() {
  for (const l of backLayers) l.toBack();
}
// Ranks for registerBackLayer.
export const BACK_RANK = { busLines: 0, cercanias: 1 };
