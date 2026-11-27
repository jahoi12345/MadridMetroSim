// Opener 1: the real Metro lines draw themselves, in their colours, at exactly the spots the live map shows
// them (positions come from the map itself), while a train circles the Line 6 ring and a few run down other
// lines. The lines stay at full strength until the train rushes past and covers them; the live map underneath
// has the very same lines in the very same places.
import { createTimeline } from "animejs";
import { whenMap } from "../../lib/map.js";
import { lineOrder } from "../../lib/format.js";
import { car, frames, lineHex, node, place, waitForNetwork } from "./common.js";

const RIDES = ["1", "2", "5", "8", "10", "ML1"]; // lines that also get a train

export async function network(ctx) {
  const net = await waitForNetwork(2000);
  if (!net) { // no map data (server down): hold a moment, then straight to the train
    const hold = createTimeline({ autoplay: false, onComplete: ctx.done });
    hold.add({ p: 0 }, { p: [0, 1], duration: 400, ease: "linear" }, 0);
    return { tl: hold };
  }
  const map = await whenMap();
  await frames(3); // MapView draws the network and sets its view in an effect after the data arrives
  const box = map.getContainer().getBoundingClientRect();
  const xy = ([lat, lon]) => { const p = map.latLngToContainerPoint([lat, lon]); return `${(p.x + box.left).toFixed(1)} ${(p.y + box.top).toFixed(1)}`; };

  const group = node("g", {}, ctx.svg);
  const lines = [...net.lines].sort((a, b) => lineOrder(a.name, b.name)).map((l) => {
    const segs = l.paths.filter((pts) => pts.length > 1);
    if (!segs.length) return null;
    const paths = segs.map((pts) => node("path", { class: "ln", d: `M${pts.map(xy).join("L")}`, stroke: lineHex(l), "stroke-width": 3.5 }, group));
    // A line is a chain of station-to-station segments in order: draw them end to end, as one stroke. The dash
    // offsets are set by hand (one eased progress for the whole chain), starting fully hidden.
    const lens = paths.map((p) => p.getTotalLength()), total = lens.reduce((a, b) => a + b, 0);
    paths.forEach((p, i) => { p.style.strokeDasharray = `${lens[i]} ${lens[i]}`; p.style.strokeDashoffset = lens[i]; });
    let run = 0;
    const starts = lens.map((len) => { const at = run; run += len; return at; });
    // The same chain as one invisible path, for a train to run along.
    const track = node("path", { d: segs.map((pts, i) => `${i ? "L" : "M"}${(i ? pts.slice(1) : pts).map(xy).join("L")}`).join(""), fill: "none", stroke: "none" }, group);
    return { name: l.name, color: lineHex(l), paths, lens, starts, total, track, p: 0 };
  }).filter(Boolean);
  const paint = (l) => l.paths.forEach((p, i) => {
    const f = Math.min(1, Math.max(0, (l.p * l.total - l.starts[i]) / l.lens[i]));
    p.style.strokeDashoffset = (l.lens[i] * (1 - f)).toFixed(1);
  });

  const tl = createTimeline({ autoplay: false, defaults: { ease: "inOutSine" }, onComplete: ctx.done });
  const drawIn = (l, at, ms) => tl.add(l, { p: [0, 1], duration: ms, onUpdate: () => paint(l) }, at);
  const ride = (l, at, ms, laps = 1, wrap = false) => {
    const path = l.track, len = path.getTotalLength(), g = car(group, l.color), s = { p: 0 };
    tl.add(g, { opacity: [0, 1], duration: 150, ease: "linear" }, at);
    tl.add(s, { p: laps, duration: ms, ease: "linear", onUpdate: () => place(g, path, len, s.p, wrap) }, at);
    tl.add(g, { opacity: [1, 0], duration: 200, ease: "linear" }, at + ms - 200);
  };

  // Where a line sits across the screen, as a stereo position: its sound comes from the side of the map it is drawn on.
  const panOf = (l) => { const b = l.track.getBBox(); return Math.max(-0.6, Math.min(0.6, ((b.x + b.width / 2) / ctx.w - 0.5) * 1.2)); };

  const ring = lines.find((l) => l.name === "6");
  if (ring) {
    drawIn(ring, 250, 1200);
    ride(ring, 800, 2700, 1.4, true);
    tl.call(() => ctx.sound.home(), 250); // the ring starts: a quiet home chord
  }
  lines.filter((l) => l !== ring).forEach((l, i) => {
    const at = 800 + i * 85, pan = panOf(l);
    drawIn(l, at, 900);
    if (RIDES.includes(l.name)) ride(l, at + 450, 1500);
    tl.call(() => ctx.sound.line(i, pan), at); // the lines, in order, play the network's tune: two lines to a note
  });
  tl.call(() => ctx.sound.statement(), 2600); // the opening phrase, left hanging for the rush to pick up
  return { tl }; // wrapped: a timeline is thenable, so returning it from an async function would wait for it to finish
}
