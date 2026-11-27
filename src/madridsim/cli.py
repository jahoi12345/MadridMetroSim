"""Command line: madridsim {download, log, serve, headways, check-waits, pull-emt, emt-pick-stops, backtest, ...}."""

import argparse
import asyncio
import logging

from madridsim import config


def cmd_download(args) -> None:
    from madridsim.gtfs.download import download_all

    download_all(args.modes or None)


def cmd_log(args) -> None:
    from madridsim.logger.run import run

    try:
        asyncio.run(run(args.sources.split(","), once=args.once))
    except KeyboardInterrupt:
        pass


def cmd_weather_backfill(args) -> None:
    """Load Open-Meteo archive weather for a date range into the logger database."""
    from datetime import date

    import httpx

    from madridsim.logger import store, weather

    conn = store.connect()
    start, end = date.fromisoformat(args.start), date.fromisoformat(args.end) if args.end else None

    async def go():
        async with httpx.AsyncClient(headers={"User-Agent": config.USER_AGENT}) as client:
            return await weather.backfill(conn, client, start, end)

    n = asyncio.run(go())
    print(f"{n} archive rows from {start}; table now {weather.summary(conn)}")


def cmd_refresh_holidays(args) -> None:
    """Rewrite src/madridsim/calendar_data/holidays.json from the city's current calendar CSV."""
    from collections import Counter

    from madridsim import holidays

    doc = holidays.refresh()
    per_year = Counter(h["date"][:4] for h in doc["holidays"])
    print(f"{len(doc['holidays'])} holidays from {doc['source']}")
    print("per year: " + ", ".join(f"{y} {n}" for y, n in sorted(per_year.items())))


def cmd_traffic_points(args) -> None:
    """Rebuild logger/traffic_points.csv: measuring points within --buffer m of an EMT bus route."""
    from pathlib import Path

    import httpx

    from madridsim.logger import traffic

    if args.pm:
        payload = Path(args.pm).read_bytes()
    else:
        resp = httpx.get(config.TRAFFIC_PM_URL, headers={"User-Agent": config.USER_AGENT}, timeout=60)
        resp.raise_for_status()
        payload = resp.content
    _, points = traffic.parse_pm(payload)
    locations = traffic.read_locations(Path(args.locations)) if args.locations else None
    kept = traffic.build_point_set(points, traffic.bus_shapes(), args.buffer, locations)
    path = traffic.write_points(kept, Path(args.out) if args.out else None)
    print(f"{len(kept)} of {len(points)} measuring points within {args.buffer:g} m of an EMT bus route -> {path}")


def cmd_serve(args) -> None:
    import uvicorn

    uvicorn.run("madridsim.api.server:app", host=args.host, port=args.port, reload=args.reload)


def cmd_headways(args) -> None:
    from madridsim.analysis.headways import line_summary
    from madridsim.logger import store

    conn = store.connect(readonly=True)
    rows = line_summary(conn, hours=args.hours)
    if not rows:
        print("No train gaps inferred yet: the logger needs to run during service hours for a while.")
    print(f"{'line':>5} {'n':>6} {'p10':>6} {'median':>7} {'p90':>6} {'cv':>5}   (minutes)")
    for r in rows:
        print(f"{r['line']:>5} {r['n']:>6} {r['p10'] / 60:6.1f} {r['median'] / 60:7.1f} {r['p90'] / 60:6.1f} {r['cv']:5.2f}")


def cmd_check_waits(args) -> None:
    from madridsim.analysis.wait_check import check_waits
    from madridsim.logger import store

    rows = check_waits(store.connect(readonly=True), days=args.days, min_gaps=args.min_gaps)
    if args.line:
        rows = [r for r in rows if r["line"] == args.line]
    if not rows:
        print("No line has enough logged gaps yet.")
        return
    print("Wait of a passenger arriving at random, minutes. plan = half the published headway; router = model with the")
    print("published headway and the irregularity it holds for the cell (cv rtr: the cell's own if it has enough gaps, else")
    print("the line's pooled cv pool; the 'all' band uses the pooled one); cell cv = same with this cell's own irregularity;")
    print("shape = same with the headway the trains kept.\n")
    print(f"{'line':>4} {'day':<8} {'band':<8} {'gaps':>5} | {'pub hw':>6} {'kept':>5} {'cv pool':>7} {'cv rtr':>6} {'cv cell':>7} | "
          f"{'plan':>5} {'router':>6} {'cell cv':>7} {'shape':>5} {'OBSERVED':>8} | {'p90 rtr':>7} {'p90 shp':>7} {'p90 obs':>7}")
    for r in rows:
        m, p = r["mean_s"], r["p90_s"]
        print(f"{r['line']:>4} {r['day_type']:<8} {r['band']:<8} {r['gaps']:>5} | {r['published_s'] / 60:6.1f} {r['kept_s'] / 60:5.1f} "
              f"{r['cv_pooled']:7.2f} {r['cv_router']:6.2f} {r['cv_cell']:7.2f} | {m['plan'] / 60:5.1f} {m['router'] / 60:6.1f} {m['cell_cv'] / 60:7.1f} "
              f"{m['shape'] / 60:5.1f} {m['observed'] / 60:8.1f} | {p['router'] / 60:7.1f} {p['shape'] / 60:7.1f} {p['observed'] / 60:7.1f}")


