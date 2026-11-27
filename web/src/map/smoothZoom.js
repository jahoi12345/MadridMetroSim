// Smooth wheel, trackpad and pinch zoom for the Leaflet map (replaces Leaflet's scrollWheelZoom).
//
// Leaflet's own handler turns every 40 ms of wheel input into at least one whole zoom level, animates it
// for 250 ms and ignores input that arrives meanwhile. On a trackpad that means a gentle swipe jumps
// 5-7 levels in visible steps, each step re-projecting every overlay and loading a new set of tiles.
// Here the zoom follows the input continuously, frame by frame, the way Leaflet's own touch pinch does
// (map._move with `pinch`): tiles and canvases are only scaled while the gesture runs, a new tile level
// is fetched once the gesture has stayed on it for a moment (not for every level it passes through),
// and when the input stops the map eases onto a whole zoom level so the raster tiles are crisp. The canvas
// overlays (lines, stations, trains, the route) are redrawn at the fractional zoom on every frame of it
// (liveCanvas.js), DOM markers and tooltips are moved by Leaflet on each `zoom` event, and SVG panes are
// scaled with the tiles: everything stays in step with the map and nothing snaps when the gesture ends.
// Leaflet's own animated zoom (buttons, keyboard, double click) runs the same way here (see the end).
import { DomEvent } from "leaflet";
import "./liveCanvas.js";

const PX_PER_LEVEL = 150; // trackpad two-finger scroll: pixels of scroll per zoom level
const PINCH_PX_PER_LEVEL = 70; // trackpad pinch (a ctrl+wheel event): Chrome's deltaY is ~100·ln(1/scale)
const NOTCH_MS = 110; // mouse wheel: one level per notch, at most one level this often
const MAX_EVENT_LEVELS = 0.3; // one trackpad event never moves more than this (fast flicks, momentum)
const FOLLOW_MS = 55; // the drawn zoom follows the input with this time constant
const SETTLE_MS = 150; // no input for this long ends the gesture: ease onto a whole level
const TILE_DWELL_MS = 110; // fetch a tile level once the gesture has been on it this long
const DONE = 0.002; // close enough to the target zoom
const ANIM_MS = 250; // a button/keyboard/double-click zoom, as long as Leaflet's own

// A mouse wheel notch rather than trackpad pixels: lines/pages, large round steps, or the
// 4.000244140625 multiples Chrome and Safari report for notched wheels on macOS. Decided by the event
// that starts a gesture (a trackpad flick's later events can be large too).
const isNotch = (e) => e.deltaMode !== 0 || Math.abs(e.deltaY) >= 40 || (e.deltaY !== 0 && e.deltaY % 4.000244140625 === 0);

