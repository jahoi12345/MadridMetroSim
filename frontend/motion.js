"use strict";
// Shared UI motion, built on Anime.js (the global `anime`, loaded before this file).
//
// DOM transitions go through anime.waapi (the Web Animations API), which the browser can run off the
// main thread, so they stay smooth while the map's frame loop and a tab's data fetch are busy. They
// only animate transform and opacity. The map's train pulse is drawn on a canvas, so it uses the JS
// engine (anime.animate on a plain object) and redraws a Leaflet circle on each update.
// Everything is skipped when the user prefers reduced motion or Anime.js failed to load.

const Motion = (() => {
  const reduce = matchMedia("(prefers-reduced-motion: reduce)");
  const enabled = () => typeof anime !== "undefined" && !reduce.matches;

  const ENTER_MS = 220;
  const INK_MS = 260;
  const STAGGER_MS = 60;
  const INK_BASE_PX = 100; // .tab-ink's CSS width; its scaleX is the tab's width over this
  const PULSE_MS = 900;
  const MAX_PULSES = 30; // concurrent arrival rings across the map

  // Un-hide `el` and fade it in with a short rise (`y` px).
  function enter(el, { y = 6 } = {}) {
    el.hidden = false;
    if (!enabled()) return;
    anime.waapi.animate(el, {
      opacity: [0, 1], transform: [`translateY(${y}px)`, "translateY(0px)"],
      duration: ENTER_MS, ease: "out(3)",
    });
  }

  // Show one panel of a group: the others hide at once, `to` comes in (if it wasn't already showing).
  function switchPanel(panels, to) {
    for (const p of panels) if (p !== to) p.hidden = true;
    if (to.hidden) enter(to);
  }

  // Slide the underline `ink` under `tab`. Moves with translateX + scaleX rather than left/width,
  // so no layout runs during the slide. `instant` places it without animating (first paint, resize).
  function moveInk(ink, tab, { instant = false } = {}) {
    if (!ink || !tab || !tab.offsetWidth) return;
    const to = `translateX(${tab.offsetLeft}px) scaleX(${tab.offsetWidth / INK_BASE_PX})`;
    const from = ink.style.transform;
    ink.style.transform = to; // the resting value once the animation ends
    if (instant || !from || from === to || !enabled()) return;
    anime.waapi.animate(ink, { transform: [from, to], duration: INK_MS, ease: "out(4)" });
  }

  // Bring a list of elements in one after another (route options, result rows).
  function staggerIn(els) {
    els = [...els];
    if (!els.length || !enabled()) return;
    anime.waapi.animate(els, {
      opacity: [0, 1], transform: ["translateY(8px)", "translateY(0px)"],
      duration: 260, ease: "out(3)", delay: anime.stagger(STAGGER_MS),
    });
  }

  // An expanding, fading ring at `latlng` on a Leaflet canvas renderer: a train arriving at a station.
  // Off-screen arrivals are skipped, and at most MAX_PULSES run at once.
  let pulses = 0;
  function pulseAt(map, latlng, color, renderer) {
    if (!enabled() || pulses >= MAX_PULSES || !map.getBounds().contains(latlng)) return;
    pulses++;
    const s = { r: 6, o: 0.9 };
    const ring = L.circleMarker(latlng, {
      renderer, radius: s.r, weight: 2, color, opacity: s.o, fill: false, interactive: false,
    }).addTo(map);
    anime.animate(s, {
      r: 18, o: 0, duration: PULSE_MS, ease: "out(2)",
      onUpdate: () => { ring.setRadius(s.r); ring.setStyle({ opacity: s.o }); },
      onComplete: () => { map.removeLayer(ring); pulses--; },
    });
  }

  return { enabled, enter, switchPanel, moveInk, staggerIn, pulseAt };
})();
