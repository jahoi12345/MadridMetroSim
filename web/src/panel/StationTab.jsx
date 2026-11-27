import { useEffect, useRef, useState } from "react";
import { useStore } from "../store.js";
import { getMap } from "../lib/map.js";
import { Chip } from "../lib/chip.jsx";
import { ago, boardTimes, lineOrder } from "../lib/format.js";
import { getJSON } from "../lib/api.js";
import { useTrains } from "../trains/trainStore.js";
import { currentTime, fmtClock } from "../trains/trainLayer.js";
import LineBoard from "./Board.jsx";
import { openReach } from "../map/reach.js";
import { ClockIcon } from "../lib/icons.jsx";
import { has } from "../lib/i18n.js";
import { useT } from "../lib/useT.js";
import { APP } from "../phone/appMode.js";

// Stations with a 3D view in public/lab (prototype): station name -> data file name.
const STATION_3D = { "cuatro caminos": "cuatro-caminos" };

// Platform floors (CRTM levels: -2 is two floors below the street) as a rider would say it.
function platformDepth(levels, t) {
  if (!levels.length) return "";
  const floors = (n) => t("station.floors", { n });
  const below = levels.filter((l) => l < 0).map((l) => -l).sort((a, b) => a - b);
  if (!below.length) return levels.some((l) => l > 0) ? t("station.above") : t("station.street");
  const lo = below[0], hi = below[below.length - 1];
  return lo === hi ? t("station.below", { floors: floors(lo) }) : t("station.belowRange", { lo, floors: floors(hi) });
}

// An exit's access, from its CRTM code (S, A, R, N).
const accessText = (e, t) => (e.access_code && has(`station.access.${e.access_code}`) ? t(`station.access.${e.access_code}`) : e.access);

const BOARD_TICK_MS = 1000;
const REPLAY_REFETCH_S = 15; // fetch the replayed displays again once the replay clock has moved this far

// The station's displays at the time the map shows: the live ones (counting down between refreshes),
// or, while replaying, what they showed then (from /api/boards).
function useStationBoards(key) {
  const mode = useTrains((st) => st.mode);
  const liveBoards = useStore((st) => st.boardsByStation[key]);
  const [now, setNow] = useState(Date.now() / 1000);
  const [past, setPast] = useState(null); // {at, logged, boards}
  useEffect(() => {
    let alive = true, fetchedAt = null, busy = false;
    setPast(null);
    const tick = async () => {
      const t = mode === "live" ? Date.now() / 1000 : currentTime();
      setNow(t);
      if (mode !== "history" || busy || (fetchedAt != null && Math.abs(t - fetchedAt) < REPLAY_REFETCH_S)) return;
      busy = true; fetchedAt = t;
      try {
        const d = await getJSON(`/api/boards?at=${t}&station=${encodeURIComponent(key)}`);
        if (alive) setPast(d);
      } catch { /* keep the last replayed boards */ } finally { busy = false; }
    };
    tick();
    const id = setInterval(tick, BOARD_TICK_MS);
    return () => { alive = false; clearInterval(id); };
  }, [mode, key]);
  if (mode === "history") return { boards: past ? past.boards : [], now, replay: { logged: past ? past.logged : null } };
  return { boards: liveBoards || [], now, replay: null };
}

