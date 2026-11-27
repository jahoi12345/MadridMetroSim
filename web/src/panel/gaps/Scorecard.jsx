// Reliability › Scorecard: can you trust our times for your trips? Only the trips you add count (one-off plans from
// the Route tab are left out). /api/scorecard/trips (analysis/backfill.py trips_view) gives everything:
//   - one overall line: on how many of your trips' checked days our promise came true, coloured like a trip;
//   - each trip: its colour (green from 8 in 10 days kept, amber 6-7, red below, grey until 5 days), one sentence,
//     its days, the routes the planner offered with their own records, and your routes (ticked "I'd take this one"
//     or built with "Edit as my own route" in the Route tab) compared with our pick;
//   - Details, collapsed: the technical numbers over the same days, in plain words.
// A trip added here is replayed at once on the logged past days at its time, then planned and checked every day.
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { getJSON } from "../../lib/api.js";
import { clock } from "../../lib/format.js";
import { usePoll } from "../../lib/usePoll.js";
import { hideTip, showTip } from "../../lib/tooltip.jsx";
import { toast } from "../../lib/toast.jsx";
import { Chip } from "../../lib/chip.jsx";
import { useStore } from "../../store.js";
import { usePlaces } from "../../route/places.js";
import { openTripInRoute, useRoute } from "../../route/routeStore.js";
import { summaryText } from "../../route/legLabels.js";
import { addToScorecard, loadScorecardTrips, removeFromScorecard, unpinRoute, useScorecardTrips } from "./scorecardApi.js";
import { fmtDate, fmtList, fmtNum, fmtPct, has, t } from "../../lib/i18n.js";
import { useLang, useT } from "../../lib/useT.js";
import "../../route/commute.css";

const TRIPS_REFRESH_MS = 60_000;
const BUSY_REFRESH_MS = 4_000; // while a trip is being replayed
const PLACES_DELAY_MS = 300;
const WEEK = [1, 2, 3, 4, 5, 6, 7];
const SAME_MIN = 0.5; // "takes about what we say" within this
const fix1 = (v) => fmtNum(v, { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const mins1 = (v) => fmtNum(Math.abs(v), { maximumFractionDigits: Math.abs(v) < 10 ? 1 : 0 });
// A weekday's name in the UI's language: 2026-01-05 was a Monday.
const weekday = (d, style) => fmtDate(new Date(Date.UTC(2026, 0, 4 + d, 12)), { weekday: style, timeZone: "UTC" });
const shortDay = (iso) => fmtDate(new Date(`${iso}T12:00:00Z`), { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });
// The grade colours as the stylesheet's tones.
const TONE = { green: "good", amber: "warn", red: "bad", grey: "na" };

function daysText(days) {
  const k = days.join("");
  if (k === "12345") return t("rel.sc.trip.weekdays");
  if (k === "67") return t("rel.sc.trip.weekends");
  if (k === "1234567") return t("rel.sc.trip.everyDay");
  return fmtList(days.map((d) => weekday(d, "short")), "unit");
}

// Why a day couldn't be checked, in plain words (the server's reason codes).
function reasonText(r) {
  if (r && has(`rel.sc.reason.${r}`)) return t(`rel.sc.reason.${r}`);
  if (/^error/.test(r || "")) return t("rel.sc.reason.error");
  return t("rel.sc.reason.unknown");
}
// {reason: n} → "no train was recorded (2), Renfe didn't report that train (1)", leaving out `skip` (e.g. pending).
function reasonsText(counts, skip = ["pending"]) {
  const parts = Object.entries(counts || {}).filter(([r, n]) => n > 0 && !skip.includes(r));
  const n = parts.reduce((a, [, k]) => a + k, 0);
  // the same text for several codes (all the errors) is said once
  const by = new Map();
  for (const [r, k] of parts) by.set(reasonText(r), (by.get(reasonText(r)) || 0) + k);
  return { n, text: fmtList([...by].map(([txt, k]) => (by.size > 1 || k > 1 ? `${txt} (${k})` : txt))) };
}

const mixText = (m) => m.split("+").map((x) => (has(`rel.sc.mix.${x}`) ? t(`rel.sc.mix.${x}`) : x)).join(" + ");

function dayClock(ts) {
  const d = new Date(ts * 1000), today = new Date();
  const day = d.toDateString() === today.toDateString() ? t("rel.sc.today")
    : d.toDateString() === new Date(today.getTime() + 86400_000).toDateString() ? fmtDate(d, { weekday: "long" })
    : fmtDate(d, { timeZone: undefined, weekday: "short", day: "numeric", month: "short" });
  return `${day} ${clock(ts)}`;
}

function useWidth(fallback = 320) {
  const ref = useRef(null);
  const [w, setW] = useState(fallback);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setW(Math.max(200, Math.round(e.contentRect.width))));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, w];
}

