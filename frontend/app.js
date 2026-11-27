"use strict";

const LIVE_REFRESH_MS = 30_000;
const STATUS_REFRESH_MS = 15_000;

const state = {
  network: null,
  lines: {},          // name -> line
  stations: {},       // key -> station
  markers: {},        // key -> leaflet marker
  live: null,         // last /api/live response
  boardsByStation: {},
  selected: null,
  tab: "route",
  gapLine: null,
};

// ---------- helpers ----------
const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtMin = (s) => (s == null ? "–" : (s / 60).toFixed(1));
const lineOrder = (a, b) => {
  const k = (n) => [n.startsWith("ML") ? 1 : 0, n === "R" ? 99 : parseInt(n.replace("ML", ""), 10) || 0];
  const [a1, a2] = k(a), [b1, b2] = k(b);
  return a1 - b1 || a2 - b2;
};

function ago(ts) {
  if (!ts) return "never";
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return `${Math.round(s)}s ago`;
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${(s / 3600).toFixed(1)} h ago`;
  return `${(s / 86400).toFixed(1)} days ago`;
}

function bytes(n) {
  if (n < 1e6) return `${(n / 1e3).toFixed(0)} KB`;
  if (n < 1e9) return `${(n / 1e6).toFixed(1)} MB`;
  return `${(n / 1e9).toFixed(2)} GB`;
}

// Lines whose brand colour is white (Ramal) are drawn in their text colour so they stay visible.
function lineColor(name) {
  const l = state.lines[name];
  if (!l) return "#888";
  return l.color.toUpperCase() === "#FFFFFF" ? l.text_color : l.color;
}

function chip(name, attrs = "") {
  const l = state.lines[name];
  const bg = l ? l.color : "#888", fg = l ? l.text_color : "#fff";
  const border = bg.toUpperCase() === "#FFFFFF" ? `box-shadow: inset 0 0 0 1.5px ${fg};` : "";
  const tag = attrs ? "button" : "span";
  return `<${tag} class="chip" style="background:${bg};color:${fg};${border}" ${attrs} title="Line ${esc(name)}">${esc(name)}</${tag}>`;
}

async function getJSON(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url}: ${r.status} ${await r.text()}`);
  return r.json();
}

const tooltip = $("#tooltip");
function showTip(html, ev) {
  tooltip.innerHTML = html;
  tooltip.hidden = false;
  const pad = 12, w = tooltip.offsetWidth, h = tooltip.offsetHeight;
  let x = ev.clientX + pad, y = ev.clientY + pad;
  if (x + w > innerWidth - 8) x = ev.clientX - w - pad;
  if (y + h > innerHeight - 8) y = ev.clientY - h - pad;
  tooltip.style.left = `${x}px`;
  tooltip.style.top = `${y}px`;
}
const hideTip = () => { tooltip.hidden = true; };

// ---------- map ----------
const map = L.map("map", { zoomControl: true, preferCanvas: true }).setView([40.4168, -3.7038], 12);
const dark = matchMedia("(prefers-color-scheme: dark)").matches;
L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 19,
  className: "base-tiles",
  attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> · Data: CRTM, Metro de Madrid',
}).addTo(map);

// Station dots scale with zoom so they don't swamp the lines at city scale.
const stationRadius = (interchange) => {
  const z = map.getZoom();
  const base = z <= 11 ? 2 : z <= 12 ? 2.6 : z <= 13 ? 3.4 : z <= 14 ? 4.2 : 5.2;
  return interchange ? base + 1.2 : base;
};
const EXITS_MIN_ZOOM = 15;
map.on("zoomend", () => {
  for (const [key, ms] of Object.entries(state.markers)) {
    for (const m of ms) m.setRadius(stationRadius(state.stations[key].points.length > 1));
  }
  updateExitsVisibility();
});

const linksLayer = L.layerGroup(), stationsLayer = L.layerGroup();

