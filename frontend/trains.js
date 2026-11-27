"use strict";
// Train markers, time slider/playback and the line diagram. Builds on app.js globals
// (map, state, $, esc, chip, lineColor, getJSON, showTip, hideTip, networkReady).
//
// Positions come from /api/trains as a "time coordinate" x along a route (seconds of running time
// from the route's start). Between estimates each train advances at running speed but never past the
// station it's approaching. The drawn train runs faster or slower (within limits) to catch up with
// each new estimate rather than jumping, and stands at each station for the first DWELL_S seconds of
// the next segment's time.
//
// A train missing from a snapshot is dead-reckoned: it keeps running on schedule, through stations,
// until an estimate picks it up again (within REMATCH_MAX_S) or DEAD_RECKON_S passes. Each board only
// shows its nearest train, so a train that has just passed a station is often invisible for a hop.
// Nothing reports the last hop into a terminus, so a train past the last board runs on to the
// terminus and is retired there. (Same rules as web/src/trains/trainLayer.js.)

const LIVE_FETCH_MS = 15_000;
const MATCH_MAX_S = 180; // same train across snapshots if within this (time coordinate)
const DEAD_RECKON_S = 240; // an unreported train is dropped after this long (snapshot time), unless past the last board
const REMATCH_MAX_S = 300; // a dead-reckoned train's position is less certain: match it within this
const DWELL_S = 20; // seconds stood at each station (capped at 35% of a segment's time)
const CATCHUP_S = 45; // a train this far behind its estimate runs at 2x speed (simulated seconds)
const MAX_RATE = 2.5; // fastest catch-up, as a multiple of normal running speed
const JUMP_S = 240; // further off than this (e.g. after a seek): jump straight to the estimate
const HOVER_PX = 9;
const SNAP_GAP_S = 120; // a snapshot older than this before tau means "no data here"
const PULSE_MAX_SPEED = 10; // arrival pulses in live mode and playback up to this speed (more is constant flashing)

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
  diagramLine: null,
};

// Trains sit above the station dots but must not take their clicks: the pane ignores pointer events
// and hover details come from the nearest train to the cursor (see the map mousemove handler below).
const trainPane = map.createPane("trains");
trainPane.style.zIndex = 450;
trainPane.style.pointerEvents = "none";
const trainRenderer = L.canvas({ pane: "trains" });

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
    const s0 = state.stations[r.stations[i - 1]], s1 = state.stations[r.stations[i]];
    return s0 && s1 ? [s0.lat + (s1.lat - s0.lat) * f, s0.lon + (s1.lon - s0.lon) * f] : null;
  }
  const target = f * lens[lens.length - 1];
  let k = 1;
  while (k < lens.length - 1 && lens[k] < target) k++;
  const span = lens[k] - lens[k - 1] || 1, g = (target - lens[k - 1]) / span;
  return [seg[k - 1][0] + (seg[k][0] - seg[k - 1][0]) * g, seg[k - 1][1] + (seg[k][1] - seg[k - 1][1]) * g];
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
    return r.circular ? x : Math.min(x, r.total);
  }
  // d0 = running time still to go to the approached station at snapshot time; it shrinks as time passes.
  return r.cum_s[m.next] - Math.max(0, m.d0 - Math.max(0, tau - m.at));
}

// Past the last station with a board (linear routes): no estimate can pick the train up again.
const pastLastBoard = (r, x) => !r.circular && x > r.cum_s[r.cum_s.length - 2];

