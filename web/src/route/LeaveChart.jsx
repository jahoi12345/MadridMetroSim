// "When should I leave?" for an arrive-by plan: each top option's chance of arriving by the deadline against
// the minute you leave (the server re-simulates the option at every minute with the same random runs, so the
// curve is smooth and steps where a timetabled train is missed: routing/leave.py), and the latest time to
// leave for a chosen chance (80/90/95/99%). Options 1-3 keep one colour each here and on their cards' edge
// (leave.css). Plain SVG drawn at the container's pixel width so the labels stay 11px on a phone.
import { useLayoutEffect, useRef, useState } from "react";
import { hideTip, showTip } from "../lib/tooltip.jsx";
import { selectOption, useRoute } from "./routeStore.js";
import { fmtClock, fmtNum, fmtPct } from "../lib/i18n.js";
import { useT } from "../lib/useT.js";
import { summaryText } from "./legLabels.js";
import "./leave.css";

const clock = (ts) => fmtClock(ts);
const pct = (p) => fmtPct(p);
const pctK = (k) => fmtPct(k / 100); // a target in whole percent
const TARGETS = [80, 90, 95, 99];
let lastTarget = 95; // kept across plans while the page is open

const H = 150, M = { l: 36, r: 12, t: 10, b: 24 };

function useWidth() {
  const ref = useRef(null);
  const [w, setW] = useState(340);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return undefined;
    const ro = new ResizeObserver(([e]) => setW(Math.max(220, Math.round(e.contentRect.width))));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, w];
}

// The chance at leave time ts on one option's curve (its points are a minute apart), or null off its ends.
function chanceAt(c, ts) {
  const i = c.times.findIndex((t) => t >= ts - 1);
  if (i < 0 || (i === 0 && c.times[0] > ts + 1)) return null;
  return c.on_time[i];
}

