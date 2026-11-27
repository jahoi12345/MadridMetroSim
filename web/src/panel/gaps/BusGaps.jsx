import { useState } from "react";
import { chartColor, useStore } from "../../store.js";
import { getJSON } from "../../lib/api.js";
import { Chip } from "../../lib/chip.jsx";
import { fmtMin } from "../../lib/format.js";
import { usePoll } from "../../lib/usePoll.js";
import { Histogram, Hourly } from "../../charts/charts.jsx";
import Regularity from "./Regularity.jsx";
import { DataWindowNote, Dash, GAPS_REFRESH_MS, NoData, cvText, min, overall, vsCell, windowWords } from "./shared.jsx";
import { fmtNum, t as tr } from "../../lib/i18n.js";
import { useT } from "../../lib/useT.js";

const busName = (line) => tr("rel.busName", { line });

const NoBuses = ({ line }) => {
  const t = useT();
  return (
    <NoData>{line ? t("rel.buses.noneLine") : t("rel.buses.none")}<br /><br />
      {t("rel.buses.noneHow", { cmd: <code>uv run madridsim log</code> })}</NoData>
  );
};

// The buses we time are those at the stops the logger polls, so a line is seen at only some of its stops.
const Partial = ({ stops }) => {
  const t = useT();
  return <p className="rel-note"><span className="rel-tag">{t("rel.buses.partialTag")}</span>{" "}{t("rel.buses.partial", { n: fmtNum(stops) })}</p>;
};

function Summary({ data }) {
  const t = useT();
  const setGapLine = useStore((s) => s.setGapLine);
  if (!data.lines.length) return <NoBuses />;
  const lead = overall(data.lines, busName);
  return (
    <>
      <p className="meta">{t("rel.buses.intro", { n: fmtNum(data.records), window: windowWords(data.hours) })}
        {" "}{t("rel.buses.explain", { irr: <b>{t("rel.irrWord")}</b>, vs: <b>{t("rel.vsWord")}</b> })}</p>
      <Partial stops={data.stops_polled} />
      <DataWindowNote since={data.since} now={data.now} hours={data.hours} />
      {lead && <p className="rel-lead">{lead}</p>}
      <table className="rel-table rel-lines">
        <thead><tr><th>{t("rel.col.line")}</th><th title={t("rel.col.usuallyTitle")}>{t("rel.col.usually")}</th><th title={t("rel.col.p90Title")}>{t("rel.col.p90")}</th>
          <th title={t("rel.col.irregularityTitle")}>{t("rel.col.irregularity")}</th><th title={t("rel.col.vsTitle")}>{t("rel.col.vs")}</th></tr></thead>
        <tbody>
          {data.lines.map((l) => (
            <tr key={l.line} className="rel-row" onClick={() => setGapLine(l.line)}>
              <td><Chip line={l.line} color={l.color} textColor={l.text_color} title={busName(l.line)} />
                <div className="meta rel-stops">{t("rel.buses.atStops", { n: l.stops })}</div></td>
              <td>{min(l.median)}</td><td>{l.p90 == null ? <Dash /> : t("rel.atMost", { v: fmtMin(l.p90) })}</td>
              <td>{cvText(l.cv)}</td><td>{vsCell(l.ratio_median)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="meta">{t("rel.buses.pick")}</p>
    </>
  );
}

function LineDetail({ data }) {
  const t = useT();
  const setGapLine = useStore((s) => s.setGapLine);
  const line = data.line, color = chartColor(data.color, data.text_color), s = data.summary;
  const hasSched = data.hourly.some((h) => h.scheduled_s);
  return (
    <>
      <button className="back" id="gap-back-buses" onClick={() => setGapLine(null)}>{t("rel.allLines")}</button>
      <div className="station-head"><div>
        <h3><Chip line={line} color={data.color} textColor={data.text_color} title={busName(line)} /> {busName(line)}</h3>
        {data.long_name && <div className="meta">{data.long_name}</div>}
      </div></div>
      {!data.records ? <NoBuses line={line} /> : (
        <>
          <div className="meta">{t("rel.buses.from", { n: fmtNum(data.records), window: windowWords(data.hours) })}</div>
          <Partial stops={data.stops_polled} />
          <DataWindowNote since={data.since} now={data.now} hours={data.hours} />
          <dl className="kv">
            <dt>{t("rel.col.usually")}</dt><dd>{min(s.median)}</dd>
            <dt>{t("rel.col.p90")}</dt><dd>{s.p90 == null ? <Dash /> : t("rel.orLess", { v: fmtMin(s.p90) })}</dd>
            <dt>{t("rel.p80")}</dt><dd>{s.p10 == null ? <Dash /> : t("rel.between", { a: fmtMin(s.p10), b: fmtMin(s.p90) })}</dd>
            <dt>{t("rel.col.irregularity")}</dt><dd>{cvText(s.cv)}</dd>
            <dt>{t("rel.col.vs")}</dt><dd>{vsCell(s.ratio_median)}</dd>
          </dl>
          <h2>{t("rel.howLong")}</h2>
          <Histogram kind="buses" bins={data.histogram} color={color} median={s.median} p90={s.p90} />
          <h2>{t("rel.throughDay")}</h2>
          <div className="chart-legend rel-legend">
            <span><i className="swatch" style={{ background: color }} />{t("rel.usualGap")}</span>
            <span><i className="swatch band" style={{ background: color }} />{t("rel.p80Gaps")}</span>
            {!hasSched && <span className="meta">{t("rel.noTimetable")}</span>}
          </div>
          <Hourly kind="buses" hourly={data.hourly} color={color} />
          <h2>{t("rel.buses.leastStops")}</h2>
          {data.stations.length ? (
            <table className="rel-table">
              <thead><tr><th>{t("rel.col.stopDir")}</th><th>{t("rel.col.timed")}</th><th>{t("rel.col.usually")}</th><th>{t("rel.col.irregularity")}</th></tr></thead>
              <tbody>
                {data.stations.slice(0, 12).map((st, i) => (
                  <tr key={i}>
                    <td>{st.station_name} <span className="meta">→ {st.destination}</span></td>
                    <td>{fmtNum(st.n)}</td><td>{min(st.median)}</td><td>{cvText(st.cv)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : <div className="meta">{t("rel.buses.needs")}</div>}
        </>
      )}
      <h2>{t("rel.bestWorst")}</h2>
      <Regularity mode="buses" line={line} hours={data.hours} />
    </>
  );
}

export default function BusGaps({ active, hours }) {
  const t = useT();
  const gapLine = useStore((s) => s.gapLine);
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  usePoll(async () => {
    try {
      const d = await getJSON(`/api/reliability/buses?hours=${hours}` + (gapLine ? `&line=${encodeURIComponent(gapLine)}` : ""));
      // Ignore a response for a mode, line or window that's no longer selected.
      const now = useStore.getState();
      if (now.gapMode === "buses" && now.gapLine === gapLine && now.gapHours === hours) { setData({ d, line: gapLine }); setError(null); }
    } catch (err) {
      setError(String(err));
    }
  }, GAPS_REFRESH_MS, active, [gapLine, hours]);

  const current = data && data.line === gapLine ? data.d : null;
  return (
    <div id="gaps-detail-buses" className={!error && !current ? "empty" : undefined}>
      {error ? <div className="err">{error}</div>
        : !current ? t("rel.loading")
        : gapLine ? <LineDetail data={current} /> : <Summary data={current} />}
    </div>
  );
}