function drawNetwork() {
  const net = state.network;
  const lines = [...net.lines].sort((a, b) => lineOrder(a.name, b.name));
  for (const l of lines) {
    const white = l.color.toUpperCase() === "#FFFFFF";
    for (const path of l.paths) {
      if (white) {
        // Ramal: drawn like Metro's own map, a white line with a blue edge (Line 10 uses the same blue).
        L.polyline(path, { color: l.text_color, weight: 6, opacity: 0.95, interactive: false }).addTo(map);
        L.polyline(path, { color: "#ffffff", weight: 2.5, opacity: 1, interactive: false }).addTo(map);
      } else {
        L.polyline(path, { color: l.color, weight: 3.5, opacity: 0.9, interactive: false }).addTo(map);
      }
    }
  }
  const ink = dark ? "#ececec" : "#1b1c1e", paper = dark ? "#1a1b1e" : "#ffffff";
  for (const s of net.stations) {
    // One dot per line, on that line's own track; interchange dots are joined to show they're one station.
    const pts = s.points.length ? s.points : [{ line: null, lat: s.lat, lon: s.lon }];
    const interchange = pts.length > 1;
    const select = () => selectStation(s.key, false);
    if (interchange) {
      for (const p of pts) {
        const link = [[s.lat, s.lon], [p.lat, p.lon]];
        L.polyline(link, { color: ink, weight: 5, opacity: 1, interactive: false }).addTo(linksLayer);
        L.polyline(link, { color: paper, weight: 2.5, opacity: 1, interactive: false }).addTo(linksLayer);
      }
    }
    state.markers[s.key] = pts.map((p) => {
      const m = L.circleMarker([p.lat, p.lon], {
        radius: stationRadius(interchange), color: ink, weight: interchange ? 1.8 : 1.2,
        fillColor: paper, fillOpacity: 1,
      }).addTo(stationsLayer);
      m.bindTooltip(() => stationTooltip(s.key), { direction: "top", offset: [0, -6], className: "station-tip" });
      m.on("click", select);
      return m;
    });
  }
  applySettings();
  // Centre on the core network; the full extent (incl. Parla tram) leaves the centre tiny.
  map.setView([40.4300, -3.6950], 12);

  $("#map-legend").innerHTML = lines.map((l) => chip(l.name, `data-line="${esc(l.name)}"`)).join("");
  $("#map-legend").addEventListener("click", (e) => {
    const b = e.target.closest("[data-line]");
    if (b) openDiagram(b.dataset.line);
  });
  $("#station-list").innerHTML = net.stations.map((s) => `<option value="${esc(s.name)}">`).join("");
}

// ---------- exits ----------
const exitsLayer = L.layerGroup();
state.exitsByStation = {};

async function loadExits() {
  try {
    const { exits } = await getJSON("/api/exits");
    for (const e of exits) {
      (state.exitsByStation[e.station_key] ||= []).push(e);
      const icon = L.divIcon({ className: `exit-icon${e.access.startsWith("step-free") ? " free" : ""}`, iconSize: [11, 11] });
      L.marker([e.lat, e.lon], { icon, keyboard: false })
        .bindTooltip(exitTooltip(e), { direction: "top", offset: [0, -6] })
        .on("click", () => selectStation(e.station_key, false))
        .addTo(exitsLayer);
    }
    updateExitsVisibility();
  } catch (err) {
    console.warn("exits unavailable", err);
  }
}

function exitTooltip(e) {
  const st = state.stations[e.station_key];
  const hours = e.opens && e.closes ? `${e.opens}–${e.closes}` : "hours unknown";
  return `<b>${esc(st ? st.name : "")} · exit ${esc(e.name)}</b><br>${esc(e.street)}${e.corner ? ` (${esc(e.corner)})` : ""}` +
    `<br>${esc(hours)} · ${esc(e.access)}`;
}

function updateExitsVisibility() {
  const show = $("#show-exits").checked && map.getZoom() >= EXITS_MIN_ZOOM;
  if (show && !map.hasLayer(exitsLayer)) exitsLayer.addTo(map);
  if (!show && map.hasLayer(exitsLayer)) map.removeLayer(exitsLayer);
  $("#exits-hint").hidden = !$("#show-exits").checked || map.getZoom() >= EXITS_MIN_ZOOM;
}
// ---------- settings (remembered per browser) ----------
const SETTINGS_KEY = "madridsim.settings";
function loadSettings() {
  try {
    const saved = JSON.parse(localStorage.getItem(SETTINGS_KEY) || "{}");
    document.querySelectorAll("[data-setting]").forEach((el) => {
      if (typeof saved[el.dataset.setting] === "boolean") el.checked = saved[el.dataset.setting];
    });
  } catch { /* storage unavailable: defaults */ }
}
function saveSettings() {
  const out = {};
  document.querySelectorAll("[data-setting]").forEach((el) => { out[el.dataset.setting] = el.checked; });
  try { localStorage.setItem(SETTINGS_KEY, JSON.stringify(out)); } catch { /* ignore */ }
}
function toggleLayer(layer, on) {
  if (on && !map.hasLayer(layer)) layer.addTo(map);
  if (!on && map.hasLayer(layer)) map.removeLayer(layer);
}
function applySettings() {
  toggleLayer(linksLayer, $("#show-links").checked);
  toggleLayer(stationsLayer, $("#show-stations").checked);
  $("#map-legend").hidden = !$("#show-legend").checked;
  updateExitsVisibility();
}
loadSettings();
document.querySelectorAll("[data-setting]").forEach((el) => el.addEventListener("change", () => {
  saveSettings();
  applySettings();
}));
$("#settings-btn").addEventListener("click", () => {
  const panel = $("#settings");
  if (panel.hidden) Motion.enter(panel, { y: -4 });
  else panel.hidden = true;
  $("#settings-btn").setAttribute("aria-expanded", String(!panel.hidden));
});
document.addEventListener("click", (e) => {
  if (!e.target.closest("#settings, #settings-btn")) {
    $("#settings").hidden = true;
    $("#settings-btn").setAttribute("aria-expanded", "false");
  }
});

