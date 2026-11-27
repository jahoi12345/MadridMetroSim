// Route tab › Your commute: how your saved trips came out day by day (/api/commute, analysis/commute.py).
// Saved places live only in this browser, so it sends their coordinates (Home → Work, Work → Home, recent
// trips) and the server answers from each trip's scorecard history. Per trip: a one-line headline, a
// small chart of each day's actual time against what we said (the 1-in-10..9-in-10 band and the usual
// time), late days in red, and "Track daily", which has the server plan the trip at your usual time
// every running day so it's scored even when you don't open the app.
import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { esc } from "../lib/format.js";
import { hideTip, showTip } from "../lib/tooltip.jsx";
import { toast } from "../lib/toast.jsx";
import { usePoll } from "../lib/usePoll.js";
import { withLang } from "../lib/api.js";
import { fmtClock, fmtDate, fmtList, t as tr } from "../lib/i18n.js";
import { useLang, useT } from "../lib/useT.js";
import { usePlaces } from "./places.js";
import { summaryText } from "./legLabels.js";
import "./commute.css";

const REFRESH_MS = 300_000;
const WEEK = [1, 2, 3, 4, 5, 6, 7]; // ISO weekdays, Monday first
// A weekday's name in the UI's language: 2026-01-05 was a Monday.
const weekday = (d, style) => fmtDate(new Date(Date.UTC(2026, 0, 4 + d, 12)), { weekday: style, timeZone: "UTC" });

async function send(url, method, body) {
  const r = await fetch(withLang(url), { method, headers: body ? { "Content-Type": "application/json" } : undefined, body: body ? JSON.stringify(body) : undefined });
  if (!r.ok) {
    let msg = `${r.status}`;
    try { msg = (await r.json()).detail || msg; } catch { /* not JSON */ }
    throw new Error(msg);
  }
  return r.json();
}

const same = (a, b) => a && b && Math.abs(a.lat - b.lat) < 1e-5 && Math.abs(a.lon - b.lon) < 1e-5;
const pt = (p) => ({ lat: p.lat, lon: p.lon, name: p.name });

// The trips this browser knows: Home ⇄ Work first, then the recent trips (named Home / Work where they match).
// Labels in the UI's language (the server uses them in its headlines).
function browserTrips(saved, recent) {
  const out = [];
  const { home, work } = saved;
  const homeName = tr("route.quick.home"), workName = tr("route.quick.work");
  const trip = (a, b) => tr("route.commute.trip", { from: a, to: b });
  if (home && work) {
    out.push({ from: pt(home), to: pt(work), label: trip(homeName, workName), pair: true, usual: "08:15" });
    out.push({ from: pt(work), to: pt(home), label: trip(workName, homeName), pair: true, usual: "18:00" });
  }
  const nameOf = (p) => (same(p, home) ? homeName : same(p, work) ? workName : p.name);
  for (const r of recent) {
    if (out.some((t) => same(t.from, r.from) && same(t.to, r.to))) continue;
    out.push({ from: pt(r.from), to: pt(r.to), label: trip(nameOf(r.from), nameOf(r.to)),
      usual: same(r.from, home) ? "08:15" : same(r.from, work) ? "18:00" : null });
  }
  return out;
}

const dayDate = (iso) => new Date(`${iso}T12:00:00Z`);
const shortDay = (iso) => fmtDate(dayDate(iso), { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });
const clockOf = (ts) => fmtClock(ts); // Madrid time

function daysText(days) {
  const k = days.join("");
  if (k === "12345") return tr("route.commute.weekdays");
  if (k === "67") return tr("route.commute.weekends");
  if (k === "1234567") return tr("route.commute.everyDay");
  return fmtList(days.map((d) => weekday(d, "short")), "unit");
}

function useWidth(fallback = 300) {
  const ref = useRef(null);
  const [w, setW] = useState(fallback);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setW(Math.max(220, Math.round(e.contentRect.width))));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, w];
}

