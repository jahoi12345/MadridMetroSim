"""Cercanías lateness from the logged Renfe trip updates.

Renfe's feed covers the whole national network and gives, for each running trip, its next stop with a predicted
arrival and delay. Polled every 30 s, a trip's updates end at each stop with the delay it had there: the last
update made within MAX_LEAD_S of the predicted arrival is that stop's delay. That close in it matches when
the vehicle feed first reports the train at the stop (median error under 10 s, checked 2026-10-22); further
out the train is still gaining or losing time.
"""

import csv
from statistics import fmean

from madridsim import config

MAX_LEAD_S = 120  # only an update this close to the predicted arrival counts
ON_TIME_S = 60  # under a minute late is on time
MAX_DELAY_S = 3600  # a stuck train or a feed glitch shouldn't drag the mean


def madrid_trip_ids() -> frozenset[str]:
    """Trips of the Madrid Cercanías timetable: the rest of the feed belongs to other cities and long distance."""
    path = config.GTFS_DIR / "cercanias" / "trips.txt"
    if not path.exists():
        return frozenset()
    with open(path, encoding="utf-8-sig", newline="") as f:
        return frozenset(r["trip_id"] for r in csv.DictReader(f))


def stop_delays(conn, since: float, trip_ids=None, until: float | None = None) -> list[dict]:
    """The delay at each stop each Madrid Cercanías trip made in [since, until), one per stop visit, as Renfe
    reported it (early is negative): [{"trip_id", "stop_id", "day", "delay_s", "scheduled"}], the scheduled time
    being the predicted arrival less the delay."""
    ids = madrid_trip_ids() if trip_ids is None else trip_ids
    if not ids:
        return []
    # Trip ids of other cities fall outside this range, so SQLite skips them using the trip index.
    lo, hi = min(ids), max(ids)
    final: dict[tuple, tuple[float, int, int]] = {}  # (trip, stop, day) -> (feed_ts, delay, scheduled time)
    for feed_ts, trip_id, stop_id, arrival, delay in conn.execute(
            "SELECT feed_ts, trip_id, stop_id, arrival_time, arrival_delay FROM renfe_trip_updates "
            "WHERE feed_ts>=? AND feed_ts<? AND trip_id BETWEEN ? AND ? AND arrival_time IS NOT NULL "
            "AND arrival_delay IS NOT NULL AND ABS(arrival_time-feed_ts)<=?",
            (since, 1e12 if until is None else until, lo, hi, MAX_LEAD_S)):
        if trip_id not in ids:
            continue
        key = (trip_id, stop_id, arrival // 86400)  # trips are daily: the same trip and stop recur each day
        if key not in final or feed_ts >= final[key][0]:
            final[key] = (feed_ts, delay, arrival - delay)
    return [{"trip_id": t, "stop_id": s, "day": day, "delay_s": delay, "scheduled": scheduled}
            for (t, s, day), (_, delay, scheduled) in final.items()]


def stored_delays(conn, since: float, trip_ids=None, until: float | None = None) -> list[dict]:
    """`stop_delays` with the delay clipped to [0, MAX_DELAY_S] (early counts as on time), for lateness."""
    return [{**r, "delay_s": min(max(r["delay_s"], 0), MAX_DELAY_S)} for r in stop_delays(conn, since, trip_ids, until)]


def fit_lateness(delays: list[float]) -> tuple[float, float]:
    """(probability of being on time, mean lateness in seconds when late), as `Distributions.late` takes them."""
    late = [d for d in delays if d >= ON_TIME_S]
    return 1 - len(late) / len(delays), fmean(late) if late else 0.0
