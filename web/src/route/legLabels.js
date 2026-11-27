// Text for the route card's legs: kept free of React so tests can run it under plain node
// (tests/test_service_alerts.py). In the UI's language (lib/i18n.js; English by default).
import { fmtClock, fmtDay, t } from "../lib/i18n.js";

export const mins = (s) => Math.max(1, Math.round(s / 60));

// An itinerary's summary is its lines ("Metro 1 → C5"); a walk-only one is "Walk".
export const summaryText = (summary) => (summary === "Walk" ? t("common.mode.walk") : summary);

const vehicleOf = (l) => t(`common.vehicle.${l.mode in { metro: 1, metro_ligero: 1, cercanias: 1, emt: 1 } ? l.mode : "other"}`);

// Why a leave-now plan's first ride is not timed live (planner live_reason), as " · reason"; "" otherwise.
export function noLiveNote(l) {
  const r = l.live ? null : l.live_reason;
  if (!r) return "";
  const key = r === "no_reading" ? `no_reading_${l.mode === "emt" ? "emt" : "metro"}` : r;
  return " · " + t(`route.legs.noLive.${key}`, { vehicle: vehicleOf(l) });
}

// A frequency ride's timing. A ride the plan times from live data (live: true) shows the wait for the
// vehicle the displays / bus estimates show coming (live_wait: the median over the simulated runs),
// anything else the expected wait from the headway (and, for a leave-now first ride, why it isn't live).
export function frequencyTiming(l) {
  const every = t("route.legs.every", { n: mins(l.headway) });
  if (l.live) return t("route.legs.liveNext", { every, vehicle: vehicleOf(l), n: mins(l.live_wait ?? l.wait) });
  return t("route.legs.expectedWait", { every, n: mins(l.wait) }) + noLiveNote(l);
}

export function rideTiming(l, clockOf = fmtClock) {
  if (l.kind === "frequency") return frequencyTiming(l);
  return t("route.legs.departs", { clock: clockOf(l.depart) })
    + (l.wait > 30 ? t("route.legs.waitN", { n: mins(l.wait) }) : "")
    + (l.also && l.also.length ? t("route.legs.orAny", { lines: l.also.join(", ") }) : "")
    + noLiveNote(l);
}

// Where a change's time comes from (planner: transfers.change_source).
export function changeNote(l) {
  if (l.source === "station_model") return t("route.legs.source.model");
  if (l.source === "timetable") return t("route.legs.source.official");
  return t("route.legs.source.estimate");
}

const when = (ts, now) => (fmtDay(ts) === fmtDay(now) ? fmtClock(ts) : t("route.legs.dayClock", { day: fmtDay(ts), clock: fmtClock(ts) }));

// An alert's active time, relative to now: "until 28 Nov, 23:59", "from 09:00 until 13:00".
export function alertWhen(a, now = Date.now() / 1000) {
  if (a.start != null && a.start > now) {
    return a.end != null ? t("route.legs.fromUntil", { start: when(a.start, now), end: when(a.end, now) })
      : t("route.legs.from", { start: when(a.start, now) });
  }
  return a.end != null ? t("route.legs.until", { end: when(a.end, now) }) : t("route.legs.furtherNotice");
}