def cmd_pull_emt(args) -> None:
    from madridsim.logger import store
    from madridsim.logger.pull import pull_emt

    n = pull_emt(store.connect(), args.host, args.remote_dir)
    logging.getLogger("madridsim.pull").info("pulled %d EMT polls from %s", n, args.host)


def cmd_rebuild_arrivals(args) -> None:
    from madridsim.analysis.headways import rebuild_arrivals
    from madridsim.logger import store

    n = rebuild_arrivals(store.connect())
    print(f"metro_arrivals rebuilt: {n:,} arrivals")


def cmd_audit_expiry(args) -> None:
    from datetime import datetime

    from collections import defaultdict

    from madridsim.analysis.expiry_audit import audit, compare_report, report
    from madridsim.logger import store

    today = datetime.now().strftime("%Y-%m-%d")
    start = datetime.fromisoformat(args.start if " " in args.start else f"{today} {args.start}").timestamp()
    end = datetime.fromisoformat(args.end if " " in args.end else f"{today} {args.end}").timestamp() if args.end else datetime.now().timestamp()
    conn = store.connect(readonly=True)
    result = audit(conn, start, end)
    print(report(result))
    deps = defaultdict(list)
    for r in conn.execute("SELECT line, headway_s FROM metro_departures WHERE headway_s IS NOT NULL"
                          " AND departed_at BETWEEN ? AND ?", (start, end)):
        deps[r[0]].append(r[1])
    print()
    print(compare_report(result, deps))


def cmd_calibrate(args) -> None:
    import gzip
    import json
    import time

    from madridsim import config
    from madridsim.logger import store
    from madridsim.logger.metro import parse_boards
    from madridsim.trains import RUN_TIMES_PATH, calibrate

    conn = store.connect(readonly=True)
    rows = conn.execute(
        "SELECT polled_at, raw_path FROM polls WHERE source='metro' AND ok=1 AND raw_path IS NOT NULL"
        " AND polled_at >= ? ORDER BY polled_at DESC LIMIT ?", (time.time() - args.days * 86400, args.max_polls)).fetchall()
    snaps = []
    for polled_at, raw_path in rows:
        path = config.DATA_DIR / raw_path
        if path.exists():
            snaps.append((polled_at, parse_boards(gzip.decompress(path.read_bytes()))))
    cal = calibrate(snaps)
    RUN_TIMES_PATH.write_text(json.dumps(cal, indent=1))
    segs = sum(len(c["runs"]) for c in cal.values())
    print(f"{len(snaps)} polls -> {segs} calibrated segments on {len(cal)} routes -> {RUN_TIMES_PATH}")
    for rid, c in sorted(cal.items()):
        print(f"  {rid:28s} scale x{c['scale']:.2f}  segments {len(c['runs'])}")


def cmd_validate_router(args) -> None:
    """RAPTOR vs an independent Dijkstra on random door-to-door journeys: they must agree."""
    import math
    import random
    from datetime import datetime

    from madridsim.routing.model import get_model
    from madridsim.routing.planner import _access, _egress, _walk_options, service_time
    from madridsim.routing.raptor import raptor
    from madridsim.routing.reference import earliest_arrival

    rng = random.Random(args.seed)
    day = datetime.now().date()
    checked = mismatches = 0
    for _ in range(args.n):
        o = (rng.uniform(40.38, 40.48), rng.uniform(-3.75, -3.64))
        d = (rng.uniform(40.38, 40.48), rng.uniform(-3.75, -3.64))
        dep = datetime(day.year, day.month, day.day, rng.randint(7, 21), rng.randint(0, 59)).timestamp()
        midnight, t0 = service_time(dep)
        model = get_model(midnight.date())
        acc = _access(model, _walk_options(model, *o), t0)
        eg = _egress(model, _walk_options(model, *d, reverse=True))
        if not acc or not eg:
            continue
        src = {s: t0 + v[0] for s, v in acc.items()}
        _, by_round, _ = raptor(model, src, eg)
        r = min(by_round) if by_round else math.inf
        ref, _ = earliest_arrival(model, src, eg)
        checked += 1
        if abs(r - ref) >= 1:
            mismatches += 1
            print(f"MISMATCH {o} -> {d} at {datetime.fromtimestamp(dep):%H:%M}: raptor {(r - t0) / 60:.1f} min, reference {(ref - t0) / 60:.1f} min")
    print(f"{checked} journeys checked, {mismatches} mismatches")


