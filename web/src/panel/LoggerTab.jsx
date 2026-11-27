// The "Data health" tab: is the logger collecting right now, how each feed has done over the last two
// days, the Metro feed's last hour, then the coverage grid and what's been stored.
import { useEffect, useRef, useState } from "react";
import { getJSON } from "../lib/api.js";
import { ago, bytes, isActive } from "../lib/format.js";
import { hideTip, showTip } from "../lib/tooltip.jsx";
import { usePoll } from "../lib/usePoll.js";
import { useStore } from "../store.js";
import Coverage from "./Coverage.jsx";
import "./health.css";
import { fmtDate, fmtNum, fmtPct, has, t } from "../lib/i18n.js";
import { useT } from "../lib/useT.js";

const REFRESH_MS = 15_000;
const HOURS = 48;
// The live transit feeds (/api/status "sources"), then the logger's other data ("other_sources"): alerts,
// traffic, weather, events. The events feeds poll once a day, so an hourly strip would be all gaps: they get none.
const SOURCES = ["metro", "renfe_trip_updates", "renfe_vehicle_positions", "emt"];
const OTHER_SOURCES = ["emt_alerts", "traffic_pm", "traffic_incidents", "weather", "weather_archive",
  "events_laliga", "events_ucl", "events_arena", "events_ifema"];
const DAILY = (s) => s.startsWith("events_");
// Feed names and states: health.source.<source>, health.sourceShort.<source> (the headline), health.status.<state>.
const sourceLabel = (s) => (has(`health.source.${s}`) ? t(`health.source.${s}`) : s);
const sourceShort = (s) => (has(`health.sourceShort.${s}`) ? t(`health.sourceShort.${s}`) : s);

const hh = (d) => `${String(d.getHours()).padStart(2, "0")}:00`;
const num = (n) => (n == null ? "–" : fmtNum(n));
// Never round 99.96% up to "100%": that would claim every poll worked.
const pct = (ok, n) => (ok === n ? fmtPct(1)
  : fmtNum(Math.floor((1000 * ok) / n) / 1000, { style: "percent", minimumFractionDigits: 1, maximumFractionDigits: 1 }));
// An hour's bar colour: all polls worked, some failed, most failed, or nothing ran.
const barLevel = (b) => (!b || !b.polls ? "none" : b.ok === b.polls ? "good" : b.ok / b.polls >= 0.5 ? "warn" : "bad");

function barTip(b, now) {
  const from = new Date(b.start * 1000);
  const to = b.start + 3600 > now ? t("health.bar.now") : hh(new Date((b.start + 3600) * 1000));
  const when = `${fmtDate(from, { timeZone: undefined, weekday: "short" })} ${hh(from)}–${to}`;
  return `<b>${when}</b> · ${b.polls ? t("health.bar.worked", { ok: fmtNum(b.ok), n: fmtNum(b.polls) }) : t("health.bar.notRunning")}`;
}

// One sentence answering "is data being collected properly right now?"
function headline(st, error, boards, tr) {
  if (error) return { tone: "bad", text: tr("health.head.unreachable"), detail: error };
  if (!st) return { tone: "idle", text: tr("health.head.checking") };
  const all = [...st.sources, ...(st.other_sources || [])];
  const running = all.filter((s) => s.state === "ok" || s.state === "failing");
  if (!running.length) return { tone: "bad", text: tr("health.head.notRecording", { cmd: <code>uv run madridsim log</code> }) };
  // A feed that was never set up (EMT without an account) isn't trouble; one that stopped while others run is.
  const trouble = all.filter((s) => s.state === "failing" || s.state === "stopped");
  if (trouble.length) {
    const names = trouble.map((s) => sourceShort(s.source)).join(", ");
    return { tone: "warn", text: tr("health.head.trouble", { n: trouble.length, names }) };
  }
  const live = boards ? ` · ${tr("health.head.platformsLive", { live: fmtNum(boards.filter(isActive).length), n: fmtNum(boards.length) })}` : "";
  return { tone: "good", text: `${tr("health.head.normal")}${live}` };
}

