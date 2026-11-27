// Train markers, time slider/playback state and the line diagram's trains.
//
// Positions come from /api/trains as a "time coordinate" x along a route (seconds of running time
// from the route's start). Between estimates each train advances at running speed but never past the
// station it's approaching. The drawn train runs faster or slower (within limits) to catch up with
// each new estimate rather than jumping, and stands at each station for the first DWELL_S seconds of
// the next segment's time.
//
// A train missing from a snapshot is dead-reckoned: it keeps running on schedule, through stations,
// until an estimate picks it up again (within REMATCH_MAX_S) or DEAD_RECKON_S passes. Each board only
// shows its nearest train, so a train that has just passed a station is often invisible for a hop while
// the next board still counts down to the train ahead. Nothing reports the last hop into a terminus
// (no board shows trains arriving "towards" their own terminus), so a train past the last board is
// dead-reckoned all the way and retired when it gets there. Where trains change (Lines 7, 9 and 10's
// section breaks) a run ends the same way: the train turns back there and /api/trains reports it again on
// the other direction's route, so it never runs on into the other section (see runEnd).
//
// All of this runs outside React: the frame loop owns `tr`, mirrors mode/playing/speed/timeline into
// useTrains for the Timebar, and writes the time label and slider position straight to the elements
// the Timebar registers with bindTimebar().
import L from "leaflet";
import { useStore, lineColor } from "../store.js";
import { whenMap, isZooming, isLiveZooming } from "../lib/map.js";
import { getJSON } from "../lib/api.js";
import { esc } from "../lib/format.js";
import { fmtDate, t as tr_ } from "../lib/i18n.js";
import { showTip, hideTip } from "../lib/tooltip.jsx";
import { pulseAt } from "../lib/motion.js";
import { useTrains } from "./trainStore.js";
import { STATIC_DEMO } from "../demo/flag.js";

const LIVE_FETCH_MS = 15_000;
const TIMELINE_REFRESH_MS = 300_000;
const MATCH_MAX_S = 180; // same train across snapshots if within this (time coordinate)
// Replaying 3 h of logged polls (2026-10-22): 240 s / 300 s cut trains vanishing mid-route by ~70%
// and before the terminus to none; longer horizons gained little and keep ghosts around longer.
const DEAD_RECKON_S = 240; // an unreported train is dropped after this long (snapshot time), unless past the last board
const REMATCH_MAX_S = 300; // a dead-reckoned train's position is less certain: match it within this
const DWELL_S = 20; // seconds stood at each station (capped at 35% of a segment's time)
const CATCHUP_S = 45; // a train this far behind its estimate runs at 2x speed (simulated seconds)
const MAX_RATE = 2.5; // fastest catch-up, as a multiple of normal running speed
const JUMP_S = 240; // further off than this (e.g. after a seek): jump straight to the estimate
const HOVER_PX = 9;
const CLICK_PX = 12; // a little more forgiving than hover, for fingers
const INFO_MS = 500; // how often the open popup's details refresh
const SNAP_GAP_S = 120; // a snapshot older than this before tau means "no data here"
const PULSE_MAX_SPEED = 10; // arrival pulses in live mode and playback up to this speed (more is constant flashing)
const DIAGRAM_MS = 200; // diagram trains redraw ~5x/s

const tr = {
  routes: {}, // id -> route (+ prepared geometry)
  markers: new Map(), // id -> {route, d0, at, next, xDisp, marker, missedAt, drFrom}
  nextId: 1,
  mode: "live", // or "history"
  playing: false,
  speed: 60,
  tau: Date.now() / 1000, // current displayed time (s)
  clockOffset: 0, // server - client (s)
  live: null, // latest live snapshot
  snaps: [], // history snapshots, sorted by at
  fetchedFrom: null, // history window already requested
  fetchedUntil: null,
  pending: null,
  seekId: 0,
  appliedAt: null,
  timeline: null,
  layout: null, // the open diagram's layout (set by Diagram)
};