// ---------- adding a trip ----------

const same = (a, b) => a && b && Math.abs(a.lat - b.lat) < 1e-5 && Math.abs(a.lon - b.lon) < 1e-5;
const pt = (p) => (p ? { lat: p.lat, lon: p.lon, name: p.name } : null);

// Whole trips to start from: the route being planned, Home ⇄ Work, the recent trips. Home → Work's usual time
// is 08:15 and Work → Home's 18:00 (as Your commute), when the server doesn't know a better one.
function useQuickTrips() {
  const { saved, recent } = usePlaces();
  const routeFrom = useRoute((s) => s.from), routeTo = useRoute((s) => s.to);
  const lang = useLang();
  return useMemo(() => {
    const out = [];
    const { home, work } = saved;
    const nameOf = (p) => (same(p, home) ? t("rel.sc.add.home") : same(p, work) ? t("rel.sc.add.work") : p.name || "?");
    const add = (from, to, extra = {}) => {
      if (!from || !to || same(from, to) || out.some((q) => same(q.from, from) && same(q.to, to))) return;
      out.push({ from: pt(from), to: pt(to), label: t("rel.sc.add.trip", { from: nameOf(from), to: nameOf(to) }),
        usual: same(from, home) && same(to, work) ? "08:15" : same(from, work) && same(to, home) ? "18:00" : null, ...extra });
    };
    add(routeFrom, routeTo, { current: true });
    if (home && work) { add(home, work); add(work, home); }
    for (const r of recent) add(r.from, r.to);
    return out.slice(0, 6);
  }, [saved, recent, routeFrom, routeTo, lang]); // eslint-disable-line react-hooks/exhaustive-deps
}

// A start or destination: type a station or an address (/api/places), or take a saved place.
function PlaceField({ label, value, onChange, saved }) {
  const tr = useT();
  const [q, setQ] = useState("");
  const [res, setRes] = useState(null); // {loading} | {results} | {error}
  useEffect(() => {
    if (q.trim().length < 2) { setRes(null); return; }
    setRes({ loading: true });
    const timer = setTimeout(() => {
      getJSON(`/api/places?q=${encodeURIComponent(q.trim())}`)
        .then((d) => setRes({ results: d.results.slice(0, 6) }))
        .catch((err) => setRes({ error: String(err.message || err) }));
    }, PLACES_DELAY_MS);
    return () => clearTimeout(timer);
  }, [q]);
  if (value) {
    return (
      <div className="sc-place chosen">
        <span className="sc-place-label">{label}</span>
        <b>{value.name || `${fmtNum(value.lat, { maximumFractionDigits: 4 })}, ${fmtNum(value.lon, { maximumFractionDigits: 4 })}`}</b>
        <button type="button" className="cm-link quiet" onClick={() => onChange(null)}>{tr("rel.sc.add.change")}</button>
      </div>
    );
  }
  return (
    <div className="sc-place">
      <label className="sc-place-label" htmlFor={`sc-place-${label}`}>{label}</label>
      <input id={`sc-place-${label}`} type="search" value={q} placeholder={tr("rel.sc.add.search")} autoComplete="off"
        onChange={(e) => setQ(e.target.value)} />
      {saved.length > 0 && !q && (
        <span className="sc-saved">{saved.map((s) => (
          <button type="button" key={s.key} className="cm-link" onClick={() => onChange(s.point)}>{s.label}</button>
        ))}</span>
      )}
      {res && (
        <div className="rt-suggest sc-suggest">
          {res.loading && <div className="meta">{tr("rel.sc.add.searching")}</div>}
          {res.error && <div className="err">{res.error}</div>}
          {res.results && (res.results.length
            ? res.results.map((r, i) => (
              <button type="button" key={i} onClick={() => { onChange({ lat: r.lat, lon: r.lon, name: r.name }); setQ(""); }}>
                <b>{r.name}</b> <span className="meta">{r.kind === "station" ? tr("rel.sc.add.station") : r.detail || ""}</span>
              </button>))
            : <div className="meta">{tr("rel.sc.add.none")}</div>)}
        </div>
      )}
    </div>
  );
}

