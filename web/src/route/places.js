// Saved places (Home, Work) and recent trips, remembered in this browser only. Storage can be
// missing or full (private windows, blocked site data), so every read and write is guarded and the
// Route tab works the same without it.
import { create } from "zustand";

const KEY = "madridsim.places";
const MAX_RECENT = 5;

function load() {
  try {
    const d = JSON.parse(localStorage.getItem(KEY) || "{}");
    return { saved: d.saved || {}, recent: Array.isArray(d.recent) ? d.recent : [] };
  } catch {
    return { saved: {}, recent: [] };
  }
}

export const usePlaces = create(load);

function persist() {
  const { saved, recent } = usePlaces.getState();
  try { localStorage.setItem(KEY, JSON.stringify({ saved, recent })); } catch { /* not remembered */ }
}

const point = (p) => ({ lat: p.lat, lon: p.lon, name: p.name });

// slot: "home" | "work"; p: {lat, lon, name} or null to forget it.
export function savePlace(slot, p) {
  const saved = { ...usePlaces.getState().saved };
  if (p) saved[slot] = point(p); else delete saved[slot];
  usePlaces.setState({ saved });
  persist();
}

// A planned trip goes to the top of the recents (once: the same pair moves up instead of repeating).
export function rememberTrip(from, to) {
  const same = (a, b) => Math.abs(a.lat - b.lat) < 1e-5 && Math.abs(a.lon - b.lon) < 1e-5;
  const recent = usePlaces.getState().recent.filter((r) => !(same(r.from, from) && same(r.to, to)));
  usePlaces.setState({ recent: [{ from: point(from), to: point(to) }, ...recent].slice(0, MAX_RECENT) });
  persist();
}

export function clearRecent() {
  usePlaces.setState({ recent: [] });
  persist();
}
