// Route tab: pick start/destination, plan with /api/plan, show itineraries ranked by reliability, and
// test a route of your own. State and map drawing live in routeStore.js.
import { Fragment, useEffect, useLayoutEffect, useRef, useState } from "react";
import { lineColor, useStore } from "../store.js";
import { Chip, badgeText } from "../lib/chip.jsx";
import { enter, popIn, staggerIn } from "../lib/motion.js";
import { hideTip, showTip } from "../lib/tooltip.jsx";
import { ChevronIcon, ClockIcon, CloseIcon, HomeIcon, LocateIcon, PinIcon, PlusIcon, RefreshIcon, SwapIcon, WorkIcon } from "../lib/icons.jsx";
import { toast } from "../lib/toast.jsx";
import { fmtClock, fmtDate, fmtNum, fmtPct, t as tr } from "../lib/i18n.js";
import { useT } from "../lib/useT.js";
import { STATIC_DEMO } from "../demo/flag.js";
import DemoExamples from "../demo/DemoExamples.jsx";
import { clearRecent, savePlace, usePlaces } from "./places.js";
import "./route.css";
import SpreadChart, { spreadScale } from "./SpreadChart.jsx";
import LeaveChart from "./LeaveChart.jsx";
import CommuteReport from "./CommuteReport.jsx";
import { AlertMark, CardAlert, LegAlerts } from "./LegAlerts.jsx";
import { CardBackup, LegBackup } from "./BackupPlan.jsx";
import CarriageHint from "./CarriageHint.jsx";
import AddToScorecard, { PinRoute } from "../panel/gaps/AddToScorecard.jsx";
import { changeNote, rideTiming, summaryText } from "./legLabels.js";
import { CardPrefs, LegStepFree, RoutePrefs } from "./RoutePrefs.jsx";
import ShareTrip from "../share/ShareTrip.jsx";
import { FareAbono, FarePrice, FareTickets, SortToggle } from "./Fare.jsx";
import { CardCrowd, CardDisruption, CardEvents, CardLastTrain, CardWeather, LegCrowd, LegLastTrain, NoService, ServiceNotes } from "./TripNotes.jsx";
import {
  addRide, chooseSuggestion, optionOrder, planAt, planFromLink, drawItinerary, evaluate, initRouteLayer, loadRides, openCustom, planRoute, removeRide,
  resetRoute, search, selectOption, setMode, setPoint, setRideLine, setRideStop, startFromMyLocation, swap, togglePick, useRoute,
} from "./routeStore.js";

const clockOf = (ts) => fmtClock(ts); // Madrid time
const mins = (s) => Math.max(1, Math.round(s / 60));
const MODES = ["metro", "metro_ligero", "cercanias", "emt"];
const modeName = (t, mode) => (MODES.includes(mode) ? t(`common.mode.${mode}`) : "");

// Walking figure (Tabler's "walk" icon, MIT), drawn as strokes so it stays legible at small sizes.
const WalkIcon = () => (
  <svg className="walk-ico" viewBox="0 0 24 24" aria-hidden="true">
    <circle cx="13" cy="4" r="1.2" /><path d="M7 21l3-4M16 21l-2-4-3-3 1-6M6 12l2-3 4-1 3 3 3 1" />
  </svg>
);

// A bicycle (Tabler's "bike" icon, MIT), for BiciMAD legs (routing/bicimad.py).
const BikeIcon = () => (
  <svg className="walk-ico" viewBox="0 0 24 24" aria-hidden="true">
    <circle cx="5" cy="17" r="3" /><circle cx="19" cy="17" r="3" /><path d="M12 19v-4l-3-3 5-4 2 3h3M17 5a1 1 0 100-2 1 1 0 000 2z" />
  </svg>
);
const BIKE_COLOR = "#1a9e5a";

