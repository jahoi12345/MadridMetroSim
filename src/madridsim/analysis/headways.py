"""Train gaps (headways) from logged platform-display countdowns, timed by ARRIVAL.

Displays show whole minutes until the next train. When a train arrives the display switches to 0,
then usually holds that 0 without refreshing until the next train is predicted (in daytime too: the
06:00-10:00 audit on 2026-10-22 found 85-89% of long-held 0s never refreshed). So the departure is
not observable, but the arrival is: the moment a fresh display switches from a countdown (>= 1 min)
to 0, stamped with that 0's own issue time (to the second, set by Metro's system, not by our poll).

An earlier version inferred departures from the countdown jumping up again; it caught only 2-5% of
trains and its gaps spanned several missed ones (Line 1: 59 gaps vs 2,620 by arrival in 4 hours).

A display often skips the 0: about a quarter of countdowns of 1 (12 h on 2026-10-22: 25.7%) jump
straight to the next train, with `proximo` showing it or blank and `siguiente` showing it. Those
arrivals are recovered too (`arrival_at`), timed by the jump's issue time less SKIP_LAG_S: checked
against the next station's 0s, a jump is issued ~18 s after the train arrived, with the same spread
as a 0. A jump to 2 is left out: over half of those count down to a 0 within 3 minutes, i.e. it was
the same train running late.

A whole line can drop out of the feed while the logger keeps polling (Line 7 on Sunday 2026-10-25 11:42-12:03:
no board in 42 polls), and the logger's gap chain only resets on a polling gap, so the first arrival after it
logged a 31-45 min "gap". `flag_dropouts` flags gaps spanning a stretch of LINE_SILENCE_S with no board row on
any of the line's boards: boards are stored only when they change, but with ~60 boards counting down a running
line changes every poll, so such a silence is the feed, not the trains.

The few trains still missed merge two gaps into one, so `flag_merged` checks the neighbouring
stations: if the previous or next station logged an arrival that, shifted by the travel time between
them, falls inside the gap, a train passed unseen and the gap is flagged. Statistics leave flagged
gaps out.

A countdown can also be shown in `siguiente` while `proximo` is blank (see `nearest_min`), so a board's
previous value is its nearest train's minutes, not just `proximo`: otherwise a countdown that went
from `siguiente` straight to 0 was never counted.
"""

import bisect
import statistics
import time
from collections import defaultdict

FRESH_MAX_S = 120  # a 0 issued longer than this before the poll that first shows it isn't a new arrival
MAX_POLL_GAP_S = 120  # larger gap between successful polls = unknown state
MAX_HEADWAY_S = 45 * 60
MERGE_MARGIN_S = 60  # a neighbour's train must fall at least this far inside the gap to count
JUMP_MIN = 2  # used by the expiry audit's description of the old departure rule
SKIP_TO_MIN = 3  # a 1 followed by a countdown of at least this: the 1 arrived without showing 0
SKIP_LAG_S = 18  # such a jump is issued this long after the arrival (median, vs the next station's 0s)
LINE_SILENCE_S = 240  # no board row on a whole line for this long: the line was out of the feed
MIN_LINE_BOARDS = 10  # a line with fewer boards (the Ramal has 4) can be quiet that long with trains running


def _has_gap(poll_times: list[float], t0: float, t1: float, max_gap: float = MAX_POLL_GAP_S) -> bool:
    """True if successful polls between t0 and t1 are ever more than max_gap seconds apart."""
    i = bisect.bisect_left(poll_times, t0)
    j = bisect.bisect_right(poll_times, t1)
    window = poll_times[i:j]
    if not window:
        return t1 - t0 > max_gap
    edges = [t0, *window, t1]
    return any(b - a > max_gap for a, b in zip(edges, edges[1:]))


def nearest_min(next_min: int | None, following_min: int | None) -> int | None:
    """Minutes to the nearest train: `proximo` when shown, else `siguiente`.

    Displays leave `proximo` blank on about 40% of boards at any poll and carry the nearest train in
    `siguiente` instead (a board with both filled is rare, 0.3%). Checked on 2026-10-22: when such a
    board next shows a `proximo`, its predicted arrival time is within a minute of the `siguiente` one
    84% of the time, so it is the same train and not the one after."""
    return next_min if next_min is not None else following_min


def is_arrival(prev_min: int | None, cur_min: int | None, issued_at: float | None, polled_at: float) -> bool:
    """A countdown of >= 1 min (pass `nearest_min` of the previous row) switched to a fresh 0."""
    fresh = issued_at is None or polled_at - issued_at <= FRESH_MAX_S
    return prev_min is not None and prev_min >= 1 and cur_min == 0 and fresh


def arrival_time(issued_at: float | None, polled_at: float) -> float:
    return issued_at if issued_at is not None and issued_at <= polled_at else polled_at