def cmd_emt_pick_stops(args) -> None:
    """Pick the EMT stops that measure the most bus line directions within a daily request budget."""
    from madridsim.gtfs import emt_sample as es

    feed = es.load_feed(args.skip_ends)
    every = args.every
    n = args.n if args.n is not None else es.stops_for_budget(args.budget, every)
    ranked = es.pick_stops(feed, None, args.max_headway)  # greedy order: any smaller sample is a prefix of it
    picks = ranked[:n]
    total = es.targets(feed, args.max_headway)
    total_lines = len({r for r, _ in total})
    print(f"{'#':>3} {'stop':>6} {'+dirs':>5} {'dirs':>5} {'lines':>5} {'routes':>6}  name")
    for i, p in enumerate(picks, 1):
        print(f"{i:>3} {p.stop_id:>6} {p.new:>5} {p.directions:>5} {p.lines:>5} {p.routes:>6}  {p.name}")
    stops = [p.stop_id for p in picks]
    interval = round(every * 60)
    load = es.request_load(len(stops), every)
    old_dirs, old_lines = es.measured(feed, es.busiest(feed, len(stops)), args.max_headway)
    full = len(ranked)
    print(f"\n{len(stops)} stops, each polled every {every:g} min")
    print(f"measures {picks[-1].directions if picks else 0} of {len(total)} line directions, "
          f"{picks[-1].lines if picks else 0} of {total_lines} lines "
          f"(directions with a scheduled gap of {args.max_headway:g} min or less, read away from each line's "
          f"first and last {args.skip_ends} stops)")
    print(f"the {len(stops)} stops served by the most routes would measure {old_dirs} directions, {old_lines} lines")
    print(f"measuring every direction takes {full} stops; polled every {every:g} min that is "
          f"{es.request_load(full, every)['per_day']:,.0f} requests/day")
    print("the same budget at other polling intervals:")
    for e in (1, 2, 3, 4, 5):
        k = min(es.stops_for_budget(args.budget, e), full)
        print(f"  every {e} min: {k:>3} stops measure {ranked[k - 1].directions if k else 0:>3} directions, "
              f"{ranked[k - 1].lines if k else 0:>3} lines")
    print(f"requests: {load['per_min']:.1f}/min, {load['per_day']:,.0f}/day "
          f"({100 * load['per_day'] / args.budget:.0f}% of the {args.budget:,.0f}/day budget)"
          + ("   ** OVER BUDGET **" if load["per_day"] > args.budget else ""))
    cycle = es.cycle_s(len(stops), interval)
    if cycle > interval:
        print(f"EmtLogger pauses 0.9 x its slot after every request, so a round really takes ~{cycle / 60:.1f} min "
              f"and the real load is ~{len(stops) / cycle * 60:.1f}/min, a little under the figures above")
    print(f"\nEMT_INTERVAL={interval}")
    print("EMT_STOPS=" + ",".join(stops))


def cmd_backtest(args) -> None:
    """Monte Carlo vs what happened, on historical cases replayed on the logged data."""
    from datetime import date
    from pathlib import Path

    from madridsim.analysis.backtest import run_backtest, text_report, write_report

    rep = run_backtest(Path(args.db), date.fromisoformat(args.start) if args.start else None,
                       date.fromisoformat(args.end) if args.end else None, n=args.n, seed=args.seed, runs=args.runs,
                       refit_hours=args.refit_hours, unobserved_trains=args.unobserved_trains,
                       renfe_raw=Path(args.renfe_raw) if args.renfe_raw else None)
    jp, tp = write_report(rep, args.out)
    print(text_report(rep))
    print(f"\nwrote {jp}\n      {tp}")