// Metro lines use the network's own badge; other modes carry their colours in the leg.
function LegChip({ l }) {
  const known = useStore((s) => !!s.lines[l.line]);
  if (l.mode === "metro" && known) return <Chip line={l.line} />;
  const white = (l.color || "").toUpperCase() === "#FFFFFF";
  const bg = white ? l.text_color : l.color;
  return <span className="chip" style={{ background: bg, color: badgeText(bg, white ? "#ffffff" : l.text_color) }}>{l.line}</span>;
}

function Legs({ it }) {
  const t = useT();
  const to = useRoute((s) => s.to);
  return (
    <ol className="rt-legs">
      {it.legs.map((l, i) => {
        if (l.type === "walk") {
          const dest = l.to === "Destination" ? (to ? to.name : t("route.legs.destination")) : l.to;
          return (
            <li key={i}><WalkIcon /><span>{t("route.legs.walkTo", { m: fmtNum(l.metres), dest: <b>{dest}</b> })}{l.via ? t("route.legs.viaExit", { via: l.via }) : ""} · {t("common.min", { n: mins(l.seconds) })}
              {l.entry_s ? t("route.legs.entry", { n: mins(l.entry_s) }) : ""}<LegStepFree l={l} /></span></li>
          );
        }
        if (l.type === "transfer" && l.kind === "bike") {
          return (
            <li key={i}><BikeIcon /><span>{t("route.legs.bike", { km: fmtNum(l.bike_metres / 1000, { maximumFractionDigits: 1 }), to: <b>{l.to}</b> })} · {t("common.min", { n: mins(l.seconds) })}<br />
              <span className="meta">{t("route.legs.bikeFrom", { from: l.from })}{l.bikes != null ? t("route.legs.bikeCounts", { bikes: l.bikes, docks: l.docks ?? "?" }) : t("route.legs.bikeUnknown")}</span></span></li>
          );
        }
        if (l.type === "transfer") {
          // Same line both sides: trains change there (Puerta de Arganda 9 -> 9B, Estadio Metropolitano 7 -> 7B).
          const sameLine = l.kind === "interchange" && it.legs[i - 1]?.line && it.legs[i - 1].line === it.legs[i + 1]?.line;
          const what = l.kind === "interchange" ? t(sameLine ? "route.legs.changeTrains" : "route.legs.interchange")
            : t("route.legs.walkToStop", { m: fmtNum(l.metres), to: l.to });
          return <li key={i}><span className="rt-dot" /><span>{what} · ~{t("common.min", { n: mins(l.seconds) })} <span className="meta">({changeNote(l)})</span><LegStepFree l={l} /></span></li>;
        }
        const timing = rideTiming(l, clockOf);
        return (
          <li key={i}><LegChip l={l} /><span>{rideHeading(t, l)}<br />
            {l.from} → <b>{l.to}</b> · <span className="nw">{t("common.stops", { n: l.stops })}</span> · <span className="nw">{t("common.min", { n: mins(l.arrive - l.depart) })}</span><br />
            <span className="meta">{timing}</span><LegLastTrain l={l} /><LegCrowd l={l} /><LegAlerts l={l} /><LegBackup l={l} />{!STATIC_DEMO && <CarriageHint l={l} />}</span></li>
        );
      })}
    </ol>
  );
}

// Where a ride goes: the train's destination (headsign); on the loops (circular: Lines 6, 12) the platform,
// "Andén 1", and which way round. `direction`: what the platform signs / displays say when that differs (Line 9
// trunk trains end at Puerta de Arganda, signed "Arganda del Rey"; planner model._metro).
function rideHeading(t, l) {
  const mode = modeName(t, l.mode), headsign = <b>{l.headsign}</b>;
  const head = l.circular
    ? t("route.legs.loop", { mode, headsign, sense: t(`route.legs.${l.circular}`) })
    : t("route.legs.towards", { mode, headsign });
  if (!l.direction) return head;
  return <>{head}<span className="meta"> · {t(l.circular ? "route.legs.loopDisplays" : "route.legs.signed", { direction: l.direction })}</span></>;
}