function UptimeStrip({ buckets, now }) {
  const tr = useT();
  // While loading, grey bars at their real size keep the layout still.
  const bars = buckets || Array.from({ length: HOURS }, () => null);
  return (
    <div className="hl-strip-wrap">
      <div className="hl-strip" onMouseLeave={hideTip} onMouseMove={(e) => {
        const i = e.target.dataset?.i;
        if (i == null || !buckets) return hideTip();
        showTip(barTip(buckets[+i], now), e);
      }}>
        {bars.map((b, i) => <i key={i} data-i={i} className={`hl-bar ${barLevel(b)}`} />)}
      </div>
      <div className="hl-strip-axis"><span>{tr("health.strip.ago", { n: bars.length })}</span><span>{tr("health.strip.now")}</span></div>
    </div>
  );
}

function SourceCard({ source, s, buckets, healthError, now, emtConfigured }) {
  const tr = useT();
  const state = s?.state ?? "never";
  const polls = buckets?.reduce((a, b) => a + b.polls, 0) ?? 0;
  const ok = buckets?.reduce((a, b) => a + b.ok, 0) ?? 0;
  const recentErr = s?.last_error && (!s.last_ok || s.last_error.polled_at > s.last_ok.polled_at - 3600);
  return (
    <div className="hl-card">
      <div className="hl-card-top">
        <b>{sourceLabel(source)}</b>
        {s && <span className={`hl-pill ${state}`}>{tr(`health.status.${state}`)}</span>}
      </div>
      {!DAILY(source) && <UptimeStrip buckets={buckets} now={now} />}
      {healthError && <div className="err">{tr("health.historyError")}</div>}
      {source === "emt" && !emtConfigured && state === "never" && (
        <div className="meta">{tr("health.emtSetup", { email: <code>EMT_EMAIL</code>, password: <code>EMT_PASSWORD</code>, stops: <code>EMT_STOPS</code>, env: <code>.env</code> })}</div>
      )}
      {s && state !== "never" && (
        <div className="hl-facts">
          <span>{tr("health.lastSuccess", { when: s.last_ok
            ? <span className="num">{tr("health.lastOk", { ago: ago(s.last_ok.polled_at), rows: num(s.last_ok.n_rows), ms: num(s.last_ok.latency_ms) })}</span>
            : <span className="hl-dash">–</span> })}</span>
          {buckets && <span className="num">{polls ? tr("health.pollsWorked", { pct: pct(ok, polls), h: buckets.length }) : tr("health.noPolls", { h: buckets.length })}</span>}
        </div>
      )}
      {recentErr && <div className="err">{tr("health.lastError", { ago: ago(s.last_error.polled_at), error: s.last_error.error })}</div>}
    </div>
  );
}

// A step of 1, 2 or 5 × 10^k so the y axis gets 3–4 round ticks.
function niceStep(max) {
  const raw = Math.max(max, 1) / 3;
  const p = 10 ** Math.floor(Math.log10(raw));
  return [1, 2, 5, 10].map((m) => m * p).find((s) => s >= raw);
}

