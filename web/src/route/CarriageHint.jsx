// Which carriage to board, on a Metro ride of the route card (planner: routing/carriage_advice.py).
// One quiet line under the ride; hover or focus shows what it's aiming for. At a station without a walking graph
// the planner may send an estimate instead (c.estimated: a zone only), shown softer and worded as a guess. Under it, "Check this on the
// platform": while riding, two taps say whether the way off was where the hint said (Right / Wrong / it's at
// car N), stored by POST /api/carriage/checks (api/carriage_checks.py), which feeds the advice back.
// The card is one <button>, so the controls inside are role="button" spans that keep their taps to themselves.
import { useEffect, useRef, useState } from "react";
import { version } from "../../package.json";
import { fmtDate } from "../lib/i18n.js";
import { hideTip, showTip } from "../lib/tooltip.jsx";
import { useT } from "../lib/useT.js";
import { APP } from "../phone/appMode.js";
import { haptic } from "../phone/haptics.js";
import { carriageDetail, carriageText } from "./backupLabels.js";
import "./backup.css";
import "./carriage.css";

// A train seen from the side, heading right (its front is the right-hand end): the advised car filled, or
// where no car is named the advised zone (the planner sends that third as good_range; at least a car's width).
function TrainBar({ c }) {
  const cars = c.cars || 6, w = 56 / cars;
  const [a, b] = c.good_range || [c.position, c.position];
  const fill = c.car
    ? { x: (cars - c.car) * w, width: w }
    : { x: (1 - Math.max(a, b)) * 56, width: Math.max(w, Math.abs(b - a) * 56) };
  return (
    <svg className="ch-train" viewBox="0 0 60 10" aria-hidden="true">
      {Array.from({ length: cars }, (_, i) => <rect key={i} x={i * w + 0.5} y="1" width={w - 1} height="8" rx="1.5" />)}
      <rect className="ch-good" x={fill.x + 0.5} y="1" width={Math.max(1, fill.width - 1)} height="8" rx="1.5" />
      <path className="ch-nose" d="M57 2.5 60 5 57 7.5z" />
    </svg>
  );
}

// ---------- checks kept on this device ----------
// "Checked by you on <date>" per hint, and checks that couldn't be sent yet (underground, no signal): sent
// again the next time a carriage hint is shown. Storage can be missing (private mode): then neither is kept.
const MINE = "madridsim.carriageChecks";
const PENDING = "madridsim.carriageChecks.pending";
const read = (k, d) => { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } };
const write = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* not kept */ } };
const hintKey = (c) => [c.station_key, c.line, c.direction, c.target_key].join("|");

async function post(body) {
  const r = await fetch("/api/carriage/checks", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!r.ok) { const e = new Error(`carriage check: ${r.status}`); e.status = r.status; throw e; }
  return r.json();
}

let flushing = false;
async function flushPending() {
  const queue = read(PENDING, []);
  if (flushing || !queue.length) return;
  flushing = true;
  const left = [];
  for (const body of queue) {
    try { await post(body); } catch (e) { if (!e.status || e.status >= 500) left.push(body); } // a 4xx won't get better
  }
  write(PENDING, left);
  flushing = false;
}

// A span that acts as a button inside the card's <button>: its tap or Enter/Space doesn't reach the card.
function Tap({ onTap, className = "", children, ...rest }) {
  const act = (e) => { e.stopPropagation(); e.preventDefault(); onTap(); };
  return (
    <span role="button" tabIndex={0} className={className} onClick={act}
      onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") act(e); }} {...rest}>{children}</span>
  );
}

const targetName = (t, x) => (x.kind === "exit" ? t("route.carriage.exit", { name: x.name })
  : x.line === "C" ? t("route.carriage.change", { name: "Cercanías" }) // the planner's "line:C"
    : x.towards ? t("route.carriage.check.lineTowards", { line: x.line, towards: x.towards }) : t("route.carriage.check.line", { line: x.line }));

