import { useState } from "react";
import { chartColor, useStore } from "../../store.js";
import { getJSON } from "../../lib/api.js";
import { Chip } from "../../lib/chip.jsx";
import { fmtMin } from "../../lib/format.js";
import { usePoll } from "../../lib/usePoll.js";
import { Histogram, Hourly } from "../../charts/charts.jsx";
import Regularity from "./Regularity.jsx";
import { DataWindowNote, Dash, GAPS_REFRESH_MS, MIN_LINE_N, NoData, min, windowWords } from "./shared.jsx";
import { fmtNum, fmtPct, t as tr } from "../../lib/i18n.js";
import { useT } from "../../lib/useT.js";

const pct = (share) => fmtPct(share);
const title = (line) => tr("rel.cercaniasName", { line });

const NoStops = ({ line }) => {
  const t = useT();
  return (
    <NoData>{line ? t("rel.cercanias.noneLine") : t("rel.cercanias.none")}<br /><br />
      {t("rel.cercanias.noneHow", { cmd: <code>uv run madridsim log</code> })}</NoData>
  );
};

// "Most punctual: C1. Least punctual: C8b (64% of its stops 5+ min late)." from lines with enough stops timed.
function lead(lines) {
  const ranked = lines.filter((l) => l.n >= MIN_LINE_N);
  if (ranked.length < 2) return null;
  const best = ranked.reduce((a, b) => (b.late5 < a.late5 ? b : a));
  const worst = ranked.reduce((a, b) => (b.late5 > a.late5 ? b : a));
  if (best === worst) return null;
  const left = lines.length - ranked.length;
  return tr("rel.cercanias.lead", { best: best.line, worst: worst.line, pct: pct(worst.late5) })
    + (left ? ` ${tr("rel.cercanias.tooFew", { n: left })}` : "");
}

function Summary({ data }) {
  const t = useT();
  const setGapLine = useStore((s) => s.setGapLine);
  if (!data.lines.length) return <NoStops />;
  const text = lead(data.lines);
  return (
    <>
      <p className="meta">{t("rel.cercanias.intro", { n: fmtNum(data.records), window: windowWords(data.hours) })}</p>
      <DataWindowNote since={data.since} now={data.now} hours={data.hours} />
      {text && <p className="rel-lead">{text}</p>}
      <table className="rel-table rel-lines">
        <thead><tr><th>{t("rel.col.line")}</th><th title={t("rel.cercanias.col.typicalTitle")}>{t("rel.cercanias.col.typical")}</th><th title={t("rel.cercanias.col.p90Title")}>{t("rel.cercanias.col.p90")}</th>
          <th title={t("rel.cercanias.col.onTitle")}>{t("rel.cercanias.col.on")}</th><th title={t("rel.cercanias.col.late5Title")}>{t("rel.cercanias.col.late5")}</th></tr></thead>
        <tbody>
          {data.lines.map((l) => (
            <tr key={l.line} className="rel-row" onClick={() => setGapLine(l.line)}>
              <td><Chip line={l.line} color={l.color} textColor={l.text_color} title={title(l.line)} /></td>
              <td>{min(l.median)}</td><td>{l.p90 == null ? <Dash /> : t("rel.atMost", { v: fmtMin(l.p90) })}</td>
              <td>{pct(l.on_time)}</td><td>{pct(l.late5)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="meta">{t("rel.cercanias.pick")}</p>
    </>
  );
}

function LineDetail({ data }) {
  const t = useT();
  const setGapLine = useStore((s) => s.setGapLine);
  const line = data.line, color = chartColor(data.color, data.text_color), s = data.summary;
  return (
    <>
      <button className="back" id="gap-back-cercanias" onClick={() => setGapLine(null)}>{t("rel.allLines")}</button>
      <div className="station-head"><div>
        <h3><Chip line={line} color={data.color} textColor={data.text_color} title={title(line)} /> {title(line)}</h3>
      </div></div>
      {!data.records ? <NoStops line={line} /> : (
        <>
          <div className="meta">{t("rel.cercanias.from", { n: fmtNum(data.records), window: windowWords(data.hours) })}</div>
          <DataWindowNote since={data.since} now={data.now} hours={data.hours} />
          <dl className="kv">
            <dt>{t("rel.cercanias.col.typical")}</dt><dd>{min(s.median)}</dd>
            <dt>{t("rel.cercanias.col.p90")}</dt><dd>{s.p90 == null ? <Dash /> : t("rel.chart.min", { v: fmtMin(s.p90) })}</dd>
            <dt>{t("rel.cercanias.p80")}</dt><dd>{s.p10 == null ? <Dash /> : t("rel.between", { a: fmtMin(s.p10), b: fmtMin(s.p90) })}</dd>
            <dt>{t("rel.cercanias.col.on")}</dt><dd>{pct(s.on_time)}</dd>
            <dt>{t("rel.cercanias.col.late5")}</dt><dd>{pct(s.late5)}</dd>
          </dl>
          <h2>{t("rel.cercanias.howLate")}</h2>
          <Histogram kind="lateness" bins={data.histogram} color={color} median={s.median} p90={s.p90} />
          <h2>{t("rel.throughDay")}</h2>
          <div className="chart-legend rel-legend">
            <span><i className="swatch" style={{ background: color }} />{t("rel.cercanias.typicalLateness")}</span>
            <span><i className="swatch band" style={{ background: color }} />{t("rel.cercanias.p80Stops")}</span>
          </div>
          <Hourly kind="lateness" hourly={data.hourly} color={color} />
        </>
      )}
      <h2>{t("rel.bestWorst")}</h2>
      <Regularity mode="cercanias" line={line} hours={data.hours} />
    </>
  );
}

export default function CercaniasGaps({ active, hours }) {
  const t = useT();
  const gapLine = useStore((s) => s.gapLine);
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  usePoll(async () => {
    try {
      const d = await getJSON(`/api/reliability/cercanias?hours=${hours}` + (gapLine ? `&line=${encodeURIComponent(gapLine)}` : ""));
      // Ignore a response for a mode, line or window that's no longer selected.
      const now = useStore.getState();
      if (now.gapMode === "cercanias" && now.gapLine === gapLine && now.gapHours === hours) { setData({ d, line: gapLine }); setError(null); }
    } catch (err) {
      setError(String(err));
    }
  }, GAPS_REFRESH_MS, active, [gapLine, hours]);

  const current = data && data.line === gapLine ? data.d : null;
  return (
    <div id="gaps-detail-cercanias" className={!error && !current ? "empty" : undefined}>
      {error ? <div className="err">{error}</div>
        : !current ? t("rel.loading")
        : gapLine ? <LineDetail data={current} /> : <Summary data={current} />}
    </div>
  );
}