let map = null;
let trainRenderer = null;
const ui = { time: null, slider: null }; // timebar elements the loop writes to
let sliderDragging = false;

const showTrains = () => useStore.getState().settings.trains;
const diagramLine = () => useStore.getState().diagramLine;
const stations = () => useStore.getState().stations;

// ---------- geometry ----------
function metres(a, b) {
  const dy = (b[0] - a[0]) * 111320, dx = (b[1] - a[1]) * 111320 * Math.cos((a[0] * Math.PI) / 180);
  return Math.hypot(dx, dy);
}

function prepareRoute(r) {
  r.total = r.cum_s[r.cum_s.length - 1];
  r.segLens = r.segments.map((seg) => {
    const acc = [0];
    for (let k = 1; k < seg.length; k++) acc.push(acc[k - 1] + metres(seg[k - 1], seg[k]));
    return acc;
  });
  return r;
}

const wrap = (r, x) => (r.circular ? ((x % r.total) + r.total) % r.total : Math.min(Math.max(x, 0), r.total));

// Index i >= 1 of the station a train at x is approaching (cum_s[i-1] <= x <= cum_s[i]).
function segIndex(r, x) {
  let lo = 1, hi = r.cum_s.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (r.cum_s[mid] < x) lo = mid + 1; else hi = mid;
  }
  return lo;
}

// How far along segment i (0..1) a train at x has *moved*: it stands at the previous station first.
function segFraction(r, x, i) {
  const a = r.cum_s[i - 1], run = r.cum_s[i] - a;
  if (run <= 0) return 1;
  const dwell = Math.min(DWELL_S, run * 0.35);
  return Math.min(1, Math.max(0, (x - a - dwell) / (run - dwell)));
}

function routePoint(r, x) {
  x = wrap(r, x);
  const i = segIndex(r, x);
  const f = segFraction(r, x, i);
  const seg = r.segments[i - 1], lens = r.segLens[i - 1];
  if (!seg || seg.length < 2) {
    const st = stations(), s0 = st[r.stations[i - 1]], s1 = st[r.stations[i]];
    return s0 && s1 ? [s0.lat + (s1.lat - s0.lat) * f, s0.lon + (s1.lon - s0.lon) * f] : null;
  }
  const target = f * lens[lens.length - 1];
  let k = 1;
  while (k < lens.length - 1 && lens[k] < target) k++;
  const span = lens[k] - lens[k - 1] || 1, g = (target - lens[k - 1]) / span;
  return [seg[k - 1][0] + (seg[k][0] - seg[k - 1][0]) * g, seg[k - 1][1] + (seg[k][1] - seg[k - 1][1]) * g];
}

// ---------- train marker ----------
// An arrowhead in the line's colour pointing the way the train is going; stations stay round, so the
// two no longer look alike. It's a circle marker (same canvas renderer, hit area and bounds) that
// draws itself rotated.
const ARROW_TIP = 8, ARROW_BACK = 6, ARROW_HALF_W = 6.5, ARROW_NOTCH = 3; // px from the train's position
const ARROW_RADIUS = ARROW_TIP; // bounds/hit radius
const HEADING_AHEAD_S = 20; // heading = direction to where the train will be this much later

const TrainArrow = L.CircleMarker.extend({
  setHeading(rad) {
    if (rad !== this._heading) { this._heading = rad; this.redraw(); }
    return this;
  },
  _updatePath() {
    const r = this._renderer;
    if (!r._drawing || this._empty()) return;
    const ctx = r._ctx, p = this._point, o = this.options;
    ctx.save();
    ctx.translate(p.x, p.y);
    ctx.rotate(this._heading || 0);
    ctx.beginPath();
    ctx.moveTo(ARROW_TIP, 0);
    ctx.lineTo(-ARROW_BACK, -ARROW_HALF_W);
    ctx.lineTo(-ARROW_BACK + ARROW_NOTCH, 0);
    ctx.lineTo(-ARROW_BACK, ARROW_HALF_W);
    ctx.closePath();
    ctx.lineJoin = "round";
    ctx.lineWidth = o.weight;
    ctx.strokeStyle = o.color;
    ctx.stroke();
    ctx.fillStyle = o.fillColor;
    ctx.fill();
    ctx.restore();
  },
});