function tipFor(d) {
  const p = d.predicted || {};
  const lines = [`<b>${esc(shortDay(d.date))} · ${clockOf(d.depart)}</b>${d.kind === "tracked" ? "" : esc(tr("route.commute.youPlanned"))}`];
  if (d.summary) lines.push(esc(summaryText(d.summary)));
  if (p.p50 != null) lines.push(esc(tr("route.commute.said", { p50: Math.round(p.p50), p90: Math.round(p.p90) })));
  if (d.status === "pending") lines.push(esc(tr("route.commute.pending")));
  else if (d.status !== "scored") lines.push(esc(tr("route.commute.unchecked")));
  else if (d.partly_observed) lines.push(esc(tr("route.commute.partly", { n: Math.round(d.actual_minutes) })));
  else lines.push(esc(tr("route.commute.took", { n: Math.round(d.actual_minutes) })) + (d.late ? tr("route.commute.late", { n: Math.max(1, Math.round(d.past_promise_min)) }) : ""));
  if (d.hindsight && d.hindsight.rank !== 0) lines.push(esc(tr("route.commute.quicker", { summary: summaryText(d.hindsight.summary), n: Math.round(d.hindsight.saved_min) })));
  return lines.join("<br>");
}

// One column per day of the window: the p10–p90 band, a tick at the usual (p50) time, and a dot at what it
// took (red when late against the promise; hollow when it couldn't be counted). Real pixel size.
function DayChart({ history, since, today }) {
  const t = useT();
  const [ref, W] = useWidth();
  const days = useMemo(() => {
    // From the first day with a plan (at least a week back) to today: leading empty days say nothing.
    const week = new Date(dayDate(today).getTime() - 6 * 86400_000).toISOString().slice(0, 10);
    const first = history.length ? history[0].date : today;
    const start = [since, first < week ? first : week].sort().pop();
    const out = [];
    for (let t = dayDate(start); t <= dayDate(today); t = new Date(t.getTime() + 86400_000)) out.push(t.toISOString().slice(0, 10));
    return out;
  }, [since, today, history]);
  const byDay = Object.fromEntries(history.map((d) => [d.date, d]));
  const vals = history.flatMap((d) => [d.predicted?.p10, d.predicted?.p90, d.actual_minutes]).filter((v) => v != null);
  if (!vals.length) return null;
  let lo = Math.floor(Math.min(...vals) - 2), hi = Math.ceil(Math.max(...vals) + 2);
  if (hi - lo < 10) { const mid = (hi + lo) / 2; lo = Math.floor(mid - 5); hi = Math.ceil(mid + 5); }
  const m = { l: 30, r: 6, t: 6, b: 20 }, H = 128;
  const slot = (W - m.l - m.r) / days.length;
  const x = (i) => m.l + slot * (i + 0.5);
  const y = (v) => m.t + (1 - (v - lo) / (hi - lo)) * (H - m.t - m.b);
  const step = Math.max(1, Math.ceil(5 / Math.max(1, slot / 7))); // a weekday label every `step` days, ~35 px apart
  const yTicks = [];
  const yStep = hi - lo > 40 ? 10 : 5;
  for (let v = Math.ceil(lo / yStep) * yStep; v <= hi; v += yStep) yTicks.push(v);
  const bw = Math.max(3, Math.min(12, slot * 0.55));
  return (
    <div className="cm-chart" ref={ref}>
      <svg className="chart" width={W} height={H} role="img"
        aria-label={history.filter((d) => d.actual_minutes != null).map((d) => t("route.commute.dayAria", {
          day: shortDay(d.date), a: Math.round(d.actual_minutes), b: Math.round(d.predicted.p50), late: d.late ? t("route.commute.dayAriaLate") : "" })).join("; ")
          || t("route.commute.noDays")}>
        {yTicks.map((v) => (
          <g key={v}>
            <line className="gridline" x1={m.l} x2={W - m.r} y1={y(v)} y2={y(v)} />
            <text x={m.l - 5} y={y(v)} dy="0.35em" textAnchor="end">{v}</text>
          </g>
        ))}
        <line className="axis" x1={m.l} x2={W - m.r} y1={H - m.b} y2={H - m.b} />
        {days.map((iso, i) => {
          const wd = dayDate(iso).getUTCDay();
          const label = (days.length - 1 - i) % step === 0;
          const d = byDay[iso];
          return label ? (
            <text key={`l${iso}`} className={d?.late && !d.partly_observed ? "cm-late-label" : undefined} x={x(i)} y={H - 6} textAnchor="middle">
              {days.length <= 10 ? fmtDate(dayDate(iso), { weekday: "short", timeZone: "UTC" }) : `${dayDate(iso).getUTCDate()}`}
            </text>
          ) : wd === 1 ? <line key={`w${iso}`} className="gridline" x1={x(i) - slot / 2} x2={x(i) - slot / 2} y1={H - m.b} y2={H - m.b + 4} /> : null;
        })}
        {days.map((iso, i) => {
          const d = byDay[iso];
          if (!d || !d.predicted) return null;
          const p = d.predicted, counted = d.status === "scored" && !d.partly_observed && d.actual_minutes != null;
          return (
            <g key={iso} className="cm-day" onMouseMove={(e) => showTip(tipFor(d), e)} onMouseLeave={hideTip}>
              <rect className="cm-hit" x={x(i) - slot / 2} width={slot} y={m.t} height={H - m.t - m.b} />
              <rect className={`cm-band${d.status === "pending" ? " pending" : ""}`} x={x(i) - bw / 2} width={bw} y={y(p.p90)} height={Math.max(1, y(p.p10) - y(p.p90))} rx={Math.min(3, bw / 2)} />
              <line className="cm-p50" x1={x(i) - bw / 2 - 1} x2={x(i) + bw / 2 + 1} y1={y(p.p50)} y2={y(p.p50)} />
              {d.actual_minutes != null && (
                <circle className={`cm-dot${counted ? (d.late ? " late" : " ok") : " na"}`} cx={x(i)} cy={y(d.actual_minutes)} r={Math.max(3, Math.min(4.5, bw / 2))} />
              )}
            </g>
          );
        })}
      </svg>
      <div className="chart-legend cm-legend">
        <span><i className="cm-key band" />{t("route.commute.legendSaid")}</span>
        <span><i className="cm-key dot" />{t("route.commute.legendTook")}</span>
        <span><i className="cm-key dot late" />{t("route.commute.legendLate")}</span>
      </div>
    </div>
  );
}