export function smoothWheelZoom(map) {
  map.scrollWheelZoom.disable();
  const el = map.getContainer();
  let g = null; // the gesture: {start, zoom, goal, anchorPt, anchorLL, lastInput, lastNotch, tileZoom, tileSince, settling}
  let raf = 0, last = 0;
  let gestureZoom = null, gestureScale = 1; // a Safari pinch in progress

  const clamp = (z) => Math.min(map.getMaxZoom(), Math.max(map.getMinZoom(), z));

  function begin(now, notched) {
    stopAnim();
    map._stop(); // stop any pan animation
    const z = map.getZoom();
    g = { notched, start: z, zoom: z, goal: z, lastInput: now, lastNotch: -Infinity, tileZoom: Math.round(z), tileSince: now, settling: false };
    map._moveStart(true, false); // zoomstart + movestart, as Leaflet's pinch does
    last = now;
    raf = requestAnimationFrame(step);
  }

  function anchorAt(e) {
    const pt = Number.isFinite(e.clientX) ? map.mouseEventToContainerPoint(e) : map.getSize().divideBy(2);
    g.anchorPt = pt;
    g.anchorLL = map.containerPointToLatLng(pt);
  }

  // The centre that keeps `ll` at container point `pt` at zoom z.
  function centerAround(pt, ll, z) {
    const off = pt.subtract(map.getSize().divideBy(2));
    return map.unproject(map.project(ll, z).subtract(off), z);
  }
  // ...the anchor (the point under the cursor) still.
  const centerFor = (z) => centerAround(g.anchorPt, g.anchorLL, z);

  // Where to come to rest: the nearest whole level, but a small deliberate push still moves one level
  // (and a tiny accidental one springs back).
  function restingZoom() {
    if (g.notched) return clamp(Math.round(g.goal));
    const moved = g.goal - g.start, base = Math.round(g.start);
    if (Math.abs(moved) < 0.12) return clamp(base);
    if (Math.abs(moved) < 1) return clamp(base + Math.sign(moved));
    return clamp(Math.round(g.goal));
  }

  function step(now) {
    const dt = Math.max(0, Math.min(100, now - last));
    last = now;
    if (!g.settling && now - g.lastInput > SETTLE_MS) {
      g.settling = true;
      g.goal = restingZoom();
    }
    const k = 1 - Math.exp(-dt / FOLLOW_MS);
    g.zoom += (g.goal - g.zoom) * k;
    const arrived = g.settling && Math.abs(g.goal - g.zoom) < DONE;
    if (arrived) g.zoom = g.goal;
    const tz = Math.round(g.zoom);
    if (tz !== g.tileZoom) { g.tileZoom = tz; g.tileSince = now; }
    // `pinch` keeps the tile layers from updating (only scaling what they have) while the gesture is
    // passing through a tile level: they fetch it once the zoom is heading to rest on it (zooming in,
    // once nearly there, or they'd fetch tiles for the wider view on the way), or has stayed on it for a
    // moment. The last frame always lets them update.
    const resting = tz === Math.round(g.goal) && g.goal - g.zoom < 0.15;
    const pinch = !arrived && !resting && now - g.tileSince < TILE_DWELL_MS;
    map._move(centerFor(g.zoom), g.zoom, { pinch });
    if (arrived) return finish();
    raf = requestAnimationFrame(step);
  }

  function finish() {
    cancelAnimationFrame(raf);
    g = null;
    map._moveEnd(true); // one zoomend + moveend for the whole gesture
  }

  function input(e, levels, notched = false) {
    const now = performance.now();
    if (!g) begin(now, notched);
    if (g.settling) { // input again while easing onto a level: carry on from here
      g.settling = false;
      g.start = Math.round(g.goal);
    }
    anchorAt(e);
    g.lastInput = now;
    g.goal = clamp(g.goal + Math.max(-MAX_EVENT_LEVELS, Math.min(MAX_EVENT_LEVELS, levels)));
  }

  function onWheel(e) {
    DomEvent.stop(e); // no page scroll, no browser zoom on pinch
    if (map._animatingZoom || !e.deltaY) return; // a button/keyboard zoom animation is running
    if (e.ctrlKey) return gestureZoom == null && input(e, -e.deltaY / PINCH_PX_PER_LEVEL); // (Safari pinches below)
    if (g ? g.notched : isNotch(e)) {
      const now = performance.now();
      if (g && now - g.lastNotch < NOTCH_MS) { g.lastInput = now; return; } // a fast spin: keep the gesture alive
      input(e, 0, true);
      g.goal = clamp(Math.round(g.goal) - Math.sign(e.deltaY)); // one whole level per notch
      g.lastNotch = now;
      return;
    }
    input(e, -e.deltaY / PX_PER_LEVEL);
  }
  DomEvent.on(el, "wheel", onWheel);

  // Safari reports trackpad pinches as gesture events, not ctrl+wheel.
  const onGestureStart = (e) => { e.preventDefault(); gestureZoom = map.getZoom(); gestureScale = 1; };
  const onGestureChange = (e) => {
    e.preventDefault();
    if (gestureZoom == null || map._animatingZoom) return;
    const levels = Math.log2(e.scale / gestureScale);
    gestureScale = e.scale;
    input(e, levels);
  };
  const onGestureEnd = (e) => { e.preventDefault(); gestureZoom = null; };
  if ("GestureEvent" in window) {
    el.addEventListener("gesturestart", onGestureStart);
    el.addEventListener("gesturechange", onGestureChange);
    el.addEventListener("gestureend", onGestureEnd);
  }

  // Leaflet's animated zoom (the + and − buttons, keyboard, double click, box zoom) scales the tiles and
  // the canvases with a CSS transition and re-renders them at the end, so lines, dots and trains grow
  // and then snap back. Here it runs frame by frame like a gesture (map._move with `pinch`), so the
  // canvases are redrawn on every frame (liveCanvas.js): 250 ms, easing out, about the same fixed point
  // Leaflet's transition scales around, and under the same conditions (otherwise Leaflet jumps).
  let anim = null; // {raf}
  function stopAnim() {
    if (!anim) return;
    cancelAnimationFrame(anim.raf);
    anim = null;
    map._moveEnd(true);
  }
  map._tryAnimatedZoom = function (center, zoom, options = {}) {
    if (this._animatingZoom) return true;
    if (!this._zoomAnimated || options.animate === false || this._nothingToAnimate() ||
        Math.abs(zoom - this._zoom) > this.options.zoomAnimationThreshold) return false;
    const z0 = this._zoom, s = this.getZoomScale(zoom, z0), mid = this.getSize().divideBy(2);
    // The screen point that stays put while the view scales by s and `center` comes to the middle.
    const fixed = this.latLngToContainerPoint(center).multiplyBy(s).subtract(mid).divideBy(s - 1);
    if (options.animate !== true && !this.getSize().contains(fixed.subtract(mid))) return false;
    if (g) finish();
    stopAnim();
    this._stop();
    const fixedLL = this.containerPointToLatLng(fixed), t0 = performance.now();
    this._moveStart(true, false);
    const frame = (now) => {
      const t = Math.min(1, (now - t0) / ANIM_MS), e = 1 - (1 - t) ** 3;
      if (t < 1) {
        const z = z0 + (zoom - z0) * e;
        map._move(centerAround(fixed, fixedLL, z), z, { pinch: true });
        anim.raf = requestAnimationFrame(frame);
      } else {
        map._move(center, zoom, { pinch: false });
        anim = null;
        map._moveEnd(true);
      }
    };
    anim = { raf: requestAnimationFrame(frame) };
    return true;
  };

  // Grabbing the map mid-zoom ends the zoom where it is.
  map.on("dragstart", () => { if (g) finish(); stopAnim(); });

  return () => {
    if (g) finish();
    stopAnim();
    delete map._tryAnimatedZoom; // Leaflet's own again
    DomEvent.off(el, "wheel", onWheel);
    el.removeEventListener("gesturestart", onGestureStart);
    el.removeEventListener("gesturechange", onGestureChange);
    el.removeEventListener("gestureend", onGestureEnd);
  };
}
