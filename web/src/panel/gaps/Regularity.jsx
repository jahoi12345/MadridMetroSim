// "Best and worst times to travel": one line's regularity by day type × service hour, from /api/regularity.
// Colour is a 5-step blue ramp (the coverage grid's --seq tokens) cut at the quintiles of the cells shown, so it
// always spans this line's best to worst hour; darker is worse. Cells with too few samples are hatched.
import { useEffect, useState } from "react";
import { getJSON } from "../../lib/api.js";
import { esc, fmtMin } from "../../lib/format.js";
import { hideTip, showTip } from "../../lib/tooltip.jsx";
import { fmtNum, fmtPct, t } from "../../lib/i18n.js";
import { useT } from "../../lib/useT.js";
import { fix2 } from "./shared.jsx";

const dayLabel = (dt) => t(`rel.rx.day.${dt}`);
const dayShort = (dt) => t(`rel.rx.dayShort.${dt}`);
const hh = (h) => String(h % 24).padStart(2, "0");
const pct = (x) => fmtPct(x);
const minutes = (v) => t("rel.chart.min", { v: fmtMin(v) });

// What each mode can colour by. `fmt` prints a value, `lead` words it in the best/worst sentence, `about` says
// what the colour shows ("what": trains or buses). Labels come from rel.rx.metric.<key>.
const METRICS = {
  gaps: [
    { key: "wait_s", fmt: minutes, leadV: fmtMin },
    { key: "cv", fmt: fix2, leadV: fix2 },
    { key: "p90", fmt: minutes, leadV: fmtMin },
  ],
  lateness: [
    { key: "mean", fmt: minutes, leadV: fmtMin },
    { key: "late5", fmt: pct, leadV: pct },
  ],
};
const label = (m) => t(`rel.rx.metric.${m.key}.label`);
const leadText = (m, v) => t(`rel.rx.metric.${m.key}.lead`, { v: m.leadV(v) });
const about = (m, what) => t(`rel.rx.metric.${m.key}.about`, { what });

// The thing each mode counts: a gap between trains or buses, or a Cercanías stop.
const UNIT = { metro: "gap", buses: "gap", cercanias: "stop" };
const units = (unit, n) => t(`rel.rx.unit.${unit}`, { n: fmtNum(n) });

// Four cut points at the 20/40/60/80th percentiles of the values: level 1 (best fifth) .. 5 (worst).
function quintiles(values) {
  const v = [...values].sort((a, b) => a - b);
  const q = (p) => v[Math.min(v.length - 1, Math.floor(p * v.length))];
  return [0.2, 0.4, 0.6, 0.8].map(q);
}
const levelOf = (x, cuts) => 1 + cuts.filter((c) => x > c).length;

function cellTip(c, dt, h, metric, data) {
  const head = `<b>${esc(dayLabel(dt))} ${hh(h)}:00–${hh(h + 1)}:00</b>`;
  const unit = UNIT[data.mode];
  if (!c) return `${head}<br>${t("rel.rx.nothingLogged")}`;
  const count = t("rel.rx.count", { count: units(unit, c.n), days: t("rel.days", { n: c.days }) });
  if (c.sparse) return `${head}<br>${t("rel.rx.sparse", { count, n: data.min_n })}`;
  const lines = data.kind === "gaps"
    ? [t("rel.rx.tipWait", { wait: `<b>${minutes(c.wait_s)}</b>`, gap: fmtMin(c.median) }),
       t("rel.rx.tipGaps", { p90: fmtMin(c.p90), cv: fix2(c.cv) })]
    : [t("rel.rx.tipLate", { mean: `<b>${minutes(c.mean)}</b>`, pct: pct(c.late5) }), t("rel.rx.tipWithin", { p90: fmtMin(c.p90) })];
  if (metric.key !== (data.kind === "gaps" ? "wait_s" : "mean")) lines.unshift(`${label(metric)}: <b>${metric.fmt(c[metric.key])}</b>`);
  return [head, ...lines, count].join("<br>");
}

const where = (c) => `${dayShort(c.day_type)} ${hh(c.hour)}:00`;

function Lead({ cells, metric }) {
  const tr = useT();
  const ranked = cells.filter((c) => !c.sparse).sort((a, b) => a[metric.key] - b[metric.key]);
  if (ranked.length < 4) return null;
  const best = ranked.slice(0, 2), worst = ranked.slice(-2).reverse();
  const say = (cs) => <>{cs.map((c, i) => <span key={i}>{i ? ", " : ""}<b>{where(c)}</b> ({leadText(metric, c[metric.key])})</span>)}</>;
  return <p className="rel-lead">{tr("rel.rx.best", { best: say(best), worst: say(worst) })}</p>;
}

