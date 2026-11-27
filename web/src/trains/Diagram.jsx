// The line diagram under the map, opened from the map legend (store.openDiagram). React draws the
// line, stops and labels; the train layer redraws the trains into #dg-trains ~5x a second.
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useStore, lineColor } from "../store.js";
import { getMap } from "../lib/map.js";
import { Chip } from "../lib/chip.jsx";
import { showTip, hideTip } from "../lib/tooltip.jsx";
import { useTrains } from "./trainStore.js";
import { lineRoutes, setDiagramLayout, trainTip } from "./trainLayer.js";
import { CloseIcon } from "../lib/icons.jsx";
import { useT } from "../lib/useT.js";

const NO_LIVE_FEED = ["ML2", "ML3", "ML4"];

// Axis layout: for each station key, a point (x, y) and an outward normal for the two directions.
function diagramLayout(routes, W) {
  const base = routes[0];
  const keys = base.circular ? base.stations.slice(0, -1) : base.stations;
  const n = keys.length;
  const pad = 36;
  if (!base.circular) {
    // Labels slant down-right from each stop, so the right side needs room for the last one.
    const y = 58, padR = 104;
    const pts = keys.map((k, i) => ({ k, x: pad + ((W - pad - padR) * i) / Math.max(1, n - 1), y, nx: 0, ny: -1 }));
    return { pts, height: 190, ring: false, y };
  }
  // Racetrack (stadium) ring: two straights joined by semicircles. Margins leave room for angled labels.
  const side = 110, R = 52, cy = 84 + R, x0 = side + R, x1 = W - side - R, S = Math.max(10, x1 - x0);
  const P = 2 * S + 2 * Math.PI * R;
  const at = (d) => {
    d = ((d % P) + P) % P;
    if (d < S) return { x: x0 + d, y: cy - R, nx: 0, ny: -1 };
    d -= S;
    if (d < Math.PI * R) { const a = -Math.PI / 2 + d / R; return { x: x1 + R * Math.cos(a), y: cy + R * Math.sin(a), nx: Math.cos(a), ny: Math.sin(a) }; }
    d -= Math.PI * R;
    if (d < S) return { x: x1 - d, y: cy + R, nx: 0, ny: 1 };
    d -= S;
    const a = Math.PI / 2 + d / R;
    return { x: x0 + R * Math.cos(a), y: cy + R * Math.sin(a), nx: Math.cos(a), ny: Math.sin(a) };
  };
  const pts = keys.map((k, i) => ({ k, ...at((P * i) / n) }));
  return { pts, height: cy + R + 84, ring: true, P, at, cy, R, x0, x1 };
}

function Stop({ p, ring, isBreak, onPick }) {
  const t = useT();
  const st = useStore.getState().stations[p.k];
  const name = st ? st.name : p.k;
  const interchange = st && st.lines.length > 1;
  // Labels sit outside the ring / below the straight line, angled to fit.
  const lx = p.x + p.nx * (ring ? 14 : 0), ly = ring ? p.y + p.ny * 14 : p.y + 34;
  const angle = ring ? (p.ny < -0.5 ? -40 : p.ny > 0.5 ? 40 : 0) : 40;
  const anchor = ring ? (p.ny < -0.5 ? "start" : p.ny > 0.5 ? "start" : p.nx > 0 ? "start" : "end") : "start";
  const short = name.length > 17 ? `${name.slice(0, 16).trim()}…` : name;
  return (
    <>
      {isBreak && (
        <>
          <line x1={p.x} x2={p.x} y1={p.y - 16} y2={p.y + 16} className="dg-break" />
          <text x={p.x} y={p.y - 20} className="dg-note" textAnchor="middle">{t("trains.diagram.changeTrains")}</text>
        </>
      )}
      <circle cx={p.x} cy={p.y} r={interchange ? 5 : 3.5} className={`dg-stop${interchange ? " ix" : ""}`} data-k={p.k} onClick={onPick}>
        <title>{name}</title>
      </circle>
      <text x={lx} y={ly} className="dg-label" textAnchor={anchor} transform={`rotate(${angle} ${lx} ${ly})`} data-k={p.k} onClick={onPick}>
        <title>{name}</title>{short}
      </text>
    </>
  );
}