// usual: from the browser's trip (Home → … at 08:15, Work → … at 18:00).
function defaultTime(t, usual) {
  if (t.tracked) return t.tracked.at_time;
  if (usual) return usual;
  const last = t.history[t.history.length - 1]; // else when you last went, to the 5 minutes
  if (!last) return "08:15";
  const [h, m] = clockOf(last.depart).split(":").map(Number), mins = Math.round((h * 60 + m) / 5) * 5;
  return `${String(Math.floor(mins / 60) % 24).padStart(2, "0")}:${String(mins % 60).padStart(2, "0")}`;
}

function TrackForm({ t, usual, onDone, onCancel }) {
  const tt = useT();
  const [mode, setMode] = useState(t.tracked?.mode || "depart");
  const [at, setAt] = useState(defaultTime(t, usual));
  const [days, setDays] = useState(t.tracked?.days || [1, 2, 3, 4, 5]);
  const [busy, setBusy] = useState(false);
  const flip = (d) => setDays((ds) => (ds.includes(d) ? ds.filter((x) => x !== d) : [...ds, d].sort()));
  const save = async (e) => {
    e.preventDefault();
    if (!days.length) { toast(tr("route.commute.pickDay"), { tone: "info" }); return; }
    setBusy(true);
    try {
      await send("/api/commute/track", "POST", { from: t.from, to: t.to, label: t.label, time: at, days, mode });
      toast(tr("route.commute.tracking", { label: t.label, days: daysText(days), at }), { tone: "good" });
      onDone();
    } catch (err) {
      toast(tr("route.commute.trackFail", { err: err.message }), { tone: "bad" });
    } finally {
      setBusy(false);
    }
  };
  return (
    <form className="cm-form" onSubmit={save}>
      <div className="cm-form-row">
        <select aria-label={tt("route.commute.usualIs")} value={mode} onChange={(e) => setMode(e.target.value)}>
          <option value="depart">{tt("route.commute.leaveAt")}</option>
          <option value="arrive">{tt("route.commute.arriveBy")}</option>
        </select>
        <input type="time" aria-label={tt("route.commute.usualTime")} value={at} required onChange={(e) => setAt(e.target.value)} />
      </div>
      <div className="cm-week" role="group" aria-label={tt("route.commute.days")}>
        {WEEK.map((d) => {
          const long = weekday(d, "long");
          return <button type="button" key={d} aria-pressed={days.includes(d)} aria-label={long} title={long} onClick={() => flip(d)}>{weekday(d, "narrow")}</button>;
        })}
      </div>
      <p className="meta">{tt("route.commute.formNote")}</p>
      <div className="cm-form-row">
        <button type="submit" className="cm-btn primary" disabled={busy}>{t.tracked ? tt("route.commute.save") : tt("route.commute.track")}</button>
        <button type="button" className="cm-btn" onClick={onCancel}>{tt("route.commute.cancel")}</button>
      </div>
    </form>
  );
}