// Screen-space direction of travel at x, or null while the train stands still (keep the last one).
function heading(r, x, ll) {
  const ahead = routePoint(r, x + HEADING_AHEAD_S);
  if (!ahead) return null;
  const a = map.latLngToLayerPoint(ll), b = map.latLngToLayerPoint(ahead);
  return a.distanceTo(b) < 0.5 ? null : Math.atan2(b.y - a.y, b.x - a.x);
}

// ---------- snapshots -> markers ----------
function circDelta(r, from, to) {
  let d = to - from;
  if (r.circular) {
    d = ((d % r.total) + r.total) % r.total;
    if (d > r.total / 2) d -= r.total;
  }
  return d;
}

function targetX(m, tau) {
  const r = tr.routes[m.route];
  if (m.missedAt != null) {
    // Dead-reckoned: on schedule from where it was last estimated, through stations, up to the terminus.
    const x = m.drFrom + Math.max(0, tau - m.missedAt);
    return r.circular ? x : Math.min(x, runEnd(r, m));
  }
  // d0 = running time still to go to the approached station at snapshot time; it shrinks as time passes.
  return r.cum_s[m.next] - Math.max(0, m.d0 - Math.max(0, tau - m.at));
}

// Where a train's run ends (linear routes): the first section break at or after the station it was last seen
// approaching (trains change there: Estadio Metropolitano, Puerta de Arganda, Tres Olivos), else the terminus.
function runEndIndex(r, m) {
  const b = (r.section_breaks || []).find((k) => k >= m.next);
  return b ?? r.cum_s.length - 1;
}
const runEnd = (r, m) => r.cum_s[runEndIndex(r, m)];

// Past the last station with a board before the end of its run (linear routes): no estimate can pick the
// train up again.
const pastLastBoard = (r, m, x) => !r.circular && x > r.cum_s[runEndIndex(r, m) - 1];

function applySnapshot(snap) {
  if (tr.appliedAt === snap.at) return;
  tr.appliedAt = snap.at;
  const byRoute = {};
  for (const t of snap.trains) if (tr.routes[t.route]) (byRoute[t.route] ||= []).push(t);
  const unmatched = new Set(tr.markers.keys());
  for (const [rid, list] of Object.entries(byRoute)) {
    const r = tr.routes[rid];
    const existing = [...tr.markers.entries()]
      .filter(([, m]) => m.route === rid && !(m.missedAt != null && pastLastBoard(r, m, m.xDisp)));
    const pairs = [];
    list.forEach((t, ti) => existing.forEach(([id, m]) => {
      const d = Math.abs(circDelta(r, m.xDisp, t.x));
      if (d <= (m.missedAt != null ? REMATCH_MAX_S : MATCH_MAX_S)) pairs.push([d, ti, id]);
    }));
    pairs.sort((a, b) => a[0] - b[0]);
    const usedT = new Set(), usedM = new Set();
    for (const [, ti, id] of pairs) {
      if (usedT.has(ti) || usedM.has(id)) continue;
      usedT.add(ti); usedM.add(id); unmatched.delete(id);
      const m = tr.markers.get(id);
      Object.assign(m, trainState(r, list[ti], snap.at));
      delete m.missedAt;
      delete m.drFrom;
    }
    list.forEach((t, ti) => {
      if (usedT.has(ti)) return;
      const m = { route: rid, ...trainState(r, t, snap.at), xDisp: t.x, marker: null };
      tr.markers.set(tr.nextId++, m);
    });
  }
  // An unreported train is dead-reckoned (see targetX) and stays in the matching pool, so an estimate
  // that comes back picks it up again. Past the last board it runs on to the terminus (the frame loop
  // retires it there).
  for (const id of unmatched) {
    const m = tr.markers.get(id);
    if (m.missedAt == null) { m.drFrom = targetX(m, snap.at); m.missedAt = snap.at; }
    const r = tr.routes[m.route];
    if (snap.at - m.missedAt >= DEAD_RECKON_S && !pastLastBoard(r, m, targetX(m, snap.at))) removeMarker(id);
  }
}

