// Plain SVG charts for the Reliability tab. Drawn at the container's real pixel width (not a scaled
// viewBox) so tick labels stay 11px on a phone. No smoothing and no animation: straight segments
// between the hours we have, flat tints, one hue per chart (the line's colour).
import { useLayoutEffect, useRef, useState } from "react";
import { fmtMin } from "../lib/format.js";
import { hideTip, showTip } from "../lib/tooltip.jsx";
import { fmtNum, t } from "../lib/i18n.js";
import { useT } from "../lib/useT.js";

// Track an element's width so the SVG can be drawn 1:1 in CSS pixels.
function useWidth(fallback = 360) {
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

// Round y ticks: 3–4 equal steps of 1/2/2.5/5 × 10^k whose top is at or above the max.
// `integer` keeps count axes from showing 0.25 steps.
function niceTicks(max, integer = false) {
  if (!(max > 0)) return [0];
  const raw = max / 4, p = 10 ** Math.floor(Math.log10(raw));
  let step = [1, 2, 2.5, 5, 10].map((m) => m * p).find((c) => Math.ceil(max / c - 1e-9) <= 4);
  if (integer) step = Math.max(1, Math.ceil(step));
  const n = Math.max(1, Math.ceil(max / step - 1e-9));
  return Array.from({ length: n + 1 }, (_, i) => +(i * step).toFixed(6));
}

// Approximate text width at 11px, enough to keep labels apart.
const textW = (s) => s.length * 6.1;

// Faint horizontal gridlines; the zero line is a step stronger so an empty chart still shows its base.
// Labels sit in the left margin, centred on their line, never on it.
function YGrid({ ticks, y, m, W, label }) {
  return ticks.map((t, i) => (
    <g key={t}>
      <line x1={m.l} x2={W - m.r} y1={y(t)} y2={y(t)} className={i ? "gridline" : "axis"} />
      <text x={m.l - 6} y={y(t)} dy="0.35em" textAnchor="end">{label(t)}</text>
    </g>
  ));
}

// Bars with at most a 2px rounded top, square at the baseline.
function barPath(x, y, w, h, r = 2) {
  r = Math.min(r, w / 2, h);
  return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
}

// Place one or two top labels next to their reference lines without overlapping each other or the
// chart edges: each prefers one side of its line, flips at the edge, and drops to a second row if the
// two still collide.
function placeLabels(items, left, right) {
  const placed = [];
  for (const it of items) {
    const w = textW(it.text);
    let anchor = it.prefer, x = it.prefer === "end" ? it.x - 4 : it.x + 4;
    if (anchor === "start" && x + w > right) { anchor = "end"; x = it.x - 4; }
    if (anchor === "end" && x - w < left) { anchor = "start"; x = it.x + 4; }
    const box = anchor === "start" ? [x, x + w] : [x - w, x];
    const row = placed.some((p) => p.row === 0 && box[0] < p.box[1] + 6 && box[1] > p.box[0] - 6) ? 1 : 0;
    placed.push({ ...it, anchor, tx: x, box, row });
  }
  return placed;
}

// How each chart kind bins and words itself. "gaps" (Metro, buses) is 30 s bars, the last bin (59) holding
// everything ≥ 29.5 min; "lateness" (Cercanías) is 1 min bars, the last (15) holding 15 min or more, and always
// 16 bars wide.
// Texts from rel.chart.<gaps|lateness>.
const fix1 = (v) => fmtNum(v, { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const HIST_KINDS = {
  gaps: {
    binS: 30, lastBin: 59, minBars: 8, unit: () => t("rel.chart.gaps.unit"), none: () => t("rel.chart.gaps.none"),
    median: (v) => t("rel.chart.gaps.median", { v: fmtMin(v) }),
    p90: (v) => t("rel.chart.gaps.p90", { v: fmtMin(v) }),
    aria: (n) => t("rel.chart.gaps.aria", { n: fmtNum(n) }),
    range: (i, last) => (last ? t("rel.chart.gaps.last") : t("rel.chart.gaps.range", { a: fix1(i * 0.5), b: fix1((i + 1) * 0.5) })),
  },
  lateness: {
    binS: 60, lastBin: 15, minBars: 16, unit: () => t("rel.chart.lateness.unit"), none: () => t("rel.chart.lateness.none"),
    median: (v) => t("rel.chart.lateness.median", { v: fmtMin(v) }),
    p90: (v) => t("rel.chart.lateness.p90", { v: fmtMin(v) }),
    aria: (n) => t("rel.chart.lateness.aria", { n: fmtNum(n) }),
    range: (i, last) => (last ? t("rel.chart.lateness.last") : t("rel.chart.lateness.range", { a: i, b: i + 1 })),
  },
};

// Buses read like trains' gaps; only what a screen reader is told differs.
HIST_KINDS.buses = { ...HIST_KINDS.gaps, aria: (n) => t("rel.chart.gaps.ariaBuses", { n: fmtNum(n) }) };

export function Histogram({ bins, color, median, p90, kind = "gaps" }) {
  useT(); // re-render in a new language
  const k = HIST_KINDS[kind];
  const [wrap, W] = useWidth();
  const H = 190, m = { l: 34, r: 10, t: 34, b: 24 };
  const BIN = k.binS; // seconds per bar, as the API bins them
  const maxBin = Math.max(...bins.map((b) => b.bin_start_s / BIN), 0);
  const nBins = Math.min(Math.max(maxBin + 1, k.minBars), k.lastBin + 1);
  const counts = Array(nBins).fill(0);
  for (const b of bins) if (b.bin_start_s / BIN < nBins) counts[b.bin_start_s / BIN] = b.count;
  const total = counts.reduce((a, c) => a + c, 0);
  const ticks = niceTicks(Math.max(...counts), true);
  const ymax = ticks[ticks.length - 1] || 1;
  const iw = W - m.l - m.r, ih = H - m.t - m.b, bw = iw / nBins;
  const y = (c) => m.t + ih - (ih * c) / ymax;
  const xs = (sec) => m.l + (sec / BIN) * bw; // a gap length in seconds → x
  const gap = bw > 5 ? 1 : 0; // a hairline between bars when they're wide enough to keep it

  // 4–7 minute labels: the smallest round step that keeps them ≤ 7 and ≥ 34px apart.
  const mins = (nBins * BIN) / 60;
  const step = [1, 2, 5, 10, 15].find((s) => mins / s <= 6 && (iw * s) / mins >= 34) ?? 15;
  const xt = [];
  for (let v = 0; v <= mins + 1e-9; v += step) xt.push(v);

  const [hover, setHover] = useState(null);
  const refs = total && median != null ? placeLabels([
    { key: "med", x: xs(median), text: k.median(median), prefer: "end" },
    ...(p90 != null ? [{ key: "p90", x: xs(p90), text: k.p90(p90), prefer: "start" }] : []),
  ], 0, W) : [];

  return (
    <div ref={wrap} className="rel-chart">
      <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} className="chart" role="img"
        aria-label={k.aria(total)} onMouseLeave={() => { setHover(null); hideTip(); }}>
        <YGrid ticks={ticks.length > 1 ? ticks : [0]} y={y} m={m} W={W} label={(v) => fmtNum(v)} />
        {hover != null && <rect className="rel-hover" x={m.l + hover * bw} y={m.t} width={bw} height={ih} />}
        {counts.map((c, i) => c > 0 && (
          <path key={i} d={barPath(m.l + i * bw + gap / 2, y(c), Math.max(bw - gap, 1), y(0) - y(c))} fill={color} />
        ))}
        {refs.map((r) => (
          <g key={r.key} className="rel-ref">
            <line x1={r.x} x2={r.x} y1={r.row ? 26 : 12} y2={m.t + ih} />
            <text x={r.tx} y={r.row ? 26 : 12} dy="0.35em" textAnchor={r.anchor}>{r.text}</text>
          </g>
        ))}
        {!total && <text className="rel-none" x={m.l + iw / 2} y={m.t + ih / 2} textAnchor="middle">{k.none()}</text>}
        {xt.map((v, i) => {
          const last = i === xt.length - 1, tx = xs(v * 60);
          const anchor = last && tx + 24 > W ? "end" : "middle";
          return <text key={v} x={anchor === "end" ? W - m.r : tx} y={H - 6} textAnchor={anchor}>{last ? t("rel.chart.min", { v }) : v}</text>;
        })}
        {/* One hit area per bin: highlight it and give the plain count. */}
        {counts.map((c, i) => (
          <rect key={i} x={m.l + i * bw} y={m.t} width={bw} height={ih} fill="transparent"
            onMouseMove={(e) => {
              setHover(i);
              showTip(`${k.range(i, i === k.lastBin)}<br><b>${fmtNum(c)}</b> ${k.unit()}`, e);
            }} />
        ))}
      </svg>
    </div>
  );
}

const hh = (h) => `${String(h % 24).padStart(2, "0")}:00`;

// Split hours into runs of consecutive hours so a missing hour breaks the line instead of being
// bridged by a straight segment that was never measured.
function runs(pts, ok, order) {
  const out = [];
  let cur = [];
  for (const p of pts) {
    if (!ok(p)) { if (cur.length) out.push(cur); cur = []; continue; }
    if (cur.length && order(p.hour) !== order(cur[cur.length - 1].hour) + 1) { out.push(cur); cur = []; }
    cur.push(p);
  }
  if (cur.length) out.push(cur);
  return out;
}

// "gaps" draws the timetable series and says what a train gap was; "lateness" has no timetable series.
const HOURLY_KINDS = {
  gaps: {
    aria: () => t("rel.chart.hourly.aria"), schedule: true,
    tip: (p) => `<b>${hh(p.hour)}–${hh(p.hour + 1)}</b><br>
      ${t("rel.chart.hourly.usually", { median: fmtMin(p.median), p10: fmtMin(p.p10), p90: fmtMin(p.p90) })}<br>
      ${t("rel.chart.hourly.tt", { tt: p.scheduled_s ? t("rel.chart.min", { v: fmtMin(p.scheduled_s) }) : "–", n: fmtNum(p.n) })}`,
  },
  lateness: {
    aria: () => t("rel.chart.hourly.ariaLate"), schedule: false,
    tip: (p) => `<b>${hh(p.hour)}–${hh(p.hour + 1)}</b><br>
      ${t("rel.chart.hourly.typically", { median: fmtMin(p.median), p10: fmtMin(p.p10), p90: fmtMin(p.p90) })}<br>
      ${t("rel.chart.hourly.stops", { n: fmtNum(p.n) })}`,
  },
};

HOURLY_KINDS.buses = { ...HOURLY_KINDS.gaps, aria: () => t("rel.chart.hourly.ariaBuses") };

export function Hourly({ hourly, color, kind = "gaps" }) {
  useT(); // re-render in a new language
  const k = HOURLY_KINDS[kind];
  const [wrap, W] = useWidth();
  const svg = useRef(null);
  const H = 196, m = { l: 34, r: 12, t: 20, b: 24 };
  const iw = W - m.l - m.r, ih = H - m.t - m.b;
  const order = (hr) => (hr - 5 + 24) % 24; // the service day: 05:00 .. 02:00 on the axis
  const x = (hr) => m.l + (iw * order(hr)) / 21;
  const pts = hourly.filter((h) => order(h.hour) <= 21).sort((a, b) => order(a.hour) - order(b.hour));
  const ticks = niceTicks(Math.max(0, ...pts.map((h) => Math.max(h.p90 ?? 0, h.scheduled_s || 0))) / 60);
  const ymax = ticks[ticks.length - 1] || 1;
  const y = (sec) => m.t + ih - (ih * sec) / 60 / ymax;
  const segs = runs(pts, (p) => p.median != null, order);
  const sched = k.schedule ? runs(pts, (p) => p.scheduled_s, order) : [];
  const [cross, setCross] = useState(null); // the hovered hour's point, or null

  // "now": a light marker at the current time of day, when it falls inside the service day.
  const d = new Date(), nowH = d.getHours() + d.getMinutes() / 60;
  const nowX = order(Math.floor(nowH)) <= 20 ? m.l + (iw * (order(Math.floor(nowH)) + (nowH % 1))) / 21 : null;

  const lastSched = sched.length ? sched[sched.length - 1].at(-1) : null;

  const move = (e) => {
    if (!pts.length) return;
    const r = svg.current.getBoundingClientRect();
    const px = e.clientX - r.left;
    const p = pts.reduce((best, q) => (Math.abs(x(q.hour) - px) < Math.abs(x(best.hour) - px) ? q : best), pts[0]);
    setCross(p);
    showTip(k.tip(p), e);
  };

  return (
    <div ref={wrap} className="rel-chart">
      <svg ref={svg} width={W} height={H} viewBox={`0 0 ${W} ${H}`} className="chart" role="img" aria-label={k.aria()}>
        <YGrid ticks={ticks} y={(v) => y(v * 60)} m={m} W={W} label={(v) => fmtNum(+v.toFixed(1))} />
        <text x={m.l - 6} y={8} dy="0.35em" textAnchor="end">{t("rel.chart.minUnit")}</text>
        {nowX != null && (
          <g className="rel-now">
            <line x1={nowX} x2={nowX} y1={m.t} y2={m.t + ih} />
            <text x={nowX} y={8} dy="0.35em" textAnchor="middle">{t("rel.chart.now")}</text>
          </g>
        )}
        {[6, 9, 12, 15, 18, 21, 0].map((hr) => (
          <text key={hr} x={x(hr)} y={H - 6} textAnchor="middle">{hh(hr)}</text>
        ))}
        {/* The middle 8 in 10 gaps, a flat tint of the line's colour. */}
        {segs.filter((s) => s.length > 1).map((s, i) => (
          <polygon key={i} fill={color} fillOpacity={0.14}
            points={s.map((p) => `${x(p.hour)},${y(p.p90)}`).concat([...s].reverse().map((p) => `${x(p.hour)},${y(p.p10)}`)).join(" ")} />
        ))}
        {sched.map((s, i) => (s.length > 1
          ? <polyline key={i} className="rel-sched" points={s.map((p) => `${x(p.hour)},${y(p.scheduled_s)}`).join(" ")} />
          : <line key={i} className="rel-sched" x1={x(s[0].hour) - 4} x2={x(s[0].hour) + 4} y1={y(s[0].scheduled_s)} y2={y(s[0].scheduled_s)} />))}
        {segs.map((s, i) => (s.length > 1
          ? <polyline key={i} points={s.map((p) => `${x(p.hour)},${y(p.median)}`).join(" ")} fill="none" stroke={color} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
          : <circle key={i} cx={x(s[0].hour)} cy={y(s[0].median)} r={2.5} fill={color} />))}
        {/* Name the timetable at its end rather than in a legend; the halo keeps it readable over the band. */}
        {lastSched && (
          <text className="rel-sched-label" x={Math.min(x(lastSched.hour), W - m.r)} y={y(lastSched.scheduled_s) - 7}
            textAnchor={x(lastSched.hour) > W - m.r - 60 ? "end" : "start"}>{t("rel.chart.timetable")}</text>
        )}
        {cross && (
          <g pointerEvents="none">
            <line x1={x(cross.hour)} x2={x(cross.hour)} y1={m.t} y2={m.t + ih} className="rel-cross" />
            {cross.median != null && <circle cx={x(cross.hour)} cy={y(cross.median)} r={4} fill={color} stroke="var(--surface)" strokeWidth={2} />}
          </g>
        )}
        <rect x={m.l} y={m.t} width={iw} height={ih} fill="transparent" onMouseMove={move} onMouseLeave={() => { setCross(null); hideTip(); }} />
      </svg>
    </div>
  );
}
