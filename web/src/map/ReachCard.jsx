// The travel-time map's card over the map: where from, when, typical vs can-count-on, the legend, the
// time under the pointer, and the way out. The drawing itself is reach.js.
import { useEffect } from "react";
import { useReach, closeReach, setReach, startReachLayer, stepsOf, rampColors, bandOf } from "./reach.js";
import { CloseIcon } from "../lib/icons.jsx";
import { fmtClock, fmtList, has } from "../lib/i18n.js";
import { useT } from "../lib/useT.js";

const WHICH = [[1, "map.reach.sure"], [0, "map.reach.typical"]];
const MAXES = [30, 45, 60];

const pad = (n) => String(n).padStart(2, "0");
const localInput = (ts) => { const d = new Date(ts * 1000); return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`; };
const clock = (ts) => fmtClock(ts, null);

function Readout({ hover, data, which }) {
  const t = useT();
  if (!data || !data.grid) return null;
  if (!hover) return <p className="reach-readout meta">{t("map.reach.pointAt")}</p>;
  if (hover.none) return <p className="reach-readout meta">{t("map.reach.notWithin", { max: data.max })}</p>;
  const sure = hover.p90 == null ? t("map.reach.over", { max: data.max }) : t("map.reach.minutes", { n: hover.p90 });
  const typical = hover.p50 == null ? t("map.reach.over", { max: data.max }) : t("map.reach.minutes", { n: hover.p50 });
  return (
    <p className="reach-readout">
      {which === 1
        ? <>{t("map.reach.readSure", { time: <b className="num">{sure}</b> })} <span className="meta">{t("map.reach.readSureTail", { time: typical })}</span></>
        : <>{t("map.reach.readTypical", { time: <b className="num">{typical}</b> })} <span className="meta">{t("map.reach.readTypicalTail", { time: sure })}</span></>}
    </p>
  );
}

// The colour steps as a strip with a line between steps (as on the map), ticks at each step's edge, and the
// "not within" swatch: the bare map. The step under the pointer is outlined.
function Legend({ bands, major, colors, on, max }) {
  const t = useT();
  return (
    <div className="reach-legend" aria-label={t("map.reach.legendLabel", { list: fmtList(bands.map(String)) })}>
      <div className="reach-scale">
        <div className="reach-bar" style={{ "--n": bands.length }}>
          {bands.map((b, i) => <i key={b} className={on === i ? "on" : undefined} style={{ background: colors[i] }} />)}
        </div>
        <div className="reach-ticks num" aria-hidden="true">
          {[0, ...bands].map((b, i) => (
            <span key={b} className={i && major[i - 1] ? "major" : undefined} style={{ left: `${(100 * i) / bands.length}%` }}>{b}</span>
          ))}
        </div>
      </div>
      <div className={`reach-beyond${on === -1 ? " on" : ""}`}>
        <i aria-hidden="true" />
        <span className="meta">{t("map.reach.beyond", { max })}</span>
      </div>
    </div>
  );
}

export default function ReachCard() {
  const t = useT();
  const { origin, depart, max, which, data, loading, error, hover } = useReach();
  useEffect(() => { startReachLayer(); }, []);
  if (!origin) return null;
  const steps = data && data.grid ? stepsOf(data) : { levels: [], major: [] }, bands = steps.levels;
  const colors = bands.length ? rampColors(bands.length) : []; // recomputed on a theme change (the store's `theme`)
  const at = hover && !hover.none ? (which === 1 ? hover.p90 : hover.p50) : null;
  const on = !hover ? null : at == null ? -1 : bandOf(at, bands);
  const name = origin.name || t("map.reach.thisPoint");
  const when = depart ? t("map.reach.leavingAt", { time: clock(depart) }) : t("map.reach.leavingNow");
  const day = data && (has(`common.dayType.${data.day_type}`) ? t(`common.dayType.${data.day_type}`) : data.day_type);
  return (
    <section className="reach-card" aria-label={t("map.reach.label")} onKeyDown={(e) => { if (e.key === "Escape") closeReach(); }}>
      <div className="reach-head">
        <div className="reach-title">
          <h3>{t("map.reach.title", { name })}</h3>
          <div className="meta">{when}{data ? ` · ${t("map.reach.service", { day })}` : ""}</div>
        </div>
        <button className="reach-x" aria-label={t("map.reach.close")} title={t("common.close")} onClick={closeReach}><CloseIcon /></button>
      </div>

      <div className="seg reach-seg" role="radiogroup" aria-label={t("map.reach.whichLabel")} style={{ "--n": 2, "--i": WHICH.findIndex(([w]) => w === which) }}>
        <span className="seg-pill" aria-hidden="true" />
        {WHICH.map(([w, label]) => (
          <label key={w}>
            <input type="radio" name="reach-which" checked={which === w} onChange={() => setReach({ which: w })} />
            <span>{t(label)}</span>
          </label>
        ))}
      </div>
      <p className="reach-explain meta">
        {t(which === 1 ? "map.reach.explainSure" : "map.reach.explainTypical")}
      </p>

      {bands.length > 0 && <Legend bands={bands} major={steps.major} colors={colors} on={on} max={data.max} />}
      <Readout hover={hover} data={data} which={which} />

      <div className="reach-opts">
        <label className="reach-when">
          <span className="meta">{t("map.reach.leave")}</span>
          <input type="datetime-local" aria-label={t("map.reach.departTime")} value={depart ? localInput(depart) : ""}
            onChange={(e) => { const t = new Date(e.target.value).getTime() / 1000; if (Number.isFinite(t)) setReach({ depart: t }); }} />
        </label>
        {depart && <button className="reach-now" onClick={() => setReach({ depart: null })}>{t("map.reach.now")}</button>}
        <label className="reach-max">
          <span className="meta">{t("map.reach.upTo")}</span>
          <select value={max} aria-label={t("map.reach.longest")} onChange={(e) => setReach({ max: Number(e.target.value) })}>
            {MAXES.map((m) => <option key={m} value={m}>{t("map.reach.minutes", { n: m })}</option>)}
          </select>
        </label>
      </div>
      {loading && <p className="reach-status meta" role="status"><span className="reach-spin" aria-hidden="true" />{t("map.reach.working")}</p>}
      {error && <p className="reach-status err" role="alert">{t("map.reach.error", { error })}</p>}
      {data && !data.grid && !loading && <p className="reach-status meta">{t("map.reach.nowhere", { max: data.max })}</p>}
    </section>
  );
}