function trainState(r, t, at) {
  let d0 = r.cum_s[t.next_station] - t.x;
  if (d0 < 0 && r.circular) d0 += r.total;
  return { d0: Math.max(0, d0), at, next: t.next_station };
}

function removeMarker(id) {
  const m = tr.markers.get(id);
  if (m && m.marker) map.removeLayer(m.marker);
  tr.markers.delete(id);
}

function clearMarkers() {
  for (const id of [...tr.markers.keys()]) removeMarker(id);
  tr.appliedAt = null;
}

// Where a train is heading and what it reaches next, for its tooltip and popup.
function trainInfo(m) {
  const r = tr.routes[m.route];
  const i = segIndex(r, wrap(r, m.xDisp));
  const eta = Math.max(0, Math.round((r.cum_s[i] - wrap(r, m.xDisp)) / 60));
  const dest = r.circular ? tr_(r.id.endsWith("-1") ? "trains.tip.loopCw" : "trains.tip.loopAcw") : r.destination;
  return { line: r.line, dest, next: r.names[i], eta, nextKey: r.stations[i] };
}

function trainLabel(m) {
  const t = trainInfo(m);
  return `<b>${esc(tr_("trains.tip.line", { line: t.line }))}</b> → ${esc(t.dest)}<br>` +
    `${esc(tr_(t.eta ? "trains.tip.nextIn" : "trains.tip.nextNow", { name: t.next, n: t.eta }))}` +
    `<br><span style="opacity:.75">${esc(tr_("trains.tip.estimated"))}</span>`;
}

// Tooltip HTML for a diagram train (its data-id is the marker id), or null if it has gone.
// The time the map is showing (now in live mode, the replay time in history), for other views to follow.
export const currentTime = () => tr.tau;

export function trainTip(id) {
  const m = tr.markers.get(id);
  return m ? trainLabel(m) : null;
}

// ---------- time ----------
function currentSnapshot() {
  if (tr.mode === "live") return tr.live;
  const s = tr.snaps;
  let lo = 0, hi = s.length - 1, best = null;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (s[mid].at <= tr.tau) { best = s[mid]; lo = mid + 1; } else hi = mid - 1;
  }
  return best && tr.tau - best.at <= SNAP_GAP_S ? best : null;
}

async function fetchLive() {
  if (tr.mode !== "live") return;
  try {
    const snap = await getJSON("/api/trains");
    tr.clockOffset = snap.at - Date.now() / 1000;
    tr.live = snap;
  } catch { /* the live pill already reports feed problems */ }
}

async function ensureHistory() {
  if (tr.mode !== "history" || tr.pending) return;
  const ahead = Math.max(300, tr.speed * 30);
  const contiguous = tr.fetchedUntil !== null && tr.fetchedFrom <= tr.tau && tr.fetchedUntil >= tr.tau;
  if (contiguous && tr.fetchedUntil >= tr.tau + ahead / 2) return;
  if (tr.timeline && !inLogged(tr.tau)) return;
  const start = contiguous ? tr.fetchedUntil : tr.tau - SNAP_GAP_S;
  const end = start + ahead;
  const token = tr.seekId;
  tr.pending = getJSON(`/api/trains/range?start=${start}&end=${end}&limit=600`)
    .then((res) => {
      if (tr.mode !== "history" || token !== tr.seekId) return; // superseded by a seek
      if (!contiguous) { tr.snaps = []; tr.fetchedFrom = start; }
      const last = tr.snaps.length ? tr.snaps[tr.snaps.length - 1].at : -Infinity;
      // Keep memory bounded: drop snapshots well behind the playhead.
      tr.snaps = tr.snaps.concat(res.snapshots.filter((x) => x.at > last)).filter((x) => x.at >= tr.tau - 600);
      const full = res.snapshots.length >= 600;
      tr.fetchedUntil = full ? res.snapshots[res.snapshots.length - 1].at : end;
    })
    .catch(() => {})
    .finally(() => { tr.pending = null; });
}