// The Metro feed's response time over the last 60 minutes: straight segments, a flat fill, and a pulsing
// dot with the newest value at the tip. Failed polls break the line and get a tick on the baseline.
function LiveLine({ recent, now, interval }) {
  const tr = useT();
  const ref = useRef(null);
  const [w, setW] = useState(0);
  useEffect(() => {
    const ro = new ResizeObserver(([e]) => setW(Math.round(e.contentRect.width)));
    ro.observe(ref.current);
    return () => ro.disconnect();
  }, []);

  const H = 120, padL = 40, padR = 8, padT = 22, padB = 18;
  const pw = Math.max(0, w - padL - padR), ph = H - padT - padB;
  const t0 = now - 3600;
  const okPolls = (recent || []).filter((p) => p.ok && p.latency_ms != null);
  const failed = (recent || []).filter((p) => !p.ok);
  const step = niceStep(Math.max(0, ...okPolls.map((p) => p.latency_ms)));
  const yMax = step * Math.max(1, Math.ceil(Math.max(0, ...okPolls.map((p) => p.latency_ms)) / step));
  const x = (t) => padL + ((t - t0) / 3600) * pw;
  const y = (v) => padT + ph - (v / yMax) * ph;
  const ticks = [];
  for (let v = 0; v <= yMax + 1e-9; v += step) ticks.push(v);

  // Split into runs wherever a poll failed or the logger paused (a gap of 3+ poll intervals).
  const runs = [];
  let prev = null;
  for (const p of recent || []) {
    if (!p.ok || p.latency_ms == null) { prev = null; continue; }
    if (!prev || p.at - prev.at > 3 * interval) runs.push([]);
    runs[runs.length - 1].push(p);
    prev = p;
  }
  const last = okPolls[okPolls.length - 1];
  const pts = (run) => run.map((p) => `${x(p.at).toFixed(1)},${y(p.latency_ms).toFixed(1)}`).join(" ");
  const badge = last ? `${fmtNum(last.latency_ms)} ms` : "";
  const bw = badge.length * 6.6 + 12;

  return (
    <div ref={ref} className="hl-live">
      {w > 0 && (
        <svg className="chart" width={w} height={H} role="img"
          aria-label={last ? tr("health.live.aria", { ms: badge }) : tr("health.live.ariaNone")}>
          {ticks.map((v) => (
            <g key={v}>
              <line className="gridline" x1={padL} x2={padL + pw} y1={y(v)} y2={y(v)} />
              <text x={padL - 6} y={y(v) + 4} textAnchor="end">{yMax >= 1000 ? (v ? `${fmtNum(v / 1000)} s` : "0") : `${fmtNum(v)} ms`}</text>
            </g>
          ))}
          {[-60, -45, -30, -15, 0].map((m) => (
            <text key={m} x={x(now + m * 60)} y={H - 4} textAnchor={m === -60 ? "start" : m === 0 ? "end" : "middle"}>
              {m === 0 ? tr("health.live.now") : tr("health.live.minAgo", { n: -m })}
            </text>
          ))}
          {runs.map((run, i) => (
            <g key={i}>
              {run.length > 1 && (
                <polygon className="hl-live-fill" points={`${x(run[0].at)},${y(0)} ${pts(run)} ${x(run[run.length - 1].at)},${y(0)}`} />
              )}
              <polyline className="hl-live-line" points={pts(run)} />
            </g>
          ))}
          {failed.map((p) => <line key={p.at} className="hl-live-fail" x1={x(p.at)} x2={x(p.at)} y1={y(0)} y2={y(0) - 8} />)}
          {last && (
            <g transform={`translate(${x(last.at)},${y(last.latency_ms)})`}>
              <circle className="hl-live-pulse" r="4" />
              <circle className="hl-live-dot" r="3.5" />
              <g transform={`translate(${-bw - 8},${y(last.latency_ms) - padT < 14 ? 4 : -22})`}>
                <rect className="hl-live-badge" width={bw} height="18" rx="5" />
                <text className="hl-live-badge-text" x={bw / 2} y="13" textAnchor="middle">{badge}</text>
              </g>
            </g>
          )}
          {recent && !okPolls.length && (
            <text x={padL + pw / 2} y={padT + ph / 2} textAnchor="middle">{tr("health.live.none")}</text>
          )}
        </svg>
      )}
    </div>
  );
}

function gtfsExpiry(network) {
  const until = ((network?.metro_gtfs || "").match(/until (\d{8})/) || [])[1];
  if (!until) return null;
  const d = new Date(`${until.slice(0, 4)}-${until.slice(4, 6)}-${until.slice(6, 8)}T00:00:00`);
  return d < new Date() ? d : null;
}

