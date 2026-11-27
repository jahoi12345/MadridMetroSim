"""Audit the expiry rule against the raw archive: do displays holding "0" keep refreshing their issue time?

The database stores board rows only on change, so it can't show whether a display sitting at "0"
(e.g. a train waiting at a terminus) kept getting fresh issue times. The raw archive has every poll.
For each run of consecutive polls where a board shows 0 for at least MIN_EPISODE_S, this reports
whether the issue time refreshed, whether the expiry rule fired, and how the run ended. A run that
ended with the countdown jumping up (a departure) while the rule had marked it expired is a
departure the logger missed.
"""

import gzip
from collections import defaultdict
from datetime import datetime

from madridsim import config
from madridsim.analysis.headways import JUMP_MIN, MAX_HEADWAY_S, MAX_POLL_GAP_S, _has_gap, summarize
from madridsim.gtfs.network import normalize
from madridsim.logger.metro import EXPIRED_GRACE_S, is_expired, parse_boards

MIN_EPISODE_S = EXPIRED_GRACE_S
# A run of 0s longer than this ending in a jump is end-of-service freezing, not a waiting train.
FROZEN_AFTER_S = 15 * 60


def _load_polls(conn, start: float, end: float) -> list[tuple[float, list[dict]]]:
    rows = conn.execute(
        "SELECT polled_at, raw_path FROM polls WHERE source='metro' AND ok=1 AND raw_path IS NOT NULL"
        " AND polled_at BETWEEN ? AND ? ORDER BY polled_at", (start, end)).fetchall()
    polls = []
    for polled_at, raw_path in rows:
        path = config.DATA_DIR / raw_path
        if path.exists():
            polls.append((polled_at, parse_boards(gzip.decompress(path.read_bytes()))))
    return polls


def audit(conn, start: float, end: float) -> dict:
    polls = _load_polls(conn, start, end)
    series: dict[tuple, list] = defaultdict(list)  # key -> [(poll index, board)]
    termini: dict[str, set[str]] = defaultdict(set)  # line -> normalized end-station names
    for i, (_, boards) in enumerate(polls):
        for b in boards:
            series[(b["line"], b["station_code"], b["platform"])].append((i, b))
            termini[b["line"]].add(normalize(b["destination"]))

    episodes = []
    for key, obs in series.items():
        j = 0
        while j < len(obs):
            i0, b0 = obs[j]
            if b0["next_min"] != 0:
                j += 1
                continue
            k = j
            # Extend while the board is present in consecutive polls, still 0, with no logging gap.
            while (k + 1 < len(obs) and obs[k + 1][0] == obs[k][0] + 1 and obs[k + 1][1]["next_min"] == 0
                   and polls[obs[k + 1][0]][0] - polls[obs[k][0]][0] <= MAX_POLL_GAP_S):
                k += 1
            i1, b1 = obs[k]
            t0, t1 = polls[i0][0], polls[i1][0]
            if t1 - t0 >= MIN_EPISODE_S:
                nxt = obs[k + 1] if k + 1 < len(obs) else None
                if nxt is None or nxt[0] != i1 + 1:
                    ending = "disappeared"
                elif polls[nxt[0]][0] - t1 > MAX_POLL_GAP_S:
                    ending = "logging gap"
                elif nxt[1]["next_min"] is None:
                    ending = "blank"
                elif nxt[1]["next_min"] >= JUMP_MIN:
                    ending = "jump (departure)"
                else:
                    ending = "small change"
                issued = [b["issued_at"] for _, b in obs[j:k + 1] if b["issued_at"]]
                expired_at_end = is_expired(b1["issued_at"], 0, t1)
                episodes.append({
                    "line": b0["line"], "station": b0["station_name"], "destination": b0["destination"],
                    "terminus": normalize(b0["station_name"]) in termini[b0["line"]],
                    "start": t0, "duration_s": t1 - t0,
                    "issue_refreshed": bool(issued) and max(issued) - min(issued) >= 30,
                    "max_issue_age_s": max((polls[i][0] - b["issued_at"]) for i, b in obs[j:k + 1] if b["issued_at"]) if issued else None,
                    "expired_at_end": expired_at_end,
                    "ending": ending,
                    "missed_departure": ending == "jump (departure)" and expired_at_end and t1 - t0 < FROZEN_AFTER_S,
                })
            j = k + 1
    return {"polls": len(polls), "start": start, "end": end, "episodes": episodes,
            "arrival_headways": arrival_headways(polls, series)}


