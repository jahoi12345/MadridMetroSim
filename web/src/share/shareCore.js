// Shared live ETA, the parts without React or Leaflet: where the traveller probably is (the same rule as the
// server's api/share.py position(), so the dot moves smoothly between polls) and the texts for it.
import { fmtClock, t } from "../lib/i18n.js";

const R = 111320;
const metres = (a, b) => Math.hypot((a[0] - b[0]) * R, (a[1] - b[1]) * R * Math.cos((a[0] * Math.PI) / 180));

// The point a fraction f of the way along a path (by length).
export function along(path, f) {
  if (!path || !path.length) return null;
  if (path.length === 1 || f <= 0) return path[0];
  if (f >= 1) return path[path.length - 1];
  const seg = [];
  let total = 0;
  for (let i = 1; i < path.length; i++) { seg.push(metres(path[i - 1], path[i])); total += seg[i - 1]; }
  const goal = f * total;
  let done = 0;
  for (let i = 1; i < path.length; i++) {
    const s = seg[i - 1];
    if (done + s >= goal) {
      const g = s > 0 ? (goal - done) / s : 0;
      const a = path[i - 1], b = path[i];
      return [a[0] + (b[0] - a[0]) * g, a[1] + (b[1] - a[1]) * g];
    }
    done += s;
  }
  return path[path.length - 1];
}

export const phaseOf = (l) => (l.type === "ride" ? "ride" : l.type === "transfer" ? (l.kind === "bike" ? "bike" : "change") : "walk");

// {status: upcoming | underway | arrived, leg, phase, point: [lat, lon], fraction} at `now` (unix seconds).
export function position(legs, times, now) {
  const last = legs.length - 1;
  if (now < times[0][0]) return { status: "upcoming", leg: 0, phase: "leave", point: along(legs[0].path, 0), fraction: 0 };
  for (let i = 0; i <= last; i++) {
    const [dep, arr] = times[i];
    if (now < dep) {
      return { status: "underway", leg: i, phase: legs[i].type === "ride" ? "wait" : phaseOf(legs[i]), point: along(legs[i].path, 0), fraction: 0 };
    }
    if (now < arr) {
      const f = (now - dep) / Math.max(1, arr - dep);
      return { status: "underway", leg: i, phase: phaseOf(legs[i]), point: along(legs[i].path, f), fraction: f };
    }
  }
  return { status: "arrived", leg: last, phase: "arrived", point: along(legs[last].path, 1), fraction: 1 };
}

export const lineName = (l) => {
  const mode = t(`share.mode.${l.mode}`);
  return l.mode === "metro" || l.mode === "metro_ligero" || l.mode === "emt" ? `${mode} ${l.line}` : `${l.line}`;
};

const place = (name, dest) => (name === "Destination" ? dest || t("share.destination") : name);

// What the traveller is doing: "On Metro 1 to Bilbao".
export function phaseText(pos, legs, dest) {
  const l = legs[pos.leg] || {};
  return t(`share.phase.${pos.phase}`, { to: place(l.to, dest), from: l.from, line: lineName(l) });
}

// One step of the trip list.
export function stepText(l, dest) {
  return t(`share.step.${phaseOf(l)}`, { to: place(l.to, dest), from: l.from, line: lineName(l) });
}

// "updated 2 min ago".
export function ago(seconds) {
  if (seconds == null) return "";
  const n = Math.floor(seconds / 60);
  return n < 1 ? t("share.ago.now") : t("share.ago.min", { n });
}

// The body for POST /api/share from a plan option (the server keeps only the trip's own fields).
export function shareBody(it, destination, source = "web") {
  return { itinerary: { legs: it.legs, summary: it.summary }, destination: destination || null, source };
}

// The message sent along with the link.
export const shareMessage = (dest, arrive) => t("share.shareText", { dest: dest || t("share.destination"), clock: fmtClock(arrive) });