export default function LoggerTab({ active }) {
  const tr = useT();
  // Each request fails on its own, so one broken endpoint leaves the rest of the tab working.
  const [st, setSt] = useState({ data: null, error: null });
  const [health, setHealth] = useState({ data: null, error: null });
  const [cov, setCov] = useState({ data: null, error: null });
  const boards = useStore((s) => s.live?.boards);
  usePoll(async () => {
    const load = (url, set) => getJSON(url).then((data) => set({ data, error: null }), (err) => set((o) => ({ data: o.data, error: String(err) })));
    await Promise.all([load("/api/status", setSt), load(`/api/health?hours=${HOURS}`, setHealth), load("/api/coverage", setCov)]);
  }, REFRESH_MS, active);

  const s = st.data, h = health.data;
  const head = headline(s, st.data ? null : st.error, boards, tr);
  const expired = gtfsExpiry(s?.network);
  const bySource = Object.fromEntries([...(s?.sources || []), ...(s?.other_sources || [])].map((x) => [x.source, x]));
  const metroRecent = h?.metro_recent;
  const metroFailed = metroRecent?.filter((p) => !p.ok).length ?? 0;

  return (
    <div id="logger-detail" className="hl">
      <p className={`hl-head ${head.tone}`}><i className="hl-dot" />{head.text}</p>
      {st.error && st.data && <div className="err">{tr("health.outOfDate", { error: st.error })}</div>}
      {head.detail && <div className="err">{head.detail}</div>}
      {expired && (
        <details className="hl-quiet">
          <summary>{tr("health.expired", { date: fmtDate(expired, { timeZone: undefined, day: "numeric", month: "long", year: "numeric" }) })}</summary>
          <p>{tr("health.expiredBody")}</p>
        </details>
      )}

      <h2>{tr("health.feeds")}</h2>
      <div className="hl-cards">
        {SOURCES.map((src) => (
          <SourceCard key={src} source={src} s={bySource[src]} buckets={h?.sources?.[src]} healthError={!h && health.error}
            now={h?.now ?? Date.now() / 1000} emtConfigured={s?.emt_configured} />
        ))}
      </div>

      <h2>{tr("health.otherData")}</h2>
      <p className="meta">{tr("health.otherDataIntro")}</p>
      <div className="hl-cards">
        {OTHER_SOURCES.map((src) => (
          <SourceCard key={src} source={src} s={bySource[src]} buckets={h?.sources?.[src]} healthError={!h && health.error}
            now={h?.now ?? Date.now() / 1000} />
        ))}
      </div>

      <h2>{tr("health.metroHour")}</h2>
      <p className="meta">{tr("health.responseTime")}{metroRecent ? <> · {tr("health.pollsFailed", { polls: <span className="num">{fmtNum(metroRecent.length)}</span>, failed: <span className="num">{fmtNum(metroFailed)}</span> })}</> : null}</p>
      {!h && health.error
        ? <div className="err">{tr("health.metroHourError", { error: health.error })}</div>
        : <LiveLine recent={metroRecent} now={h?.now ?? Date.now() / 1000} interval={bySource.metro?.interval || 30} />}

      {cov.data ? <Coverage cov={cov.data} /> : (
        <><h2>{tr("health.cov.title")}</h2>{cov.error ? <div className="err">{tr("health.cov.error", { error: cov.error })}</div> : <p className="meta">{tr("common.loading")}</p>}</>
      )}

      <h2>{tr("health.stored")}</h2>
      <dl className="kv">
        <dt>{tr("health.kv.since")}</dt><dd>{s?.logging_since ? fmtDate(s.logging_since, { timeZone: undefined, dateStyle: "medium", timeStyle: "short" }) : <span className="hl-dash">–</span>}</dd>
        <dt>{tr("health.kv.boards")}</dt><dd>{num(s?.tables.metro_boards)}</dd>
        <dt>{tr("health.kv.trips")}</dt><dd>{num(s?.tables.renfe_trip_updates)}</dd>
        <dt>{tr("health.kv.positions")}</dt><dd>{num(s?.tables.renfe_vehicle_positions)}</dd>
        <dt>{tr("health.kv.bus")}</dt><dd>{num(s?.tables.emt_arrivals)}</dd>
        <dt>{tr("health.kv.db")}</dt><dd>{s ? bytes(s.disk.db_bytes) : "–"}</dd>
        <dt>{tr("health.kv.raw")}</dt><dd>{s ? tr("health.kv.files", { size: bytes(s.disk.raw_bytes), n: s.disk.raw_files, count: fmtNum(s.disk.raw_files) }) : "–"}</dd>
      </dl>
    </div>
  );
}