function TripCard({ t, usual, data, reload, canTrack }) {
  const tt = useT();
  const [editing, setEditing] = useState(false);
  const s = t.summary;
  const untrack = async () => {
    try {
      await send(`/api/commute/track?trip_key=${encodeURIComponent(t.key)}`, "DELETE");
      toast(tr("route.commute.stopped", { label: t.label }), { tone: "info" });
      reload();
    } catch (err) {
      toast(tr("route.commute.stopFail", { err: err.message }), { tone: "bad" });
    }
  };
  const tracked = t.tracked;
  return (
    <article className="cm-trip">
      <header className="cm-head">
        <b>{t.label}</b>
        {tracked ? (
          <span className="cm-tracked">
            <button className="cm-link" onClick={() => setEditing((e) => !e)} title={tt("route.commute.changeTime")}>
              {tt(tracked.mode === "arrive" ? "route.commute.trackedArrive" : "route.commute.trackedLeave", { at: tracked.at_time, days: daysText(tracked.days) })}
            </button>
            <button className="cm-link quiet" onClick={untrack}>{tt("route.commute.stop")}</button>
          </span>
        ) : (
          <button className="cm-link" onClick={() => setEditing((e) => !e)} disabled={!canTrack}
            title={canTrack ? tt("route.commute.trackTitle") : tt("route.commute.maxTracked", { n: data.max_tracked })}>{tt("route.commute.track")}</button>
        )}
      </header>
      {editing && <TrackForm t={t} usual={usual} onCancel={() => setEditing(false)} onDone={() => { setEditing(false); reload(); }} />}
      <p className={t.headline ? "cm-headline" : "meta cm-empty"}>{t.headline || t.message}</p>
      {t.history.some((d) => d.predicted) && <DayChart history={t.history} since={data.since_date} today={data.today} />}
      {s && (
        <ul className="cm-facts">
          {s.worst[0] && (
            <li>{tt("route.commute.worst", { day: shortDay(s.worst[0].date), a: Math.round(s.worst[0].actual_minutes), b: Math.round(s.worst[0].vs_p50_min), c: Math.round(s.worst[0].p50) })}</li>
          )}
          {s.hindsight && <li>{s.hindsight.sentence}</li>}
          {t.counts.partly_observed > 0 && <li className="meta">{tt("route.commute.partlyDays", { n: t.counts.partly_observed })}</li>}
        </ul>
      )}
      {t.note && <p className="meta cm-note">{t.note}</p>}
    </article>
  );
}

export default function CommuteReport() {
  const t = useT();
  const lang = useLang();
  const { saved, recent } = usePlaces();
  const trips = useMemo(() => browserTrips(saved, recent), [saved, recent, lang]); // eslint-disable-line react-hooks/exhaustive-deps
  const tripsKey = JSON.stringify(trips.map((t) => [t.from.lat, t.from.lon, t.to.lat, t.to.lon, t.label]));
  const [days, setDays] = useState(14);
  const [res, setRes] = useState(null);
  const [error, setError] = useState(null);
  const load = async () => {
    try {
      const d = await send("/api/commute", "POST", { trips: trips.map(({ from, to, label }) => ({ from, to, label })), days });
      setRes({ d, days, tripsKey });
      setError(null);
    } catch (err) {
      setError(String(err.message || err));
    }
  };
  usePoll(load, REFRESH_MS, true, [tripsKey, days, lang]); // the server writes the headlines in the UI's language

  const data = res?.d;
  // Home ⇄ Work and tracked trips always; a recent trip once it has some history.
  const shown = (data?.trips || []).filter((t, i) => t.tracked || trips[i]?.pair || t.counts.plans > 0 || !t.sent);
  if (!data && !error) return null;
  if (data && !shown.length) return null; // nothing saved or planned yet: Saved places above says how to start
  const canTrack = (data?.n_tracked ?? 0) < (data?.max_tracked ?? 10);
  return (
    <section className="cm" aria-label={t("route.commute.title")}>
      <h2>{t("route.commute.title")}
        <select className="cm-days" aria-label={t("route.commute.window")} value={days} onChange={(e) => setDays(+e.target.value)}>
          <option value="14">{t("common.days", { n: 14 })}</option>
          <option value="30">{t("common.days", { n: 30 })}</option>
        </select>
      </h2>
      {error && <div className="err">{error}</div>}
      {data && shown.map((x) => <TripCard key={x.key} t={x} usual={trips.find((b) => same(b.from, x.from) && same(b.to, x.to))?.usual} data={data} reload={load} canTrack={canTrack || !!x.tracked} />)}
      {data && <p className="meta cm-foot">{data.notes[0]}</p>}
    </section>
  );
}
