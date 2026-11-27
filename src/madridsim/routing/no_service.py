"""When a plan finds no journey with a ride (after the last train, to a suburb with no night bus): what you could do.

- last: the latest departure, before the one asked for, that still gets there tonight. Searched backwards in
  STEP_BACK_S steps (up to MAX_BACK_S), then refined forward in REFINE_S steps.
- next: the first departure after the one asked for with a journey (the first trains around 06:00, or the first
  night bus), searched forward in STEP_FWD_S steps (up to MAX_FWD_S) and refined back.
- reach: how far you can get tonight: the stop reachable by riding from now (within 3 h) nearest the destination,
  when it is at least MIN_GAIN_M nearer than the start and beyond a walk (MIN_LEFT_M) from it; "no night bus
  beyond here, about N km left" (a taxi from there).

The searches are planner.Probe's: one RAPTOR run each, no simulation, so times are the planned (expected) ones.
"""

from __future__ import annotations

from datetime import datetime

from madridsim.i18n import tr

STEP_BACK_S, MAX_BACK_S = 20 * 60, 4 * 3600
STEP_FWD_S, MAX_FWD_S = 30 * 60, 9 * 3600
REFINE_S = 5 * 60
MIN_GAIN_M, MIN_LEFT_M = 1500, 1200


def _summary(it: dict) -> dict:
    """leave: when to set off; for a timetabled first ride, late enough to reach the platform as it leaves (the
    probe's start time may sit an hour before the first train)."""
    rides = [l for l in it["legs"] if l["type"] == "ride"]
    leave = it["legs"][0]["depart"]
    first = rides[0] if rides else None
    if first and first.get("ready") is not None:
        wait = first["depart"] - first["ready"]
        # timetabled: just catch it; a frequency line waiting for its first vehicle: keep the usual wait
        leave += max(0.0, wait if first.get("kind") == "timetable" else wait - (first.get("headway") or 0))
    return {"leave": leave, "arrive": it["legs"][-1]["arrive"], "summary": it["summary"],
            "lines": [{"mode": l["mode"], "line": l["line"], "color": l.get("color"), "text_color": l.get("text_color")}
                      for l in rides]}


def last_departure(probe, depart_ts: float) -> dict | None:
    t = depart_ts - STEP_BACK_S
    while t >= depart_ts - MAX_BACK_S:
        it = probe.first(t)
        if it:
            best = it
            u = t + REFINE_S
            while u < min(t + STEP_BACK_S, depart_ts):
                later = probe.first(u)
                if not later:
                    break
                best, u = later, u + REFINE_S
            return _summary(best)
        t -= STEP_BACK_S
    return None


def next_departure(probe, depart_ts: float) -> dict | None:
    t = depart_ts + STEP_FWD_S
    while t <= depart_ts + MAX_FWD_S:
        it = probe.first(t)
        if it:
            best = it
            u = t - REFINE_S
            while u > t - STEP_FWD_S and u > depart_ts:
                earlier = probe.first(u)
                if not earlier:
                    break
                best, u = earlier, u - REFINE_S
            return _summary(best)
        t += STEP_FWD_S
    return None


def furthest(probe, depart_ts: float) -> dict | None:
    f = probe.furthest(depart_ts)
    if not f or f["start_m"] - f["left_m"] < MIN_GAIN_M or f["left_m"] < MIN_LEFT_M:
        return None
    return f


def _clock(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%H:%M")


def fallback(probe, depart_ts: float) -> dict:
    """{last, next, reach, text}: what to say when the plan for depart_ts has no journey."""
    last = last_departure(probe, depart_ts)
    nxt = next_departure(probe, depart_ts)
    reach = furthest(probe, depart_ts)
    text = []
    if last:
        text.append(tr(f"The last departure that still gets you there tonight was {_clock(last['leave'])} ({last['summary']}, "
                       f"arriving {_clock(last['arrive'])})",
                       f"La última salida que aún te llevaba esta noche era a las {_clock(last['leave'])} ({last['summary']}, "
                       f"llegando a las {_clock(last['arrive'])})"))
    if nxt:
        text.append(tr(f"The next one leaves at {_clock(nxt['leave'])} ({nxt['summary']}), arriving {_clock(nxt['arrive'])}",
                       f"La siguiente sale a las {_clock(nxt['leave'])} ({nxt['summary']}) y llega a las {_clock(nxt['arrive'])}"))
    if reach:
        km = reach["left_m"] / 1000
        lines = " → ".join(r["line"] for r in reach["rides"])
        text.append(tr(f"Tonight you can get as far as {reach['name']} ({lines}, arriving {_clock(reach['arrive'])}); no night "
                       f"bus beyond there, about {km:.0f} km left in a straight line: a taxi from there",
                       f"Esta noche puedes llegar hasta {reach['name']} ({lines}, llegando a las {_clock(reach['arrive'])}); "
                       f"desde ahí no hay autobús nocturno, quedan unos {km:.0f} km en línea recta: un taxi desde ahí"))
    return {"last": last, "next": nxt, "reach": reach, "text": text}
