import { useState } from "react";
import { lineColor, useStore } from "../../store.js";
import { getJSON } from "../../lib/api.js";
import { Chip } from "../../lib/chip.jsx";
import { fmtMin } from "../../lib/format.js";
import { usePoll } from "../../lib/usePoll.js";
import { Histogram, Hourly } from "../../charts/charts.jsx";
import Regularity from "./Regularity.jsx";
import { Dash, GAPS_REFRESH_MS, cvText, min, overall, vsCell, windowWords } from "./shared.jsx";
import { fmtNum } from "../../lib/i18n.js";
import { useT } from "../../lib/useT.js";

const NoGaps = () => {
  const t = useT();
  return (
    <div className="empty">{t("rel.metro.none")}<br /><br />
      {t("rel.metro.noneHow", { cmd: <code>uv run madridsim log</code> })}</div>
  );
};

function Summary({ data }) {
  const t = useT();
  const openGapLine = useStore((s) => s.openGapLine);
  if (!data.lines.length) return <NoGaps />;
  const lead = overall(data.lines);
  return (
    <>
      {lead && <p className="rel-lead">{lead}</p>}
      <p className="meta">{t("rel.metro.intro", { n: fmtNum(data.records), window: windowWords(data.hours) })}
        {" "}{t("rel.metro.explain", { irr: <b>{t("rel.irrWord")}</b>, vs: <b>{t("rel.vsWord")}</b> })}</p>
      <table className="rel-table rel-lines">
        <thead><tr><th>{t("rel.col.line")}</th><th title={t("rel.col.usuallyTitle")}>{t("rel.col.usually")}</th><th title={t("rel.col.p90Title")}>{t("rel.col.p90")}</th>
          <th title={t("rel.col.irregularityTitle")}>{t("rel.col.irregularity")}</th><th title={t("rel.col.vsTitle")}>{t("rel.col.vs")}</th></tr></thead>
        <tbody>
          {data.lines.map((l) => (
            <tr key={l.line} className="rel-row" onClick={() => openGapLine(l.line)}>
              <td><Chip line={l.line} /></td><td>{min(l.median)}</td><td>{l.p90 == null ? <Dash /> : t("rel.atMost", { v: fmtMin(l.p90) })}</td>
              <td>{cvText(l.cv)}</td><td>{vsCell(l.ratio_median)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="meta">{t("rel.metro.pick")}</p>
    </>
  );
}

function LineDetail({ data, ratio }) {
  const t = useT();
  const { setGapLine, selectStation } = useStore.getState();
  const line = data.line, color = lineColor(line), s = data.summary;
  const hasSched = data.hourly.some((h) => h.scheduled_s);
  return (
    <>
      <button className="back" id="gap-back" onClick={() => setGapLine(null)}>{t("rel.allLines")}</button>
      <div className="station-head"><div><h3><Chip line={line} /> {t("rel.lineName", { line })}</h3></div></div>
      {!data.records ? <NoGaps /> : (
        <>
          <div className="meta">{t("rel.metro.from", { n: fmtNum(data.records), window: windowWords(data.hours) })}</div>
          <dl className="kv">
            <dt>{t("rel.col.usually")}</dt><dd>{min(s.median)}</dd>
            <dt>{t("rel.col.p90")}</dt><dd>{s.p90 == null ? <Dash /> : t("rel.orLess", { v: fmtMin(s.p90) })}</dd>
            <dt>{t("rel.p80")}</dt><dd>{s.p10 == null ? <Dash /> : t("rel.between", { a: fmtMin(s.p10), b: fmtMin(s.p90) })}</dd>
            <dt>{t("rel.col.irregularity")}</dt><dd>{cvText(s.cv)}</dd>
            <dt>{t("rel.col.vs")}</dt><dd>{vsCell(ratio)}</dd>
          </dl>
          <h2>{t("rel.howLong")}</h2>
          <Histogram bins={data.histogram} color={color} median={s.median} p90={s.p90} />
          <h2>{t("rel.throughDay")}</h2>
          <div className="chart-legend rel-legend">
            <span><i className="swatch" style={{ background: color }} />{t("rel.usualGap")}</span>
            <span><i className="swatch band" style={{ background: color }} />{t("rel.p80Gaps")}</span>
            {!hasSched && <span className="meta">{t("rel.noTimetable")}</span>}
          </div>
          <Hourly hourly={data.hourly} color={color} />
          <h2>{t("rel.metro.leastStations")}</h2>
          {data.stations.length ? (
            <table className="rel-table">
              <thead><tr><th>{t("rel.col.stationDir")}</th><th>{t("rel.col.timed")}</th><th>{t("rel.col.usually")}</th><th>{t("rel.col.irregularity")}</th></tr></thead>
              <tbody>
                {data.stations.slice(0, 12).map((st, i) => (
                  <tr key={i} className="clickable" onClick={() => selectStation(st.station_key)}>
                    <td>{st.station_name} <span className="meta">→ {st.destination}</span></td>
                    <td>{fmtNum(st.n)}</td><td>{min(st.median)}</td><td>{cvText(st.cv)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : <div className="meta">{t("rel.metro.needs")}</div>}
        </>
      )}
      <h2>{t("rel.bestWorst")}</h2>
      <Regularity mode="metro" line={line} hours={data.hours} />
    </>
  );
}

export default function MetroGaps({ active, hours }) {
  const t = useT();
  const gapLine = useStore((s) => s.gapLine);
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  usePoll(async () => {
    try {
      const url = `/api/headways?hours=${hours}` + (gapLine ? `&line=${encodeURIComponent(gapLine)}` : "");
      // The line detail has no timetable ratio of its own; it comes from the all-lines summary, which
      // the server caches for a minute. Without it the "vs timetable" figure shows a dash.
      const [d, all] = await Promise.all([
        getJSON(url),
        gapLine ? getJSON(`/api/headways?hours=${hours}`).catch(() => null) : null,
      ]);
      const ratio = all?.lines?.find((l) => l.line === gapLine)?.ratio_median ?? null;
      // Ignore a response for a line or window that's no longer selected.
      const now = useStore.getState();
      if (now.gapLine === gapLine && now.gapHours === hours) { setData({ d, line: gapLine, ratio }); setError(null); }
    } catch (err) {
      setError(String(err));
    }
  }, GAPS_REFRESH_MS, active, [gapLine, hours]);

  const current = data && data.line === gapLine ? data.d : null;
  return (
    <div id="gaps-detail" className={!error && !current ? "empty" : undefined}>
      {error ? <div className="err">{error}</div>
        : !current ? t("rel.loading")
        : gapLine ? <LineDetail data={current} ratio={data.ratio} /> : <Summary data={current} />}
    </div>
  );
}