function StationDetail({ s }) {
  const t = useT();
  const live = useStore((st) => st.live);
  const { boards, now, replay } = useStationBoards(s.key);
  const exits = useStore((st) => st.exitsByStation[s.key]) || [];
  const openGapLine = useStore((st) => st.openGapLine);
  const byLine = {};
  for (const b of boards) (byLine[b.line] ||= []).push(b);
  const lines = Object.keys(byLine).sort(lineOrder);
  const view3d = STATION_3D[s.name.toLowerCase()];

  return (
    <div id="station-detail">
      <div className="station-head">
        <div><h3>{s.name}</h3><div className="meta" title={s.levels.length ? t("station.levels", { levels: s.levels.join(", ") }) : undefined}>{platformDepth(s.levels, t)}</div></div>
        <div className="chips">{s.lines.map((l) => <Chip key={l} line={l} onClick={() => (APP ? useStore.getState().openDiagram(l) : openGapLine(l))} />)}</div>
      </div>
      <button className="btn-reach" onClick={() => openReach({ lat: s.lat, lon: s.lon, name: s.name, station: s.key })}><ClockIcon />{t("station.reach")}</button>
      {view3d && <a className="btn-3d" href={`${import.meta.env.BASE_URL}lab/station3d.html?station=${view3d}`} target="_blank" rel="noopener">{t("station.view3d")}</a>}
      {replay && (
        <div className="replay-tag"><span className="replay-dot" />{t("station.replay", { time: fmtClock(now, false) })}
          <span className="meta">{replay.logged === false ? t("station.replayNothing") : t("station.replayShowed")}</span></div>
      )}
      {!lines.length && (replay
        ? replay.logged !== null && <div className="empty">{t("station.noRecorded", { time: fmtClock(now, false) })}</div>
        : <div className="empty">{live ? t("station.noLive") : t("station.noLiveYet")}</div>)}
      {lines.map((line) => <LineBoard key={line} line={line} boards={byLine[line]} now={now} live={!replay} />)}
      {lines.length > 0 && !boards.some((b) => boardTimes(b, now).first != null) && (
        <div className="note info">{replay ? t("station.noneThen") : t("station.noneNow")}</div>
      )}
      {!replay && live && <p className="meta" title={t("station.updatedTitle")}>{t("station.updated", { ago: ago(live.polled_at) })}</p>}
      {exits.length > 0 && (
        <>
          <h2>{t("station.exits", { n: exits.length })}</h2>
          <div className="exits">
            {exits.map((e, i) => (
              <button className="exit-row" key={i} onClick={() => { const m = getMap(); m.setView([e.lat, e.lon], Math.max(m.getZoom(), 18)); }}>
                <i className={`exit-icon${e.access.startsWith("step-free") ? " free" : ""}`} />
                <span><b>{e.name}</b><br /><span className="meta">{e.street}{e.corner ? ` · ${e.corner}` : ""}<br />
                  {e.opens && e.closes ? `${e.opens}–${e.closes}` : t("station.hoursUnknown")} · {accessText(e, t)}</span></span>
              </button>
            ))}
          </div>
        </>
      )}
    </div>
  );
}

export default function StationTab() {
  const t = useT();
  const network = useStore((s) => s.network);
  const networkError = useStore((s) => s.networkError);
  const selected = useStore((s) => s.stations[s.selected]);

  // The browser's own "change" (Enter, a picked suggestion, leaving the field), not React's
  // per-keystroke onChange: typing "A" shouldn't jump to the first station containing an "a".
  const input = useRef(null);
  useEffect(() => {
    const el = input.current;
    const search = () => {
      const q = el.value.trim().toLowerCase();
      const { network: net, selectStation } = useStore.getState();
      if (!q || !net) return;
      const s = net.stations.find((x) => x.name.toLowerCase() === q) || net.stations.find((x) => x.name.toLowerCase().includes(q));
      if (s) selectStation(s.key);
    };
    el.addEventListener("change", search);
    return () => el.removeEventListener("change", search);
  }, []);

  return (
    <>
      <div className="search">
        <input id="station-search" ref={input} type="search" placeholder={t("station.search")} list="station-list" autoComplete="off" autoCorrect="off" autoCapitalize="off" spellCheck={false} />
        <datalist id="station-list">{network?.stations.map((s) => <option key={s.key} value={s.name} />)}</datalist>
      </div>
      {networkError ? (
        <div id="station-detail"><div className="err">{t("station.networkError", { error: networkError })}<br />{t("station.runDownload", { cmd: <code>uv run madridsim download</code> })}</div></div>
      ) : selected ? <StationDetail s={selected} /> : (
        <div id="station-detail" className="empty">{t("station.pick")}</div>
      )}
    </>
  );
}