function applySnapshot(snap) {
  if (tr.appliedAt === snap.at) return;
  tr.appliedAt = snap.at;
  const byRoute = {};
  for (const t of snap.trains) if (tr.routes[t.route]) (byRoute[t.route] ||= []).push(t);
  const unmatched = new Set(tr.markers.keys());
  for (const [rid, list] of Object.entries(byRoute)) {
    const r = tr.routes[rid];
    const existing = [...tr.markers.entries()]
      .filter(([, m]) => m.route === rid && !(m.missedAt != null && pastLastBoard(r, m.xDisp)));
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
    if (snap.at - m.missedAt >= DEAD_RECKON_S && !pastLastBoard(r, targetX(m, snap.at))) removeMarker(id);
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

function trainLabel(m) {
  const r = tr.routes[m.route];
  const i = segIndex(r, wrap(r, m.xDisp));
  const eta = Math.max(0, Math.round((r.cum_s[i] - wrap(r, m.xDisp)) / 60));
  const dest = r.circular ? (r.id.endsWith("-1") ? "loop, clockwise on the diagram" : "loop, anticlockwise on the diagram") : r.destination;
  return `<b>Line ${esc(r.line)}</b> → ${esc(dest)}<br>Next: ${esc(r.names[i])} ${eta ? `in ~${eta} min` : "now"}` +
    `<br><span style="opacity:.75">Estimated from platform displays</span>`;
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
    const show = $("#show-trains").checked;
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
        const cap = m.missedAt == null ? r.cum_s[m.next] : r.circular ? null : r.total;
        if (cap !== null && circDelta(r, m.xDisp, cap) < 0) m.xDisp = cap;
      }
      if (m.missedAt != null && !r.circular && m.xDisp >= r.total) { atTerminus.push(id); continue; }
      // Moving into a new segment means the train has just reached the station that starts it.
      const seg = segIndex(r, wrap(r, m.xDisp));
      const arrived = !jumped && m.seg !== undefined && seg !== m.seg;
      m.seg = seg;
      const ll = routePoint(r, m.xDisp);
      if (!ll || !show) {
        if (m.marker) { map.removeLayer(m.marker); m.marker = null; }
        continue;
      }
      if (!m.marker) {
        m.marker = L.circleMarker(ll, {
          renderer: trainRenderer, radius: 5.5, weight: 2, color: "#ffffff",
          fillColor: lineColor(r.line), fillOpacity: 1, interactive: false,
        }).addTo(map);
      } else m.marker.setLatLng(ll);
      if (arrived && (tr.mode === "live" || tr.speed <= PULSE_MAX_SPEED)) Motion.pulseAt(map, ll, lineColor(r.line), trainRenderer);
    }
    for (const id of atTerminus) removeMarker(id);
  }
  updateTimeLabel();
  if (tr.diagramLine && now - lastDiagram > 200) { lastDiagram = now; drawDiagramTrains(); }
  requestAnimationFrame(frame);
}

// Hover details for the train nearest the cursor (the train pane itself ignores the mouse).
let trainTip = false;
map.on("mousemove", (e) => {
  let best = null, bestD = HOVER_PX;
  for (const m of tr.markers.values()) {
    if (!m.marker) continue;
    const d = map.latLngToContainerPoint(m.marker.getLatLng()).distanceTo(e.containerPoint);
    if (d <= bestD) { best = m; bestD = d; }
  }
  if (best) { showTip(trainLabel(best), e.originalEvent); trainTip = true; }
  else if (trainTip) { hideTip(); trainTip = false; }
});
map.on("mouseout", () => { if (trainTip) { hideTip(); trainTip = false; } });

// ---------- time bar ----------
const fmtClock = (ts, sec = true) => new Date(ts * 1000).toLocaleTimeString("en-GB", {
  timeZone: "Europe/Madrid", hour: "2-digit", minute: "2-digit", ...(sec ? { second: "2-digit" } : {}),
});

function updateTimeLabel() {
  const label = tr.mode === "live" ? `Live · ${fmtClock(tr.tau, false)}` : fmtClock(tr.tau);
  const gap = tr.mode === "history" && !currentSnapshot();
  const el = $("#tb-time");
  const text = gap ? `${label} · no data` : label;
  if (el.textContent !== text) el.textContent = text;
  if (tr.mode === "history" && tr.timeline && !sliderDragging) $("#tb-slider").value = Math.round(tr.tau);
}

function setMode(mode) {
  tr.mode = mode;
  $("#tb-live").setAttribute("aria-pressed", String(mode === "live"));
  $("#timebar").classList.toggle("history", mode === "history");
  clearMarkers();
  if (mode === "live") {
    setPlaying(false);
    tr.snaps = [];
    tr.fetchedFrom = tr.fetchedUntil = null;
    fetchLive();
    if (tr.timeline) $("#tb-slider").value = $("#tb-slider").max;
  }
}

function setPlaying(p) {
  tr.playing = p;
  const b = $("#tb-play");
  b.textContent = p ? "❚❚" : "▶";
  b.setAttribute("aria-label", p ? "Pause" : "Play");
}

