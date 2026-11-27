"use strict";
// Route tab: pick start/destination, plan with /api/plan, show itineraries ranked by reliability and
// draw the selected one. Builds on app.js globals (map, state, $, esc, chip, getJSON, setTab, dark).

const rt = {
  from: null, to: null, // {lat, lon, name}
  pick: null, // "from" | "to" while choosing on the map
  markers: {},
  layer: L.layerGroup().addTo(map),
  result: null,
  selected: 0,
  suggestFor: null,
};

const clockOf = (ts) => new Date(ts * 1000).toLocaleTimeString("en-GB", { timeZone: "Europe/Madrid", hour: "2-digit", minute: "2-digit" });
const mins = (s) => Math.max(1, Math.round(s / 60));

// While picking a point, clicks on station dots must not open the station panel.
const _selectStation = selectStation;
selectStation = (...args) => { if (!rt.pick) _selectStation(...args); };

// ---------- choosing places ----------
function setPoint(which, p) {
  rt[which] = p;
  $(`#rt-${which}`).value = p ? p.name : "";
  if (rt.markers[which]) { map.removeLayer(rt.markers[which]); delete rt.markers[which]; }
  if (p) {
    const icon = L.divIcon({ className: `rt-marker ${which === "from" ? "a" : "b"}`, html: which === "from" ? "A" : "B", iconSize: [24, 24] });
    const m = L.marker([p.lat, p.lon], { icon, draggable: true, keyboard: false, zIndexOffset: 1000 }).addTo(map);
    m.on("dragend", () => {
      const ll = m.getLatLng();
      setPoint(which, { lat: ll.lat, lon: ll.lng, name: nearName(ll.lat, ll.lng) });
      if (rt.from && rt.to) planRoute();
    });
    rt.markers[which] = m;
  }
}

function nearName(lat, lon) {
  let best = null, bestD = 250;
  for (const s of Object.values(state.stations)) {
    const d = map.distance([lat, lon], [s.lat, s.lon]);
    if (d < bestD) { best = s; bestD = d; }
  }
  return best ? `Near ${best.name}` : `Point ${lat.toFixed(4)}, ${lon.toFixed(4)}`;
}

document.querySelectorAll(".rt-pick").forEach((b) => b.addEventListener("click", () => {
  rt.pick = rt.pick === b.dataset.pick ? null : b.dataset.pick;
  document.querySelectorAll(".rt-pick").forEach((x) => x.classList.toggle("active", x.dataset.pick === rt.pick));
  $("#map").classList.toggle("picking", !!rt.pick);
  $("#rt-hint").textContent = rt.pick ? `Click the map to set the ${rt.pick === "from" ? "start" : "destination"}.` : "Type a place and press Enter, or use ⌖ and click the map.";
}));

map.on("click", (e) => {
  if (!rt.pick) return;
  const which = rt.pick;
  setPoint(which, { lat: e.latlng.lat, lon: e.latlng.lng, name: nearName(e.latlng.lat, e.latlng.lng) });
  document.querySelector(`.rt-pick[data-pick="${which}"]`).click(); // leave pick mode
  if (rt.from && rt.to) planRoute();
});

async function search(which) {
  const q = $(`#rt-${which}`).value.trim();
  const box = $("#rt-suggest");
  if (q.length < 2) { box.hidden = true; return; }
  box.hidden = false;
  box.innerHTML = `<div class="meta">Searching…</div>`;
  rt.suggestFor = which;
  try {
    const { results } = await getJSON(`/api/places?q=${encodeURIComponent(q)}`);
    box.innerHTML = results.length
      ? results.map((r, i) => `<button data-i="${i}"><b>${esc(r.name)}</b> <span class="meta">${esc(r.detail || "")}</span></button>`).join("")
      : `<div class="meta">No match in Madrid. Try ⌖ and click the map.</div>`;
    box.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
      const r = results[+b.dataset.i];
      setPoint(which, { lat: r.lat, lon: r.lon, name: r.name });
      box.hidden = true;
      map.setView([r.lat, r.lon], Math.max(map.getZoom(), 14));
      if (rt.from && rt.to) planRoute();
    }));
  } catch (err) {
    box.innerHTML = `<div class="err">${esc(err)}</div>`;
  }
}
for (const which of ["from", "to"]) {
  $(`#rt-${which}`).addEventListener("keydown", (e) => { if (e.key === "Enter") search(which); });
}