// Is anything logged at or after `t`? (stop prefetching past the end of the day's data)
function inLogged(t) {
  return !tr.timeline || tr.timeline.intervals.some(([, b]) => b >= t);
}

// ---------- frame loop ----------
let lastFrame = performance.now();
let lastDiagram = 0;
let lastCount = 0;
function frame(now) {
  const dt = Math.min(0.5, (now - lastFrame) / 1000);
  lastFrame = now;
  if (tr.mode === "live") tr.tau = Date.now() / 1000 + tr.clockOffset;
  else {
    if (tr.playing) {
      tr.tau += dt * tr.speed;
      if (tr.timeline && tr.tau >= tr.timeline.end) { tr.tau = tr.timeline.end; setPlaying(false); }
    }
    ensureHistory();
  }
  const snap = currentSnapshot();
  if (!snap) {
    if (tr.markers.size) clearMarkers();
  } else {
    applySnapshot(snap);
    const show = showTrains();
    // During a gesture zoom the train canvas is redrawn every frame (map/liveCanvas.js), so trains keep
    // moving. During Leaflet's CSS zoom animation (buttons, keys) it's only scaled; drawing on it then
    // would put trains in the wrong place, so they keep moving underneath and are drawn at zoomend.
    const still = isZooming() && !isLiveZooming();
    const dtSim = tr.mode === "live" ? dt : tr.playing ? dt * tr.speed : 0;
    const atTerminus = [];
    for (const [id, m] of tr.markers) {
      const r = tr.routes[m.route];
      const target = targetX(m, tr.tau);
      const err = circDelta(r, m.xDisp, target);
      const jumped = dtSim === 0 || Math.abs(err) > JUMP_S;
      if (jumped) {
        m.xDisp = target; // paused, or far off after a seek
      } else {
        // Run at normal speed, faster when behind the estimate, slower (down to a stop) when ahead.
        m.xDisp += Math.min(MAX_RATE, Math.max(0, 1 + err / CATCHUP_S)) * dtSim;
        // Never past the station it's estimated to be approaching (a dead-reckoned train runs on).
        const cap = m.missedAt == null ? r.cum_s[m.next] : r.circular ? null : runEnd(r, m);
        if (cap !== null && circDelta(r, m.xDisp, cap) < 0) m.xDisp = cap;
      }
      if (m.missedAt != null && !r.circular && m.xDisp >= runEnd(r, m)) { atTerminus.push(id); continue; }
      // Moving into a new segment means the train has just reached the station that starts it.
      const seg = segIndex(r, wrap(r, m.xDisp));
      const arrived = !jumped && m.seg !== undefined && seg !== m.seg;
      m.seg = seg;
      const ll = routePoint(r, m.xDisp);
      if (!ll || !show) {
        if (m.marker) { map.removeLayer(m.marker); m.marker = null; }
        continue;
      }
      if (still) continue;
      if (!m.marker) {
        m.marker = new TrainArrow(ll, {
          renderer: trainRenderer, radius: ARROW_RADIUS, weight: 2, color: "#ffffff",
          fillColor: lineColor(r.line), fillOpacity: 1, interactive: false,
        }).addTo(map);
      } else m.marker.setLatLng(ll);
      const dir = heading(r, m.xDisp, ll);
      if (dir !== null) m.marker.setHeading(dir);
      if (arrived && (tr.mode === "live" || tr.speed <= PULSE_MAX_SPEED)) pulseAt(map, ll, lineColor(r.line), trainRenderer);
    }
    for (const id of atTerminus) removeMarker(id);
  }
  updateTimeLabel();
  if (!isZooming()) trackSelected(now);
  // Trains currently drawn, for the top bar's status island (at most once a second, only on change).
  if (now - lastCount > 1000) {
    lastCount = now;
    let n = 0;
    for (const m of tr.markers.values()) if (m.marker) n++;
    if (n !== useTrains.getState().onMap) useTrains.setState({ onMap: n });
  }
  if (diagramLine() && now - lastDiagram > DIAGRAM_MS) { lastDiagram = now; drawDiagramTrains(); }
  requestAnimationFrame(frame);
}