// While planning: what the server is doing, ticked off as it goes. /api/plan is one request and
// doesn't report progress, so the steps advance on its usual timings and all complete when the
// answer arrives (the first search of a day also builds the timetable, so it can sit on step 2).
// Keys under route.steps.
const PLAN_STEPS = ["find", "search", "simulate", "rank"];
const ARRIVE_STEPS = ["find", "leaveLate", "simulate", "rank"];
const EVAL_STEPS = ["evalFind", "evalSimulate", "evalCompare"];
const STEP_AT_MS = [0, 400, 1300, 2600];

function Steps({ steps }) {
  const t = useT();
  const [elapsed, setElapsed] = useState(0);
  useEffect(() => {
    const t0 = Date.now(), id = setInterval(() => setElapsed(Date.now() - t0), 100);
    return () => clearInterval(id);
  }, []);
  const current = Math.min(steps.length - 1, STEP_AT_MS.filter((ms) => elapsed >= ms).length - 1);
  return (
    <ol className="rt-steps" aria-live="polite">
      {steps.map((s, i) => (
        <li key={s} className={i < current ? "done" : i === current ? "active" : ""}>
          <span className="rt-step-mark" aria-hidden="true" />{t(`route.steps.${s}`, { n: fmtNum(1000) })}
        </li>
      ))}
    </ol>
  );
}

// A trip's shape at a glance (Citymapper): one bar from leaving to arriving, split into walking,
// waiting and riding (in the line's colour) and changing, each as long as it takes.
function JourneyStrip({ it }) {
  const t = useT();
  const t0 = it.planned.depart, span = Math.max(1, it.planned.arrive - t0);
  const parts = [];
  for (const l of it.legs) {
    if (l.type === "ride") {
      if (l.ready != null && l.depart > l.ready) parts.push({ kind: "wait", from: l.ready, to: l.depart, title: t("route.card.stripWait", { n: mins(l.depart - l.ready) }) });
      const white = (l.color || "").toUpperCase() === "#FFFFFF";
      const known = l.mode === "metro" && useStore.getState().lines[l.line];
      const color = known ? lineColor(l.line) : white ? l.text_color : l.color;
      parts.push({ kind: "ride", from: l.depart, to: l.arrive, color, text: badgeText(color, "#ffffff"), label: l.line,
        title: t("route.card.stripRide", { mode: modeName(t, l.mode), line: l.line, from: l.from, to: l.to, n: mins(l.arrive - l.depart) }).trim() });
    } else if (l.type === "transfer" && l.kind === "bike") {
      parts.push({ kind: "ride", from: l.depart, to: l.arrive, color: BIKE_COLOR, text: "#ffffff", label: <BikeIcon />,
        title: t("route.card.stripBike", { n: mins(l.arrive - l.depart) }) });
    } else if (l.depart != null && l.arrive != null) {
      parts.push({ kind: l.type === "transfer" ? "change" : "walk", from: l.depart, to: l.arrive,
        title: t(l.type === "transfer" ? "route.card.stripChange" : "route.card.stripWalk", { n: mins(l.arrive - l.depart) }) });
    }
  }
  return (
    <div className="rt-trip">
      <div className="rt-strip" aria-label={parts.map((p) => p.title).join(", ")}>
        {parts.map((p, i) => {
          const share = (p.to - p.from) / span;
          return (
            <i key={i} className={p.kind} onMouseMove={(e) => showTip(p.title, e)} onMouseLeave={hideTip}
              style={{ flexGrow: Math.max(0.01, share), ...(p.color ? { background: p.color, color: p.text } : {}) }}>
              {p.kind === "ride" && share > 0.08 ? p.label : p.kind === "walk" && share > 0.06 ? <WalkIcon /> : null}
            </i>
          );
        })}
      </div>
      <div className="rt-trip-times"><span>{t("route.card.leave", { clock: clockOf(it.planned.depart) })}</span><span>{t("route.card.arrive", { clock: clockOf(it.planned.arrive) })}</span></div>
    </div>
  );
}

