// The logo opener: the Metro diamond draws itself, the blue bar and the word wipe in, then the logo shrinks and flies
// onto the real logo in the top bar, where the train's rush then covers it. It takes turns with the network opener.
import { createDrawable, createTimeline } from "animejs";
import { node } from "./common.js";

const DIAMOND = "M480 0 960 289 480 578 0 289Z";
const FILL_ORIGIN = "transform-box: fill-box; transform-origin: center";

export async function logo(ctx) {
  const { svg, w, h } = ctx;
  const s = Math.min(w * 0.5, 560) / 960;
  const x0 = w / 2 - 480 * s, y0 = h / 2 - 289 * s;
  const wrap = node("g", { style: `transform-origin: 0 0; transform: translate(${x0}px, ${y0}px) scale(${s})` }, svg);

  const clip = node("clipPath", { id: "intro-logo-clip" }, wrap);
  const clipRect = node("rect", { x: 252, y: 198, width: 0, height: 180 }, clip);
  const outline = node("path", { class: "ln", d: DIAMOND, stroke: "#E8112D", "stroke-width": 8, "stroke-linejoin": "miter" }, wrap);
  const red = node("path", { d: DIAMOND, fill: "#E8112D", opacity: 0 }, wrap);
  const white = node("path", { d: "M480 115 768 289 480 463 192 289Z", fill: "#fff", opacity: 0, style: FILL_ORIGIN }, wrap);
  const bar = node("rect", { x: 252, y: 198, width: 456, height: 180, fill: "#0039A6", style: "transform-box: fill-box; transform-origin: 0 50%" }, wrap);
  const text = node("text", {
    x: 480, y: 290, "text-anchor": "middle", "dominant-baseline": "central", fill: "#fff", "font-family": "Helvetica Neue, Helvetica, Arial, sans-serif",
    "font-weight": 700, "font-size": 140, "letter-spacing": -2, "clip-path": "url(#intro-logo-clip)",
  }, wrap);
  text.textContent = "Metro";

  const dOutline = createDrawable(outline);
  dOutline.forEach((d) => { d.draw = "0 0"; });
  bar.style.transform = "scaleX(0)";

  // Where it lands: the real logo in the top bar (or a corner if it isn't there).
  const real = document.querySelector(".logo-img")?.getBoundingClientRect();
  const to = real ? { x: real.left, y: real.top, s: real.width / 960 } : { x: 16, y: 16, s: 0.05 };

  const DOCK = 1850; // a beat after the word lands
  const tl = createTimeline({ autoplay: false, defaults: { ease: "outExpo" }, onComplete: ctx.done });
  tl.add(dOutline, { draw: ["0 0", "0 1"], duration: 750, ease: "inOutQuad" }, 150);
  tl.add(red, { opacity: [0, 1], duration: 350, ease: "linear" }, 650);
  tl.add(white, { opacity: [0, 1], scale: [0.4, 1], duration: 500, ease: "outBack" }, 800);
  tl.add(bar, { scaleX: [0, 1], duration: 600 }, 1100);
  tl.add(clipRect, { width: [0, 456], duration: 600 }, 1100);
  tl.add(wrap, { translateX: [x0, to.x], translateY: [y0, to.y], scale: [s, to.s], duration: 750, ease: "inOutExpo" }, DOCK);

  // The sound, on the same clock as the pictures: a quiet home chord as the diamond draws, the low C as it fills, one
  // note as the white diamond pops, and the opening phrase (left hanging) as the word lands.
  const snd = ctx.sound;
  tl.call(() => snd.home(), 150);
  tl.call(() => snd.note(-5, 0.4, 0, 0, 1.4), 650);
  tl.call(() => snd.note(7, 0.45), 800);
  tl.call(() => snd.statement(), 1500);
  return { tl }; // wrapped: a timeline is thenable, so returning it from an async function would wait for it to finish
}
