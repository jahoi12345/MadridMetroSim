// The static demo's "server": replaces window.fetch for /api/* URLs with answers from the JSON files recorded
// by scripts/demo/record_day.py (web/public/demo/). Anything the recording doesn't hold gets a 404 with a
// {detail} body, which the app's own error handling shows, so nothing crashes and nothing hits the network.
// Installed once, from lib/api.js, only when VITE_STATIC_DEMO=1.
const BASE = import.meta.env.BASE_URL;
const realFetch = window.fetch.bind(window);
const files = new Map();

function file(name) {
  if (!files.has(name)) {
    files.set(name, realFetch(`${BASE}demo/${name}`).then((r) => {
      if (!r.ok) throw new Error(`demo/${name}: ${r.status}`);
      return r.json();
    }).catch((e) => { files.delete(name); throw e; }));
  }
  return files.get(name);
}

export const demoExamples = () => file("plans.json").then((d) => d.examples);

const reply = (body, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
export const NOT_IN_DEMO = "Not available in the static demo (recorded data only)";
const missing = () => reply({ detail: NOT_IN_DEMO }, 404);

// ---- trains: the day's positions, 30-minute chunks; any [start, end] range is cut from them ----
async function trainsRange(q) {
  const start = +q.get("start"), end = +q.get("end"), limit = Math.min(+q.get("limit") || 240, 600);
  const man = await file("trains/manifest.json");
  const first = Math.floor((start - man.start) / man.chunk_s), last = Math.floor((end - man.start) / man.chunk_s);
  const wanted = man.chunks.filter((k) => k >= first && k <= last);
  const parts = await Promise.all(wanted.map((k) => file(`trains/c${String(k).padStart(3, "0")}.json`)));
  const snapshots = [];
  for (const part of parts) {
    for (const [at, flat] of part.s) {
      if (at < start || at > end) continue;
      const trains = [];
      for (let i = 0; i < flat.length; i += 3) {
        const route = man.routes[flat[i]];
        trains.push({ route, line: route.split(":")[0], x: flat[i + 1], next_station: flat[i + 2], eta_s: 0 });
      }
      snapshots.push({ at, trains });
    }
  }
  snapshots.sort((a, b) => a.at - b.at);
  return { snapshots: snapshots.slice(0, limit) };
}

const norm = (s) => s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();

async function places(q) {
  const text = norm((q.get("q") || "").trim());
  if (text.length < 2) return { results: [] };
  const { results } = await file("places.json");
  const hit = results.filter((p) => norm(p.name).includes(text));
  hit.sort((a, b) => (norm(a.name).startsWith(text) ? 0 : 1) - (norm(b.name).startsWith(text) ? 0 : 1));
  return { results: hit.slice(0, 8) };
}

// A plan is answered only for one of the pre-computed examples (endpoints within ~120 m).
async function plan(q) {
  const { examples, plans } = await file("plans.json");
  const near = (la, lo, p) => Math.abs(la - p.lat) < 0.0011 && Math.abs(lo - p.lon) < 0.0015;
  const ex = examples.find((e) => near(+q.get("from_lat"), +q.get("from_lon"), e.from) && near(+q.get("to_lat"), +q.get("to_lon"), e.to));
  return ex ? reply(plans[ex.id]) : reply({ detail: NOT_IN_DEMO, demo: true }, 404);
}

async function route(path, q) {
  switch (path) {
    case "/api/network": return reply(await file("network.json"));
    case "/api/routes": return reply(await file("routes.json"));
    case "/api/exits": return reply(await file("exits.json"));
    case "/api/bus-lines": return reply(await file("bus-lines.json"));
    case "/api/timeline": return reply(await file("timeline.json"));
    case "/api/trains/range": return reply(await trainsRange(q));
    case "/api/trains": return reply({ at: Date.now() / 1000, live: false, trains: [] });
    case "/api/places": return reply(await places(q));
    case "/api/plan": return plan(q);
    case "/api/live": return reply({ source: "logger", polled_at: (await file("timeline.json")).end, boards: [] });
    case "/api/boards": return reply({ at: +q.get("at"), logged: false, boards: [] });
    case "/api/alerts": return reply({ now: Date.now() / 1000, emt: [] });
    case "/api/buses": return reply({ now: Date.now() / 1000, buses: [], stops: [], polled_stops: 0 });
    default: return missing(); // scorecard, share, commute, carriage, reach, evaluate, health, headways, ...
  }
}

export function installStaticApi() {
  window.fetch = (input, init) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    if (!/^\/api\//.test(url)) return realFetch(input, init);
    const u = new URL(url, location.origin);
    return route(u.pathname, u.searchParams).catch(() => reply({ detail: "demo data unavailable" }, 503));
  };
}