def arrival_headways(polls, series) -> dict[str, list[float]]:
    """Alternative to departure detection: time trains by ARRIVAL, i.e. the moment a fresh display
    switches from a countdown to 0, stamped with that 0's issue time. Unaffected by a display that
    freezes at 0 afterwards. Returns line -> headways (s) between consecutive arrivals per platform."""
    poll_times = [t for t, _ in polls]
    out: dict[str, list[float]] = defaultdict(list)
    for (line, *_), obs in series.items():
        last_arrival = None
        for (ia, a), (ib, b) in zip(obs, obs[1:]):
            tb = poll_times[ib]
            if ib != ia + 1 or tb - poll_times[ia] > MAX_POLL_GAP_S:
                last_arrival = None  # board missing or logging gap: chain broken
                continue
            if (a["next_min"] or 0) >= 1 and b["next_min"] == 0 and not is_expired(b["issued_at"], 0, tb):
                arrival = b["issued_at"] or tb
                if last_arrival and 0 < arrival - last_arrival <= MAX_HEADWAY_S and not _has_gap(poll_times, last_arrival, arrival):
                    out[line].append(arrival - last_arrival)
                last_arrival = arrival
    return out


def report(result: dict) -> str:
    eps = result["episodes"]
    fmt = lambda ts: datetime.fromtimestamp(ts).strftime("%H:%M")  # noqa: E731
    out = [f"Window {datetime.fromtimestamp(result['start']):%Y-%m-%d %H:%M} - {fmt(result['end'])}, "
           f"{result['polls']} polls, {len(eps)} runs of '0' lasting >= {MIN_EPISODE_S // 60} min"]
    if not eps:
        return "\n".join(out)
    for label, group in (("terminus", [e for e in eps if e["terminus"]]), ("other", [e for e in eps if not e["terminus"]])):
        if not group:
            continue
        endings = defaultdict(int)
        for e in group:
            endings[e["ending"]] += 1
        out.append(
            f"  {label:8s} runs={len(group):4d}  issue time refreshed={sum(e['issue_refreshed'] for e in group):4d}"
            f"  expired by rule={sum(e['expired_at_end'] for e in group):4d}"
            f"  missed departures={sum(e['missed_departure'] for e in group):4d}  endings={dict(endings)}")
    missed = [e for e in eps if e["missed_departure"]]
    if missed:
        out.append("  Departures with unknown time (frozen '0' that later jumped to a new countdown within 15 min;")
        out.append("  the departure-based logger drops these):")
        for e in sorted(missed, key=lambda e: -e["duration_s"])[:15]:
            out.append(f"    L{e['line']:>3} {e['station']} -> {e['destination']}  at {fmt(e['start'])}  "
                       f"0 for {e['duration_s'] / 60:.1f} min  issue age up to {e['max_issue_age_s'] / 60:.1f} min"
                       f"{'  [terminus]' if e['terminus'] else ''}")
    return "\n".join(out)


def compare_report(result: dict, departure_headways: dict[str, list[float]]) -> str:
    """Per line: headways from arrivals (raw archive) vs from logged departures, same window."""
    out = ["Headways by line, arrival-based vs departure-based (minutes):",
           f"  {'line':>4} {'arr n':>6} {'median':>6} {'p90':>5}   {'dep n':>6} {'median':>6} {'p90':>5}"]
    arr = result["arrival_headways"]
    for line in sorted(set(arr) | set(departure_headways), key=lambda l: (len(l), l)):
        a, d = arr.get(line, []), departure_headways.get(line, [])
        sa = summarize(a) if a else None
        sd = summarize(d) if d else None
        col = lambda s: f"{s['median'] / 60:6.1f} {s['p90'] / 60:5.1f}" if s else f"{'-':>6} {'-':>5}"  # noqa: E731
        out.append(f"  {line:>4} {len(a):6d} {col(sa)}   {len(d):6d} {col(sd)}")
    return "\n".join(out)