function DiagramBody({ line, width }) {
  const t = useT();
  const routes = lineRoutes(line);
  const color = lineColor(line);
  const W = Math.max(640, width - 24);
  const L = diagramLayout(routes, W);
  const breaks = new Set((routes[0].section_breaks || []).map((i) => routes[0].stations[i]));
  const hasLive = !NO_LIVE_FEED.includes(line);
  const selectStation = useStore((s) => s.selectStation);

  // Hand the layout to the train layer once the SVG (and its #dg-trains group) is in the page.
  useLayoutEffect(() => {
    setDiagramLayout(L);
    return () => setDiagramLayout(null);
  });

  return (
    <>
      <div className="dg-scroll">
        <svg className="dg-svg" width={W} height={L.height} viewBox={`0 0 ${W} ${L.height}`}>
          {L.ring
            ? <rect x={L.x0 - L.R} y={L.cy - L.R} width={L.x1 - L.x0 + 2 * L.R} height={2 * L.R} rx={L.R} fill="none" stroke={color} strokeWidth="5" />
            : <line x1={L.pts[0].x} x2={L.pts[L.pts.length - 1].x} y1={L.y} y2={L.y} stroke={color} strokeWidth="5" strokeLinecap="round" />}
          {L.pts.map((p) => <Stop key={p.k} p={p} ring={L.ring} isBreak={breaks.has(p.k)} onPick={() => selectStation(p.k)} />)}
          <g id="dg-trains"></g>
        </svg>
      </div>
      <div className="dg-legend">
        {routes.map((r, i) => (
          <span key={r.id}>
            <i className={`dg-arrow ${i ? "b" : "a"}`} style={{ color }}></i>
            {r.circular ? t(i ? "trains.diagram.inside" : "trains.diagram.outside") : t(i ? "trains.diagram.below" : "trains.diagram.above", { dest: r.destination })}
          </span>
        ))}
        {!hasLive && <span className="meta">{t("trains.diagram.noFeed")}</span>}
      </div>
    </>
  );
}

export default function Diagram() {
  const t = useT();
  const line = useStore((s) => s.diagramLine);
  const closeDiagram = useStore((s) => s.closeDiagram);
  const openGapLine = useStore((s) => s.openGapLine);
  useTrains((s) => s.routesReady); // re-render once routes arrive
  const ref = useRef(null);
  const [width, setWidth] = useState(0);
  const opened = useRef(false);

  // The map shares the column with the diagram, so it must re-measure when the diagram opens or closes.
  useEffect(() => {
    if (!line && !opened.current) return;
    opened.current = !!line;
    const map = getMap();
    if (map) map.invalidateSize();
  }, [line]);

  // The diagram is laid out to the panel's width: measure on open and redraw on window resize.
  useLayoutEffect(() => {
    if (!line) return;
    const measure = () => { if (ref.current) setWidth(ref.current.clientWidth); };
    measure();
    addEventListener("resize", measure);
    return () => removeEventListener("resize", measure);
  }, [line]);

  if (!line) return null;
  const hasRoutes = lineRoutes(line).length > 0;

  const onMouseMove = (e) => {
    const t = e.target.closest(".dg-train");
    if (!t) return hideTip();
    const html = trainTip(+t.dataset.id);
    if (html) showTip(html, e);
  };

  return (
    <div className="diagram" id="diagram" ref={ref} onMouseMove={onMouseMove} onMouseLeave={hideTip}>
      <div className="dg-head">
        <Chip line={line} /><b>{t("trains.diagram.line", { line })}</b>
        <span className="meta" id="dg-count"></span>
        <button className="back" id="dg-gaps" onClick={() => openGapLine(line)}>{t("trains.diagram.gaps")}</button>
        <button className="dg-close" id="dg-close" aria-label={t("trains.diagram.close")} onClick={closeDiagram}><CloseIcon /></button>
      </div>
      {!hasRoutes
        ? <div className="empty">{t("trains.diagram.noRoutes")}</div>
        : width > 0 && <DiagramBody line={line} width={width} />}
    </div>
  );
}