function stationTooltip(key) {
  const s = state.stations[key];
  const boards = state.boardsByStation[key] || [];
  const soonest = boards.filter(isActive).map((b) => b.next_now).sort((a, b) => a - b)[0];
  const tail = soonest == null ? (boards.length ? "<br>No live predictions" : "")
    : soonest === 0 ? "<br>Train arriving" : `<br>Next train in ${soonest} min`;
  return `<b>${esc(s.name)}</b><br>${s.lines.map((l) => chip(l)).join(" ")}` + tail;
}

// ---------- live ----------
// A board is "active" when it has a current prediction. Displays keep showing their last value
// (often "0") after the last train; the API marks those "expired".
const isActive = (b) => b.status === "arriving" || b.status === "countdown";
const clock = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

function boardCells(b) {
  if (b.status === "arriving") {
    return `<span class="mins"><b>Arriving</b></span><span class="mins later">${b.following_now == null ? "" : `${b.following_now} min`}</span>`;
  }
  if (b.status === "countdown") {
    return `<span class="mins"><b>${b.next_now}</b> <small>min</small></span><span class="mins later">${b.following_now == null ? "" : `${b.following_now} min`}</span>`;
  }
  const why = b.status === "expired"
    ? `Display frozen since ${clock(b.issued_at)} (shows ${b.next_min} min). Usually means no more trains.`
    : "The display shows no train.";
  return `<span class="mins stale" title="${esc(why)}"><small>no live prediction</small></span><span class="mins later"></span>`;
}

async function refreshLive() {
  const pill = $("#live-pill");
  try {
    const live = await getJSON("/api/live");
    state.live = live;
    state.boardsByStation = {};
    for (const b of live.boards) (state.boardsByStation[b.station_key] ||= []).push(b);
    const withTrains = live.boards.filter(isActive).length;
    pill.className = "live-pill " + (live.source === "logger" ? "ok" : "warn");
    $("#live-text").textContent = `${live.source === "logger" ? "Logger" : "Direct"} · ${withTrains}/${live.boards.length} platforms · ${ago(live.polled_at)}`;
    pill.title = live.source === "logger"
      ? "Live boards from the running logger"
      : "Logger isn't running: fetching the Metro feed directly";
    if (state.selected) renderStation();
  } catch (err) {
    pill.className = "live-pill bad";
    $("#live-text").textContent = "Live feed unavailable";
    pill.title = String(err);
  }
}

function selectStation(key, pan = true) {
  state.selected = key;
  setTab("station");
  const s = state.stations[key];
  if (pan && s) map.setView([s.lat, s.lon], Math.max(map.getZoom(), 15));
  renderStation();
}

// Stations with a 3D view in frontend/lab (prototype): station name -> data file name.
const STATION_3D = { "cuatro caminos": "cuatro-caminos" };

function renderStation() {
  const s = state.stations[state.selected];
  if (!s) return;
  const boards = state.boardsByStation[s.key] || [];
  const byLine = {};
  for (const b of boards) (byLine[b.line] ||= []).push(b);
  const levels = s.levels.length ? `Platform level (CRTM): ${s.levels.join(", ")}` : "";
  let html = `
    <div class="station-head">
      <div><h3>${esc(s.name)}</h3><div class="meta">${esc(levels)}</div></div>
      <div class="chips">${s.lines.map((l) => chip(l, `data-line="${esc(l)}"`)).join("")}</div>
    </div>`;
  const view3d = STATION_3D[s.name.toLowerCase()];
  if (view3d) html += `<a class="btn-3d" href="/static/lab/station3d.html?station=${view3d}" target="_blank" rel="noopener">View station in 3D ↗</a>`;
  const lines = Object.keys(byLine).sort(lineOrder);
  if (!lines.length) {
    html += `<div class="empty">No live display data for this station${state.live ? "" : " yet"}.</div>`;
  }
  for (const line of lines) {
    const rows = byLine[line].sort((a, b) => String(a.platform).localeCompare(String(b.platform)));
    html += `<div class="board"><div class="board-line">${chip(line)} <span>Line ${esc(line)}</span></div>`;
    for (const b of rows) {
      html += `<div class="board-row${isActive(b) ? "" : " inactive"}">
        <span class="dest">${esc(b.destination)}</span>
        ${boardCells(b)}
      </div>`;
    }
    html += `</div>`;
  }
  if (lines.length && !boards.some(isActive)) {
    html += `<div class="note info">None of this station's displays has a current prediction. After closing, displays keep their last value (usually 0) for a few minutes before dropping out of the feed.</div>`;
  }
  if (state.live) html += `<p class="meta">Updated ${ago(state.live.polled_at)} · minutes counted from when each display issued its prediction (whole minutes).</p>`;
  const exits = state.exitsByStation[s.key] || [];
  if (exits.length) {
    html += `<h2>Exits (${exits.length})</h2><div class="exits">`;
    exits.forEach((e, i) => {
      const hours = e.opens && e.closes ? `${e.opens}–${e.closes}` : "hours unknown";
      html += `<button class="exit-row" data-exit="${i}"><i class="exit-icon${e.access.startsWith("step-free") ? " free" : ""}"></i>
        <span><b>${esc(e.name)}</b><br><span class="meta">${esc(e.street)}${e.corner ? ` · ${esc(e.corner)}` : ""}<br>${esc(hours)} · ${esc(e.access)}</span></span></button>`;
    });
    html += `</div>`;
  }
  const el = $("#station-detail");
  el.className = "";
  el.innerHTML = html;
  el.querySelectorAll("[data-line]").forEach((b) => b.addEventListener("click", () => openGapLine(b.dataset.line)));
  el.querySelectorAll("[data-exit]").forEach((b) => b.addEventListener("click", () => {
    const e = exits[+b.dataset.exit];
    map.setView([e.lat, e.lon], Math.max(map.getZoom(), 18));
  }));
}