async function loadTimeline(day) {
  const tl = await getJSON(`/api/timeline${day ? `?day=${encodeURIComponent(day)}` : ""}`);
  tr.timeline = tl.days.length ? tl : null;
  const sel = $("#tb-day");
  sel.innerHTML = tl.days.length
    ? tl.days.slice().reverse().map((d) => `<option value="${d}"${d === tl.day ? " selected" : ""}>${
        new Date(`${d}T12:00:00`).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" })}</option>`).join("")
    : `<option>No history yet</option>`;
  sel.disabled = !tl.days.length;
  const slider = $("#tb-slider");
  if (!tr.timeline) { slider.disabled = true; return; }
  slider.disabled = false;
  slider.min = Math.round(tl.start);
  slider.max = Math.round(tl.end);
  const span = tl.end - tl.start;
  $("#tb-intervals").innerHTML = tl.intervals.map(([a, b]) =>
    `<i style="left:${(100 * (a - tl.start)) / span}%;width:${Math.max(0.3, (100 * (b - a)) / span)}%"></i>`).join("") +
    [6, 12, 18, 24].map((h) => `<b style="left:${(100 * (h - 4)) / 24}%">${String(h % 24).padStart(2, "0")}</b>`).join("");
  if (tr.mode === "live") slider.value = slider.max;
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

let sliderDragging = false;
$("#tb-slider").addEventListener("input", (e) => { sliderDragging = true; seek(+e.target.value); });
$("#tb-slider").addEventListener("change", () => { sliderDragging = false; });
$("#tb-live").addEventListener("click", () => setMode("live"));
$("#tb-play").addEventListener("click", () => {
  if (tr.mode === "live") {
    // Start replaying from the beginning of the newest logged stretch.
    const iv = tr.timeline && tr.timeline.intervals;
    if (!iv || !iv.length) return;
    seek(iv[iv.length - 1][0]);
  }
  setPlaying(!tr.playing);
});
$("#tb-speed").addEventListener("change", (e) => { tr.speed = +e.target.value; });
$("#tb-day").addEventListener("change", async (e) => {
  await loadTimeline(e.target.value);
  if (tr.timeline && tr.timeline.intervals.length) seek(tr.timeline.intervals[0][0]);
});
$("#show-trains").addEventListener("change", () => { if (tr.diagramLine) drawDiagramTrains(); });

// ---------- line diagram ----------
function lineRoutes(line) {
  return Object.values(tr.routes).filter((r) => r.line === line).sort((a, b) => a.id.localeCompare(b.id));
}

function openDiagram(line) {
  tr.diagramLine = line;
  const el = $("#diagram");
  el.hidden = false;
  renderDiagram();
  map.invalidateSize();
}

function closeDiagram() {
  tr.diagramLine = null;
  $("#diagram").hidden = true;
  map.invalidateSize();
}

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

function renderDiagram() {
  const line = tr.diagramLine;
  const el = $("#diagram");
  const routes = lineRoutes(line);
  const color = lineColor(line);
  const hasLive = routes.length && !["6", "ML2", "ML3", "ML4"].includes(line);
  const head = `<div class="dg-head">${chip(line)}<b>Line ${esc(line)}</b>
    <span class="meta" id="dg-count"></span>
    <button class="back" id="dg-gaps">Train gaps →</button>
    <button class="dg-close" id="dg-close" aria-label="Close diagram">✕</button></div>`;
  if (!routes.length) { el.innerHTML = head + `<div class="empty">No route data for this line.</div>`; bindDiagramHead(line); return; }
  const W = Math.max(640, el.clientWidth - 24);
  const L = diagramLayout(routes, W);
  tr.layout = L;
  let svg = `<svg class="dg-svg" width="${W}" height="${L.height}" viewBox="0 0 ${W} ${L.height}">`;
  if (L.ring) {
    svg += `<rect x="${L.x0 - L.R}" y="${L.cy - L.R}" width="${L.x1 - L.x0 + 2 * L.R}" height="${2 * L.R}" rx="${L.R}" fill="none" stroke="${color}" stroke-width="5"/>`;
  } else {
    svg += `<line x1="${L.pts[0].x}" x2="${L.pts[L.pts.length - 1].x}" y1="${L.y}" y2="${L.y}" stroke="${color}" stroke-width="5" stroke-linecap="round"/>`;
  }
  const breaks = new Set((routes[0].section_breaks || []).map((i) => routes[0].stations[i]));
  L.pts.forEach((p) => {
    const st = state.stations[p.k];
    const name = st ? st.name : p.k;
    const interchange = st && st.lines.length > 1;
    if (breaks.has(p.k)) {
      svg += `<line x1="${p.x}" x2="${p.x}" y1="${p.y - 16}" y2="${p.y + 16}" class="dg-break"/>
        <text x="${p.x}" y="${p.y - 20}" class="dg-note" text-anchor="middle">change trains</text>`;
    }
    svg += `<circle cx="${p.x}" cy="${p.y}" r="${interchange ? 5 : 3.5}" class="dg-stop${interchange ? " ix" : ""}" data-k="${esc(p.k)}"><title>${esc(name)}</title></circle>`;
    // Labels sit outside the ring / below the straight line, angled to fit.
    const lx = p.x + p.nx * (L.ring ? 14 : 0), ly = L.ring ? p.y + p.ny * 14 : p.y + 34;
    const angle = L.ring ? (p.ny < -0.5 ? -40 : p.ny > 0.5 ? 40 : 0) : 40;
    const anchor = L.ring ? (p.ny < -0.5 ? "start" : p.ny > 0.5 ? "start" : p.nx > 0 ? "start" : "end") : "start";
    const short = name.length > 17 ? `${name.slice(0, 16).trim()}…` : name;
    svg += `<text x="${lx}" y="${ly}" class="dg-label" text-anchor="${anchor}" transform="rotate(${angle} ${lx} ${ly})" data-k="${esc(p.k)}"><title>${esc(name)}</title>${esc(short)}</text>`;
  });
  svg += `<g id="dg-trains"></g></svg>`;
  const legend = routes.map((r, i) => `<span><i class="dg-arrow ${i ? "b" : "a"}" style="color:${color}"></i>${
    esc(r.circular ? (i ? "Inside: anticlockwise" : "Outside: clockwise") : `${i ? "Below" : "Above"}: to ${r.destination}`)}</span>`).join("");
  el.innerHTML = head + `<div class="dg-scroll">${svg}</div><div class="dg-legend">${legend}${
    hasLive ? "" : `<span class="meta">This line isn't in Metro's live display feed, so no trains can be shown.</span>`}</div>`;
  bindDiagramHead(line);
  el.querySelectorAll("[data-k]").forEach((n) => n.addEventListener("click", () => selectStation(n.dataset.k)));
  drawDiagramTrains();
}

function bindDiagramHead(line) {
  $("#dg-close").onclick = closeDiagram;
  $("#dg-gaps").onclick = () => openGapLine(line);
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

function drawDiagramTrains() {
  const g = document.getElementById("dg-trains");
  if (!g) return;
  const routes = lineRoutes(tr.diagramLine);
  const color = lineColor(tr.diagramLine);
  let html = "", count = 0;
  if ($("#show-trains").checked) {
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
  const c = $("#dg-count");
  if (c) c.textContent = `${count} train${count === 1 ? "" : "s"} · ${tr.mode === "live" ? "live" : fmtClock(tr.tau)}`;
}

$("#diagram").addEventListener("mousemove", (e) => {
  const t = e.target.closest(".dg-train");
  if (!t) return hideTip();
  const m = tr.markers.get(+t.dataset.id);
  if (m) showTip(trainLabel(m), e);
});
$("#diagram").addEventListener("mouseleave", hideTip);
addEventListener("resize", () => { if (tr.diagramLine) renderDiagram(); });

// ---------- boot ----------
(async function bootTrains() {
  await networkReady;
  if (!state.network) return;
  try {
    const { routes } = await getJSON("/api/routes");
    for (const r of routes) tr.routes[r.id] = prepareRoute(r);
  } catch (err) {
    console.warn("routes unavailable", err);
    return;
  }
  loadTimeline().catch(() => {});
  setInterval(() => { if (tr.mode === "live") loadTimeline($("#tb-day").value).catch(() => {}); }, 300_000);
  await fetchLive();
  setInterval(fetchLive, LIVE_FETCH_MS);
  requestAnimationFrame(frame);
})();