// Hover details for the train nearest the cursor (the train pane itself ignores the mouse).
let trainTipShown = false;
// The drawn train nearest a point on the map (container pixels), within `px`; null if none.
function nearestTrain(point, px) {
  let best = null, bestD = px;
  for (const [id, m] of tr.markers) {
    if (!m.marker) continue;
    const d = map.latLngToContainerPoint(m.marker.getLatLng()).distanceTo(point);
    if (d <= bestD) { best = { id, m }; bestD = d; }
  }
  return best;
}

function bindMapHover() {
  map.on("mousemove", (e) => {
    const hit = nearestTrain(e.containerPoint, HOVER_PX);
    if (hit && hit.id !== useTrains.getState().selected) { showTip(trainLabel(hit.m), e.originalEvent); trainTipShown = true; }
    else if (trainTipShown) { hideTip(); trainTipShown = false; }
  });
  map.on("mouseout", () => { if (trainTipShown) { hideTip(); trainTipShown = false; } });
  // Clicking a train opens its popup; clicking elsewhere on the map closes it (not while the Route tab
  // is picking a point). Dragging the map stops following.
  map.on("click", (e) => {
    if (useStore.getState().pickMode) return;
    const hit = nearestTrain(e.containerPoint, CLICK_PX);
    if (hit) { selectTrain(hit.id); hideTip(); trainTipShown = false; }
    else if (useTrains.getState().selected) selectTrain(null);
  });
  map.on("dragstart", () => { if (useTrains.getState().following) useTrains.setState({ following: false }); });
}

// ---------- the selected train (popup, follow) ----------
let trainPopup = null; // a Leaflet popup the TrainPopup component fills
let lastInfo = 0;
export const bindTrainPopup = (popup) => { trainPopup = popup; };
export const trainLatLng = (id) => { const m = tr.markers.get(id); return m && m.marker ? m.marker.getLatLng() : null; };
export function selectTrain(id) {
  const m = id == null ? null : tr.markers.get(id);
  useTrains.setState({ selected: m ? id : null, following: false, info: m ? trainInfo(m) : null });
}
export function setFollowing(on) {
  useTrains.setState({ following: on });
  const m = tr.markers.get(useTrains.getState().selected);
  if (on && m && m.marker) map.panTo(m.marker.getLatLng());
}

// Called every frame: keep the popup on its train, follow it, refresh its details twice a second,
// and let go when the train leaves the map.
function trackSelected(now) {
  const { selected, following } = useTrains.getState();
  if (selected == null) return;
  const m = tr.markers.get(selected);
  if (!m || !m.marker) { selectTrain(null); return; }
  const ll = m.marker.getLatLng();
  if (trainPopup) trainPopup.setLatLng(ll);
  if (following) {
    const off = map.latLngToContainerPoint(ll).distanceTo(map.getSize().divideBy(2));
    if (off > 1) map.panTo(ll, { animate: false });
  }
  if (now - lastInfo > INFO_MS) { lastInfo = now; useTrains.setState({ info: trainInfo(m) }); }
}

// ---------- time bar ----------
export const fmtClock = (ts, sec = true) => fmtDate(ts, { hour: "2-digit", minute: "2-digit", ...(sec ? { second: "2-digit" } : {}) });