function AddTripForm({ onDone, onCancel, h }) {
  const tr = useT();
  const quick = useQuickTrips();
  const { saved } = usePlaces();
  const [from, setFrom] = useState(null);
  const [to, setTo] = useState(null);
  const [label, setLabel] = useState(null);
  const [usualFallback, setUsualFallback] = useState(null);
  const [mode, setMode] = useState("depart");
  const [usual, setUsual] = useState(false);
  const [at, setAt] = useState("08:30");
  const [days, setDays] = useState([1, 2, 3, 4, 5]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const savedPlaces = [["home", saved.home], ["work", saved.work]].filter(([, p]) => p)
    .map(([k, p]) => ({ key: k, label: tr(`rel.sc.add.${k}`), point: pt(p) }));
  const flip = (d) => setDays((ds) => (ds.includes(d) ? ds.filter((x) => x !== d) : [...ds, d].sort()));
  const pick = (q) => {
    setFrom(q.from); setTo(q.to); setLabel(q.label); setUsualFallback(q.usual);
    if (q.usual) { setUsual(true); setAt(q.usual); }
    setError(null);
  };
  const submit = async (e) => {
    e.preventDefault();
    if (!from || !to) { setError(tr("rel.sc.add.pickBoth")); return; }
    if (!days.length) { setError(tr("rel.sc.add.pickDay")); return; }
    setBusy(true);
    setError(null);
    try {
      const out = await addToScorecard({ from, to, time: usual ? "usual" : at, days, mode, usualFallback,
        label: label || (from.name && to.name ? t("rel.sc.add.trip", { from: from.name, to: to.name }) : undefined) });
      toast(t("rel.sc.add.added", { at: out.tracked.at_time }), { tone: "good" });
      onDone?.(out);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <form className="cm-form sc-add" onSubmit={submit} aria-label={tr("rel.sc.add.title")}>
      {quick.length > 0 && (
        <div className="sc-quick" role="group" aria-label={tr("rel.sc.add.quick")}>
          {quick.map((q, i) => (
            <button type="button" key={i} className="sc-chip" aria-pressed={same(q.from, from) && same(q.to, to)} onClick={() => pick(q)}>
              {q.current ? <span className="meta">{tr("rel.sc.add.currentRoute")} </span> : null}{q.label}
            </button>
          ))}
        </div>
      )}
      <PlaceField label={tr("rel.sc.add.from")} value={from} saved={savedPlaces} onChange={(p) => { setFrom(p); setLabel(null); setUsualFallback(null); }} />
      <PlaceField label={tr("rel.sc.add.to")} value={to} saved={savedPlaces} onChange={(p) => { setTo(p); setLabel(null); setUsualFallback(null); }} />
      <div className="cm-form-row">
        <select aria-label={tr("rel.sc.add.timeIs")} value={mode} onChange={(e) => setMode(e.target.value)}>
          <option value="depart">{tr("rel.sc.add.leaveAt")}</option>
          <option value="arrive">{tr("rel.sc.add.arriveBy")}</option>
        </select>
        <input type="time" aria-label={tr("rel.sc.add.time")} value={at} required={!usual} disabled={usual} onChange={(e) => setAt(e.target.value)} />
        <label className="sc-usual" title={tr("rel.sc.add.usualHelp")}>
          <input type="checkbox" checked={usual} onChange={(e) => setUsual(e.target.checked)} /> {tr("rel.sc.add.usual")}
        </label>
      </div>
      <div className="cm-week" role="group" aria-label={tr("rel.sc.add.days")}>
        {WEEK.map((d) => {
          const long = weekday(d, "long");
          return <button type="button" key={d} aria-pressed={days.includes(d)} aria-label={long} title={long} onClick={() => flip(d)}>{weekday(d, "narrow")}</button>;
        })}
      </div>
      <p className="meta">{tr("rel.sc.add.note", { h })}</p>
      {error && <div className="err">{error}</div>}
      <div className="cm-form-row">
        <button type="submit" className="cm-btn primary" disabled={busy}>{busy ? tr("rel.sc.add.adding") : tr("rel.sc.add.submit")}</button>
        {onCancel && <button type="button" className="cm-btn" onClick={onCancel}>{tr("rel.sc.add.cancel")}</button>}
      </div>
    </form>
  );
}

// ---------- the overall line ----------

function Grade({ data }) {
  const tr = useT();
  const o = data.overall;
  const busy = data.trips.some((x) => x.backfill && ["queued", "running"].includes(x.backfill.state));
  if (!o.n) {
    return (
      <section className="sc-grade na" aria-live="polite">
        <p className="sc-grade-lead">{tr(data.trips.length && busy ? "rel.sc.grade.waiting" : "rel.sc.grade.none")}</p>
        {!data.trips.length && <p className="meta">{tr("rel.sc.grade.noneHow")}</p>}
      </section>
    );
  }
  return (
    <section className={`sc-grade ${TONE[o.grade]}`} aria-live="polite">
      <p className="sc-grade-lead"><span className="sc-dot" aria-hidden="true" />
        <span>{tr("rel.sc.grade.lead", { pct: <b>{fmtPct(o.rate)}</b> })}</span></p>
      <p className="meta">{tr("rel.sc.grade.from", { n: o.n })}{tr("rel.sc.grade.onTrips", { n: o.trips_checked })}
        {o.grade === "grey" ? ` ${tr("rel.sc.grade.few", { n: o.n })}` : ""}</p>
    </section>
  );
}

// ---------- a trip ----------

// A route's rides as line badges (Metro in the network's colours, others in the colours the planner gave).
function RouteChips({ chips, summary }) {
  const lines = useStore((s) => s.lines);
  if (!chips?.length) return <span className="sc-route-name">{summaryText(summary) || "–"}</span>;
  return (
    <span className="sc-chips" aria-label={summaryText(summary) || undefined}>
      {chips.map((c, i) => (
        <span key={i} className="sc-chip-wrap">{i > 0 && <span className="sc-sep" aria-hidden="true">›</span>}
          {c.mode === "metro" && lines[c.line] ? <Chip line={c.line} />
            : <Chip line={c.line} color={c.color && c.color.toUpperCase() !== "#FFFFFF" ? c.color : "#6b7280"}
              textColor={c.color && c.color.toUpperCase() !== "#FFFFFF" ? c.text_color : "#ffffff"} title={summaryText(summary)} />}
        </span>
      ))}
    </span>
  );
}

function recordText(r) {
  return r.n ? t("rel.sc.routes.record", { kept: r.kept, n: r.n, mins: Math.round(r.mean_minutes) }) : t("rel.sc.routes.recordNone");
}

// "Moncloa → Goya, 08:30 weekdays: on time 3 of 4 days; it usually takes 3 min longer than we say."
function tripSentence(trip, label) {
  const when = t(trip.mode === "arrive" ? "rel.sc.trip.whenArrive" : "rel.sc.trip.whenLeave", { at: trip.at_time, days: daysText(trip.days) });
  const r = trip.record;
  if (!r.n) return t("rel.sc.trip.lineNone", { label, when });
  const d = r.longer_than_said;
  const tail = Math.abs(d) < SAME_MIN ? t("rel.sc.trip.asSaid")
    : t(d > 0 ? "rel.sc.trip.longer" : "rel.sc.trip.shorter", { n: mins1(Math.round(d * 2) / 2) });
  return `${t("rel.sc.trip.line", { label, when, kept: r.kept, n: r.n })}${tail}`;
}

function GradePill({ record }) {
  const tr = useT();
  const text = record.grade === "grey" ? tr("rel.sc.trip.onlyDays", { n: record.n })
    : `${tr(`rel.sc.grade.word.${record.grade}`)} · ${tr("rel.sc.trip.gradeDays", { kept: record.kept, n: record.n })}`;
  return <span className={`sc-pill ${TONE[record.grade]}`}>{text}</span>;
}

function DayStrip({ days }) {
  const tr = useT();
  const shown = days.slice(0, 20).reverse(); // oldest first, like a calendar
  if (!shown.length) return null;
  return (
    <ul className="sc-strip" aria-label={tr("rel.sc.trip.daysAria")}>
      {shown.map((d) => {
        const c = d.pick;
        const tip = c ? t("rel.sc.trip.dayTip", { day: shortDay(d.date), took: Math.round(c.minutes), p90: Math.round(c.p90),
          source: t(d.source === "history" ? "rel.sc.trip.historyTag" : "rel.sc.trip.servedTag") })
          : t("rel.sc.trip.dayTipNone", { day: shortDay(d.date) });
        return (
          <li key={d.plan_id} className={c ? (c.kept ? "good" : "bad") : "na"} aria-label={tip}
            onMouseMove={(e) => showTip(tip, e)} onMouseLeave={hideTip} />
        );
      })}
    </ul>
  );
}

function skippedText(skipped) {
  const parts = Object.entries(skipped || {}).filter(([, n]) => n > 0)
    .map(([r, n]) => (has(`rel.sc.trip.skipped.${r}`) ? t(`rel.sc.trip.skipped.${r}`, { n }) : null)).filter(Boolean);
  return parts.length ? fmtList(parts) : null;
}

// Your route against our pick, in two or three plain sentences.
function Versus({ pin, replaying }) {
  const tr = useT();
  const v = pin.vs_pick;
  const off = reasonsText(pin.not_checked);
  let body;
  if (!v.days) body = <p className="meta">{tr(replaying ? "rel.sc.vs.checking" : "rel.sc.vs.none")}</p>;
  else {
    const parts = ["faster", "slower", "same"].filter((k) => v[k] > 0).map((k) => tr(`rel.sc.vs.${k}`, { n: v[k] }));
    const avg = Math.abs(v.mean_diff_min) < SAME_MIN ? tr("rel.sc.vs.avgSame")
      : tr(v.mean_diff_min > 0 ? "rel.sc.vs.avgSlower" : "rel.sc.vs.avgFaster", { n: fix1(Math.abs(v.mean_diff_min)) });
    body = (
      <p>{tr("rel.sc.vs.lead", { n: v.days })}{tr("rel.sc.vs.yours")}{fmtList(parts)}. {avg} {tr("rel.sc.vs.kept", { mine: v.kept_mine, pick: v.kept_pick })}
        {pin.same_as_pick_days ? ` ${tr("rel.sc.vs.samePick", { n: pin.same_as_pick_days })}` : ""}</p>
    );
  }
  return (
    <div className="sc-vs">
      <h4>{tr("rel.sc.vs.title")}</h4>
      {body}
      {off.n > 0 && <p className="meta">{tr("rel.sc.vs.notRunning", { n: off.n, why: off.text })}</p>}
    </div>
  );
}

// "Remove" for a route of yours.
function Unpin({ pin }) {
  const tr = useT();
  const [busy, setBusy] = useState(false);
  const remove = async () => {
    setBusy(true);
    try {
      await unpinRoute(pin.id);
      toast(t("rel.sc.routes.removed"), { tone: "info" });
    } catch (err) {
      toast(t("rel.sc.routes.removeFail", { err: err.message }), { tone: "bad" });
      setBusy(false);
    }
  };
  return <button type="button" className="cm-link quiet sc-route-x" onClick={remove} disabled={busy} title={tr("rel.sc.routes.remove")}>{tr("rel.sc.trip.remove")}</button>;
}

// One way to make the trip: a route the planner offered (its record on the days it offered it), a route of yours
// (its record on every day, and how it did against our pick), or both.
function RouteRow({ route, pin, trip, replaying }) {
  const tr = useT();
  const record = pin ? pin.record : route.record;
  return (
    <li className={`sc-route${pin ? " mine" : ""}`}>
      <div className="sc-route-top">
        <RouteChips chips={(route || pin).chips} summary={(route || pin).summary} />
        {route?.usual_pick && <span className="sc-tag-sm pick">{tr("rel.sc.routes.usualPick")}</span>}
        {pin && <span className="sc-tag-sm mine">{tr("rel.sc.routes.yours")}</span>}
        {pin && <Unpin pin={pin} />}
      </div>
      <div className="sc-route-rec">{recordText(record)}
        {route && <span className="meta"> · {route.picked ? tr("rel.sc.routes.picked", { n: route.picked, m: trip.record.days })
          : tr("rel.sc.routes.offered", { n: route.offered })}</span>}</div>
      {pin && <Versus pin={pin} replaying={replaying} />}
    </li>
  );
}

function Routes({ trip, replaying }) {
  const tr = useT();
  if (!trip.routes.length && !trip.pins.length) return null;
  const pinOf = new Map(trip.pins.map((p) => [p.id, p]));
  const offered = new Set(trip.routes.map((r) => r.pin_id).filter((id) => pinOf.has(id)));
  return (
    <div className="sc-routes">
      <h3>{tr("rel.sc.routes.title")}</h3>
      <p className="meta">{tr("rel.sc.routes.help")}</p>
      <ul>
        {trip.routes.map((r) => <RouteRow key={r.signature} route={r} pin={pinOf.get(r.pin_id)} trip={trip} replaying={replaying} />)}
        {trip.pins.filter((p) => !offered.has(p.id)).map((p) => <RouteRow key={`pin-${p.id}`} pin={p} trip={trip} replaying={replaying} />)}
      </ul>
    </div>
  );
}

function TripCard({ trip }) {
  const tr = useT();
  const [busy, setBusy] = useState(false);
  const label = trip.label || t("rel.sc.add.trip", { from: trip.from.name || "?", to: trip.to.name || "?" });
  const b = trip.backfill;
  const replaying = !!b && (b.state === "queued" || b.state === "running");
  const off = reasonsText(trip.not_checked);
  const remove = async () => {
    setBusy(true);
    try {
      await removeFromScorecard(trip.trip_key);
      toast(t("rel.sc.trip.removed", { label }), { tone: "info" });
    } catch (err) {
      toast(t("rel.sc.trip.removeFail", { err: err.message }), { tone: "bad" });
      setBusy(false);
    }
  };
  const open = () => openTripInRoute({ from: trip.from, to: trip.to, at: trip.next_at, mode: trip.mode });
  return (
    <article className={`cm-trip sc-card ${TONE[trip.record.grade]}`}>
      <header className="cm-head">
        <b title={label}><span className="sc-dot" aria-hidden="true" />{label}</b>
        <span className="cm-tracked">
          <span className="meta">{tr(trip.mode === "arrive" ? "rel.sc.trip.arrive" : "rel.sc.trip.leave", { at: trip.at_time, days: daysText(trip.days) })}</span>
          <button className="cm-link quiet" onClick={remove} disabled={busy}>{tr("rel.sc.trip.remove")}</button>
        </span>
      </header>
      <div className="sc-verdict">
        {trip.record.n > 0 && <GradePill record={trip.record} />}
        <p className="cm-headline">{tripSentence(trip, label)}</p>
      </div>
      <DayStrip days={trip.day_list} />
      {replaying && (
        <p className="meta sc-progress" role="status">
          {b.state === "queued" || !b.days_todo ? tr("rel.sc.trip.queued") : tr("rel.sc.trip.running", { done: b.days_done || 0, todo: b.days_todo })}
        </p>
      )}
      {!replaying && !trip.record.n && b && (
        <p className="meta cm-empty">{tr("rel.sc.trip.noHistory", { why: skippedText(b.skipped) ? ` (${skippedText(b.skipped)})` : "" })}</p>
      )}
      {off.n > 0 && <p className="meta">{tr("rel.sc.trip.notChecked", { n: off.n, why: off.text })}</p>}
      <Routes trip={trip} replaying={replaying} />
      <div className="sc-try">
        <h4>{tr("rel.sc.try.title")}</h4>
        <p className="meta">{trip.pins.length >= trip.max_pins ? tr("rel.sc.try.full", { n: trip.max_pins }) : tr("rel.sc.try.help")}</p>
        <button type="button" className="cm-btn" onClick={open}>{tr("rel.sc.try.open")}</button>
      </div>
      {trip.next_serve_at && <p className="meta cm-note">{tr("rel.sc.trip.next", { when: dayClock(trip.next_serve_at) })}</p>}
    </article>
  );
}

function YourTrips({ data, error }) {
  const tr = useT();
  const [adding, setAdding] = useState(false);
  const h = fmtNum(data?.score_delay_h ?? 3);
  const trips = data?.trips || [];
  const full = data && trips.length >= data.max_tracked;
  return (
    <section className="sc-yours" aria-label={tr("rel.sc.yours")}>
      <h2 className="sc-h">{tr("rel.sc.yours")}
        {trips.length > 0 && !adding && !full && <button className="cm-link" onClick={() => setAdding(true)}>{tr("rel.sc.add.open")}</button>}
      </h2>
      {error && !data && <div className="err">{error}</div>}
      {data && !trips.length && <p className="meta">{tr("rel.sc.yoursEmpty", { n: data.history_days })}</p>}
      {data && (adding || !trips.length) && (
        <AddTripForm h={h} onDone={() => setAdding(false)} onCancel={trips.length ? () => setAdding(false) : null} />
      )}
      {full && <p className="meta">{tr("rel.sc.add.full", { n: data.max_tracked })}</p>}
      {trips.map((x) => <TripCard key={`${x.trip_key}|${x.at_time}`} trip={x} />)}
    </section>
  );
}

// ---------- details ----------

// The chances we gave against how often they came true, one dot per tenth (area ~ how many), on the dashed
// diagonal when they were right. Drawn at real pixel size like the other Reliability charts.
function Diagram({ bins }) {
  const tr = useT();
  const [ref, W] = useWidth();
  const size = Math.min(W, 300), m = { l: 34, r: 10, t: 10, b: 30 };
  const S = size - m.l - m.r, H = S + m.t + m.b;
  const x = (p) => m.l + p * S, y = (p) => m.t + (1 - p) * S;
  const maxN = Math.max(1, ...bins.map((b) => b.n));
  const ticks = [0, 0.25, 0.5, 0.75, 1];
  const pts = bins.map((b) => `${x(b.predicted)},${y(b.observed)}`).join(" ");
  return (
    <div className="rel-chart sc-diagram" ref={ref}>
      <svg className="chart" width={size} height={H} role="img"
        aria-label={tr("rel.sc.details.aria", { points: bins.map((b) => tr("rel.sc.details.point", { said: fmtPct(b.predicted), happened: fmtPct(b.observed), n: b.n })).join("; ") })}>
        {ticks.map((v) => (
          <g key={v}>
            <line className={v ? "gridline" : "axis"} x1={m.l} x2={m.l + S} y1={y(v)} y2={y(v)} />
            <line className={v ? "gridline" : "axis"} x1={x(v)} x2={x(v)} y1={m.t} y2={m.t + S} />
            <text x={m.l - 6} y={y(v)} dy="0.35em" textAnchor="end">{fmtPct(v)}</text>
            <text x={x(v)} y={m.t + S + 14} textAnchor={v === 0 ? "start" : v === 1 ? "end" : "middle"}>{fmtPct(v)}</text>
          </g>
        ))}
        <line className="sc-ideal" x1={x(0)} y1={y(0)} x2={x(1)} y2={y(1)} />
        <text className="sc-axis-label" x={m.l + S / 2} y={H - 2} textAnchor="middle">{tr("rel.sc.details.weSaid")}</text>
        <text className="sc-axis-label" x={m.l + 6} y={m.t + 10}>{tr("rel.sc.details.happened")}</text>
        {bins.length > 1 && <polyline className="sc-line" points={pts} />}
        {bins.map((b) => (
          <circle key={b.bin} className="sc-dot-c" cx={x(b.predicted)} cy={y(b.observed)} r={3 + 6 * Math.sqrt(b.n / maxN)}
            onMouseMove={(e) => showTip(t("rel.sc.details.dotTip", { said: fmtPct(b.predicted), happened: fmtPct(b.observed), n: t("rel.sc.details.chances", { n: b.n }) }), e)}
            onMouseLeave={hideTip} />
        ))}
      </svg>
    </div>
  );
}

function Details({ data }) {
  const tr = useT();
  const d = data.details;
  const h = fmtNum(data.score_delay_h);
  const off = reasonsText(d.not_checked);
  const waiting = d.not_checked?.pending || 0;
  return (
    <details className="sc-details">
      <summary>{tr("rel.sc.details.title")}</summary>
      <p className="meta">{tr("rel.sc.details.help")}</p>
      {!d.n ? <p className="meta">{tr("rel.sc.details.none")}</p> : (
        <>
          <ul className="sc-facts">
            <li>{tr("rel.sc.details.inside", { pct: <b>{fmtPct(d.inside)}</b> })}</li>
            <li>{tr("rel.sc.details.outside", { below: <b>{fmtPct(d.below)}</b>, above: <b>{fmtPct(d.above)}</b> })}</li>
            <li>{Math.abs(d.bias_min) < SAME_MIN ? tr("rel.sc.details.asSaid")
              : tr(d.bias_min > 0 ? "rel.sc.details.longer" : "rel.sc.details.shorter", { n: <b>{fix1(Math.abs(d.bias_min))}</b> })}</li>
            <li>{tr("rel.sc.details.miss", { n: <b>{fix1(d.typical_miss_min)}</b> })}</li>
            <li>{tr("rel.sc.details.sources", { history: d.by_source.history || 0, live: d.by_source.served || 0 })}</li>
          </ul>
          {d.calibration?.length > 0 && (
            <>
              <h3>{tr("rel.sc.details.chart")}</h3>
              <p className="meta">{tr("rel.sc.details.chartHelp")}</p>
              <Diagram bins={d.calibration} />
            </>
          )}
          {Object.keys(d.by_mode_mix || {}).length > 0 && (
            <>
              <h3>{tr("rel.sc.details.byKind")}</h3>
              <table className="rel-table sc-mix">
                <thead><tr><th>{tr("rel.sc.details.col.kind")}</th><th>{tr("rel.sc.details.col.days")}</th><th>{tr("rel.sc.details.col.onTime")}</th></tr></thead>
                <tbody>
                  {Object.entries(d.by_mode_mix).map(([k, r]) => (
                    <tr key={k}><td>{mixText(k)}</td><td>{r.n}</td><td>{fmtPct(r.rate)}</td></tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
        </>
      )}
      {off.n > 0 && <p className="meta">{tr("rel.sc.details.notChecked", { n: off.n, why: off.text })}</p>}
      {waiting > 0 && <p className="meta">{tr("rel.sc.details.waiting", { n: waiting, h })}</p>}
      <p className="meta rel-note">{tr("rel.sc.details.how")}</p>
    </details>
  );
}

export default function Scorecard({ active }) {
  const t = useT();
  const lang = useLang(); // the reason texts are the UI's: render again when it changes
  const { data, error } = useScorecardTrips();
  const busy = !!data?.trips?.some((x) => x.backfill && (x.backfill.state === "queued" || x.backfill.state === "running"));
  usePoll(() => loadScorecardTrips().catch(() => {}), busy ? BUSY_REFRESH_MS : TRIPS_REFRESH_MS, active, [busy]);
  return (
    <div className="sc" data-lang={lang}>
      {data ? <Grade data={data} /> : error ? <div className="err">{error}</div> : <div className="empty">{t("rel.loading")}</div>}
      {data && data.trips.length > 0 && <p className="meta sc-promise">{t("rel.sc.grade.promise")}</p>}
      <YourTrips data={data} error={error} />
      {data && data.trips.length > 0 && <Details data={data} />}
    </div>
  );
}