// pin: {from, to, depart, arriveBy} of the plan, for "I'd take this one" (put the option on your scorecard).
function Card({ it, pos, selected, label, copy, pin, onClick }) {
  const t = useT();
  const s = it.sim, rides = it.legs.filter((l) => l.type === "ride");
  const changes = Math.max(0, rides.length - 1);
  const chips = it.legs.filter((l) => l.type === "ride" || l.type === "walk" || l.kind === "bike");
  return (
    <button className={`rt-card${selected ? " sel" : ""}${it.custom ? " custom" : ""}`} onClick={onClick}>
      {label && <div className="rt-label">{label}</div>}
      <div className="rt-row1"><span className="rt-chips">{chips.map((l, i) => (
        <Fragment key={i}>{i > 0 && <span className="rt-sep">›</span>}{l.type === "ride" ? <><LegChip l={l} /><AlertMark l={l} /></> : l.kind === "bike" ? <BikeIcon /> : <WalkIcon />}</Fragment>
      ))}</span>
        <span className="rt-time"><b>{Math.round(s.p50)}</b> min</span></div>
      {it.planned && <JourneyStrip it={it} />}
      <SpreadChart it={it} scale={pos} />
      <div className="rt-facts">{changes ? t("common.changes", { n: changes }) : rides.length ? t("route.card.direct") : it.bike ? t("route.card.bikeOnly") : t("route.card.walkOnly")} · {t("route.card.walking", { m: fmtNum(it.walk_m) })}
        {s.on_time !== null && <> · <b>{t("route.card.onTime", { pct: fmtPct(s.on_time) })}</b></>}<FarePrice it={it} /></div>
      <FareAbono it={it} />
      {(it.warnings || []).map((w, i) => <div className="rt-warn" key={i}>{w}</div>)}
      <CardLastTrain it={it} />
      <CardEvents it={it} />
      <CardDisruption it={it} />
      <CardWeather it={it} />
      <CardCrowd it={it} />
      <CardAlert it={it} />
      <CardPrefs it={it} />
      <CardBackup it={it} />
      {selected && <Legs it={it} />}
      {selected && <FareTickets it={it} />}
      {!STATIC_DEMO && selected && copy && rides.length > 0 && (
        <span className="rt-copy" role="button" tabIndex={0}
          onClick={(e) => { e.stopPropagation(); loadRides(it); }}
          onKeyDown={(e) => { if (e.key === "Enter") { e.stopPropagation(); loadRides(it); } }}>{t("route.card.edit")}</span>
      )}
      {!STATIC_DEMO && selected && pin && rides.length > 0 && <PinRoute it={it} {...pin} source="option" inButton className="cm-link rt-take" />}
      {!STATIC_DEMO && selected && it.planned && !it.custom && <ShareTrip it={it} />}
    </button>
  );
}

function Results() {
  const t = useT();
  const { result: res, selected, status, revealId, from, to, sort } = useRoute();
  const out = useRef(null);
  // A fresh plan brings the options in one by one; picking another option doesn't.
  useLayoutEffect(() => {
    if (revealId) staggerIn(out.current.querySelectorAll(".rt-head, .rt-card, .rt-notes"));
  }, [revealId]);

  let body = null;
  if (status) body = status.kind === "planning" ? <Steps steps={status.arriveBy ? ARRIVE_STEPS : PLAN_STEPS} /> : <div className={status.kind}>{status.key ? t(status.key, status.vars) : status.text}</div>;
  else if (res && !res.itineraries.length) body = res.no_service && (res.no_service.last || res.no_service.next || res.no_service.reach)
    ? <><ServiceNotes res={res} /><NoService ns={res.no_service} onPlan={planAt} /></>
    : <div className="empty">{t("route.results.none")}</div>;
  else if (res) {
    const its = res.itineraries, pos = spreadScale(its, res.arrive_by);
    body = (
      <>
        <div className="rt-head meta">
          <span>{t(sort === "cheapest" ? "route.results.optionsCheapest" : "route.results.options", { n: its.length })}
            {res.arrive_by ? t("route.results.arriveBy", { by: clockOf(res.arrive_by), leave: <b>{clockOf(res.depart)}</b> })
              : t("route.results.leaving", { clock: clockOf(res.depart) })}</span>
          {/* One per planned route: track this trip at its time on the Reliability › Scorecard */}
          {!STATIC_DEMO && <AddToScorecard from={from} to={to} depart={res.depart} arriveBy={res.arrive_by || undefined} className="cm-link rt-sc-add" />}
          {its.length > 1 && its.some((it) => it.fare) && <div className="rt-sort-row"><SortToggle /></div>}
        </div>
        <ServiceNotes res={res} />
        <NoService ns={res.no_service} onPlan={planAt} />
        {res.leave_curve && <LeaveChart res={res} />}
        {optionOrder(its, sort).map((i) => <Card key={`${revealId}-${i}`} it={its[i]} pos={pos} selected={i === selected} copy
          pin={{ from, to, depart: res.depart, arriveBy: res.arrive_by || undefined }} onClick={() => selectOption(i)} />)}
        <p className="meta rt-notes">{res.assumptions.join(" · ")}. {t("route.results.simulated", { n: fmtNum(its[0].sim.runs) })}</p>
      </>
    );
  }
  return <div id="rt-results" ref={out}>{body}</div>;
}

