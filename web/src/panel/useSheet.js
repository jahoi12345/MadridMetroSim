// On a phone the side panel becomes a bottom sheet over a full-screen map (Vaul-style): it rests at
// peek (the tabs and a glimpse), half or full height, follows the finger while dragged by its handle
// or tab bar, and on release flicks to the next stop if thrown fast, else settles at the nearest one.
// The sheet moves with transform only; its scroll area is padded by the part hidden below the screen
// (set once per stop, never while dragging) so the last rows can still be scrolled into view.
import { useCallback, useEffect, useRef, useState } from "react";
import { APP } from "../phone/appMode.js";

export const PHONE = "(max-width: 700px)";
const TOP_GAP = 64; // the top bar stays visible above the sheet at full height
const PEEK_PX = 176; // handle + tabs + a little of the tab's content
const HALF = 0.46; // share of the screen above the sheet at half height
const DRAG_START_PX = 6; // movement before a press on the tabs becomes a drag (taps still switch tabs)
const FLICK = 0.5; // px/ms: a release faster than this goes to the next stop in its direction
const RUBBER = 0.25; // resistance past the top and bottom stops

// The app (phone/appMode.js) has no top bar: at full height the sheet stops just under the status bar, and
// peeking it shows "Where to?" and Home/Work above the home indicator.
const APP_PEEK_PX = 168;
function safeArea() {
  const probe = document.createElement("div");
  probe.style.cssText = "position:fixed;visibility:hidden;padding-top:env(safe-area-inset-top);padding-bottom:env(safe-area-inset-bottom)";
  document.body.appendChild(probe);
  const cs = getComputedStyle(probe), out = { top: parseFloat(cs.paddingTop) || 0, bottom: parseFloat(cs.paddingBottom) || 0 };
  probe.remove();
  return out;
}

const stops = () => {
  const h = innerHeight;
  if (APP) {
    const sa = safeArea(), peek = APP_PEEK_PX + sa.bottom;
    document.documentElement.style.setProperty("--peek-h", `${peek}px`);
    return { full: Math.round(sa.top + 8), half: Math.round(h * HALF), peek: h - peek };
  }
  return { full: TOP_GAP, half: Math.round(h * HALF), peek: h - PEEK_PX };
};

export function useSheet() {
  const [phone, setPhone] = useState(() => matchMedia(PHONE).matches);
  const [stop, setStop] = useState(APP ? "half" : "peek"); // the app opens with its nearby departures showing
  const el = useRef(null);
  const drag = useRef(null);

  useEffect(() => {
    const mq = matchMedia(PHONE), f = () => setPhone(mq.matches);
    mq.addEventListener("change", f);
    return () => mq.removeEventListener("change", f);
  }, []);

  // Rest at the current stop (also on rotation/resize, when the stops move).
  const place = useCallback((name, animate = true) => {
    const s = el.current;
    if (!s) return;
    const all = stops(), y = all[name];
    s.style.transition = animate ? "" : "none";
    s.style.transform = `translateY(${y}px)`;
    s.style.setProperty("--sheet-hidden", `${Math.max(0, y - all.full)}px`);
  }, []);
  useEffect(() => {
    if (!phone) { if (el.current) { el.current.style.transform = ""; el.current.style.removeProperty("--sheet-hidden"); } return; }
    place(stop);
    const f = () => place(stop, false);
    addEventListener("resize", f);
    return () => removeEventListener("resize", f);
  }, [phone, stop, place]);

  const onPointerDown = (e) => {
    if (!phone || e.button > 0) return;
    const s = el.current, m = new DOMMatrix(getComputedStyle(s).transform);
    drag.current = { id: e.pointerId, y0: e.clientY, top0: m.m42, moved: false, samples: [{ y: e.clientY, t: e.timeStamp }] };
  };
  const onPointerMove = (e) => {
    const d = drag.current;
    if (!d || e.pointerId !== d.id) return;
    const dy = e.clientY - d.y0;
    if (!d.moved) {
      if (Math.abs(dy) < DRAG_START_PX) return;
      d.moved = true;
      try { e.currentTarget.setPointerCapture(e.pointerId); } catch { /* the pointer is already gone */ }
      el.current.style.transition = "none";
    }
    const { full, peek } = stops();
    let y = d.top0 + dy;
    if (y < full) y = full - (full - y) * RUBBER;
    if (y > peek) y = peek + (y - peek) * RUBBER;
    el.current.style.transform = `translateY(${y}px)`;
    d.samples.push({ y: e.clientY, t: e.timeStamp });
    if (d.samples.length > 6) d.samples.shift();
  };
  const onPointerUp = (e) => {
    const d = drag.current;
    drag.current = null;
    if (!d || !d.moved) return;
    // A drag that ended over a tab must not also switch to it.
    // (React clears e.currentTarget after the handler, so keep the element; and remove the blocker on
    // the next tick, since a touch drag often fires no click at all and it would eat the next tap.)
    const head = e.currentTarget;
    const block = (ev) => { ev.stopPropagation(); ev.preventDefault(); };
    head.addEventListener("click", block, { capture: true, once: true });
    setTimeout(() => head.removeEventListener("click", block, { capture: true }), 0);

    const first = d.samples[0], last = d.samples[d.samples.length - 1];
    const v = (last.y - first.y) / Math.max(1, last.t - first.t); // px/ms, + is downwards
    const y = new DOMMatrix(getComputedStyle(el.current).transform).m42;
    const order = ["full", "half", "peek"], s = stops();
    // Thrown: the next stop beyond where it is, in the throw's direction. Otherwise: the nearest stop.
    const next = v > FLICK ? order.find((n) => s[n] > y + 1) || "peek"
      : v < -FLICK ? order.findLast((n) => s[n] < y - 1) || "full"
      : order.reduce((a, b) => (Math.abs(s[b] - y) < Math.abs(s[a] - y) ? b : a));
    el.current.style.transition = "";
    if (next === stop) place(next); else setStop(next);
  };

  // Something to read appeared (a tab, a station, route results): come up if only peeking.
  const raise = useCallback(() => setStop((s) => (s === "peek" ? "half" : s)), []);

  const handlers = phone ? { onPointerDown, onPointerMove, onPointerUp, onPointerCancel: onPointerUp } : {};
  return { el, phone, stop, setStop, raise, handlers };
}
