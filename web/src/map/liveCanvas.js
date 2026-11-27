// Canvas overlays that follow a live zoom frame by frame, the way the base tiles do.
//
// Leaflet's canvas renderer only scales its canvas with CSS while the zoom changes under a gesture
// (smoothWheelZoom, touch pinch, flyTo) and re-renders it at zoomend. Scaling a canvas scales what's
// on it: line widths, station dots and train arrows grow and blur when zooming in, shrink when zooming
// out (where the canvas, only 10% bigger than the view, also leaves the edges empty), and then snap
// back to their real size and fill in when the gesture ends.
//
// Here every canvas renderer is instead redrawn on each `zoom` event of such a gesture, in the same
// frame as the tiles move, at the map's fractional zoom: paths from their lat/lngs (kept as zoom-0
// "world" pixels, so each frame is only a multiply-add per point), circles and train arrows at their
// projected points with their own pixel size. Line widths stay as they are, nothing is clipped, and
// what the gesture's last frame shows is what Leaflet's own redraw at zoomend draws.
//
// Leaflet's CSS zoom animation (buttons, keyboard, double click, the end of a touch pinch) is left as
// it is: its `zoomanim` transform is applied on top of the last live frame.
import L from "leaflet";
import { runLiveZoom } from "../lib/map.js";

const HUGE = L.bounds([-1e12, -1e12], [1e12, 1e12]);
const D = Math.PI / 180;
const renderers = new Set();
const wp = new Float64Array(2); // scratch

// ---------- zoom-0 world pixels ----------
// For EPSG:3857 (the map's CRS) this is Leaflet's own SphericalMercator + transformation, inline.
function worldOf(map) {
  const crs = map.options.crs;
  if (crs !== L.CRS.EPSG3857) {
    return (lat, lng, out, i) => { const p = map.project([lat, lng], 0); out[i] = p.x; out[i + 1] = p.y; };
  }
  const max = L.Projection.SphericalMercator.MAX_LATITUDE, k = 256 / (2 * Math.PI);
  return (lat, lng, out, i) => {
    const s = Math.sin(Math.max(Math.min(max, lat), -max) * D);
    out[i] = 128 + lng * D * k;
    out[i + 1] = 128 - (Math.log((1 + s) / (1 - s)) / 2) * k;
  };
}

function flatRings(latlngs, rings) {
  if (!latlngs.length) return rings;
  if (L.LineUtil.isFlat(latlngs)) rings.push(latlngs);
  else for (const l of latlngs) flatRings(l, rings);
  return rings;
}

// A side-by-side stripe (cercanias.js) is drawn from its un-offset track `_liveBase`, moved
// `_liveSlot` stroke widths to the left of its direction of travel, with the same mitred normals as
// cercanias.js's offsetPath. These are its normals (×mitre) per point.
function normals(w) {
  const n = w.length / 2, out = new Float64Array(w.length);
  const nrm = (a, b) => {
    const dx = w[2 * b] - w[2 * a], dy = w[2 * b + 1] - w[2 * a + 1], len = Math.hypot(dx, dy);
    return len ? [dy / len, -dx / len] : null;
  };
  for (let i = 0; i < n; i++) {
    const n1 = i > 0 ? nrm(i - 1, i) : null, n2 = i < n - 1 ? nrm(i, i + 1) : null;
    const a = n1 || n2, b = n2 || n1;
    if (!a) continue;
    let nx = a[0] + b[0], ny = a[1] + b[1];
    const len = Math.hypot(nx, ny);
    if (len < 1e-6) { nx = a[0]; ny = a[1]; } else { nx /= len; ny /= len; }
    const miter = Math.min(2, 1 / Math.max(0.5, nx * a[0] + ny * a[1]));
    out[2 * i] = nx * miter;
    out[2 * i + 1] = ny * miter;
  }
  return out;
}

// The path's rings in world pixels, with their bounds; rebuilt when its lat/lngs change.
function geometry(layer, world) {
  const src = layer._liveBase || layer._latlngs;
  let g = layer._liveGeom;
  if (g && g.src === src) return g;
  g = { src, rings: [], nrms: null, x0: Infinity, y0: Infinity, x1: -Infinity, y1: -Infinity };
  for (const ring of flatRings(src, [])) {
    const w = new Float64Array(ring.length * 2);
    for (let i = 0; i < ring.length; i++) {
      const ll = ring[i];
      world(ll.lat ?? ll[0], ll.lng ?? ll[1], w, 2 * i);
      const x = w[2 * i], y = w[2 * i + 1];
      if (x < g.x0) g.x0 = x; if (x > g.x1) g.x1 = x;
      if (y < g.y0) g.y0 = y; if (y > g.y1) g.y1 = y;
    }
    g.rings.push(w);
  }
  if (layer._liveBase) g.nrms = g.rings.map(normals);
  layer._liveGeom = g;
  return g;
}

