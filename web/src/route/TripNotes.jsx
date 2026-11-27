// The plan's conditions on the route card (planner: routing/night.py and the other context modules): the
// banner over the options (service_notes: Metro closed / closing, a line's early closing, events, weather,
// disruptions), the card's warnings (a last train at risk, ...) and each ride's last train.
import { fmtClock } from "../lib/i18n.js";
import { useT } from "../lib/useT.js";
import "./tripnotes.css";

const RAIL = { metro: 1, metro_ligero: 1, cercanias: 1 };
// "Line 9" for the Metro, "C4" / "ML1" otherwise.
export const lineName = (t, mode, line) => (mode === "metro" ? t("route.night.metroLine", { line }) : line);

// Over the options: what the server says about tonight / this trip (one line each).
export function ServiceNotes({ res }) {
  const notes = res.service_notes || [];
  if (!notes.length) return null;
  return (
    <div className="rt-svc">
      {notes.map((n, i) => <div key={i} className={`rt-svc-note ${n.kind}`}>{n.text}.</div>)}
    </div>
  );
}

// Under a ride: "Last Line 9 train from here: 01:28".
export function LegLastTrain({ l }) {
  const t = useT();
  const lt = l.last_train;
  if (!lt || !RAIL[l.mode]) return null;
  return (
    <span className={`rt-last ${lt.level}`}>
      {t(l.mode === "cercanias" ? "route.night.lastTrainHereAny" : "route.night.lastTrainHere", { line: lineName(t, l.mode, l.line), clock: fmtClock(lt.at) })}
    </span>
  );
}

// On the card: a last train at risk (or tight).
export function CardLastTrain({ it }) {
  const t = useT();
  const r = it.last_train_risk;
  if (!r) return null;
  const vars = { line: lineName(t, r.mode, r.line), from: r.from, clock: fmtClock(r.at), n: Math.max(0, Math.round(r.margin_min)) };
  return <div className={`rt-warn rt-last-card ${r.level}`}>{t(r.level === "risk" ? "route.night.risk" : "route.night.tight", vars)}</div>;
}

// On the card: the event crowd it meets (the worst one), and how it ranks.
export function CardEvents({ it }) {
  const t = useT();
  const evs = it.events || [];
  if (!evs.length) return null;
  const e = evs[0];
  const when = e.time_known
    ? t(e.phase === "in" ? "route.events.starts" : "route.events.ends", { clock: fmtClock(e.at) })
    : t(e.phase === "in" ? "route.events.morning" : "route.events.evening");
  const where = t(`route.events.role.${e.role}`, { station: e.station });
  return (
    <div className="rt-ctx warn">
      {t("route.events.crowds", { name: e.name, when, where })}
      {evs.length > 1 ? t("route.events.more", { n: evs.length - 1 }) : ""}
      <span className="meta"> · {t("route.events.ranked", { n: Math.round(evs.reduce((s, x) => s + x.penalty_min, 0)) })}</span>
    </div>
  );
}

// On the card, in rain / snow / heat: the minutes walked outside and what they cost in the ranking.
export function CardWeather({ it }) {
  const t = useT();
  const w = it.weather_walk;
  if (!w || !(w.minutes >= 1)) return null;
  return (
    <div className="rt-ctx">
      {t("route.weather.outside", { n: Math.round(w.minutes), where: t(`route.weather.kind.${w.kind}`) })}
      {w.penalty_min >= 1 && <span className="meta"> · {t("route.events.ranked", { n: Math.round(w.penalty_min) })}</span>}
    </div>
  );
}

// On the card: a line the live displays show stalled or badly slowed, on this option's way.
export function CardDisruption({ it }) {
  const t = useT();
  const d = it.disruption;
  if (!d) return null;
  return (
    <div className="rt-ctx warn">
      {t("route.disruption.card", { line: d.line, dest: d.destination, n: Math.round(d.worst_wait_min), at: d.stations[0], usual: Math.round(d.usual_min) })}
      <span className="meta"> · {t("route.events.ranked", { n: Math.round(d.penalty_min) })}</span>
    </div>
  );
}

// Rough crowding (routing/crowding.py): under each ride, and on the card for a busy one. Labelled rough.
export function LegCrowd({ l }) {
  const t = useT();
  if (!l.crowd) return null;
  return <span className={`rt-crowd ${l.crowd.level}`}>{t(`route.crowd.leg.${l.crowd.level}`)}</span>;
}

export function CardCrowd({ it }) {
  const t = useT();
  const c = it.crowd;
  if (!c) return null;
  return <div className="rt-ctx">{t(`route.crowd.card.${c.level}`, { line: lineName(t, c.mode, c.line) })}</div>;
}

// When nothing can be ridden (planner: routing/no_service.py, res.no_service): the last departure that still
// worked, the next one (a button plans it), and how far you can get tonight.
export function NoService({ ns, onPlan }) {
  const t = useT();
  if (!ns || (!ns.last && !ns.next && !ns.reach)) return null;
  const lines = (x) => x.lines.map((l) => lineName(t, l.mode, l.line)).join(" → ");
  return (
    <div className="rt-nosvc">
      <b>{t("route.noService.title")}</b>
      {ns.last && <p>{t("route.noService.last", { clock: fmtClock(ns.last.leave), lines: lines(ns.last), arrive: fmtClock(ns.last.arrive) })}</p>}
      {ns.next && <p>{t("route.noService.next", { clock: fmtClock(ns.next.leave), lines: lines(ns.next), arrive: fmtClock(ns.next.arrive) })}</p>}
      {ns.reach && <p>{t("route.noService.reach", { name: ns.reach.name, lines: ns.reach.rides.map((r) => lineName(t, r.mode, r.line)).join(" → "),
        arrive: fmtClock(ns.reach.arrive), km: Math.round(ns.reach.left_m / 1000) })}</p>}
      {ns.next && <button className="rt-go" onClick={() => onPlan(ns.next.leave)}>{t("route.noService.planNext", { clock: fmtClock(ns.next.leave) })}</button>}
    </div>
  );
}
