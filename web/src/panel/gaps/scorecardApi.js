// The trips on the Scorecard (/api/scorecard/trips, analysis/backfill.py): adding one tracks it (planned at its
// time every running day from now on) and replays it at once on the logged history of the same weekdays and
// time, so "we said X; it happened Y" shows straight away. Shared by the Scorecard panel and by any "Add to
// scorecard" action elsewhere (AddToScorecard.jsx, for a planned route).
import { create } from "zustand";
import { withLang } from "../../lib/api.js";

// {data: GET /api/scorecard/trips, error}; every add or remove reloads it.
export const useScorecardTrips = create(() => ({ data: null, error: null }));

async function send(url, method = "GET", body) {
  const r = await fetch(withLang(url), {
    method, headers: body ? { "Content-Type": "application/json" } : undefined, body: body ? JSON.stringify(body) : undefined,
  });
  if (!r.ok) {
    let msg = `${r.status}`;
    try { msg = (await r.json()).detail || msg; } catch { /* not JSON */ }
    const err = new Error(msg);
    err.status = r.status;
    throw err;
  }
  return r.json();
}

export async function loadScorecardTrips() {
  try {
    const data = await send("/api/scorecard/trips");
    useScorecardTrips.setState({ data, error: null });
    return data;
  } catch (err) {
    useScorecardTrips.setState({ error: String(err.message || err) });
    throw err;
  }
}

const point = (p) => ({ lat: p.lat, lon: p.lon, name: p.name || undefined });

// Add a trip. from/to: {lat, lon, name}. time: "HH:MM" (Madrid) or "usual" (the trip's tracked time, else the
// time you plan it most, else usualFallback; the server answers 400 when none is known). days: ISO weekdays,
// Monday = 1 (default Monday to Friday). mode: "depart" (time = leave at) or "arrive" (time = arrive by).
// Resolves to {tracked, job, usual}; rejects with the server's message (err.status 409: too many trips tracked).
export async function addToScorecard({ from, to, time = "usual", days = [1, 2, 3, 4, 5], mode = "depart", label, usualFallback }) {
  const out = await send("/api/scorecard/trips", "POST", {
    from: point(from), to: point(to), time, days, mode, label: label || undefined, usual_fallback: usualFallback || undefined,
  });
  loadScorecardTrips().catch(() => {});
  return out;
}

export async function removeFromScorecard(tripKey) {
  const out = await send(`/api/scorecard/trips?trip_key=${encodeURIComponent(tripKey)}`, "DELETE");
  loadScorecardTrips().catch(() => {});
  return out;
}

// The time and days to add a planned trip with: its departure (or arrive-by deadline) as Madrid HH:MM, and
// weekdays or weekends like the day it was planned for. depart / arriveBy: Unix seconds.
export function tripTiming({ depart, arriveBy }) {
  const ts = arriveBy || depart || Date.now() / 1000;
  const wd = new Intl.DateTimeFormat("en-GB", { weekday: "short", timeZone: "Europe/Madrid" }).format(new Date(ts * 1000));
  const time = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: "Europe/Madrid" })
    .format(new Date(ts * 1000));
  return { time, mode: arriveBy ? "arrive" : "depart",
    days: wd === "Sat" || wd === "Sun" ? [6, 7] : [1, 2, 3, 4, 5] };
}

// ---------- your routes on a trip ("I'd take this one", or one you built with "Edit as my own route") ----------

// The trip's key as the server makes it (scorecard.trip_key): start and destination rounded to ~100 m.
export const tripKeyOf = (from, to) => `${from.lat.toFixed(3)},${from.lon.toFixed(3)}>${to.lat.toFixed(3)},${to.lon.toFixed(3)}`;

// An itinerary's rides as the server takes them, and which way it goes (scorecard.ride_signature).
export const ridesOf = (it) => it.legs.filter((l) => l.type === "ride")
  .map(({ mode, line, from_stop, to_stop }) => ({ mode, line, from_stop, to_stop }));
export const signatureOf = (rides) => rides.map((r) => `${r.mode}|${r.line}|${r.from_stop}|${r.to_stop}`).join(">");

// Pin a route to a trip: the trip is added first when it isn't on the scorecard (at `timing`, as tripTiming gives).
// source: "option" (one of our options you'd take) | "own" (one you built). Resolves to {pin, trip, added, job}.
export async function pinRoute({ from, to, rides, source, summary, timing, label }) {
  const out = await send("/api/scorecard/pins", "POST", {
    from: point(from), to: point(to), rides, source, summary: summary || undefined, label: label || undefined, ...(timing || {}),
  });
  loadScorecardTrips().catch(() => {});
  return out;
}

export async function unpinRoute(pinId) {
  const out = await send(`/api/scorecard/pins?pin_id=${encodeURIComponent(pinId)}`, "DELETE");
  loadScorecardTrips().catch(() => {});
  return out;
}

// The pinned route with these rides on the trip from → to, if any (from the loaded trips).
export function findPin(data, from, to, rides) {
  if (!data || !from || !to) return null;
  const trip = data.trips.find((x) => x.trip_key === tripKeyOf(from, to));
  const sig = signatureOf(rides);
  return trip ? trip.pins.find((p) => signatureOf(p.rides) === sig) || null : null;
}
