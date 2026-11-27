// Text for a ride's backup plan, tight change and carriage advice on the route card (planner:
// routing/backup.py, routing/carriage_advice.py). Free of React so tests can run it under plain node
// (tests/test_backup.py). In the UI's language (lib/i18n.js; English by default).
import { fmtClock, fmtPct, t } from "../lib/i18n.js";

const clock = (ts) => fmtClock(ts);
const pct = (p) => fmtPct(p);
const minText = (m) => t("route.backup.minText", { n: Math.max(1, Math.round(m)) });
const vehicle = (mode) => t(`common.vehicle.${mode in { emt: 1, metro: 1, metro_ligero: 1, cercanias: 1 } ? mode : "other"}`);

// "If you miss the 08:52 at Atocha (20% of trips), the next is 08:57 (C2) and you'd arrive about 5 min later."
export function missText(l, b) {
  const later = b.extra_min != null ? t("route.backup.later", { m: minText(b.extra_min) }) : "";
  if (b.next && b.next.every_min) {
    return t("route.backup.every", { v: vehicle(l.mode), n: b.next.every_min, clock: clock(b.miss_at), pct: pct(b.p_miss), later });
  }
  const next = b.next
    ? t("route.backup.next", { clock: clock(b.next.depart) }) + (b.next.line && b.next.line !== l.line ? t("route.backup.nextLine", { line: b.next.line }) : "")
    : "";
  return t("route.backup.miss", { clock: clock(b.planned), from: l.from, pct: pct(b.p_miss), next, later });
}

// "Instead: Metro 1 → Metro 10, arriving ~09:24, 6 min sooner than waiting."
export function alternativeText(a) {
  return t("route.backup.alternative", { summary: a.summary, clock: clock(a.arrive_p50), m: minText(a.saves_min) });
}

// "Hurry at Atocha: 55% → 80% if you walk fast"
export function hurryText(h) {
  return t("route.backup.hurry", { at: h.at, a: pct(h.p_catch), b: pct(h.p_fast) });
}

// The card's one-line headline: a change worth hurrying for, else a likely miss.
export function cardBackupText(it) {
  for (const l of it.legs || []) if (l.backup && l.backup.hurry) return t("route.backup.tight", { at: l.backup.hurry.at });
  // A long-headway bus without live times is only "a long wait sometimes": that stays on its leg.
  const risky = (it.legs || []).filter((l) => l.backup && l.backup.p_miss >= 0.25 && (l.kind === "timetable" || l.live))
    .sort((a, b) => b.backup.p_miss - a.backup.p_miss)[0];
  if (!risky) return null;
  const b = risky.backup;
  const vars = { pct: pct(b.p_miss), line: risky.line, from: risky.from };
  return b.next && b.next.every_min ? t("route.backup.longWait", vars) : t("route.backup.missing", vars);
}

// "Board near the front (car 1 of 6) · saves ~45 s at Moncloa"; an estimate (a station without a walking
// graph: no car, no saving): "Probably near the front (estimated) · at Tirso de Molina".
export function carriageText(c) {
  const zone = ["front", "middle", "rear"].includes(c.zone) ? t(`route.carriage.zone.${c.zone}`) : c.zone;
  if (c.estimated) return t("route.carriage.estimate.text", { zone, station: c.station });
  const car = c.car && c.cars ? t("route.carriage.car", { car: c.car, cars: c.cars }) : "";
  return t("route.carriage.text", { zone, car, s: c.saving_s, station: c.station });
}

export function carriageDetail(c) {
  const what = c.target === "exit" ? t("route.carriage.exit", { name: c.target_name }) : t("route.carriage.change", { name: c.target_name });
  const weak = c.weak ? t("route.carriage.weak", { reason: c.weak_reason }) : "";
  if (c.estimated) {
    const key = c.checked && c.checked.status === "confirmed" ? "checked" : "detail";
    return t(`route.carriage.estimate.${key}`, { what, front: t("route.carriage.front"), weak });
  }
  return t("route.carriage.detail", { what, front: t("route.carriage.front"), weak });
}