$("#station-search").addEventListener("change", (e) => {
  const q = e.target.value.trim().toLowerCase();
  const s = state.network.stations.find((x) => x.name.toLowerCase() === q) ||
            state.network.stations.find((x) => x.name.toLowerCase().includes(q));
  if (s) selectStation(s.key);
});

// ---------- tabs ----------
function setTab(tab) {
  state.tab = tab;
  document.querySelectorAll(".tabs button").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === tab)));
  Motion.switchPanel(["route", "station", "logger", "gaps"].map((t) => $(`#tab-${t}`)), $(`#tab-${tab}`));
  Motion.moveInk($(".tab-ink"), $(`.tabs button[data-tab="${tab}"]`));
  if (tab === "logger") refreshStatus();
  if (tab === "gaps") refreshGaps();
}
document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => setTab(b.dataset.tab)));
const placeInk = () => Motion.moveInk($(".tab-ink"), $(`.tabs button[data-tab="${state.tab}"]`), { instant: true });
placeInk();
window.addEventListener("resize", placeInk);

// ---------- logger ----------
const STATUS_ICON = {
  ok: '<svg viewBox="0 0 16 16"><circle cx="8" cy="8" r="7" fill="currentColor"/><path d="M4.5 8.2l2.3 2.3 4.7-4.8" stroke="#fff" stroke-width="1.8" fill="none" stroke-linecap="round"/></svg>',
  failing: '<svg viewBox="0 0 16 16"><circle cx="8" cy="8" r="7" fill="currentColor"/><path d="M5.5 5.5l5 5m0-5l-5 5" stroke="#fff" stroke-width="1.8" stroke-linecap="round"/></svg>',
  stopped: '<svg viewBox="0 0 16 16"><circle cx="8" cy="8" r="7" fill="currentColor"/><rect x="5.5" y="5.5" width="5" height="5" rx="1" fill="#fff"/></svg>',
  never: '<svg viewBox="0 0 16 16"><circle cx="8" cy="8" r="6.2" stroke="currentColor" stroke-width="1.6" fill="none"/></svg>',
};
const STATUS_LABEL = { ok: "Running", failing: "Failing", stopped: "Stopped", never: "Not started" };
const SOURCE_LABEL = {
  metro: "Metro displays",
  renfe_trip_updates: "Renfe trip updates",
  renfe_vehicle_positions: "Renfe vehicle positions",
  emt: "EMT bus arrivals",
};