def is_skipped_arrival(prev_min: int | None, cur_min: int | None, issued_at: float | None, polled_at: float) -> bool:
    """A countdown of 1 switched to a fresh countdown of SKIP_TO_MIN or more (pass `nearest_min` of both
    rows): the next train, so the 1 arrived without the display showing 0."""
    fresh = issued_at is None or polled_at - issued_at <= FRESH_MAX_S
    return prev_min == 1 and cur_min is not None and cur_min >= SKIP_TO_MIN and fresh


def arrival_at(prev_min: int | None, cur_next: int | None, cur_following: int | None,
               issued_at: float | None, polled_at: float) -> float | None:
    """When the train a board was counting down to arrived, if this row shows that it has (a fresh 0,
    or a 1 skipping to the next train); None otherwise. prev_min: `nearest_min` of the previous row."""
    if is_arrival(prev_min, cur_next, issued_at, polled_at):
        return arrival_time(issued_at, polled_at)
    if is_skipped_arrival(prev_min, nearest_min(cur_next, cur_following), issued_at, polled_at):
        return arrival_time(issued_at, polled_at) - SKIP_LAG_S
    return None


def infer_arrivals(series: list[tuple], poll_times: list[float]) -> list[float]:
    """series: (polled_at, next_min, issued_at[, following_min]) for one board, sorted, change-only.
    Returns arrival times. A row's following_min counts as its countdown while its next_min is blank."""
    out = []
    for (t_a, n_a, _, *f_a), (t_b, n_b, issued_b, *f_b) in zip(series, series[1:]):
        prev = nearest_min(n_a, f_a[0] if f_a else None)
        at = arrival_at(prev, n_b, f_b[0] if f_b else None, issued_b, t_b)
        if at is not None and not _has_gap(poll_times, t_a, t_b):
            out.append(at)
    return out


def gaps_between(events: list[float], poll_times: list[float]) -> list[tuple[float, float]]:
    """(event time, seconds since the previous event) for consecutive events with no logging gap."""
    out = []
    for e0, e1 in zip(events, events[1:]):
        hw = e1 - e0
        if 0 < hw <= MAX_HEADWAY_S and not _has_gap(poll_times, e0, e1):
            out.append((e1, hw))
    return out


def arrival_records(conn, since: float, line: str | None = None) -> list[dict]:
    """Arrivals inferred offline from metro_boards (the change-only board history), with their gaps
    (headway_s None for the first of a chain). This is what metro_arrivals stores."""
    poll_times = [r[0] for r in conn.execute(
        "SELECT polled_at FROM polls WHERE source='metro' AND ok=1 AND polled_at>=? ORDER BY polled_at", (since,))]
    sql = ("SELECT line, station_code, station_name, platform, destination, polled_at, next_min, issued_at, "
           "following_min FROM metro_boards WHERE polled_at>=?")
    params: list = [since]
    if line:
        sql += " AND line=?"
        params.append(line)
    boards: dict[tuple, dict] = {}
    series: dict[tuple, list] = defaultdict(list)
    for r in conn.execute(sql + " ORDER BY polled_at", params):
        key = (r["line"], r["station_code"], r["platform"])
        boards.setdefault(key, {"line": r["line"], "station_code": r["station_code"], "station_name": r["station_name"],
                                "platform": r["platform"], "destination": r["destination"]})
        series[key].append((r["polled_at"], r["next_min"], r["issued_at"], r["following_min"]))
    records = []
    for key, s in series.items():
        arrivals = infer_arrivals(s, poll_times)
        gaps = dict(gaps_between(arrivals, poll_times))
        records += [{**boards[key], "arrived_at": a, "headway_s": gaps.get(a)} for a in arrivals]
    return records


def rebuild_arrivals(conn) -> int:
    """Recompute metro_arrivals from the full metro_boards history (after changing the rules)."""
    conn.execute("DELETE FROM metro_arrivals")
    rows = [(r["line"], r["station_code"], r["station_name"], r["platform"], r["destination"], r["arrived_at"], r["headway_s"])
            for r in arrival_records(conn, 0)]
    conn.executemany("INSERT INTO metro_arrivals VALUES (?,?,?,?,?,?,?)", rows)
    conn.commit()
    return len(rows)


