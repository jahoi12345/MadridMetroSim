#!/usr/bin/env python3
"""Record one service day of the running MadridMetroSim API as static JSON for the GitHub Pages demo.

    uv run python scripts/demo/record_day.py [--api http://127.0.0.1:8000] [--day 2026-11-18]
        [--raw-dir data/raw/metro] [--out web/public/demo]

Then build the site with `npm --prefix web run build:demo` (web/dist-demo).

What it writes under web/public/demo (see web/src/demo/staticApi.js, which serves it as /api/*):
  network.json routes.json exits.json bus-lines.json   map data (coordinates rounded to 5 decimals)
  timeline.json                                         the day's logged intervals (from /api/timeline)
  places.json                                           every station plus the example endpoints (search)
  plans.json                                            ~8 pre-computed /api/plan answers (live=false)
  trains/manifest.json, trains/cNNN.json                the day's train positions in 30-minute chunks

Train positions are NOT taken from /api/trains/range: that endpoint re-estimates them from the raw Metro
XML files, which the server may not have for the chosen day. The script lists the logged poll times
through the API, then runs the same madridsim.trains.estimate_trains on the raw files in --raw-dir
(raw/metro/<date>/HHMMSS.xml.gz, Madrid local time), so it must run inside the repo's environment.
Nothing under data/ is written.
"""
from __future__ import annotations

import argparse
import gzip
import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

MADRID = ZoneInfo("Europe/Madrid")
CHUNK_S = 1800
USER_AGENT = "madridsim-demo-recorder"

# (id, from name, from lat/lon, to name, to lat/lon, departure HH:MM on the day, label)
EXAMPLES = [
    ("sol-atocha", "Puerta del Sol", (40.41694, -3.70359), "Atocha", (40.40704, -3.68866), "08:30", "Short hop, Metro or bus"),
    ("castilla-atocha", "Plaza de Castilla", (40.46675, -3.68848), "Atocha", (40.40704, -3.68866), "18:15", "Line 1 direct or via Line 10"),
    ("t4-sol", "Aeropuerto T4", (40.49147, -3.59305), "Puerta del Sol", (40.41694, -3.70359), "13:00", "Airport to the centre"),
    ("pitis-vicalvaro", "Pitis", (40.49554, -3.72513), "Vicalvaro", (40.40424, -3.60938), "09:00", "Across the city, with changes and a bus"),
    ("infanta-sur", "Hospital Infanta Sofia", (40.55984, -3.61145), "Puerta del Sur", (40.34519, -3.81203), "17:30", "Longest: Metro Ligero, changes"),
    ("colonia-ministerios", "Colonia Jardin", (40.39685, -3.77487), "Nuevos Ministerios", (40.44468, -3.69258), "08:00", "Line 10 straight through"),
    ("bernabeu-prado", "Estadio Santiago Bernabeu", (40.45303, -3.68827), "Museo del Prado", (40.41378, -3.69214), "11:00", "Bus only, landmark to landmark"),
    ("matadero-mayor", "Matadero Madrid", (40.39173, -3.69791), "Plaza Mayor", (40.41554, -3.70743), "21:30", "Evening, Metro or bus"),
]
# Landmarks that are not stations, so the demo's place search finds them.
EXTRA_PLACES = [
    ("Estadio Santiago Bernabeu", "Landmark", 40.45303, -3.68827), ("Museo del Prado", "Landmark", 40.41378, -3.69214),
    ("Matadero Madrid", "Landmark", 40.39173, -3.69791), ("Plaza Mayor", "Landmark", 40.41554, -3.70743),
    ("Aeropuerto T4", "Airport", 40.49147, -3.59305), ("Parque del Retiro", "Park", 40.41527, -3.68442),
]


def get(api: str, path: str, params: dict | None = None):
    url = api + path + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.load(r)


def rnd(o, nd=5):
    """Round every float (coordinates mostly) and drop nothing else."""
    if isinstance(o, float):
        r = round(o, nd)
        return int(r) if r == int(r) and abs(r) < 1e9 else r
    if isinstance(o, list):
        return [rnd(x, nd) for x in o]
    if isinstance(o, dict):
        return {k: rnd(v, nd) for k, v in o.items()}
    return o


def dump(path: Path, obj, compact=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":") if compact else None), encoding="utf-8")
    return path.stat().st_size


