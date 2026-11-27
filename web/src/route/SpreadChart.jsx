// The spread of arrival times on a route option card: the Monte Carlo histogram (sim.histogram: 24 bins
// over trip minutes) drawn as clock times of arrival, so a route that is usually quick but sometimes very
// slow looks different from a steady one. Every card of one plan shares one scale (spreadScale), and bar
// heights are trips per minute on a shared axis too, so a steady route is a tall narrow peak and an
// unreliable one a low wide smear. For arrive-by plans the deadline is a line and arrivals after it are
// tinted. Plain SVG stretched to the card's width (no text inside it, strokes don't scale).
import { useId } from "react";
import { hideTip, showTip } from "../lib/tooltip.jsx";
import { fmtClock, fmtNum, fmtPct } from "../lib/i18n.js";
import { useT } from "../lib/useT.js";
import "./spread.css";

const VB = 1000; // viewBox width; x is stretched to the card, y is real pixels
const H = 34, BASE = 24; // bars from 0 to BASE, the p10-p90 band just under it

// Same clock as the rest of the card (RouteTab's clockOf), so the deadline reads as in the header.
const clock = (ts) => fmtClock(ts);

// The simulation's start: arrive_p50 is depart + p50 minutes (p50 rounded to 0.1 min, so within 3 s).
const departOf = (s) => s.arrive_p50 - s.p50 * 60;

// The p-quantile (0..1) of trip minutes from the histogram, interpolating inside the bin.
function histQuantile({ counts, edges }, p) {
  const total = counts.reduce((a, c) => a + c, 0);
  let seen = 0;
  for (let i = 0; i < counts.length; i++) {
    if (counts[i] && seen + counts[i] >= p * total) return edges[i] + ((p * total - seen) / counts[i]) * (edges[i + 1] - edges[i]);
    seen += counts[i];
  }
  return edges[edges.length - 1];
}

const hasHist = (s) => s.histogram && s.histogram.counts?.length && s.histogram.edges?.length === s.histogram.counts.length + 1;

// One scale for the cards being compared: arrival clock times from the earliest 1st percentile to the
// latest 99th (so one freak run doesn't squash everything), widened to show the deadline, at least 10 min.
export function spreadScale(its, deadline = null) {
  let lo = Infinity, hi = -Infinity, peak = 0;
  for (const it of its) {
    const s = it.sim, t0 = departOf(s);
    if (hasHist(s)) {
      lo = Math.min(lo, t0 + histQuantile(s.histogram, 0.01) * 60);
      hi = Math.max(hi, t0 + histQuantile(s.histogram, 0.99) * 60);
      const { counts, edges } = s.histogram, n = counts.reduce((a, c) => a + c, 0) || 1;
      counts.forEach((c, i) => { peak = Math.max(peak, c / n / Math.max(1e-6, edges[i + 1] - edges[i])); });
    } else {
      lo = Math.min(lo, t0 + s.p10 * 60);
      hi = Math.max(hi, t0 + s.p90 * 60);
    }
  }
  if (deadline) { lo = Math.min(lo, deadline - 120); hi = Math.max(hi, deadline + 120); }
  if (hi - lo < 600) { const mid = (lo + hi) / 2; lo = mid - 300; hi = mid + 300; }
  const pad = (hi - lo) * 0.03;
  return { lo: lo - pad, hi: hi + pad, peak: peak || 1, deadline };
}

// Faint clock gridlines: the smallest round step that gives at most 6 lines.
function gridTimes(lo, hi) {
  const step = [5, 10, 15, 30, 60, 120].find((m) => (hi - lo) / 60 / m <= 6) ?? 240;
  const out = [];
  for (let t = Math.ceil(lo / (step * 60)) * step * 60; t < hi; t += step * 60) out.push(t);
  return out;
}