function Check({ c }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [other, setOther] = useState(false); // choosing another thing they were looking for
  const [target, setTarget] = useState(null); // a check_targets entry other than the hint's own
  const [note, setNote] = useState(null); // "thanks" | "queued" | "failed"
  const [mine, setMine] = useState(() => read(MINE, {})[hintKey(c)] || null);
  const timer = useRef(null);
  useEffect(() => () => clearTimeout(timer.current), []);

  const own = !target || target.key === c.target_key;
  const mineTarget = (c.check_targets || []).find((x) => x.key === c.target_key);
  const what = !own ? targetName(t, target) : mineTarget ? targetName(t, mineTarget)
    : c.target === "exit" ? t("route.carriage.exit", { name: c.target_name }) : t("route.carriage.change", { name: c.target_name });
  const zone = ["front", "middle", "rear"].includes(c.zone) ? t(`route.carriage.zone.${c.zone}`) : c.zone;
  const ask = !own ? t("route.carriage.check.askOther", { what })
    : c.car ? t("route.carriage.check.askCar", { what, car: c.car }) : t("route.carriage.check.askZone", { what, zone });

  const send = async (verdict, car) => {
    haptic.tick();
    const body = {
      station: c.station_key, line: c.line, direction: c.direction, target: own ? c.target_key : target.key,
      target_name: own ? c.target_name : target.name || target.line, verdict, car,
      shown: own ? { car: c.car, cars: c.cars, zone: c.zone, position: c.position, good_range: c.good_range, geometry_source: c.geometry_source } : null,
      source: APP ? "app" : "web", version,
    };
    let result = "thanks";
    try {
      await post(body);
      flushPending();
    } catch (e) {
      if (e.status && e.status < 500) result = "failed";
      else { write(PENDING, [...read(PENDING, []), body]); result = "queued"; }
    }
    if (result !== "failed") {
      const rec = { at: Date.now() / 1000, verdict, car: car ?? null, target: body.target };
      write(MINE, { ...read(MINE, {}), [hintKey(c)]: rec });
      setMine(rec);
      setOpen(false); setOther(false); setTarget(null);
    } else haptic.warn();
    setNote(result);
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setNote(null), result === "thanks" ? 3500 : 6000);
  };

  const cars = c.cars || 6;
  const status = mine ? t("route.carriage.check.mine", { date: fmtDate(mine.at, { day: "numeric", month: "short" }) })
    : c.checked && c.checked.status === "confirmed" ? t("route.carriage.check.confirmed") : null;

  if (!open) {
    return (
      <span className="cc">
        {note && <span className={`cc-note ${note}`} role="status">{t(`route.carriage.check.${note}`)}</span>}
        {status && <span className="cc-status">✓ {status}</span>}
        <Tap className="cc-open" aria-expanded="false" onTap={() => { haptic.tick(); setNote(null); setOpen(true); }}>
          {t(mine ? "route.carriage.check.again" : "route.carriage.check.open")}
        </Tap>
      </span>
    );
  }
  return (
    <span className="cc cc-panel" role="group" aria-label={t("route.carriage.check.open")}>
      <span className="cc-ask">{ask}</span>
      {note === "failed" && <span className="cc-note failed" role="status">{t("route.carriage.check.failed")}</span>}
      {own && (
        <span className="cc-row">
          <Tap className="cc-btn right" onTap={() => send("right")}>{t("route.carriage.check.right")}</Tap>
          <Tap className="cc-btn wrong" onTap={() => send("wrong")}>{t("route.carriage.check.wrong")}</Tap>
        </span>
      )}
      <span className="cc-label">{t(own ? "route.carriage.check.atCar" : "route.carriage.check.atCarOther")}</span>
      {/* Laid out like the train above it: the front (car 1) on the right. */}
      <span className="cc-cars">
        {Array.from({ length: cars }, (_, i) => cars - i).map((n) => (
          <Tap key={n} className={`cc-car${own && c.car === n ? " shown" : ""}`} aria-label={t("route.carriage.check.carN", { n })}
            onTap={() => send("car", n)}>{n}</Tap>
        ))}
      </span>
      <span className="cc-ends" aria-hidden="true"><span>{t("route.carriage.check.rear")}</span><span>{t("route.carriage.check.front")} ▸</span></span>
      <span className="cc-for">
        {t("route.carriage.check.lookingFor", { what })}{" "}
        {!other && (c.check_targets || []).length > 1 && (
          <Tap className="cc-link" aria-expanded="false" onTap={() => setOther(true)}>{t("route.carriage.check.other")}</Tap>
        )}
      </span>
      {other && (
        <span className="cc-targets">
          {(c.check_targets || []).map((x) => (
            <Tap key={x.key} className={`cc-target${(target ? target.key : c.target_key) === x.key ? " on" : ""}`}
              aria-pressed={(target ? target.key : c.target_key) === x.key ? "true" : "false"}
              onTap={() => { haptic.tick(); setTarget(x.key === c.target_key ? null : x); }}>{targetName(t, x)}</Tap>
          ))}
        </span>
      )}
      <Tap className="cc-link cc-close" onTap={() => { setOpen(false); setOther(false); setTarget(null); }}>{t("route.carriage.check.close")}</Tap>
    </span>
  );
}

export default function CarriageHint({ l }) {
  const t = useT();
  const c = l.carriage;
  useEffect(() => { if (c) flushPending(); }, [c]);
  if (!c) return null;
  // The planner says what the advice was estimated from (Albert's 3D model or his drawing of the station),
  // and what checks on the platform said about it. An estimate (a station without a walking graph: a likely
  // zone from where its street exits are on the map) is worded and drawn softer, and its tooltip says so.
  const ck = c.checked;
  const detail = carriageDetail(c) + (c.basis && !c.estimated ? ` ${c.basis}.` : "")
    + (ck && ck.status === "zone" ? t("route.carriage.check.heldBack") : "")
    + (ck && ck.status === "confirmed" ? t("route.carriage.check.confirmedNote", { n: ck.right }) : "");
  return (
    <>
      <span className={`ch${c.weak ? " weak" : ""}${c.estimated ? " estimated" : ""}`} tabIndex={0} aria-label={`${carriageText(c)}. ${detail}`}
        onMouseMove={(e) => showTip(detail, e)} onMouseLeave={hideTip} onBlur={hideTip}>
        <TrainBar c={c} /><span>{carriageText(c)}{c.weak ? t("route.carriage.weakTag") : ""}</span>
      </span>
      {c.station_key && c.target_key && <Check key={`${c.station_key}|${c.direction}|${c.target_key}`} c={c} />}
    </>
  );
}