function Rides() {
  const t = useT();
  const { rides, lines, stops } = useRoute();
  if (!lines) return <div id="rt-rides" />;
  const groups = { metro: t("common.mode.metro"), metro_ligero: t("common.mode.metro_ligero"), cercanias: t("common.mode.cercanias"), emt: t("common.mode.emtLong") };
  return (
    <div id="rt-rides">
      {rides.map((r, i) => {
        const st = r.mode ? stops[`${r.mode}|${r.line}`] || [] : [];
        const stopSelect = (which, label) => (
          <select className={`rt-${which === "from_stop" ? "from" : "to"}`} aria-label={label} disabled={!st.length}
            value={r[which]} onChange={(e) => setRideStop(i, which, e.target.value)}>
            <option value="">{r.mode ? t("route.custom.chooseStop") : "—"}</option>
            {st.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
        );
        return (
          <div className="rt-ride" key={i}>
            <span className="rt-ride-n">{i + 1}</span>
            <select className="rt-line" aria-label={t("route.custom.line")} value={r.mode ? `${r.mode}|${r.line}` : ""} onChange={(e) => setRideLine(i, e.target.value)}>
              <option value="">{t("route.custom.chooseLine")}</option>
              {Object.entries(groups).map(([mode, label]) => {
                const ls = lines.filter((l) => l.mode === mode);
                return ls.length > 0 && (
                  <optgroup key={mode} label={label}>
                    {ls.map((l) => <option key={l.line} value={`${l.mode}|${l.line}`}>{l.label}</option>)}
                  </optgroup>
                );
              })}
            </select>
            {stopSelect("from_stop", t("route.custom.boardAt"))}
            {stopSelect("to_stop", t("route.custom.getOffAt"))}
            <button className="rt-del" aria-label={t("route.custom.removeRide", { n: i + 1 })} title={t("common.remove")} onClick={() => removeRide(i)}><CloseIcon /></button>
          </div>
        );
      })}
    </div>
  );
}

function CustomResult() {
  const t = useT();
  const { custom: it, customStatus, customAgainst: result, from, to } = useRoute();
  if (customStatus) return <div id="rt-custom-result">{customStatus.kind === "planning" ? <Steps steps={EVAL_STEPS} /> : <div className={customStatus.kind}>{customStatus.key ? t(customStatus.key, customStatus.vars) : customStatus.text}</div>}</div>;
  if (!it) return <div id="rt-custom-result" />;
  const best = result && result.itineraries[0];
  // The deadline the route was tested against (evaluate sends the arrive-by time when it has one).
  const deadline = it.sim.on_time !== null ? (result?.arrive_by || whenDeadline()) : null;
  const pos = spreadScale(best ? [it, ...result.itineraries] : [it], deadline);
  const sig = (x) => x.legs.filter((l) => l.type === "ride").map((l) => `${l.mode}|${l.line}|${l.from_stop}|${l.to_stop}`).join(">");
  const same = result ? result.itineraries.findIndex((x) => sig(x) === sig(it)) : -1;
  let cmp = null;
  if (same === 0) cmp = <p className="rt-cmp">{t("route.custom.top")}</p>;
  else if (best) {
    const d50 = it.sim.p50 - best.sim.p50, d90 = it.sim.p90 - best.sim.p90;
    const word = (d) => (Math.abs(d) < 0.5 ? t("route.custom.same")
      : t(d > 0 ? "route.custom.slower" : "route.custom.faster", { n: fmtNum(Math.abs(d), { minimumFractionDigits: 1, maximumFractionDigits: 1 }) }));
    const onTime = it.sim.on_time !== null && best.sim.on_time !== null
      ? t("route.custom.onTime", { a: fmtPct(it.sim.on_time), b: fmtPct(best.sim.on_time) }) : "";
    const tail = same > 0 ? t("route.custom.foundToo", { n: same + 1 }) : d90 < -0.5 ? t("route.custom.missed") : "";
    cmp = (
      <p className="rt-cmp">{t("route.custom.compared", { summary: summaryText(best.summary), d50: <b>{word(d50)}</b>, d90: <b>{word(d90)}</b>, onTime, tail })}</p>
    );
  }
  return (
    <div id="rt-custom-result">{cmp}<Card it={it} pos={pos} selected label={t("route.card.yourRoute")} onClick={() => drawItinerary(it)} />
      {/* Your route on the scorecard, timed and replayed each day next to our pick (Reliability › Scorecard) */}
      <PinRoute it={it} from={from} to={to} depart={result && !result.arrive_by ? result.depart : it.planned?.depart}
        arriveBy={result?.arrive_by || deadline || undefined} source="own" className="cm-btn rt-take-own" />
    </div>
  );
}

function whenDeadline() {
  const { mode, time } = useRoute.getState();
  return mode === "arrive" && time ? new Date(time).getTime() / 1000 : null;
}

function Custom() {
  const t = useT();
  const open = useRoute((s) => s.customOpen);
  return (
    <details className="rt-custom" id="rt-custom" open={open} onToggle={(e) => { if (e.currentTarget.open !== open) openCustom(e.currentTarget.open); }}>
      <summary>{t("route.custom.summary")} <ChevronIcon /></summary>
      <p className="meta">{t("route.custom.help")}</p>
      <Rides />
      <div className="rt-custom-actions">
        <button className="rt-add" id="rt-add-ride" onClick={addRide}>{t("route.custom.addRide")}</button>
        <button className="rt-go" id="rt-eval" onClick={() => evaluate()}>{t("route.custom.test")}</button>
      </div>
      <CustomResult />
    </details>
  );
}

// The empty Route tab: start from where you are, saved places, and recent trips.
const SLOTS = [["home", HomeIcon], ["work", WorkIcon]]; // labels route.quick.<slot>
function fillNext(p) {
  const { from, to } = useRoute.getState();
  const which = !from ? "from" : !to ? "to" : "to";
  setPoint(which, p);
  if (useRoute.getState().from && useRoute.getState().to) planRoute({ auto: true });
}
function saveCurrent(slot, label) {
  const { from, to } = useRoute.getState();
  const p = to || from;
  if (!p) { toast(tr("route.quick.chooseFirst", { label }), { tone: "info" }); return; }
  savePlace(slot, p);
  toast(tr("route.quick.savedAs", { name: p.name, label }), { tone: "good" });
}

function QuickStart() {
  const t = useT();
  const { saved, recent } = usePlaces();
  return (
    <div className="rt-quick">
      <button className="rt-loc" onClick={startFromMyLocation}><LocateIcon /> {t("route.quick.useLocation")}</button>
      <h2>{t("route.quick.saved")}</h2>
      <div className="rt-saved">
        {SLOTS.map(([slot, Icon]) => { const label = t(`route.quick.${slot}`); return saved[slot] ? (
          <span className="rt-place" key={slot}>
            <button onClick={() => fillNext(saved[slot])} title={saved[slot].name}>
              <Icon /><span className="rt-place-text"><b>{label}</b><small>{saved[slot].name}</small></span>
            </button>
            <button className="rt-place-x" aria-label={t("route.quick.forget", { label })} title={t("route.quick.forget", { label })} onClick={() => savePlace(slot, null)}><CloseIcon /></button>
          </span>
        ) : (
          <button className="rt-place empty" key={slot} onClick={() => saveCurrent(slot, label)} title={t("route.quick.saveAs", { label })}><PlusIcon /> {t("route.quick.set", { label })}</button>
        ); })}
      </div>
      {recent.length > 0 && (
        <>
          <h2>{t("route.quick.recent")} <button className="rt-clear" onClick={clearRecent}>{t("common.clear")}</button></h2>
          <div className="rt-recent">
            {recent.map((r, i) => (
              <button key={i} onClick={() => { setPoint("from", r.from); setPoint("to", r.to); planRoute({ auto: true }); }}>
                <ClockIcon /><span>{r.from.name}</span><span className="rt-arrow" aria-hidden="true">→</span><span>{r.to.name}</span>
              </button>
            ))}
          </div>
        </>
      )}
      <CommuteReport />
    </div>
  );
}

function Field({ which, pin, placeholder, pickTitle }) {
  const text = useRoute((s) => s.text[which]);
  const pickMode = useStore((s) => s.pickMode);
  return (
    <div className="rt-field">
      <span className={`rt-pin ${pin.toLowerCase()}`}>{pin}</span>
      <input id={`rt-${which}`} type="search" placeholder={placeholder} autoComplete="off" autoCorrect="off" autoCapitalize="off" spellCheck={false} value={text}
        onChange={(e) => useRoute.setState({ text: { ...useRoute.getState().text, [which]: e.target.value } })}
        onKeyDown={(e) => { if (e.key === "Enter") search(which); }} />
      <button className={`rt-pick${pickMode === which ? " active" : ""}`} data-pick={which} title={pickTitle} aria-label={pickTitle} onClick={() => togglePick(which)}><PinIcon /></button>
    </div>
  );
}

function Suggest() {
  const t = useT();
  const suggest = useRoute((s) => s.suggest);
  const el = useRef(null);
  // The list grows out of the rail when it first appears; loading → results doesn't replay it.
  const shown = !!suggest;
  useLayoutEffect(() => { if (shown) popIn(el.current); }, [shown]);
  return (
    <div className="rt-suggest" id="rt-suggest" ref={el} hidden={!suggest}>
      {suggest?.loading && <div className="meta">{t("route.form.searching")}</div>}
      {suggest?.error && <div className="err">{suggest.error}</div>}
      {suggest?.results && (suggest.results.length
        ? suggest.results.map((r, i) => <button key={i} onClick={() => chooseSuggestion(r)}><b>{r.name}</b> <span className="meta">{r.kind === "station" ? t("route.form.station") : r.detail || ""}</span></button>)
        : <div className="meta">{t("route.form.noMatch")}</div>)}
    </div>
  );
}

// When: one chip showing the choice; it opens Leave now / Depart at / Arrive by. There is no Plan
// button: with a start and a destination chosen, a change here plans again (a beat after the last
// keystroke), and the refresh button plans again for "now" when the clock has moved on.
const WHEN = ["now", "depart", "arrive"]; // labels route.when.<mode>
const REPLAN_MS = 400;

// The datetime-local value is the browser's own time, so it's shown in the browser's time zone.
function whenLabel(t, mode, time) {
  if (mode === "now" || !time) return t(`route.when.${mode}`);
  const d = new Date(time), today = new Date();
  const clock = fmtClock(d, null);
  if (d.toDateString() === today.toDateString()) return t(mode === "depart" ? "route.when.departToday" : "route.when.arriveToday", { clock });
  const day = fmtDate(d, { weekday: "short", day: "numeric", month: "short", timeZone: Intl.DateTimeFormat().resolvedOptions().timeZone });
  return t(mode === "depart" ? "route.when.departDay" : "route.when.arriveDay", { day, clock });
}

function When() {
  const t = useT();
  const { mode, time, from, to } = useRoute();
  const [open, setOpen] = useState(false);
  const panel = useRef(null), timer = useRef(0);
  useLayoutEffect(() => { if (open) enter(panel.current); }, [open]);
  useEffect(() => () => clearTimeout(timer.current), []);

  const replan = () => {
    clearTimeout(timer.current);
    timer.current = setTimeout(() => { const r = useRoute.getState(); if (r.from && r.to) planRoute(); }, REPLAN_MS);
  };
  const ready = !!from && !!to;
  // Reset shows once there is something to clear: a place, typed text, options or your own route.
  const dirty = useRoute((s) => !!(s.from || s.to || s.text.from || s.text.to || s.result || s.status || s.custom || s.customStatus));
  return (
    <>
      <div className="rt-when-row">
        <button className="rt-chip" aria-expanded={open} aria-controls="rt-when-panel" onClick={() => setOpen((o) => !o)}>
          <ClockIcon />{whenLabel(t, mode, time)}<ChevronIcon className="chev" />
        </button>
        {dirty && <button className="rt-reset" id="rt-reset" title={t("route.form.resetHelp")}
          onClick={() => { clearTimeout(timer.current); setOpen(false); resetRoute(); }}><CloseIcon />{t("route.form.reset")}</button>}
        {ready && <button className="rt-refresh" title={t("route.when.planAgain")} aria-label={t("route.when.planAgain")} onClick={() => planRoute()}><RefreshIcon /></button>}
      </div>
      <div className="rt-when-panel" id="rt-when-panel" ref={panel} hidden={!open}
        onKeyDown={(e) => { if (e.key === "Escape") setOpen(false); }}>
        <div className="seg" id="rt-mode" role="radiogroup" aria-label={t("route.when.label")} style={{ "--n": WHEN.length, "--i": WHEN.indexOf(mode) }}>
          <span className="seg-pill" aria-hidden="true" />
          {WHEN.map((m) => (
            <label key={m}>
              <input type="radio" name="rt-mode" value={m} checked={mode === m} onChange={() => { setMode(m); replan(); }} />
              <span>{t(`route.when.${m}`)}</span>
            </label>
          ))}
        </div>
        <input type="datetime-local" id="rt-time" aria-label={t("route.when.time")} hidden={mode === "now"} value={time}
          onChange={(e) => { useRoute.setState({ time: e.target.value }); replan(); }} />
      </div>
    </>
  );
}

export default function RouteTab() {
  const t = useT();
  const { from, to, result, status } = useRoute();
  const pickMode = useStore((s) => s.pickMode);
  useEffect(() => { initRouteLayer(); }, []);
  // Wait for the stations (nearName uses them) before planning a route given in the link.
  const network = useStore((st) => st.network);
  useEffect(() => { if (network) planFromLink(); }, [network]);

  return (
    <>
      <div className="rt-form">
        <div className="rt-fields">
          <div className="rt-rail">
            <Field which="from" pin="A" placeholder={t("route.form.from")} pickTitle={t("route.form.pickFrom")} />
            <Field which="to" pin="B" placeholder={t("route.form.to")} pickTitle={t("route.form.pickTo")} />
          </div>
          <button className="rt-swap" id="rt-swap" title={t("route.form.swap")} aria-label={t("route.form.swap")} onClick={swap}><SwapIcon /></button>
        </div>
        <Suggest />
        {!STATIC_DEMO && <When />}
        {!STATIC_DEMO && <RoutePrefs />}
        <p className="meta" id="rt-hint" hidden={!pickMode && !!from && !!to}>{pickMode
          ? t(pickMode === "from" ? "route.form.hintPickFrom" : "route.form.hintPickTo")
          : t("route.form.hintType")}</p>
      </div>
      {STATIC_DEMO && <DemoExamples />}
      {!STATIC_DEMO && !result && !status && <QuickStart />}
      <Results />
      {!STATIC_DEMO && <Custom />}
    </>
  );
}