export default function Regularity({ mode, line, hours }) {
  const tr = useT();
  const days = hours >= 720 ? 30 : 14;
  const [state, setState] = useState({ key: null, data: null, error: null });
  const [metricKey, setMetricKey] = useState(null);
  const key = `${mode}|${line}|${days}`;

  useEffect(() => {
    let live = true;
    getJSON(`/api/regularity?mode=${mode}&line=${encodeURIComponent(line)}&days=${days}`)
      .then((data) => live && setState({ key, data, error: null }))
      .catch((err) => live && setState({ key, data: null, error: String(err) }));
    return () => { live = false; };
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps

  if (state.key !== key) return <div className="empty">{tr("rel.loading")}</div>;
  if (state.error) return <div className="err">{state.error}</div>;
  const data = state.data;
  const metrics = METRICS[data.kind];
  const metric = metrics.find((m) => m.key === metricKey) ?? metrics[0];
  const many = tr(`rel.rx.unitMany.${UNIT[mode]}`);
  if (!data.cells.length) {
    return <div className="meta">{tr("rel.rx.nothing", { n: days })}</div>;
  }

  const byKey = new Map(data.cells.map((c) => [`${c.day_type}|${c.hour}`, c]));
  const shown = data.cells.filter((c) => !c.sparse);
  const cuts = quintiles(shown.map((c) => c[metric.key]));
  const col = (h) => data.hours.indexOf(h) + 2; // column 1 holds the row labels
  const allDates = new Set(Object.values(data.dates).flat());
  const thinRows = data.day_types.filter((dt) => data.dates[dt].length === 1).length;

  // Level l holds values up to cuts[l - 1]; the last, everything above cuts[3]. Ties (many equal values) can
  // make two levels print the same bound: the repeat is dropped.
  const legend = [];
  [1, 2, 3, 4, 5].forEach((l) => {
    const text = l < 5 ? `≤ ${metric.fmt(cuts[l - 1])}` : `> ${metric.fmt(cuts[3])}`;
    if (legend.length && legend[legend.length - 1].text === text) return;
    legend.push({ l, text });
  });

  // Hover on desktop, tap on a phone.
  const tip = (e) => {
    const el = e.target.closest(".rx-cell");
    if (!el) return hideTip();
    showTip(cellTip(byKey.get(`${el.dataset.dt}|${el.dataset.h}`), el.dataset.dt, +el.dataset.h, metric, data), e);
  };

  return (
    <div className="rx">
      {metrics.length > 1 && (
        <div className="seg sm rx-metric" role="radiogroup" aria-label={tr("rel.rx.colourBy")}
          style={{ "--n": metrics.length, "--i": metrics.indexOf(metric) }}>
          <span className="seg-pill" aria-hidden="true" />
          {metrics.map((m) => (
            <label key={m.key}>
              <input type="radio" name={`rx-metric-${mode}`} value={m.key} checked={m === metric} onChange={() => setMetricKey(m.key)} />
              <span>{label(m)}</span>
            </label>
          ))}
        </div>
      )}
      <Lead cells={data.cells} metric={metric} />
      <div className="cov rx-grid" style={{ "--cols": data.hours.length }} onMouseLeave={hideTip}
        onMouseMove={tip} onClick={tip}>
        {data.day_types.map((dt, i) => {
          const row = i + 1;
          const n = data.dates[dt].length;
          return [
            <div key={dt} className="cov-label rx-label" style={{ gridArea: `${row} / 1` }}>
              {dayShort(dt)}<small>{n ? tr("rel.days", { n }) : tr("rel.rx.noData")}</small>
            </div>,
            ...data.hours.map((h) => {
              const c = byKey.get(`${dt}|${h}`);
              const cls = !c ? "rx-none" : c.sparse ? "rx-thin" : `lvl-${levelOf(c[metric.key], cuts)}`;
              const text = !c ? tr("rel.rx.cellNothing") : c.sparse ? tr("rel.rx.cellFew", { what: many }) : metric.fmt(c[metric.key]);
              return <div key={`${dt}-${h}`} className={`cov-cell rx-cell ${cls}`} style={{ gridArea: `${row} / ${col(h)}` }}
                data-dt={dt} data-h={h} aria-label={`${dayLabel(dt)} ${hh(h)}:00, ${text}`} />;
            }),
          ];
        })}
        {data.hours.filter((h) => h % 3 === 0).map((h) => (
          <div key={`h${h}`} className="cov-hour" style={{ gridRow: data.day_types.length + 1, gridColumn: `${col(h)} / span 2` }}>{hh(h)}h</div>
        ))}
      </div>
      <div className="cov-legend">
        <span className="meta">{label(metric)}</span>
        {legend.map(({ l, text }) => <span key={l}><i className={`cov-swatch lvl-${l}`} />{text}</span>)}
        <span><i className="cov-swatch rx-thin" />{tr("rel.rx.tooFew")}</span>
      </div>
      <p className="meta rel-note">{tr("rel.rx.note", { about: about(metric, tr(mode === "buses" ? "rel.rx.buses" : "rel.rx.trains")) })}
        {" "}{tr("rel.rx.based", { days: tr("rel.days", { n: allDates.size }), n: days })}{thinRows ? tr("rel.rx.thin", { n: thinRows }) : ""}.
        {" "}{tr("rel.rx.needs", { n: data.min_n, what: many })}
        {data.excluded && (data.excluded.dropout > 0) ? ` ${tr("rel.rx.dropout", { n: data.excluded.dropout })}` : ""}</p>
    </div>
  );
}