// ---------- the live frame ----------
function liveDraw(r) {
  const map = r._map;
  if (!map) return;
  if (r._redrawRequest) { L.Util.cancelAnimFrame(r._redrawRequest); r._redrawRequest = null; }
  r._redrawBounds = null;

  // The canvas covers the view plus padding, like Renderer._update, at the current (fractional) zoom.
  const size = map.getSize(), pad = r.options.padding;
  const min = map.containerPointToLayerPoint(size.multiplyBy(-pad)).round();
  const dim = size.multiplyBy(1 + pad * 2).round();
  const el = r._container, m = L.Browser.retina ? 2 : 1;
  if (el.width !== m * dim.x || el.height !== m * dim.y) {
    el.width = m * dim.x; el.height = m * dim.y;
    el.style.width = `${dim.x}px`; el.style.height = `${dim.y}px`;
  }
  L.DomUtil.setPosition(el, min); // also drops the CSS scale

  const ctx = r._ctx, z = map.getZoom(), S = 2 ** z;
  const origin = map.getPixelOrigin(), ox = origin.x + min.x, oy = origin.y + min.y;
  const world = r._liveWorld ||= worldOf(map);
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.clearRect(0, 0, el.width, el.height);
  ctx.save();
  ctx.setTransform(m, 0, 0, m, 0, 0); // canvas-local CSS pixels; strokes keep their own width
  const bounds = r._bounds;
  r._bounds = HUGE; // CircleMarker._empty() tests against it; what's off screen is skipped below
  r._drawing = true;
  try {
    for (let o = r._drawFirst; o; o = o.next) {
      const l = o.layer;
      if (l._latlngs) {
        const g = geometry(l, world);
        if (!g.rings.length) continue;
        const w = l.options.stroke ? l.options.weight || 0 : 0;
        const off = l._liveSlot ? l._liveSlot * w : 0;
        const edge = w / 2 + Math.abs(off) * 2 + 2;
        if (g.x0 * S - ox > dim.x + edge || g.x1 * S - ox < -edge || g.y0 * S - oy > dim.y + edge || g.y1 * S - oy < -edge) continue;
        const closed = l instanceof L.Polygon;
        ctx.beginPath();
        for (let k = 0; k < g.rings.length; k++) {
          const p = g.rings[k], n = off && g.nrms ? g.nrms[k] : null;
          for (let i = 0; i < p.length; i += 2) {
            const x = p[i] * S - ox + (n ? n[i] * off : 0), y = p[i + 1] * S - oy + (n ? n[i + 1] * off : 0);
            if (i) ctx.lineTo(x, y); else ctx.moveTo(x, y);
          }
          if (closed) ctx.closePath();
        }
        r._fillStroke(ctx, l);
      } else if (l._latlng) {
        // Circle markers and train arrows draw themselves at _point; swap in where they are now.
        const ll = l._latlng;
        const pt = L.point(0, 0);
        world(ll.lat, ll.lng, wp, 0);
        pt.x = wp[0] * S - ox + min.x; pt.y = wp[1] * S - oy + min.y; // layer point
        const scaled = l._mRadius !== undefined && l._liveZoom !== undefined; // L.circle: metres, so it scales
        const f = scaled ? 2 ** (z - l._liveZoom) : 1;
        const rad = (l._radius || 0) * f, radY = l._radiusY * f;
        const cx = pt.x - min.x, cy = pt.y - min.y, reach = Math.max(rad, radY || 0) + (l.options.weight || 0) + 12;
        if (cx < -reach || cx > dim.x + reach || cy < -reach || cy > dim.y + reach) continue;
        const keep = [l._point, l._radius, l._radiusY];
        l._point = pt; l._radius = rad; if (keep[2] !== undefined) l._radiusY = radY;
        // Layer points are what the renderer's context is translated for: shift it to this canvas.
        ctx.setTransform(m, 0, 0, m, -m * min.x, -m * min.y);
        try { l._updatePath(); } finally {
          [l._point, l._radius, l._radiusY] = keep;
          ctx.setTransform(m, 0, 0, m, 0, 0);
        }
      }
    }
  } finally {
    r._drawing = false;
    r._bounds = bounds;
    ctx.restore();
  }
  // The canvas now shows the map as it is: a CSS zoom animation that follows (the end of a touch
  // pinch) transforms it from here (Renderer._updateTransform).
  r._center = map.getCenter();
  r._zoom = z;
  r._live = true; // until the renderer's own _update at moveend
}

// ---------- hooking Leaflet's canvas renderer ----------
const proto = L.Canvas.prototype;
const { onAdd, onRemove, _update, _redraw } = proto;
proto.onAdd = function () {
  onAdd.call(this);
  renderers.add(this);
  hookMap(this._map);
};
proto.onRemove = function () {
  renderers.delete(this);
  this._live = false;
  onRemove.call(this);
};
proto._update = function () {
  this._live = false;
  return _update.call(this);
};
// Leaflet's CSS scaling on `zoom` is replaced by the live frame (see hookMap).
proto._onZoom = function () {};
proto._redraw = function () {
  if (!this._live) return _redraw.call(this);
  this._redrawRequest = null;
  // A path changed mid-gesture (a train moved): redraw the live frame. Not during a CSS zoom
  // animation: the canvas is being transformed then, and moveend redraws it anyway.
  if (this._map && !this._map._animatingZoom) liveDraw(this);
};

// L.circle's radius is in metres: remember the zoom its pixel radius is for.
const circleProject = L.Circle.prototype._project;
L.Circle.prototype._project = function () {
  circleProject.call(this);
  this._liveZoom = this._map._zoom;
};

function hookMap(map) {
  if (!map || map._liveCanvas) return;
  map._liveCanvas = true;
  map.on("zoom", (e) => {
    // Only zooms that move frame by frame: smoothWheelZoom and touch pinch pass `pinch`, flyTo
    // `flyTo`. A plain setView fires `zoom` right before its moveend redraw: nothing to do then.
    if (map._animatingZoom || !("pinch" in e || e.flyTo)) return;
    runLiveZoom(map.getZoom());
    for (const r of renderers) if (r._map === map) liveDraw(r);
  });
}