export default function LeaveChart({ res }) {
  const t = useT();
  const selected = useRoute((s) => s.selected);
  const [target, setTargetState] = useState(lastTarget);
  const setTarget = (t) => { lastTarget = t; setTargetState(t); };
  const [box, W] = useWidth();
  const [hover, setHover] = useState(null);
  const opts = res.itineraries.map((it, i) => ({ it, i, c: it.leave_curve })).filter((o) => o.c && o.c.times.length > 1);
  if (!opts.length) return null;

  const best = res.leave_curve?.best || {};
  const pick = best[target], other = target === 80 ? 95 : 80, alt = best[other];
  const many = opts.length > 1;
  const name = (i) => (res.itineraries[i]?.summary
    ? t("route.leave.optionNamed", { n: i + 1, summary: summaryText(res.itineraries[i].summary) }) : t("route.leave.option", { n: i + 1 }));

  // Scales: leave times across every curve, chance 0-100%.
  const lo = Math.min(...opts.map((o) => o.c.times[0])), hi = Math.max(...opts.map((o) => o.c.times[o.c.times.length - 1]));
  const x = (ts) => M.l + ((W - M.l - M.r) * (ts - lo)) / Math.max(60, hi - lo);
  const y = (p) => M.t + (H - M.t - M.b) * (1 - p);
  const stepMin = [5, 10, 15, 20, 30].find((m) => (hi - lo) / 60 / m <= Math.max(2, Math.floor((W - M.l - M.r) / 64))) ?? 60;
  const ticks = [];
  for (let t = Math.ceil(lo / (stepMin * 60)) * stepMin * 60; t <= hi; t += stepMin * 60) ticks.push(t);

  const tip = (e) => {
    const r = e.currentTarget.getBoundingClientRect();
    const px = e.clientX - r.left;
    const ts = Math.round((lo + ((px - M.l) / Math.max(1, W - M.l - M.r)) * (hi - lo)) / 60) * 60;
    if (ts < lo - 30 || ts > hi + 30) { hideTip(); setHover(null); return; }
    setHover(ts);
    const rows = opts.map((o) => {
      const p = chanceAt(o.c, ts);
      return p == null ? "" : `<br><span class="lv-key lv-c${o.i}"></span>`
        + t("route.leave.tipOnTime", { opt: many ? t("route.leave.tipOption", { n: o.i + 1 }) : "", pct: `<b>${pct(p)}</b>` });
    }).join("");
    showTip(`<b>${t("route.leave.tipLeave", { clock: clock(ts) })}</b>${rows}`, e);
  };

  const summary = t("route.leave.summary", { by: clock(res.arrive_by), lo: clock(lo), hi: clock(hi) })
    + opts.map((o) => `${name(o.i)}: ` + TARGETS.map((k) => (o.c.leave_by[k]
      ? t("route.leave.item", { pct: pctK(k), clock: clock(o.c.leave_by[k]) })
      : t("route.leave.itemBefore", { pct: pctK(k), clock: clock(o.c.times[0]) }))).join(", ")).join("; ") + ".";

  return (
    <section className="lv" aria-labelledby="lv-title">
      <div className="lv-top">
        <h3 id="lv-title">{t("route.leave.title")}</h3>
        <div className="seg sm lv-seg" role="radiogroup" aria-label={t("route.leave.chance")} style={{ "--n": TARGETS.length, "--i": TARGETS.indexOf(target) }}>
          <span className="seg-pill" aria-hidden="true" />
          {TARGETS.map((k) => (
            <label key={k}><input type="radio" name="lv-target" value={k} checked={target === k} onChange={() => setTarget(k)} /><span>{pctK(k)}</span></label>
          ))}
        </div>
      </div>
      <p className="lv-rec" aria-live="polite">
        {pick ? <>{t("route.leave.rec", { clock: <b>{clock(pick.leave)}</b>, pct: pctK(target) })}{many && <span className="lv-with">{t("route.leave.recOption", { n: pick.option + 1 })}</span>}</>
          : t("route.leave.none", { pct: pctK(target) })}
        {alt && <span className="lv-alt">{t("route.leave.alt", { clock: clock(alt.leave), pct: pctK(other) })}{many && pick && alt.option !== pick.option ? t("route.leave.recOption", { n: alt.option + 1 }) : ""}</span>}
      </p>
      <div className="lv-plot" ref={box}>
        <svg width={W} height={H} role="img" aria-label={summary} onPointerMove={tip} onPointerDown={tip}
          onPointerLeave={() => { hideTip(); setHover(null); }}>
          {[0, 0.5, 1].map((p) => (
            <g key={p}>
              <line className={p ? "lv-grid" : "lv-axis"} x1={M.l} x2={W - M.r} y1={y(p)} y2={y(p)} />
              <text x={M.l - 6} y={y(p)} dy="0.35em" textAnchor="end">{pct(p)}</text>
            </g>
          ))}
          {ticks.map((t) => (
            <g key={t}>
              <line className="lv-grid" x1={x(t)} x2={x(t)} y1={M.t} y2={H - M.b} />
              <text x={x(t)} y={H - M.b + 15} textAnchor="middle">{clock(t)}</text>
            </g>
          ))}
          <line className="lv-target" x1={M.l} x2={W - M.r} y1={y(target / 100)} y2={y(target / 100)} />
          {hover != null && <line className="lv-cross" x1={x(hover)} x2={x(hover)} y1={M.t} y2={H - M.b} />}
          {opts.slice().sort((a, b) => (a.i === selected) - (b.i === selected)).map((o) => {
            const d = o.c.times.map((t, k) => `${k ? "L" : "M"}${x(t).toFixed(1)},${y(o.c.on_time[k]).toFixed(1)}`).join("");
            const at = o.c.leave_by[target];
            return (
              <g key={o.i} className={`lv-c${o.i}${o.i === selected || !many ? " sel" : ""}`}>
                <path className="lv-line" d={d} />
                {at != null && <circle className="lv-dot" cx={x(at)} cy={y(chanceAt(o.c, at))} r={o.i === pick?.option ? 4.5 : 3} />}
              </g>
            );
          })}
          {pick && (() => {
            // Up and to the right of its dot: above the latest curve, so clear of every line (left of it near the edge).
            const cx = x(pick.leave), right = cx < W - M.r - 44;
            return <text className="lv-label" x={cx + (right ? 7 : -7)} y={y(target / 100) - 7} textAnchor={right ? "start" : "end"}>{clock(pick.leave)}</text>;
          })()}
        </svg>
      </div>
      {many && (
        <div className="lv-legend">
          {opts.map((o) => (
            <button key={o.i} className={o.i === selected ? "sel" : ""} aria-pressed={o.i === selected} onClick={() => selectOption(o.i)}>
              <span className={`lv-key lv-c${o.i}`} aria-hidden="true" />{o.i + 1}. {summaryText(o.it.summary)}
            </button>
          ))}
        </div>
      )}
      <details className="lv-table">
        <summary>{t("route.leave.table")}</summary>
        <table>
          <thead><tr><th scope="col">{t("route.leave.colOption")}</th>{TARGETS.map((k) => <th scope="col" key={k}>{pctK(k)}</th>)}</tr></thead>
          <tbody>
            {opts.map((o) => (
              <tr key={o.i}><th scope="row">{o.i + 1}. {summaryText(o.it.summary)}</th>
                {TARGETS.map((k) => <td key={k}>{o.c.leave_by[k] ? clock(o.c.leave_by[k]) : t("route.leave.earlier")}</td>)}</tr>
            ))}
          </tbody>
        </table>
        <p className="meta">{t("route.leave.tableNote", { by: clock(res.arrive_by), n: fmtNum(res.leave_curve?.runs ?? 1000) })}</p>
      </details>
    </section>
  );
}
