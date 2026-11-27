// Shared UI motion, built on Anime.js.
//
// DOM transitions go through waapi (the Web Animations API), which the browser can run off the main
// thread, so they stay smooth while the map's frame loop and a tab's data fetch are busy. They only
// animate transform and opacity. The map's train pulse is drawn on a canvas, so it uses the JS engine
// (animate on a plain object) and redraws a Leaflet circle on each update.
// With reduced motion, things still fade (gentler, not gone) but nothing moves; the map pulse is off.
import { animate, cubicBezier, stagger, waapi } from "animejs";
import L from "leaflet";

const reduce = matchMedia("(prefers-reduced-motion: reduce)");
export const motionEnabled = () => !reduce.matches;

// Timings follow Emil Kowalski's rules: UI motion under 300 ms, ease-out curves, never ease-in.
export const EASE_OUT = cubicBezier(0.23, 1, 0.32, 1);
const ENTER_MS = 220;
const POP_MS = 180;
const FADE_MS = 150;
const INK_MS = 260;
const STAGGER_MS = 60;
const INK_BASE_PX = 100; // .tab-ink's CSS width; its scaleX is the tab's width over this
const PULSE_MS = 900;
const MAX_PULSES = 30; // concurrent arrival rings across the map

const fade = (el) => waapi.animate(el, { opacity: [0, 1], duration: FADE_MS, ease: EASE_OUT });

// Fade `el` in with a short rise (`y` px). The caller makes it visible first.
export function enter(el, { y = 6 } = {}) {
  if (!el) return;
  if (!motionEnabled()) return fade(el);
  waapi.animate(el, {
    opacity: [0, 1], transform: [`translateY(${y}px)`, "translateY(0px)"],
    duration: ENTER_MS, ease: EASE_OUT,
  });
}

// A menu or popover growing out of its trigger (set transform-origin on it in CSS): from 95%, never 0.
export function popIn(el) {
  if (!el) return;
  if (!motionEnabled()) return fade(el);
  waapi.animate(el, { opacity: [0, 1], transform: ["scale(0.95)", "scale(1)"], duration: POP_MS, ease: EASE_OUT });
}

// Slide the underline `ink` under `tab`. Moves with translateX + scaleX rather than left/width,
// so no layout runs during the slide. `instant` places it without animating (first paint, resize).
export function moveInk(ink, tab, { instant = false } = {}) {
  if (!ink || !tab || !tab.offsetWidth) return;
  const to = `translateX(${tab.offsetLeft}px) scaleX(${tab.offsetWidth / INK_BASE_PX})`;
  const from = ink.style.transform;
  ink.style.transform = to; // the resting value once the animation ends
  if (instant || !from || from === to || !motionEnabled()) return;
  waapi.animate(ink, { transform: [from, to], duration: INK_MS, ease: EASE_OUT });
}

// Rows moving up one line (a departed train's place taken by the next): from one row lower, into place.
export function slideUp(el) {
  if (!el) return;
  if (!motionEnabled()) return fade(el);
  waapi.animate(el, { transform: ["translateY(55%)", "translateY(0%)"], opacity: [0.3, 1], duration: ENTER_MS, ease: EASE_OUT });
}

// Bring a list of elements in one after another (route options, result rows).
export function staggerIn(els) {
  els = [...els];
  if (!els.length || !motionEnabled()) return;
  waapi.animate(els, {
    opacity: [0, 1], transform: ["translateY(8px)", "translateY(0px)"],
    duration: 260, ease: EASE_OUT, delay: stagger(STAGGER_MS),
  });
}

// An expanding, fading ring at `latlng` on a Leaflet canvas renderer: a train arriving at a station.
// Off-screen arrivals are skipped, and at most MAX_PULSES run at once.
let pulses = 0;
export function pulseAt(map, latlng, color, renderer) {
  if (!motionEnabled() || pulses >= MAX_PULSES || !map.getBounds().contains(latlng)) return;
  pulses++;
  const s = { r: 6, o: 0.9 };
  const ring = L.circleMarker(latlng, {
    renderer, radius: s.r, weight: 2, color, opacity: s.o, fill: false, interactive: false,
  }).addTo(map);
  animate(s, {
    r: 18, o: 0, duration: PULSE_MS, ease: "out(2)",
    onUpdate: () => { ring.setRadius(s.r); ring.setStyle({ opacity: s.o }); },
    onComplete: () => { map.removeLayer(ring); pulses--; },
  });
}