async function refreshStatus() {
  let st, cov;
  try { [st, cov] = await Promise.all([getJSON("/api/status"), getJSON("/api/coverage")]); }
  catch (err) { $("#logger-detail").innerHTML = `<div class="err">${esc(err)}</div>`; return; }
  const el = $("#logger-detail");
  el.className = "";
  let html = "";
  const anyRunning = st.sources.some((s) => s.state === "ok" || s.state === "failing");
  if (!anyRunning) {
    html += `<div class="note">The logger isn't running. Start it in a terminal with <code>uv run madridsim log</code>.</div>`;
  }
  const gtfs = st.network.metro_gtfs || "";
  const until = (gtfs.match(/until (\d{8})/) || [])[1];
  if (until) {
    const d = new Date(`${until.slice(0, 4)}-${until.slice(4, 6)}-${until.slice(6, 8)}T00:00:00`);
    if (d < new Date()) {
      html += `<div class="note">The Metro GTFS feed expired on ${d.toLocaleDateString()}. Its scheduled train gaps are a rough baseline only, and it has no Line 3. Stations and track geometry come from the current CRTM layers instead.</div>`;
    }
  }
  html += renderCoverage(cov);
  html += `<h2>Sources</h2><div class="cards">`;
  for (const s of st.sources) {
    const okRate = (n, ok) => (n ? `${ok}/${n} (${Math.round((100 * ok) / n)}%)` : "–");
    html += `<div class="card">
      <div class="card-top"><b>${SOURCE_LABEL[s.source] || esc(s.source)}</b>
        <span class="status ${s.state}">${STATUS_ICON[s.state]}${STATUS_LABEL[s.state]}</span></div>`;
    if (s.source === "emt" && !st.emt_configured) {
      html += `<div class="meta" style="margin-top:6px">Needs a free MobilityLabs account: set <code>EMT_EMAIL</code>, <code>EMT_PASSWORD</code> and <code>EMT_STOPS</code> in <code>.env</code>.</div>`;
    }
    if (s.state !== "never") {
      html += `<dl class="kv">
        <dt>Last poll</dt><dd>${ago(s.last_poll)}</dd>
        <dt>Last success</dt><dd>${s.last_ok ? `${ago(s.last_ok.polled_at)} · ${s.last_ok.n_rows} rows · ${s.last_ok.latency_ms} ms` : "–"}</dd>
        <dt>Success, 1 h</dt><dd>${okRate(s.polls_1h, s.ok_1h)}</dd>
        <dt>Success, 24 h</dt><dd>${okRate(s.polls_24h, s.ok_24h)}</dd>
        <dt>Interval</dt><dd>${s.interval}s</dd>
      </dl>`;
      if (s.last_error && (!s.last_ok || s.last_error.polled_at > s.last_ok.polled_at - 3600)) {
        html += `<div class="err">Last error ${ago(s.last_error.polled_at)}: ${esc(s.last_error.error)}</div>`;
      }
    }
    html += `</div>`;
  }
  html += `</div><h2>Storage</h2><dl class="kv">
    <dt>Logging since</dt><dd>${st.logging_since ? new Date(st.logging_since * 1000).toLocaleString() : "–"}</dd>
    <dt>Metro board changes</dt><dd>${(st.tables.metro_boards || 0).toLocaleString()}</dd>
    <dt>Renfe trip updates</dt><dd>${(st.tables.renfe_trip_updates || 0).toLocaleString()}</dd>
    <dt>Renfe positions</dt><dd>${(st.tables.renfe_vehicle_positions || 0).toLocaleString()}</dd>
    <dt>EMT arrivals</dt><dd>${(st.tables.emt_arrivals || 0).toLocaleString()}</dd>
    <dt>Database</dt><dd>${bytes(st.disk.db_bytes)}</dd>
    <dt>Raw archive</dt><dd>${bytes(st.disk.raw_bytes)} · ${st.disk.raw_files.toLocaleString()} files</dd>
  </dl>`;
  el.innerHTML = html;
  attachCoverageTips(el, cov);
}

// ---------- coverage grid ----------
const DAY_LABEL = { weekday: "Weekday", saturday: "Saturday", sunday: "Sunday / holiday" };
const DAY_SHORT = { weekday: "Mon–Fri", saturday: "Sat", sunday: "Sun" };
const hh = (h) => String(h % 24).padStart(2, "0");
const covLevel = (days, target) => (days <= 0 ? 0 : Math.min(5, Math.ceil((5 * days) / target)));

function renderCoverage(cov) {
  const cols = cov.hours.length;
  const col = (h) => cov.hours.indexOf(h) + 2; // column 1 holds the row labels
  let g = `<div class="cov" style="--cols:${cols}">`;
  for (const b of cov.bands) {
    g += `<div class="cov-band" style="grid-area:1 / ${col(b.start)} / 2 / ${col(b.end)}">${esc(b.label)}</div>`;
  }
  cov.day_types.forEach((dt, i) => {
    const row = i + 2; // row 1 holds the band labels
    g += `<div class="cov-label" style="grid-area:${row} / 1">${DAY_SHORT[dt]}</div>`;
    for (const h of cov.hours) {
      const c = cov.cells.find((x) => x.day_type === dt && x.hour === h);
      const lvl = covLevel(c.days, cov.target_days);
      g += `<div class="cov-cell lvl-${lvl}" style="grid-area:${row} / ${col(h)}" data-dt="${dt}" data-h="${h}" aria-label="${DAY_LABEL[dt]} ${hh(h)}:00, ${c.days} days">${c.days || ""}</div>`;
    }
  });
  const hourRow = cov.day_types.length + 2;
  for (const h of cov.hours) {
    if ((h - 6) % 3 === 0) g += `<div class="cov-hour" style="grid-row:${hourRow}; grid-column:${col(h)} / span 2">${hh(h)}h</div>`;
  }
  g += `</div>`;

  const legend = [0, 1, 2, 3, 4, 5].map((l) => {
    const lo = l === 0 ? 0 : Math.floor(((l - 1) * cov.target_days) / 5) + 1;
    const hi = Math.floor((l * cov.target_days) / 5);
    const text = l === 0 ? "0" : l === 5 ? `${cov.target_days}+` : lo === hi ? `${lo}` : `${lo}–${hi}`;
    return `<span><i class="cov-swatch lvl-${l}"></i>${text}</span>`;
  }).join("");

  const needed = cov.needed.length
    ? `<p class="meta">Most needed: ${cov.needed.map((n) => `<b>${DAY_SHORT[n.day_type]} ${hh(n.hour)}h</b> (${n.days})`).join(", ")}</p>`
    : `<p class="meta">Every slot has reached the target.</p>`;

  return `<h2>Coverage</h2>
    <p class="meta"><b>${cov.cells_met}</b> of ${cov.cells_total} service hours have ${cov.target_days}+ separate days logged
      · ${cov.hours_logged} hours over ${cov.days_logged} days so far.
      An hour counts when the logger ran for ${cov.min_minutes}+ minutes of it.</p>
    ${g}
    <div class="cov-legend"><span class="meta">Days logged</span>${legend}</div>
    ${needed}`;
}

