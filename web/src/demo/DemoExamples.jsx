// Static demo: the Route tab offers the pre-computed example journeys (scripts/demo/record_day.py) instead of
// free planning. Picking one fills A and B and plans it, answered from public/demo/plans.json.
import { useEffect, useState } from "react";
import { demoExamples } from "./staticApi.js";
import { DEMO_DAY } from "./flag.js";
import { planRoute, setPoint, useRoute } from "../route/routeStore.js";
import { fmtDate } from "../lib/i18n.js";
import { useT } from "../lib/useT.js";
import "./demo.css";

export default function DemoExamples() {
  const t = useT();
  const [examples, setExamples] = useState(null);
  const { from, to, result, status } = useRoute();
  const compact = !!(result || status); // once a journey shows, the examples shrink to a row so the results stay in view
  useEffect(() => { demoExamples().then(setExamples).catch(() => setExamples([])); }, []);
  const day = fmtDate(new Date(`${DEMO_DAY}T12:00:00`), { timeZone: undefined, weekday: "short", day: "numeric", month: "short" });
  const pick = (e) => { setPoint("from", e.from); setPoint("to", e.to); planRoute({ auto: false }); };
  return (
    <div className={`demo-examples${compact ? " compact" : ""}`}>
      <h2>{t("demo.examplesTitle")}</h2>
      {!compact && <p className="meta">{t("demo.examplesNote", { day })}</p>}
      <div className="demo-chips">
        {(examples || []).map((e) => {
          const on = from && to && from.name === e.from.name && to.name === e.to.name;
          return (
            <button key={e.id} className={on ? "on" : ""} aria-pressed={!!on} onClick={() => pick(e)}>
              <span className="demo-route"><b>{e.from.name}</b><span aria-hidden="true"> → </span><b>{e.to.name}</b></span>
              <small hidden={compact}>{e.label} · {t("demo.examplesAt", { time: e.time })}</small>
            </button>
          );
        })}
      </div>
    </div>
  );
}