$("#rt-swap").addEventListener("click", () => {
  const a = rt.from, b = rt.to;
  setPoint("from", b);
  setPoint("to", a);
  if (rt.from && rt.to) planRoute();
});

$("#rt-mode").addEventListener("change", () => {
  const t = $("#rt-time");
  t.hidden = $("#rt-mode").value === "now";
  if (!t.hidden && !t.value) {
    const d = new Date(Date.now() + 15 * 60_000);
    t.value = new Date(d.getTime() - d.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
  }
});
$("#rt-go").addEventListener("click", () => planRoute());

// ---------- planning ----------
async function planRoute() {
  const out = $("#rt-results");
  if (!rt.from || !rt.to) { out.innerHTML = `<div class="empty">Choose a start and a destination.</div>`; return; }
  const mode = $("#rt-mode").value;
  const params = new URLSearchParams({ from_lat: rt.from.lat, from_lon: rt.from.lon, to_lat: rt.to.lat, to_lon: rt.to.lon });
  if (mode !== "now" && $("#rt-time").value) {
    const ts = new Date($("#rt-time").value).getTime() / 1000;
    params.set(mode === "arrive" ? "arrive_by" : "depart", ts);
  }
  out.innerHTML = `<div class="empty">Planning… (the first search of a day builds the timetable, a few seconds)</div>`;
  try {
    rt.result = await getJSON(`/api/plan?${params}`);
    rt.selected = 0;
    renderResults({ reveal: true });
  } catch (err) {
    out.innerHTML = `<div class="err">${esc(err)}</div>`;
  }
}

function legChip(l) {
  if (l.type !== "ride") return "";
  if (l.mode === "metro" && state.lines[l.line]) return chip(l.line);
  const white = (l.color || "").toUpperCase() === "#FFFFFF";
  const bg = white ? l.text_color : l.color, fg = white ? "#ffffff" : l.text_color;
  return `<span class="chip" style="background:${bg};color:${fg}">${esc(l.line)}</span>`;
}

const WALK_ICON = `<svg class="walk-ico" viewBox="0 0 16 16" aria-hidden="true"><circle cx="9" cy="2.5" r="1.6" fill="currentColor"/><path d="M8 5l-2.5 3 1.5 1.2L8.5 7.5l.5 3-2 4.2 1.5.6 2.3-4.6-.3-2 1.6 1.7 1.3-1-2.6-3.2z" fill="currentColor"/></svg>`;
const MODE_NAME = { metro: "Metro", emt: "Bus", cercanias: "Cercanías", metro_ligero: "Metro Ligero" };

// One option card. `pos` maps minutes to a % along the shared range bar.
function cardHtml(it, key, pos, selected, { label = "", copy = false } = {}) {
  const s = it.sim, rides = it.legs.filter((l) => l.type === "ride");
  const chips = it.legs.map((l) => (l.type === "ride" ? legChip(l) : l.type === "walk" ? WALK_ICON : "")).filter(Boolean).join('<span class="rt-sep">›</span>');
  const changes = Math.max(0, rides.length - 1);
  return `<button class="rt-card${selected ? " sel" : ""}${it.custom ? " custom" : ""}" data-key="${key}">
    ${label ? `<div class="rt-label">${label}</div>` : ""}
    <div class="rt-row1"><span class="rt-chips">${chips}</span>
      <span class="rt-time"><b>${Math.round(s.p50)}</b> min</span></div>
    <div class="rt-range" title="10% of simulated trips take under ${s.p10} min, 90% under ${s.p90} min">
      <i style="left:${pos(s.p10)}%;width:${Math.max(1.5, pos(s.p90) - pos(s.p10))}%"></i><b style="left:${pos(s.p50)}%"></b></div>
    <div class="meta">Usually ${Math.round(s.p50)} min, up to ${Math.round(s.p90)} (9 in 10 trips) · arrive ~${clockOf(s.arrive_p50)}${
      s.on_time !== null ? ` · <b>${Math.round(s.on_time * 100)}% on time</b>` : ""}<br>${
      changes ? `${changes} change${changes > 1 ? "s" : ""}` : rides.length ? "direct" : "walk only"} · ${it.walk_m} m walking</div>
    ${(it.warnings || []).map((w) => `<div class="rt-warn">${esc(w)}</div>`).join("")}
    ${selected ? legsHtml(it) : ""}
    ${selected && copy && rides.length ? `<span class="rt-copy" data-copy="${key}" role="button" tabindex="0">Edit as my own route ›</span>` : ""}
  </button>`;
}

function rangeFor(its) {
  const lo = Math.min(...its.map((i) => i.sim.p10)), hi = Math.max(...its.map((i) => i.sim.p90));
  return (v) => (100 * (v - lo)) / Math.max(1, hi - lo);
}

// `reveal` brings the options in one by one (a fresh plan, not a change of selected option).
function renderResults({ reveal = false } = {}) {
  const res = rt.result, out = $("#rt-results");
  const its = res.itineraries;
  if (!its.length) {
    out.innerHTML = `<div class="empty">No journey found within walking range. Try points closer to a station or stop.</div>`;
    drawItinerary(null);
    return;
  }
  const pos = rangeFor(its);
  let html = `<div class="rt-head meta">${its.length} option${its.length > 1 ? "s" : ""}, most reliable first${
    res.arrive_by ? ` · to arrive by ${clockOf(res.arrive_by)}, leave at <b>${clockOf(res.depart)}</b>` : ` · leaving ${clockOf(res.depart)}`}</div>`;
  its.forEach((it, i) => { html += cardHtml(it, i, pos, i === rt.selected, { copy: true }); });
  html += `<p class="meta rt-notes">${res.assumptions.map(esc).join(" · ")}. Times are simulated ${its[0].sim.runs}× per option.</p>`;
  out.innerHTML = html;
  if (reveal) Motion.staggerIn(out.querySelectorAll(".rt-head, .rt-card, .rt-notes"));
  out.querySelectorAll(".rt-card").forEach((c) => c.addEventListener("click", (e) => {
    const copy = e.target.closest("[data-copy]");
    if (copy) { e.stopPropagation(); loadRides(its[+copy.dataset.copy]); return; }
    rt.selected = +c.dataset.key;
    renderResults();
  }));
  if (rt.selected >= 0) drawItinerary(its[rt.selected]);
}

function legsHtml(it) {
  let h = `<ol class="rt-legs">`;
  for (const l of it.legs) {
    if (l.type === "walk") {
      const to = l.to === "Destination" ? (rt.to ? rt.to.name : "destination") : l.to;
      h += `<li>${WALK_ICON}<span>Walk ${l.metres} m to <b>${esc(to)}</b>${l.via ? ` (exit ${esc(l.via)})` : ""} · ${mins(l.seconds)} min${
        l.entry_s ? ` incl. ~${mins(l.entry_s)} min station entry` : ""}</span></li>`;
    } else if (l.type === "transfer") {
      const what = l.kind === "interchange" ? "Change lines inside the station" : `Walk ${l.metres} m to ${esc(l.to)}`;
      h += `<li><span class="rt-dot"></span><span>${what} · ~${mins(l.seconds)} min <span class="meta">(estimate)</span></span></li>`;
    } else {
      const timing = l.kind === "frequency"
        ? `every ${mins(l.headway)} min · expected wait ~${mins(l.wait)} min`
        : `departs ${clockOf(l.depart)}${l.wait > 30 ? ` (wait ${mins(l.wait)} min)` : ""}${
          l.also && l.also.length ? ` · or any ${l.also.map(esc).join(", ")} train` : ""}`;
      h += `<li>${legChip(l)}<span>${MODE_NAME[l.mode] || ""} towards <b>${esc(l.headsign)}</b><br>
        ${esc(l.from)} → <b>${esc(l.to)}</b> · ${l.stops} stop${l.stops > 1 ? "s" : ""} · ${mins(l.arrive - l.depart)} min<br>
        <span class="meta">${timing}</span></span></li>`;
    }
  }
  return h + `</ol>`;
}

function drawItinerary(it) {
  rt.layer.clearLayers();
  if (!it) return;
  const ink = dark ? "#ececec" : "#1b1c1e";
  const bounds = [];
  for (const l of it.legs) {
    if (!l.path || l.path.length < 2) continue;
    bounds.push(...l.path);
    if (l.type === "ride") {
      const white = (l.color || "").toUpperCase() === "#FFFFFF";
      const color = l.mode === "metro" && state.lines[l.line] ? lineColor(l.line) : white ? l.text_color : l.color;
      L.polyline(l.path, { color: ink, weight: 9, opacity: 0.55, interactive: false }).addTo(rt.layer);
      L.polyline(l.path, { color, weight: 6, opacity: 1, interactive: false }).addTo(rt.layer);
    } else {
      L.polyline(l.path, { color: ink, weight: 3.5, opacity: 0.9, dashArray: "2 7", lineCap: "round", interactive: false }).addTo(rt.layer);
    }
  }
  if (bounds.length) map.fitBounds(bounds, { padding: [40, 40], maxZoom: 16 });
}

// ---------- testing a route of your own ----------
rt.rides = []; // [{mode, line, from_stop, to_stop}]
rt.lines = null;
rt.stopCache = {};
rt.custom = null;

function whenParams() {
  const mode = $("#rt-mode").value;
  const ts = mode !== "now" && $("#rt-time").value ? new Date($("#rt-time").value).getTime() / 1000 : null;
  return { mode, ts };
}

async function ensureLines() {
  const { ts } = whenParams();
  const key = ts ? new Date(ts * 1000).toDateString() : "now";
  if (rt.lines && rt.linesKey === key) return;
  const { lines } = await getJSON(`/api/routing/lines${ts ? `?at=${ts}` : ""}`);
  rt.lines = lines;
  rt.linesKey = key;
}

async function lineStops(mode, line) {
  const k = `${mode}|${line}`;
  if (!rt.stopCache[k]) {
    const { ts } = whenParams();
    const q = new URLSearchParams({ mode, line, ...(ts ? { at: ts } : {}) });
    rt.stopCache[k] = (await getJSON(`/api/routing/line?${q}`)).stops;
  }
  return rt.stopCache[k];
}

function lineOptions(selected) {
  const groups = { metro: "Metro", metro_ligero: "Metro Ligero", cercanias: "Cercanías", emt: "Bus (EMT)" };
  let html = `<option value="">Choose a line…</option>`;
  for (const [mode, label] of Object.entries(groups)) {
    const ls = rt.lines.filter((l) => l.mode === mode);
    if (!ls.length) continue;
    html += `<optgroup label="${label}">` + ls.map((l) => {
      const v = `${l.mode}|${l.line}`;
      return `<option value="${esc(v)}"${v === selected ? " selected" : ""}>${esc(l.label)}</option>`;
    }).join("") + `</optgroup>`;
  }
  return html;
}

async function renderRides() {
  const box = $("#rt-rides");
  if (!rt.rides.length) rt.rides.push({ mode: "", line: "", from_stop: "", to_stop: "" });
  await ensureLines();
  const rows = await Promise.all(rt.rides.map(async (r, i) => {
    const stops = r.mode ? await lineStops(r.mode, r.line) : [];
    const opts = (sel) => `<option value="">${r.mode ? "Choose a stop…" : "—"}</option>` +
      stops.map((s) => `<option value="${esc(s.id)}"${s.id === sel ? " selected" : ""}>${esc(s.name)}</option>`).join("");
    return `<div class="rt-ride" data-i="${i}">
      <span class="rt-ride-n">${i + 1}</span>
      <select class="rt-line" aria-label="Line">${lineOptions(r.mode ? `${r.mode}|${r.line}` : "")}</select>
      <select class="rt-from" aria-label="Board at"${stops.length ? "" : " disabled"}>${opts(r.from_stop)}</select>
      <select class="rt-to" aria-label="Get off at"${stops.length ? "" : " disabled"}>${opts(r.to_stop)}</select>
      <button class="rt-del" aria-label="Remove ride ${i + 1}" title="Remove">✕</button>
    </div>`;
  }));
  box.innerHTML = rows.join("");
  box.querySelectorAll(".rt-ride").forEach((row) => {
    const r = rt.rides[+row.dataset.i];
    row.querySelector(".rt-line").addEventListener("change", (e) => {
      const [mode, line] = e.target.value.split("|");
      Object.assign(r, { mode: mode || "", line: line || "", from_stop: "", to_stop: "" });
      // Changing at the same station: pre-select the stop where the previous ride ends, if this line serves it.
      const prev = rt.rides[+row.dataset.i - 1];
      if (prev && prev.to_stop && mode) {
        lineStops(mode, line).then((stops) => {
          const station = prev.to_stop.startsWith("M:") ? prev.to_stop.split("|")[0] : null;
          const same = stops.find((s) => s.id === prev.to_stop || (station && s.id.split("|")[0] === station));
          if (same) r.from_stop = same.id;
          renderRides();
        });
      } else renderRides();
    });
    row.querySelector(".rt-from").addEventListener("change", (e) => { r.from_stop = e.target.value; });
    row.querySelector(".rt-to").addEventListener("change", (e) => { r.to_stop = e.target.value; });
    row.querySelector(".rt-del").addEventListener("click", () => { rt.rides.splice(+row.dataset.i, 1); renderRides(); });
  });
}

function loadRides(it) {
  rt.rides = it.legs.filter((l) => l.type === "ride").map((l) => ({ mode: l.mode, line: l.line, from_stop: l.from_stop, to_stop: l.to_stop }));
  $("#rt-custom").open = true;
  renderRides().then(() => $("#rt-custom").scrollIntoView({ behavior: "smooth", block: "start" }));
}

$("#rt-custom").addEventListener("toggle", () => { if ($("#rt-custom").open) renderRides(); });
$("#rt-add-ride").addEventListener("click", () => {
  const prev = rt.rides[rt.rides.length - 1];
  rt.rides.push({ mode: "", line: "", from_stop: "", to_stop: "", after: prev && prev.to_stop });
  renderRides();
});

$("#rt-eval").addEventListener("click", async () => {
  const out = $("#rt-custom-result");
  if (!rt.from || !rt.to) { out.innerHTML = `<div class="err">Choose a start and a destination above first.</div>`; return; }
  const incomplete = rt.rides.findIndex((r) => !r.mode || !r.from_stop || !r.to_stop);
  if (incomplete >= 0) { out.innerHTML = `<div class="err">Ride ${incomplete + 1}: choose a line, where you board and where you get off.</div>`; return; }
  const { mode, ts } = whenParams();
  const body = { from: rt.from, to: rt.to, rides: rt.rides.map(({ mode, line, from_stop, to_stop }) => ({ mode, line, from_stop, to_stop })) };
  if (mode === "arrive" && ts) {
    body.arrive_by = ts;
    if (rt.result && rt.result.arrive_by === ts) body.leave_by = rt.result.depart; // compare like for like
  } else if (mode === "depart" && ts) body.depart = ts;
  else if (rt.result && !rt.result.arrive_by) body.depart = rt.result.depart;
  out.innerHTML = `<div class="meta">Timing your route…</div>`;
  try {
    const r = await fetch("/api/evaluate", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const data = await r.json();
    if (!r.ok) throw new Error(data.detail || r.status);
    rt.custom = data.itinerary;
    renderCustom();
  } catch (err) {
    out.innerHTML = `<div class="err">${esc(err.message || err)}</div>`;
  }
});

function renderCustom() {
  const it = rt.custom, out = $("#rt-custom-result");
  const best = rt.result && rt.result.itineraries[0];
  const pos = rangeFor(best ? [it, ...rt.result.itineraries] : [it]);
  let cmp = "";
  const sig = (x) => x.legs.filter((l) => l.type === "ride").map((l) => `${l.mode}|${l.line}|${l.from_stop}|${l.to_stop}`).join(">");
  const same = rt.result ? rt.result.itineraries.findIndex((x) => sig(x) === sig(it)) : -1;
  if (same === 0) {
    cmp = `<p class="rt-cmp">This is the planner's top option.</p>`;
  } else if (best) {
    const d50 = it.sim.p50 - best.sim.p50, d90 = it.sim.p90 - best.sim.p90;
    const word = (d) => (Math.abs(d) < 0.5 ? "about the same" : `${Math.abs(d).toFixed(1)} min ${d > 0 ? "slower" : "faster"}`);
    cmp = `<p class="rt-cmp">Compared with the top option (${esc(best.summary)}): usually <b>${word(d50)}</b>, worst case <b>${word(d90)}</b>${
      it.sim.on_time !== null && best.sim.on_time !== null ? `; on time ${Math.round(it.sim.on_time * 100)}% vs ${Math.round(best.sim.on_time * 100)}%` : ""}.${
      same > 0 ? ` The planner found it too (option ${same + 1}) but ranked it lower on reliability.`
        : d90 < -0.5 ? " The planner missed a more reliable route: worth reporting." : ""}</p>`;
  }
  out.innerHTML = cmp + cardHtml(it, "custom", pos, true, { label: "Your route" });
  out.querySelector(".rt-card").addEventListener("click", () => drawItinerary(it));
  rt.selected = -1;
  if (rt.result) renderResults();
  drawItinerary(it);
}