def flag_merged(records: list[dict]) -> list[dict]:
    """Set records' "merged" flag: True when a neighbouring station's arrival, shifted by the travel time
    between the two, falls inside the gap (a train passed this platform unseen)."""
    from madridsim.gtfs.network import gtfs_line, normalize
    from madridsim.trains import _route_for_board, load_routes

    routes = load_routes()
    by_line: dict[str, list] = defaultdict(list)
    for r in routes.values():
        by_line[r.line].append(r)
    place: dict[tuple, tuple] = {}  # (line, station, destination) -> (route, index)
    times: dict[tuple, list[float]] = defaultdict(list)  # (route id, index) -> sorted arrival times
    for rec in records:
        platform = rec["platform"] if "platform" in rec.keys() else None  # decides the direction on loop lines 6 and 12
        key = (rec["line"], rec["station_name"], rec["destination"], platform)
        if key not in place:
            route, i = _route_for_board(by_line, gtfs_line(rec["line"]), normalize(rec["station_name"]), normalize(rec["destination"]),
                                        platform)
            place[key] = (route, i)
        route, i = place[key]
        if route is not None:
            times[(route.id, i)].append(rec["arrived_at"])
    for v in times.values():
        v.sort()
    for rec in records:
        rec["merged"] = False
        route, i = place[(rec["line"], rec["station_name"], rec["destination"],
                          rec["platform"] if "platform" in rec.keys() else None)]
        if route is None or rec["headway_s"] is None:
            continue
        lo, hi = rec["arrived_at"] - rec["headway_s"] + MERGE_MARGIN_S, rec["arrived_at"] - MERGE_MARGIN_S
        for j, shift in ((i - 1, route.cum_s[i] - route.cum_s[i - 1] if i > 0 else None),
                         (i + 1, -(route.cum_s[i + 1] - route.cum_s[i]) if i + 1 < len(route.cum_s) else None)):
            if shift is None:
                continue
            ts = times.get((route.id, j), [])
            k = bisect.bisect_left(ts, lo - shift)
            if k < len(ts) and ts[k] + shift < hi:
                rec["merged"] = True
                break
    return records


def stored_arrivals(conn, since: float, line: str | None = None, until: float | None = None) -> list[dict]:
    """Arrivals in [since, until) from metro_arrivals (written live by the logger, or by rebuild_arrivals),
    merged-flagged. Includes chain starts (headway_s None): they're evidence for the neighbours' merged checks."""
    sql = "SELECT * FROM metro_arrivals WHERE arrived_at>=? AND arrived_at<?"
    params: list = [since, 1e12 if until is None else until]
    if line:
        sql += " AND line=?"
        params.append(line)
    return flag_merged([dict(r) for r in conn.execute(sql, params)])


def line_silences(conn, since: float, until: float | None = None,
                  min_s: float = LINE_SILENCE_S) -> dict[str, list[tuple[float, float]]]:
    """Board line -> the stretches of over `min_s` in [since, until) with no metro_boards row on any of its boards,
    for lines with at least MIN_LINE_BOARDS boards."""
    until = 1e12 if until is None else until
    times: dict[str, list[float]] = defaultdict(list)
    for line, t in conn.execute("SELECT line, polled_at FROM metro_boards WHERE polled_at>=? AND polled_at<?"
                                " GROUP BY line, polled_at ORDER BY polled_at", (since, until)):
        times[line].append(t)
    boards = dict(conn.execute("SELECT line, COUNT(DISTINCT station_code || '/' || platform) FROM metro_latest GROUP BY line"))
    return {line: [(a, b) for a, b in zip(ts, ts[1:]) if b - a > min_s] for line, ts in times.items()
            if boards.get(line, 0) >= MIN_LINE_BOARDS}


def flag_dropouts(records: list[dict], silences: dict[str, list[tuple[float, float]]]) -> list[dict]:
    """Set records' "dropout" flag: True when the gap spans a silence of its line (see `line_silences`)."""
    starts = {line: [a for a, _ in v] for line, v in silences.items()}
    for rec in records:
        rec["dropout"] = False
        if rec["headway_s"] is None:
            continue
        lo, hi = rec["arrived_at"] - rec["headway_s"], rec["arrived_at"]
        v, s = silences.get(rec["line"], []), starts.get(rec["line"], [])
        k = bisect.bisect_left(s, lo) - 1  # a silence that began before the gap may reach into it
        rec["dropout"] = any(a < hi and b > lo for a, b in v[max(k, 0):bisect.bisect_right(s, hi)])
    return records


def clean_gaps(records: list[dict]) -> list[dict]:
    """Gaps fit for statistics: measured (not a chain start), not merged and not across a feed dropout (when
    flagged by `flag_dropouts`)."""
    return [r for r in records if r["headway_s"] is not None and not r.get("merged") and not r.get("dropout")]


def summarize(values: list[float]) -> dict:
    v = sorted(values)
    q = statistics.quantiles(v, n=10) if len(v) >= 2 else [v[0]] * 9
    mean = statistics.fmean(v)
    return {
        "n": len(v),
        "mean": mean,
        "median": statistics.median(v),
        "p10": q[0],
        "p90": q[8],
        "cv": (statistics.pstdev(v) / mean) if mean else 0.0,
    }


def line_summary(conn, hours: float = 24) -> list[dict]:
    by_line: dict[str, list[float]] = defaultdict(list)
    for r in clean_gaps(stored_arrivals(conn, time.time() - hours * 3600)):
        by_line[r["line"]].append(r["headway_s"])
    order = lambda l: (int(l) if l.isdigit() else 999)  # noqa: E731
    return [{"line": l, **summarize(v)} for l, v in sorted(by_line.items(), key=lambda kv: order(kv[0])) if v]
