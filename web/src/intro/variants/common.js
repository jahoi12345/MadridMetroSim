// Drawing helpers shared by the intro openers (SVG built in code).
import { useStore } from "../../store.js";

const NS = "http://www.w3.org/2000/svg";

export function node(tag, attrs, parent) {
  const n = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) n.setAttribute(k, v);
  if (parent) parent.appendChild(n);
  return n;
}

// Resolves after `n` animation frames (or `n` x 50 ms if the page is hidden and frames are paused).
export const frames = (n) => new Promise((resolve) => {
  const timer = setTimeout(resolve, n * 50);
  const step = () => { if (--n <= 0) { clearTimeout(timer); resolve(); } else requestAnimationFrame(step); };
  requestAnimationFrame(step);
});

// The network data, as soon as the app has it; null if it hasn't arrived within `ms` (server down).
export function waitForNetwork(ms) {
  return new Promise((resolve) => {
    const have = useStore.getState().network;
    if (have) { resolve(have); return; }
    const off = useStore.subscribe((s) => { if (s.network) { off(); clearTimeout(timer); resolve(s.network); } });
    const timer = setTimeout(() => { off(); resolve(null); }, ms);
  });
}

// A line's own colour; the white Ramal line is drawn in its blue text colour so it shows.
export const lineHex = (l) => (l.color.toUpperCase() === "#FFFFFF" ? l.text_color : l.color);

// A train as the map draws it: a line-coloured capsule that points the way it is going. Starts hidden.
export function car(parent, color, length = 24, height = 11) {
  const g = node("g", { opacity: 0 }, parent);
  node("rect", { x: -length / 2, y: -height / 2, width: length, height, rx: height / 2, fill: color, class: "i-bgstroke", "stroke-width": height * 0.14 }, g);
  node("path", { d: `M${length / 2 - height * 0.3} 0l${-height * 0.4} ${-height * 0.3}v${height * 0.6}z`, fill: "#fff" }, g);
  return g;
}

// Put `g` at fraction p of `path` (looping if `wrap`), turned along it.
export function place(g, path, len, p, wrap = false) {
  const f = wrap ? ((p % 1) + 1) % 1 : Math.min(1, Math.max(0, p));
  const t = f * len;
  const a = path.getPointAtLength(Math.max(0, t - 1)), b = path.getPointAtLength(Math.min(len, t + 1)), c = path.getPointAtLength(t);
  g.setAttribute("transform", `translate(${c.x} ${c.y}) rotate(${(Math.atan2(b.y - a.y, b.x - a.x) * 180) / Math.PI})`);
}