def cmd_scorecard(args) -> None:
    """The prediction scorecard: score the served plans that are due, then print it (or its JSON)."""
    import json

    from madridsim.analysis import scorecard

    if args.score:
        print(scorecard.score_pending(args.db, args.path, progress=print))
    rep = scorecard.report(args.path, days=args.days)
    print(json.dumps(rep, indent=1) if args.json else scorecard.text_report(rep))


def cmd_reach_build(args) -> None:
    """Precompute the travel-time map's street walks from every exit (otherwise the first map request does it)."""
    import time
    from datetime import date, timedelta

    from madridsim.routing import reach
    from madridsim.routing.model import get_model

    t = time.time()
    table = reach.egress_table()
    for i in range(args.days):
        table = reach.egress_table(get_model(date.today() + timedelta(days=i)))
    print(f"{len(table.index)} exits in {reach.TABLE_PATH} ({time.time() - t:.0f}s)")


def cmd_validate_reach(args) -> None:
    """The travel-time map against full planner + Monte Carlo plans to random points it reaches."""
    import json
    from datetime import datetime

    from madridsim.logger import store
    from madridsim.routing import reach
    from madridsim.routing.montecarlo import Distributions

    dists = Distributions.default()
    if not args.default_dists and config.DB_PATH.exists():
        conn = store.connect(readonly=True)
        try:
            dists = Distributions.from_db(conn)
        finally:
            conn.close()
    dep = datetime.fromisoformat(args.at).timestamp()
    origins = [("Sol", 40.41694, -3.70360), ("Getafe Central", 40.30993, -3.73494)]
    report = reach.validate(origins, dep, n=args.n, dists=dists, max_minutes=args.max, seed=args.seed)
    if args.out:
        with open(args.out, "w") as f:
            json.dump(report, f, indent=1)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    p = argparse.ArgumentParser(prog="madridsim")
    sub = p.add_subparsers(required=True)

    s = sub.add_parser("download", help="download CRTM GTFS feeds and network layers")
    s.add_argument("modes", nargs="*", choices=list(config.CRTM_GTFS_ITEMS),help="default: all")
    s.set_defaults(func=cmd_download)

    s = sub.add_parser("log", help="run the live data loggers")
    s.add_argument("--sources", default="metro,renfe,emt,emt_alerts,traffic,weather,events,bicimad")
    s.add_argument("--once", action="store_true", help="poll each source once and exit")
    s.set_defaults(func=cmd_log)

    s = sub.add_parser("traffic-points", help="rebuild the road-traffic measuring points the logger keeps (near EMT bus routes)")
    s.add_argument("--buffer", type=float, default=150, help="metres from an EMT bus shape (default 150)")
    s.add_argument("--pm", default=None, help="a saved pm.xml (default: fetch the live one)")
    s.add_argument("--locations", default=None, help="a pmed_ubicacion_MM-YYYY.csv, adds tipo_elem/distrito")
    s.add_argument("--out", default=None, help="default: src/madridsim/logger/traffic_points.csv")
    s.set_defaults(func=cmd_traffic_points)

    s = sub.add_parser("weather-backfill", help="load archive weather (Open-Meteo) for a date range")
    s.add_argument("--start", required=True, help="YYYY-MM-DD")
    s.add_argument("--end", default=None, help="YYYY-MM-DD (default and latest: yesterday; the archive lags about a day)")
    s.set_defaults(func=cmd_weather_backfill)

    s = sub.add_parser("refresh-holidays", help="re-download the Madrid public-holiday calendar (yearly)")
    s.set_defaults(func=cmd_refresh_holidays)

    s = sub.add_parser("serve", help="run the API + frontend")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--reload", action="store_true")
    s.set_defaults(func=cmd_serve)

    s = sub.add_parser("headways", help="summarize inferred Metro train gaps per line")
    s.add_argument("--hours", type=float, default=24)
    s.set_defaults(func=cmd_headways)

    s = sub.add_parser("pull-emt", help="copy the EMT bus data the server logs into this database (over SSH)")
    s.add_argument("host", help="e.g. ubuntu@<public-ip>")
    s.add_argument("--remote-dir", default="MadridMetroSim", help="project folder on the server, from its home")
    s.set_defaults(func=cmd_pull_emt)

    s = sub.add_parser("rebuild-arrivals", help="recompute train arrivals (and gaps) from the full board history")
    s.set_defaults(func=cmd_rebuild_arrivals)

    s = sub.add_parser("audit-expiry", help="check the expired-display rule against the raw archive")
    s.add_argument("--start", default="06:00", help="'HH:MM' (today) or 'YYYY-MM-DD HH:MM'")
    s.add_argument("--end", default=None, help="default: now")
    s.set_defaults(func=cmd_audit_expiry)

    s = sub.add_parser("calibrate", help="calibrate station-to-station run times from the raw archive")
    s.add_argument("--days", type=float, default=7)
    s.add_argument("--max-polls", type=int, default=4000)
    s.set_defaults(func=cmd_calibrate)

    s = sub.add_parser("validate-router", help="check RAPTOR against an independent search on random journeys")
    s.add_argument("--n", type=int, default=30)
    s.add_argument("--seed", type=int, default=1)
    s.set_defaults(func=cmd_validate_router)

    s = sub.add_parser("check-waits", help="compare the router's Metro wait model with waits seen in the logged boards")
    s.add_argument("--days", type=float, default=14)
    s.add_argument("--min-gaps", type=int, default=30)
    s.add_argument("--line", default=None, help="only this line, e.g. 10")
    s.set_defaults(func=cmd_check_waits)

    s = sub.add_parser("emt-pick-stops", help="suggest EMT stops to poll: greedy cover of bus line directions within a request budget")
    s.add_argument("--budget", type=float, default=18000, help="requests per day to spend (default: 90%% of an assumed 20,000/day account limit)")
    s.add_argument("--every", type=float, default=3, help="minutes between polls of each stop; becomes EMT_INTERVAL")
    s.add_argument("--n", type=int, default=None, help="number of stops (default: as many as the budget allows)")
    s.add_argument("--max-headway", type=float, default=30, help="ignore line directions whose scheduled gap is longer, minutes")
    s.add_argument("--skip-ends", type=int, default=2, help="a line is not counted at its first/last stops: departures there are tidier than on the road")
    s.set_defaults(func=cmd_emt_pick_stops)

    s = sub.add_parser("backtest", help="check the Monte Carlo's predictions against replayed historical journeys")
    s.add_argument("--db", default=str(config.DB_PATH), help="logger database (read-only), e.g. a copy of the server's")
    s.add_argument("--start", default=None, help="first service day, YYYY-MM-DD (default: first logged)")
    s.add_argument("--end", default=None, help="last service day, YYYY-MM-DD (default: last with 4 h logged after)")
    s.add_argument("--n", type=int, default=300, help="cases to sample")
    s.add_argument("--seed", type=int, default=1, help="case sampling seed: keep it to compare model changes")
    s.add_argument("--runs", type=int, default=1000, help="Monte Carlo runs per prediction")
    s.add_argument("--refit-hours", type=float, default=6, help="refit the distributions this often (on data before each refit)")
    s.add_argument("--unobserved-trains", choices=["exclude", "cancelled"], default="exclude",
                   help="a Cercanías train never seen in the feed and not reported cancelled: leave the case out, or assume it was cancelled")
    s.add_argument("--renfe-raw", default=None, help="archived Renfe trip updates (data/raw/renfe_trip_updates) to read "
                   "cancellations from, for a database logged before it stored them")
    s.add_argument("--out", default=str(config.DATA_DIR / "backtest"), help="folder for the JSON + text report")
    s.set_defaults(func=cmd_backtest)

    s = sub.add_parser("scorecard", help="served plans against what happened (the API scores them every 15 min)")
    s.add_argument("--score", action="store_true", help="score the plans that are due first")
    s.add_argument("--db", default=str(config.DB_PATH), help="logger database to replay on (read-only)")
    s.add_argument("--path", default=None, help="scorecard database (default data/scorecard.sqlite or $MADRIDSIM_SCORECARD)")
    s.add_argument("--days", type=float, default=30, help="plans served in the last this many days")
    s.add_argument("--json", action="store_true", help="print the /api/scorecard JSON")
    s.set_defaults(func=cmd_scorecard)

    s = sub.add_parser("reach-build", help="precompute the travel-time map's street walks from every station exit and stop")
    s.add_argument("--days", type=int, default=1, help="also add the exits of this many days' models from today")
    s.set_defaults(func=cmd_reach_build)

    s = sub.add_parser("validate-reach", help="check the travel-time map against full plans to random points")
    s.add_argument("--n", type=int, default=30, help="points (and journeys) per origin")
    s.add_argument("--at", default="2026-10-28T08:30", help="departure, local ISO time")
    s.add_argument("--max", type=float, default=45, help="map limit, minutes")
    s.add_argument("--seed", type=int, default=1)
    s.add_argument("--default-dists", action="store_true", help="default variability instead of the logger's calibration")
    s.add_argument("--out", default=None, help="write the JSON report here")
    s.set_defaults(func=cmd_validate_reach)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