def record_trains(api, out, day, raw_dir, tl):
    from madridsim.logger.metro import parse_boards
    from madridsim.trains import estimate_trains

    start, end = tl["start"], tl["end"]
    routes = [r["id"] for r in get(api, "/api/routes")["routes"]]
    ridx = {r: i for i, r in enumerate(routes)}
    # The logged poll times, 30-minute window by window through the API (its `at` values are exact).
    ats: list[float] = []
    t = start
    while t < end:
        res = get(api, "/api/trains/range", {"start": t, "end": t + CHUNK_S - 0.001, "limit": 600})
        ats += [s["at"] for s in res["snapshots"]]
        t += CHUNK_S
    ats = sorted(set(ats))
    print(f"{len(ats)} logged polls on {day}")
    chunks = {}
    missing = 0
    for at in ats:
        local = datetime.fromtimestamp(at, MADRID)
        f = raw_dir / local.date().isoformat() / local.strftime("%H%M%S.xml.gz")
        if not f.exists():
            missing += 1
            continue
        trains = estimate_trains(parse_boards(gzip.decompress(f.read_bytes())), at)
        flat = []
        for tr in trains:
            if tr["route"] in ridx:
                flat += [ridx[tr["route"]], int(round(tr["x"])), int(tr["next_station"])]
        chunks.setdefault(int((at - start) // CHUNK_S), []).append([round(at, 1), flat])
    print(f"{missing} polls without a raw file (left out)")
    total, files = 0, []
    for k in sorted(chunks):
        total += dump(out / "trains" / f"c{k:03d}.json", {"s": chunks[k]})
        files.append(k)
    manifest = {"day": day, "start": start, "end": end, "chunk_s": CHUNK_S, "routes": routes, "chunks": files}
    total += dump(out / "trains" / "manifest.json", manifest)
    print(f"trains: {len(files)} chunks, {total / 1e6:.1f} MB")


def record_plans(api, out, day, tl):
    plans, index = {}, []
    for pid, fn, f, tn, t, hhmm, label in EXAMPLES:
        h, m = map(int, hhmm.split(":"))
        depart = datetime.fromisoformat(day).replace(hour=h, minute=m, tzinfo=MADRID).timestamp()
        res = get(api, "/api/plan", {"from_lat": f[0], "from_lon": f[1], "to_lat": t[0], "to_lon": t[1],
                                     "depart": depart, "live": "false", "runs": 1000})
        modes = sorted({(l.get("mode") or l["type"]) for it in res["itineraries"] for l in it["legs"]})
        print(f"plan {pid}: {len(res['itineraries'])} options, legs {modes}")
        plans[pid] = rnd(res)
        index.append({"id": pid, "label": label, "from": {"name": fn, "lat": f[0], "lon": f[1]},
                      "to": {"name": tn, "lat": t[0], "lon": t[1]}, "depart": depart, "time": hhmm})
    dump(out / "plans.json", {"examples": index, "plans": plans})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--api", default="http://127.0.0.1:8000")
    ap.add_argument("--day", default="2026-11-18", help="service day (04:00 to 04:00) with gap-free coverage")
    ap.add_argument("--raw-dir", default=str(ROOT / "data/raw/metro"))
    ap.add_argument("--out", default=str(ROOT / "web/public/demo"))
    ap.add_argument("--skip", default="", help="comma list of steps to skip: map,trains,plans")
    a = ap.parse_args()
    out, skip = Path(a.out), set(a.skip.split(","))
    tl = get(a.api, "/api/timeline", {"day": a.day})
    if tl["day"] != a.day:
        sys.exit(f"{a.day} is not a logged service day (have {tl['days'][0]} .. {tl['days'][-1]})")
    dump(out / "timeline.json", rnd({**tl, "days": [a.day]}, 1))  # one day only: the demo replays just this one
    print("timeline:", len(tl["intervals"]), "interval(s)")
    if "map" not in skip:
        for name, path in [("network", "/api/network"), ("routes", "/api/routes"), ("exits", "/api/exits"), ("bus-lines", "/api/bus-lines")]:
            data = get(a.api, path)
            if name == "network":
                data["sources"] = {}
            print(name, dump(out / f"{name}.json", rnd(data)) // 1000, "kB")
        net = get(a.api, "/api/network")
        places = [{"name": s["name"], "detail": "Station", "lat": round(s["lat"], 5), "lon": round(s["lon"], 5), "kind": "station"}
                  for s in net["stations"]]
        places += [{"name": n, "detail": d, "lat": la, "lon": lo, "kind": "address"} for n, d, la, lo in EXTRA_PLACES]
        dump(out / "places.json", {"results": places})
    if "plans" not in skip:
        record_plans(a.api, out, a.day, tl)
    if "trains" not in skip:
        record_trains(a.api, out, a.day, Path(a.raw_dir), tl)


if __name__ == "__main__":
    main()