function attachCoverageTips(root, cov) {
  const grid = root.querySelector(".cov");
  if (!grid) return;
  const fmt = (iso) => new Date(`${iso}T12:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "short" });
  grid.addEventListener("mousemove", (e) => {
    const cell = e.target.closest(".cov-cell");
    if (!cell) return hideTip();
    const c = cov.cells.find((x) => x.day_type === cell.dataset.dt && x.hour === +cell.dataset.h);
    const short = cov.target_days - c.days;
    const dates = c.dates.slice(-8).map(fmt).join(", ") + (c.dates.length > 8 ? ", …" : "");
    showTip(`<b>${DAY_LABEL[c.day_type]} ${hh(c.hour)}:00–${hh(c.hour + 1)}:00</b><br>
      ${c.days} of ${cov.target_days} days${short > 0 ? ` · ${short} more needed` : " · target met"}
      ${c.dates.length ? `<br>${dates}` : ""}`, e);
  });
  grid.addEventListener("mouseleave", hideTip);
}

// ---------- train gaps ----------
$("#gap-hours").addEventListener("change", () => refreshGaps());

function openGapLine(line) {
  state.gapLine = line;
  setTab("gaps");
}

async function refreshGaps() {
  const hours = $("#gap-hours").value;
  const el = $("#gaps-detail");
  try {
    if (state.gapLine) {
      renderGapLine(await getJSON(`/api/headways?hours=${hours}&line=${encodeURIComponent(state.gapLine)}`));
    } else {
      renderGapSummary(await getJSON(`/api/headways?hours=${hours}`));
    }
  } catch (err) {
    el.className = "";
    el.innerHTML = `<div class="err">${esc(err)}</div>`;
  }
}

const NO_GAPS = `<div class="empty">No train gaps observed in this window yet.<br><br>
  Train gaps are inferred when a platform countdown resets, so the logger has to run during service hours (06:00–01:30).
  Start it with <code>uv run madridsim log</code>.</div>`;

function renderGapSummary(data) {
  const el = $("#gaps-detail");
  el.className = "";
  if (!data.lines.length) { el.innerHTML = NO_GAPS; return; }
  let html = `<p class="meta">Time between consecutive trains leaving the same platform, from ${data.records.toLocaleString()} observed gaps.
    <b>CV</b> (spread relative to the mean) is the irregularity: 0 means perfectly even. <b>vs plan</b> is the median of observed ÷ scheduled gap.</p>
    <table><thead><tr><th>Line</th><th>Gaps</th><th>Median</th><th>p10–p90</th><th>CV</th><th>vs plan</th></tr></thead><tbody>`;
  for (const l of data.lines) {
    html += `<tr class="clickable" data-line="${esc(l.line)}">
      <td>${chip(l.line)}</td><td>${l.n.toLocaleString()}</td><td>${fmtMin(l.median)}m</td>
      <td>${fmtMin(l.p10)}–${fmtMin(l.p90)}m</td><td>${l.cv.toFixed(2)}</td>
      <td>${l.ratio_median ? `×${l.ratio_median.toFixed(2)}` : "–"}</td></tr>`;
  }
  html += `</tbody></table><p class="meta">Click a line for its distribution, its hour-by-hour pattern and its least regular stations.</p>`;
  el.innerHTML = html;
  el.querySelectorAll("tr[data-line]").forEach((tr) => tr.addEventListener("click", () => openGapLine(tr.dataset.line)));
}

function renderGapLine(data) {
  const el = $("#gaps-detail");
  el.className = "";
  const line = data.line;
  let html = `<button class="back" id="gap-back">← All lines</button>
    <div class="station-head"><div><h3>${chip(line)} Line ${esc(line)}</h3>
    <div class="meta">${data.records.toLocaleString()} observed gaps</div></div></div>`;
  if (!data.records) { el.innerHTML = html + NO_GAPS; $("#gap-back").onclick = () => { state.gapLine = null; refreshGaps(); }; return; }
  const s = data.summary;
  html += `<dl class="kv">
    <dt>Median gap</dt><dd>${fmtMin(s.median)} min</dd>
    <dt>p10 – p90</dt><dd>${fmtMin(s.p10)} – ${fmtMin(s.p90)} min</dd>
    <dt>Irregularity (CV)</dt><dd>${s.cv.toFixed(2)}</dd></dl>`;
  html += `<h2>Distribution of gaps</h2><div id="hist"></div>`;
  html += `<h2>By hour of day</h2>
    <div class="chart-legend">
      <span><i class="swatch" style="background:${lineColor(line)}"></i>Observed median</span>
      <span><i class="swatch band" style="background:${lineColor(line)}"></i>p10–p90</span>
      ${data.hourly.some((h) => h.scheduled_s) ? '<span><i class="swatch dash"></i>Scheduled</span>' : '<span class="meta">No published schedule</span>'}
    </div><div id="hourly"></div>`;
  html += `<h2>Least regular platforms</h2>`;
  if (data.stations.length) {
    html += `<table><thead><tr><th>Station → direction</th><th>Gaps</th><th>Median</th><th>CV</th></tr></thead><tbody>`;
    for (const st of data.stations.slice(0, 12)) {
      html += `<tr class="clickable" data-station="${esc(st.station_key)}"><td>${esc(st.station_name)} <span class="meta">→ ${esc(st.destination)}</span></td>
        <td>${st.n}</td><td>${fmtMin(st.median)}m</td><td>${st.cv.toFixed(2)}</td></tr>`;
    }
    html += `</tbody></table>`;
  } else {
    html += `<div class="meta">Needs at least 3 gaps per platform.</div>`;
  }
  el.innerHTML = html;
  $("#gap-back").onclick = () => { state.gapLine = null; refreshGaps(); };
  el.querySelectorAll("tr[data-station]").forEach((tr) => tr.addEventListener("click", () => selectStation(tr.dataset.station)));
  drawHistogram($("#hist"), data.histogram, lineColor(line));
  drawHourly($("#hourly"), data.hourly, lineColor(line));
}

// ---------- charts (plain SVG) ----------
const NS = "http://www.w3.org/2000/svg";
function svgEl(tag, attrs, parent) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (parent) parent.appendChild(e);
  return e;
}
function niceMax(v) {
  if (v <= 0) return 1;
  const p = 10 ** Math.floor(Math.log10(v));
  return [1, 2, 2.5, 5, 10].map((m) => m * p).find((m) => m >= v);
}

// Bars with a 4px rounded top, square at the baseline.
function barPath(x, y, w, h, r = 4) {
  r = Math.min(r, w / 2, h);
  return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
}

function drawHistogram(host, bins, color) {
  const W = 388, H = 170, m = { l: 34, r: 8, t: 8, b: 26 };
  const maxBin = Math.max(...bins.map((b) => b.bin_start_s / 30), 0);
  const nBins = Math.min(Math.max(maxBin + 1, 8), 60);
  const counts = Array(nBins).fill(0);
  for (const b of bins) if (b.bin_start_s / 30 < nBins) counts[b.bin_start_s / 30] = b.count;
  const ymax = niceMax(Math.max(...counts));
  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart", role: "img", "aria-label": "Histogram of gaps between trains" });
  const iw = W - m.l - m.r, ih = H - m.t - m.b;
  for (let i = 0; i <= 4; i++) {
    const y = m.t + ih - (ih * i) / 4;
    svgEl("line", { x1: m.l, x2: W - m.r, y1: y, y2: y, class: i ? "gridline" : "axis" }, svg);
    svgEl("text", { x: m.l - 6, y: y + 3.5, "text-anchor": "end" }, svg).textContent = Math.round((ymax * i) / 4);
  }
  const bw = iw / nBins;
  counts.forEach((c, i) => {
    const x = m.l + i * bw;
    if (c > 0) {
      const h = (ih * c) / ymax;
      svgEl("path", { d: barPath(x + 1, m.t + ih - h, Math.max(bw - 2, 1), h), fill: color }, svg);
    }
    const hit = svgEl("rect", { x, y: m.t, width: bw, height: ih, fill: "transparent" }, svg);
    hit.addEventListener("mousemove", (e) => showTip(`${(i * 0.5).toFixed(1)}–${((i + 1) * 0.5).toFixed(1)} min<br><b>${c}</b> gaps`, e));
    hit.addEventListener("mouseleave", hideTip);
  });
  const step = nBins > 24 ? 4 : 2;
  for (let i = 0; i <= nBins; i += step) {
    if (m.l + i * bw > W - m.r - 28) break; // keep clear of the unit label
    svgEl("text", { x: m.l + i * bw, y: H - 8, "text-anchor": "middle" }, svg).textContent = `${i / 2}`;
  }
  svgEl("text", { x: W - m.r, y: H - 8, "text-anchor": "end" }, svg).textContent = "min";
  host.replaceChildren(svg);
}

function drawHourly(host, hourly, color) {
  const W = 388, H = 180, m = { l: 34, r: 8, t: 8, b: 26 };
  const iw = W - m.l - m.r, ih = H - m.t - m.b;
  const ymax = niceMax(Math.max(...hourly.map((h) => Math.max(h.p90, h.scheduled_s || 0))) / 60);
  const x = (hr) => m.l + (iw * ((hr - 5 + 24) % 24)) / 21; // 05:00 .. 02:00 on the axis
  const y = (sec) => m.t + ih - (ih * sec) / 60 / ymax;
  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart", role: "img", "aria-label": "Train gaps by hour of day" });
  for (let i = 0; i <= 4; i++) {
    const yy = m.t + ih - (ih * i) / 4;
    svgEl("line", { x1: m.l, x2: W - m.r, y1: yy, y2: yy, class: i ? "gridline" : "axis" }, svg);
    svgEl("text", { x: m.l - 6, y: yy + 3.5, "text-anchor": "end" }, svg).textContent = `${+((ymax * i) / 4).toFixed(1)}`;
  }
  for (const hr of [6, 9, 12, 15, 18, 21, 0]) {
    svgEl("text", { x: x(hr), y: H - 8, "text-anchor": "middle" }, svg).textContent = `${String(hr).padStart(2, "0")}h`;
  }
  const pts = [...hourly].sort((a, b) => ((a.hour - 5 + 24) % 24) - ((b.hour - 5 + 24) % 24));
  if (pts.length > 1) {
    const band = pts.map((p) => `${x(p.hour)},${y(p.p90)}`).concat([...pts].reverse().map((p) => `${x(p.hour)},${y(p.p10)}`));
    svgEl("polygon", { points: band.join(" "), fill: color, opacity: 0.18 }, svg);
  }
  const sched = pts.filter((p) => p.scheduled_s);
  if (sched.length > 1) {
    svgEl("polyline", { points: sched.map((p) => `${x(p.hour)},${y(p.scheduled_s)}`).join(" "), fill: "none",
      stroke: "var(--ink-3)", "stroke-width": 2, "stroke-dasharray": "4 3" }, svg);
  }
  svgEl("polyline", { points: pts.map((p) => `${x(p.hour)},${y(p.median)}`).join(" "), fill: "none",
    stroke: color, "stroke-width": 2, "stroke-linejoin": "round" }, svg);
  for (const p of pts) {
    svgEl("circle", { cx: x(p.hour), cy: y(p.median), r: 4, fill: color, stroke: "var(--surface)", "stroke-width": 2 }, svg);
  }
  // Crosshair + tooltip on the nearest hour.
  const cross = svgEl("line", { y1: m.t, y2: m.t + ih, stroke: "var(--ink-3)", "stroke-width": 1, opacity: 0 }, svg);
  const hit = svgEl("rect", { x: m.l, y: m.t, width: iw, height: ih, fill: "transparent" }, svg);
  hit.addEventListener("mousemove", (e) => {
    const r = svg.getBoundingClientRect();
    const px = ((e.clientX - r.left) / r.width) * W;
    const p = pts.reduce((best, q) => (Math.abs(x(q.hour) - px) < Math.abs(x(best.hour) - px) ? q : best), pts[0]);
    cross.setAttribute("x1", x(p.hour)); cross.setAttribute("x2", x(p.hour)); cross.setAttribute("opacity", 1);
    showTip(`<b>${String(p.hour).padStart(2, "0")}:00–${String((p.hour + 1) % 24).padStart(2, "0")}:00</b><br>
      Median ${fmtMin(p.median)} min (p10–p90 ${fmtMin(p.p10)}–${fmtMin(p.p90)})<br>
      Scheduled ${p.scheduled_s ? fmtMin(p.scheduled_s) + " min" : "–"} · ${p.n} gaps`, e);
  });
  hit.addEventListener("mouseleave", () => { cross.setAttribute("opacity", 0); hideTip(); });
  host.replaceChildren(svg);
}

// ---------- boot ----------
const networkReady = (async function boot() {
  try {
    state.network = await getJSON("/api/network");
  } catch (err) {
    $("#station-detail").innerHTML = `<div class="err">Couldn't load the network: ${esc(err)}<br>Run <code>uv run madridsim download</code> first.</div>`;
    return;
  }
  for (const l of state.network.lines) state.lines[l.name] = l;
  for (const s of state.network.stations) state.stations[s.key] = s;
  drawNetwork();
  loadExits();
  await refreshLive();
  setInterval(refreshLive, LIVE_REFRESH_MS);
  setInterval(() => { if (state.tab === "logger") refreshStatus(); }, STATUS_REFRESH_MS);
  setInterval(() => { if (state.tab === "gaps") refreshGaps(); }, 60_000);
})();