// Written every frame, but the DOM is only touched when the text changes (once a second at most).
function updateTimeLabel() {
  const el = ui.time;
  if (!el) return;
  const label = tr.mode === "live" ? tr_("trains.tb.liveClock", { time: fmtClock(tr.tau, false) }) : fmtClock(tr.tau);
  const gap = tr.mode === "history" && !currentSnapshot();
  const text = gap ? `${label} · ${tr_("trains.tb.noData")}` : label;
  if (el.textContent !== text) el.textContent = text;
  const v = String(Math.round(tr.tau));
  if (tr.mode === "history" && tr.timeline && !sliderDragging && ui.slider && ui.slider.value !== v) ui.slider.value = v;
}

// The Timebar hands over its time label and slider; returns the unbind function.
export function bindTimebar({ time, slider }) {
  ui.time = time;
  ui.slider = slider;
  if (time && !time.textContent) time.textContent = "--:--";
  return () => { ui.time = ui.slider = null; };
}

export function setMode(mode) {
  tr.mode = mode;
  useTrains.setState({ mode });
  clearMarkers();
  if (mode === "live") {
    setPlaying(false);
    tr.snaps = [];
    tr.fetchedFrom = tr.fetchedUntil = null;
    fetchLive();
    // The Timebar parks the slider at its max when the mode turns live.
  }
}

export function setPlaying(p) {
  tr.playing = p;
  useTrains.setState({ playing: p });
}

export function setSpeed(speed) {
  tr.speed = speed;
  useTrains.setState({ speed });
}

async function loadTimeline(day) {
  const tl = await getJSON(`/api/timeline${day ? `?day=${encodeURIComponent(day)}` : ""}`);
  tr.timeline = tl.days.length ? tl : null;
  useTrains.setState({ tl }); // the Timebar redraws the day list, slider range and logged intervals
}

function seek(t) {
  if (tr.mode !== "history") setMode("history");
  tr.tau = t;
  tr.seekId++;
  tr.snaps = [];
  tr.fetchedFrom = tr.fetchedUntil = null;
  clearMarkers();
  ensureHistory();
}

// Slider: "input" while dragging seeks; "change" (released) hands the slider back to the loop.
export function sliderInput(t) { sliderDragging = true; seek(t); }
export function sliderRelease() { sliderDragging = false; }

export function togglePlay() {
  if (tr.mode === "live") {
    // Start replaying from the beginning of the newest logged stretch.
    const iv = tr.timeline && tr.timeline.intervals;
    if (!iv || !iv.length) return;
    seek(iv[iv.length - 1][0]);
  }
  setPlaying(!tr.playing);
}

export async function changeDay(day) {
  await loadTimeline(day);
  if (tr.timeline && tr.timeline.intervals.length) seek(tr.timeline.intervals[0][0]);
}

// The day currently picked in the day select (none when there is no history yet).
const selectedDay = () => {
  const tl = useTrains.getState().tl;
  return tl && tl.days.length ? tl.day : undefined;
};

// ---------- line diagram ----------
export function lineRoutes(line) {
  return Object.values(tr.routes).filter((r) => r.line === line).sort((a, b) => a.id.localeCompare(b.id));
}

// Diagram calls this after each render with its station layout (null when closed).
export function setDiagramLayout(layout) {
  tr.layout = layout;
  if (layout) drawDiagramTrains();
}

// Diagram position of a train: interpolate between the axis points of the two stations it's between.
function diagramPoint(r, x) {
  const L = tr.layout;
  if (!L) return null;
  x = wrap(r, x);
  const i = segIndex(r, x);
  const f = segFraction(r, x, i);
  const idx = (k) => L.pts.findIndex((p) => p.k === k);
  const a = idx(r.stations[i - 1]), b = idx(r.stations[i]);
  if (a < 0 || b < 0) return null;
  if (L.ring) {
    const n = L.pts.length;
    let d = b - a;
    if (d > n / 2) d -= n;
    if (d < -n / 2) d += n;
    return L.at((L.P * (a + d * f)) / n);
  }
  const pa = L.pts[a], pb = L.pts[b];
  return { x: pa.x + (pb.x - pa.x) * f, y: L.y, nx: 0, ny: -1, dir: Math.sign(pb.x - pa.x) };
}