export default function SpreadChart({ it, scale }) {
  const t = useT();
  const id = useId().replace(/:/g, "");
  const s = it.sim, t0 = departOf(s), { lo, hi, peak, deadline } = scale;
  const x = (ts) => (VB * (Math.min(hi, Math.max(lo, ts)) - lo)) / (hi - lo);
  const at = (min) => t0 + min * 60;
  const p10 = at(s.p10), p50 = at(s.p50), p90 = at(s.p90);

  const bars = [];
  let tail = 0, late = null;
  if (hasHist(s)) {
    const { counts, edges } = s.histogram, n = counts.reduce((a, c) => a + c, 0) || 1;
    counts.forEach((c, i) => {
      const a = at(edges[i]), b = at(edges[i + 1]);
      if (a >= hi) { tail += c; return; }
      if (!c || b <= lo) return;
      const h = Math.max(1.5, (BASE - 2) * (c / n / Math.max(1e-6, edges[i + 1] - edges[i])) / peak);
      bars.push({ x: x(a), w: Math.max(1, x(b) - x(a)), h });
    });
    tail /= n;
  }
  if (deadline && s.on_time != null) late = 1 - s.on_time;
  const dx = deadline ? x(deadline) : null;

  const pct = (v) => fmtPct(v);
  const runs = fmtNum(s.runs);
  const q = { p10: clock(p10), p50: clock(p50), p90: clock(p90) };
  const summary = t("route.spread.summary", { n: runs, ...q })
    + (late != null ? t("route.spread.summaryLate", { pct: pct(late), clock: clock(deadline) }) : "");
  const tip = (e) => {
    const r = e.currentTarget.getBoundingClientRect();
    const ts = lo + ((e.clientX - r.left) / Math.max(1, r.width)) * (hi - lo);
    let bin = "";
    if (hasHist(s)) {
      const { counts, edges } = s.histogram, n = counts.reduce((a, c) => a + c, 0) || 1;
      const i = edges.findIndex((m, k) => k < counts.length && ts >= at(m) && ts < at(edges[k + 1]));
      if (i >= 0) bin = `<br>${t("route.spread.tipBin", { pct: pct(counts[i] / n), a: clock(at(edges[i])), b: clock(at(edges[i + 1])) })}`;
    }
    showTip(`<b>${t("route.spread.tipHead", { n: runs })}</b><br>`
      + t("route.spread.tipLine", q)
      + (late != null ? `<br>${t("route.spread.tipLate", { pct: pct(late), clock: clock(deadline) })}` : "")
      + (tail >= 0.005 ? `<br>${t("route.spread.tipTail", { pct: pct(tail) })}` : "")
      + `${bin}<br>${t("route.spread.sameScale")}`, e);
  };

  return (
    <div className="rt-arr" onMouseMove={tip} onMouseLeave={hideTip}>
      <svg className="rt-arr-chart" viewBox={`0 0 ${VB} ${H}`} preserveAspectRatio="none" role="img" aria-label={summary}>
        <defs>
          {dx != null && <>
            <clipPath id={`${id}e`}><rect x={0} y={0} width={dx} height={H} /></clipPath>
            <clipPath id={`${id}l`}><rect x={dx} y={0} width={VB - dx} height={H} /></clipPath>
          </>}
        </defs>
        {dx != null && <rect className="rt-arr-late" x={dx} y={0} width={VB - dx} height={BASE} />}
        {gridTimes(lo, hi).map((t) => <line key={t} className="rt-arr-grid" x1={x(t)} x2={x(t)} y1={0} y2={BASE} />)}
        {(dx != null ? ["e", "l"] : [""]).map((part) => (
          <g key={part} className={part === "l" ? "rt-arr-bars late" : "rt-arr-bars"} clipPath={part ? `url(#${id}${part})` : undefined}>
            {bars.map((b, i) => <rect key={i} x={b.x} y={BASE - b.h} width={b.w} height={b.h} />)}
          </g>
        ))}
        <line className="rt-arr-base" x1={0} x2={VB} y1={BASE + 0.5} y2={BASE + 0.5} />
        <line className="rt-arr-band" x1={x(p10)} x2={Math.max(x(p90), x(p10) + 4)} y1={BASE + 5} y2={BASE + 5} />
        {[p10, p90].map((t, i) => <line key={i} className="rt-arr-q" x1={x(t)} x2={x(t)} y1={BASE + 2} y2={BASE + 8} />)}
        <line className="rt-arr-p50" x1={x(p50)} x2={x(p50)} y1={1} y2={H - 1} />
        {dx != null && <line className="rt-arr-deadline" x1={dx} x2={dx} y1={0} y2={H} />}
        {tail >= 0.005 && <path className="rt-arr-tail" d={`M${VB - 10},${BASE - 9} L${VB - 2},${BASE - 5} L${VB - 10},${BASE - 1}`} />}
      </svg>
      <div className="rt-arr-text" aria-hidden="true">
        <span>{t("route.spread.label")}</span>
        <span>{t("route.spread.text", { p50: <b>{clock(p50)}</b>, p90: <b>{clock(p90)}</b> })}</span>
      </div>
    </div>
  );
}