// Trains go into the diagram's <g id="dg-trains"> as raw SVG: React renders the static diagram
// once and this redraws only the trains, ~5x a second, without re-rendering React.
function drawDiagramTrains() {
  const g = document.getElementById("dg-trains");
  const line = diagramLine();
  if (!g || !line || !tr.layout) return;
  const routes = lineRoutes(line);
  const color = lineColor(line);
  let html = "", count = 0;
  if (showTrains()) {
    for (const [id, m] of tr.markers) {
      const ri = routes.findIndex((r) => r.id === m.route);
      if (ri < 0) continue;
      const r = routes[ri];
      const p = diagramPoint(r, m.xDisp);
      if (!p) continue;
      count++;
      // Direction 1 sits on the outer/upper side, direction 2 on the inner/lower side.
      const off = ri === 0 ? 13 : -13;
      const cx = p.x + p.nx * off, cy = p.y + p.ny * off;
      let angle;
      if (tr.layout.ring) {
        const q = diagramPoint(r, m.xDisp + 20) || p;
        angle = (Math.atan2(q.y - p.y, q.x - p.x) * 180) / Math.PI;
      } else angle = (p.dir || (ri === 0 ? 1 : -1)) > 0 ? 0 : 180;
      html += `<path d="M -7 -5 L 7 0 L -7 5 Z" transform="translate(${cx.toFixed(1)} ${cy.toFixed(1)}) rotate(${angle.toFixed(0)})"
        fill="${color}" class="dg-train" data-id="${id}"/>`;
    }
  }
  g.innerHTML = html;
  const c = document.getElementById("dg-count");
  if (c) c.textContent = tr_("trains.diagram.count", { n: count, when: tr.mode === "live" ? tr_("trains.diagram.live") : fmtClock(tr.tau) });
}

// The static demo has no live feed: it opens replaying the recorded day from the morning peak.
function startDemoReplay() {
  if (!tr.timeline) return;
  tr.speed = 60;
  useTrains.setState({ speed: 60 });
  seek(tr.timeline.start + 4 * 3600 + 1800); // 08:30 (the service day starts at 04:00)
  setPlaying(true);
}

// ---------- boot ----------
let started = false;
export async function startTrainLayer() {
  if (started) return;
  started = true;
  map = await whenMap();
  if (!useStore.getState().network) return;
  // Trains sit above the station dots but must not take their clicks: the pane ignores pointer events
  // and hover details come from the nearest train to the cursor (see bindMapHover).
  const trainPane = map.getPane("trains") || map.createPane("trains");
  trainPane.style.zIndex = 450;
  trainPane.style.pointerEvents = "none";
  trainRenderer = L.canvas({ pane: "trains" });
  bindMapHover();
  // Toggling trains off/on should show in the diagram straight away, not on its next redraw.
  useStore.subscribe((s, prev) => { if (s.settings.trains !== prev.settings.trains) drawDiagramTrains(); });
  try {
    const { routes } = await getJSON("/api/routes");
    for (const r of routes) tr.routes[r.id] = prepareRoute(r);
  } catch (err) {
    console.warn("routes unavailable", err);
    return;
  }
  useTrains.setState({ routesReady: true });
  loadTimeline().then(() => { if (STATIC_DEMO) startDemoReplay(); }).catch(() => {});
  setInterval(() => { if (tr.mode === "live") loadTimeline(selectedDay()).catch(() => {}); }, TIMELINE_REFRESH_MS);
  await fetchLive();
  setInterval(fetchLive, LIVE_FETCH_MS);
  requestAnimationFrame(frame);
}
