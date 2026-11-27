"""Your commute report: how a saved trip (Home -> Work, a recent trip) came out day by day.

"Your Home -> Work trip took 31 min on average (we said 29); it was late against our 9-in-10 time on 2 of 14 days."

History comes from the prediction scorecard (analysis/scorecard.py): every plan the API serves is stored with its
`trip_key` (origin and destination rounded to ~100 m) and replayed on the logged vehicles about 3 hours after the
trip, every option (rank) of it. Saved places live only in the browser, so the browser sends its trips'
coordinates and this module answers from that trip_key's history: one plan per Madrid day (the tracked plan when
there is one, else the earliest the user asked for), its p10/p50/p90 against what happened, the days it was late
against its promise (9 in 10 by p90 without a deadline, the deadline with one), the worst days, and which option
would have been best in hindsight (the stored outcomes of ranks > 0).

The scorecard only knows plans someone asked for, so a saved trip can be tracked: the browser registers it with
its usual time and days of the week (`tracked_trips`, in the scorecard database, at most MAX_TRACKED), and the API's
background loop (`serve_due`, every minute) plans it at that time each day as if it had been requested
(live=false, stored with kind 'tracked', through scorecard.record and so its dedupe), so it is scored like any other
plan. Days outside the chosen weekdays, and Madrid public holidays unless asked, are skipped; a day missed by more
than GRACE_S (the server was down) is skipped, never planned late. Times are Madrid wall-clock times.
"""

import re
import sqlite3
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from datetime import time as dtime
from statistics import fmean, median
from zoneinfo import ZoneInfo

from madridsim import config
from madridsim.analysis import scorecard
from madridsim.i18n import plural, tr

TZ = ZoneInfo("Europe/Madrid")
MAX_TRACKED = 10
GRACE_S = 2 * 3600  # a tracked trip is planned up to this long after its time (a restart), else that day is skipped
ARRIVE_LEAD_S = 90 * 60  # an arrive-by trip is planned this long before its deadline (the API's first pass window)
SCORE_EVERY_S = 900  # the API scores every 15 min (server.SCORECARD_EVERY_S)
HINDSIGHT_MIN = 1.0  # another option counts as better in hindsight when it arrived at least this much earlier
MAX_TRIPS = 20  # trips per report request
WORST = 3
DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
DAY_NAMES_ES = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
_TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


class TrackLimit(ValueError):
    """MAX_TRACKED trips are tracked already (the API answers 409)."""


# ---------- tracked trips ----------

def _local(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, TZ)


def _norm_days(days) -> str:
    if isinstance(days, str):
        days = [int(c) for c in days if c.isdigit()]
    out = sorted({int(d) for d in days or []})
    if not out or any(d < 1 or d > 7 for d in out):
        raise ValueError("days must be ISO weekdays 1 (Monday) to 7 (Sunday), at least one")
    return "".join(map(str, out))


def _norm_time(at: str) -> str:
    m = _TIME_RE.match(str(at or "").strip())
    if not m:
        raise ValueError("time must be HH:MM")
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def _point(p: dict, which: str) -> tuple[float, float, str | None]:
    try:
        lat, lon = float(p["lat"]), float(p["lon"])
    except (KeyError, TypeError, ValueError):
        raise ValueError(f"{which} needs lat and lon") from None
    if not (39.5 < lat < 41.5 and -4.8 < lon < -2.8):
        raise ValueError(f"{which} is not in the Madrid region")
    name = p.get("name")
    return lat, lon, (str(name)[:120] if name else None)


def _row(r) -> dict:
    t = dict(r)
    t["days"] = [int(c) for c in t["days"]]
    t["skip_holidays"] = bool(t["skip_holidays"])
    return t


def _readonly(path):
    """The scorecard database read-only, or None (missing, or older than the tracked_trips table)."""
    return scorecard.connect(path, readonly=True)


def tracked(path=None, conn: sqlite3.Connection | None = None) -> list[dict]:
    own = conn is None
    conn = conn or _readonly(path)
    if conn is None:
        return []
    try:
        return [_row(r) for r in conn.execute("SELECT * FROM tracked_trips ORDER BY created_at")]
    except sqlite3.OperationalError:  # a database from before tracked trips, not yet opened for writing
        return []
    finally:
        if own:
            conn.close()


def track(origin: dict, dest: dict, at: str, days=(1, 2, 3, 4, 5), mode: str = "depart", label: str | None = None,
          skip_holidays: bool = True, path=None, now: float | None = None) -> dict:
    """Register (or update) a trip to plan every day at its usual time. Raises ValueError on bad input or when
    MAX_TRACKED other trips are already tracked."""
    now = time.time() if now is None else float(now)
    o_lat, o_lon, o_name = _point(origin, "from")
    d_lat, d_lon, d_name = _point(dest, "to")
    if mode not in ("depart", "arrive"):
        raise ValueError("mode must be depart or arrive")
    at, days = _norm_time(at), _norm_days(days)
    key = scorecard.trip_key(o_lat, o_lon, d_lat, d_lon)
    if key.split(">")[0] == key.split(">")[1]:
        raise ValueError(tr("start and destination are the same place", "el origen y el destino son el mismo sitio"))
    label = str(label)[:80] if label else None
    with scorecard._write_lock:
        conn = scorecard.connect(path)
        try:
            old = conn.execute("SELECT id FROM tracked_trips WHERE trip_key=?", (key,)).fetchone()
            with conn:
                if old:
                    conn.execute("UPDATE tracked_trips SET from_lat=?, from_lon=?, to_lat=?, to_lon=?, from_name=?, to_name=?,"
                                 " label=?, at_time=?, mode=?, days=?, skip_holidays=?, updated_at=? WHERE id=?",
                                 (o_lat, o_lon, d_lat, d_lon, o_name, d_name, label, at, mode, days, int(skip_holidays), now, old[0]))
                else:
                    if conn.execute("SELECT COUNT(*) FROM tracked_trips").fetchone()[0] >= MAX_TRACKED:
                        raise TrackLimit(tr(f"at most {MAX_TRACKED} trips can be tracked; stop tracking one first",
                                            f"se pueden seguir como máximo {MAX_TRACKED} viajes; deja de seguir alguno antes"))
                    conn.execute("INSERT INTO tracked_trips (trip_key, from_lat, from_lon, to_lat, to_lon, from_name, to_name,"
                                 " label, at_time, mode, days, skip_holidays, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                 (key, o_lat, o_lon, d_lat, d_lon, o_name, d_name, label, at, mode, days, int(skip_holidays), now, now))
            return _row(conn.execute("SELECT * FROM tracked_trips WHERE trip_key=?", (key,)).fetchone())
        finally:
            conn.close()


def untrack(trip_key: str, path=None) -> bool:
    """Stop planning a trip every day (its history stays). True when it was tracked."""
    with scorecard._write_lock:
        conn = scorecard.connect(path)
        try:
            with conn:
                return conn.execute("DELETE FROM tracked_trips WHERE trip_key=?", (trip_key,)).rowcount > 0
        finally:
            conn.close()


def runs_on(trip: dict, day: date) -> bool:
    """Does a tracked trip run on this Madrid date (its weekdays, and not a public holiday unless asked)?"""
    if day.isoweekday() not in trip["days"]:
        return False
    return not (trip["skip_holidays"] and day.isoformat() in config.HOLIDAYS)


def target_at(trip: dict, day: date) -> float:
    """The usual time on that date: the departure (mode depart) or the arrival deadline (mode arrive)."""
    h, m = map(int, trip["at_time"].split(":"))
    return datetime.combine(day, dtime(h, m), tzinfo=TZ).timestamp()


def serve_at(trip: dict, day: date) -> float:
    """When the server plans it that day: at the departure, or ARRIVE_LEAD_S before an arrival deadline."""
    return target_at(trip, day) - (ARRIVE_LEAD_S if trip["mode"] == "arrive" else 0)


def _counts_from(trip: dict) -> float:
    """A day whose time came before the trip was registered (or last changed) is not owed: it starts the next one."""
    return trip.get("updated_at") or trip["created_at"]


def due(trip: dict, now: float) -> date | None:
    """The Madrid date to plan now, if any: a running day whose time has come within GRACE_S, not yet planned,
    and not before the trip was registered."""
    today = _local(now).date()
    # yesterday: a time whose grace runs past midnight; tomorrow: an arrive-by deadline before 01:30, which is
    # planned (ARRIVE_LEAD_S before it) the evening before
    days = (today, today - timedelta(days=1)) + ((today + timedelta(days=1),) if trip["mode"] == "arrive" else ())
    for day in days:
        at = serve_at(trip, day)
        if (runs_on(trip, day) and at <= now < at + GRACE_S and trip.get("last_served_date") != day.isoformat()
                and at >= _counts_from(trip)):
            return day
    return None


def next_serve(trip: dict, now: float) -> float | None:
    """When it will next be planned (now, when due)."""
    if due(trip, now):
        return now
    today = _local(now).date()
    for k in range(0, 15):
        day = today + timedelta(days=k)
        at = serve_at(trip, day)
        if runs_on(trip, day) and at > now and trip.get("last_served_date") != day.isoformat() and at >= _counts_from(trip):
            return at
    return None


def serve_due(serve, path=None, now: float | None = None) -> list[dict]:
    """Plan every tracked trip that is due. `serve(trip, depart=, arrive_by=)` plans it as a request would and
    stores it (kind 'tracked'), returning a status ('served', 'deduped', 'no_itineraries'). Each trip is marked
    for the day before planning, so a failure or a restart never plans it twice. Returns what was done."""
    now = time.time() if now is None else float(now)
    with scorecard._write_lock:
        conn = scorecard.connect(path)
        try:
            trips = tracked(conn=conn)
        finally:
            conn.close()
    done = []
    for trip in trips:
        day = due(trip, now)
        if not day:
            continue
        with scorecard._write_lock:
            conn = scorecard.connect(path)
            try:
                with conn:
                    claimed = conn.execute("UPDATE tracked_trips SET last_served_date=?, last_served_at=?, last_status='serving'"
                                           " WHERE id=? AND (last_served_date IS NULL OR last_served_date<>?)",
                                           (day.isoformat(), now, trip["id"], day.isoformat())).rowcount
            finally:
                conn.close()
        if not claimed:
            continue
        at = target_at(trip, day)
        try:
            status = serve(trip, depart=None if trip["mode"] == "arrive" else at,
                           arrive_by=at if trip["mode"] == "arrive" else None) or "served"
        except Exception as exc:  # noqa: BLE001 - recorded on the trip; the next day tries again
            status = f"error: {type(exc).__name__}: {exc}"[:160]
        with scorecard._write_lock:
            conn = scorecard.connect(path)
            try:
                with conn:
                    conn.execute("UPDATE tracked_trips SET last_status=? WHERE id=?", (status, trip["id"]))
            finally:
                conn.close()
        done.append({"trip_key": trip["trip_key"], "date": day.isoformat(), "at": at, "status": status})
    return done


# ---------- the report ----------

def _said_late(p: dict, it: dict) -> tuple[str, float, bool, float]:
    """(promise, what we said, late?, minutes past the promise) of a scored first option."""
    if p["arrive_by"] and it["on_time"] is not None:
        return "deadline", it["on_time"], it["actual_arrive"] > p["arrive_by"], (it["actual_arrive"] - p["arrive_by"]) / 60
    return "p90", scorecard.PROMISE_NO_DEADLINE, it["actual_minutes"] > it["p90"], it["actual_minutes"] - it["p90"]


def _hindsight(p: dict, its: list[dict]) -> dict | None:
    """Which stored option arrived first when replayed (the shown-first one wins ties); None without two."""
    ok = [it for it in its if it["outcome"] == "ok" and not it["emt_ride_planned"] and it["actual_arrive"] is not None]
    first = next((it for it in ok if it["rank"] == 0), None)
    if not first or len(ok) < 2:
        return None
    best = min(ok, key=lambda it: (it["actual_arrive"], it["rank"]))
    saved = (first["actual_arrive"] - best["actual_arrive"]) / 60
    if best["rank"] != 0 and saved < HINDSIGHT_MIN:
        best, saved = first, 0.0
    return {"rank": best["rank"], "summary": best["summary"], "actual_minutes": best["actual_minutes"],
            "saved_min": round(saved, 1), "compared": len(ok)}


def _day_item(p: dict, its: list[dict], others: int) -> dict:
    first = next((it for it in its if it["rank"] == 0), None)
    d = _local(p["depart"])
    out = {"date": d.date().isoformat(), "weekday": d.isoweekday(), "plan_id": p["id"], "kind": p["kind"],
           "served_at": p["served_at"], "depart": p["depart"], "arrive_by": p["arrive_by"], "status": p["status"],
           "reason": p["reason"], "score_after": p["score_after"], "other_plans": others}
    if first:
        out.update(summary=first["summary"], mode_mix=first["mode_mix"], origin=first["origin"], dest=first["dest"],
                   predicted={"p10": first["p10"], "p50": first["p50"], "p90": first["p90"], "on_time": first["on_time"]},
                   actual_minutes=first["actual_minutes"], partly_observed=bool(first["emt_ride_planned"]))
        if p["status"] == "scored" and first["actual_minutes"] is not None:
            promise, said, late, past = _said_late(p, first)
            out.update(promise=promise, said=said, late=bool(late), past_promise_min=round(past, 1),
                       vs_p50_min=round(first["actual_minutes"] - first["p50"], 1), hindsight=_hindsight(p, its))
    return out


def _pick(plans: list[dict]) -> dict:
    """One plan per day: the tracked one, else a scored one, else the earliest."""
    return min(plans, key=lambda p: (p["kind"] != "tracked", p["status"] != "scored", p["depart"]))


def _clock(ts: float) -> str:
    return _local(ts).strftime("%H:%M")


def _when(ts: float, now: float) -> str:
    """'today at 08:15', 'tomorrow at 08:15', 'on Monday at 08:15'."""
    d, today = _local(ts).date(), _local(now).date()
    if d == today:
        day = tr("today", "hoy")
    elif d == today + timedelta(days=1):
        day = tr("tomorrow", "mañana")
    else:
        day = tr(f"on {DAY_NAMES[d.weekday()]}", f"el {DAY_NAMES_ES[d.weekday()]}")
    return tr(f"{day} at {_clock(ts)}", f"{day} a las {_clock(ts)}")


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _days(n: int) -> str:
    return plural(n, "{n} day", "{n} days", "{n} día", "{n} días")


def summarise(label: str, days: list[dict]) -> dict | None:
    """The numbers and the headline sentence over the scored days (bus rides the logs don't follow left out)."""
    scored = [d for d in days if d.get("late") is not None and not d.get("partly_observed")]
    if not scored:
        return None
    actual = [d["actual_minutes"] for d in scored]
    p50 = [d["predicted"]["p50"] for d in scored]
    late = [d for d in scored if d["late"]]
    promises = Counter(d["promise"] for d in scored)
    n = len(scored)
    worst = sorted(scored, key=lambda d: d["actual_minutes"] - d["predicted"]["p50"], reverse=True)[:WORST]
    worst = [{"date": d["date"], "plan_id": d["plan_id"], "actual_minutes": d["actual_minutes"], "p50": d["predicted"]["p50"],
              "p90": d["predicted"]["p90"], "vs_p50_min": d["vs_p50_min"], "late": d["late"], "summary": d.get("summary")}
             for d in worst if d["vs_p50_min"] > 0]
    # Best in hindsight: on how many days the first option was (within HINDSIGHT_MIN) the fastest, and which other did better
    compared = [d for d in scored if d.get("hindsight")]
    alt = defaultdict(list)
    for d in compared:
        if d["hindsight"]["rank"] != 0:
            alt[d["hindsight"]["summary"]].append(d["hindsight"]["saved_min"])
    alternatives = sorted(({"summary": s, "days": len(v), "avg_saved_min": round(fmean(v), 1)} for s, v in alt.items()),
                          key=lambda a: (-a["days"], -a["avg_saved_min"]))
    hindsight = None
    if compared:
        ours = len(compared) - sum(a["days"] for a in alternatives)
        hindsight = {"days_compared": len(compared), "first_was_best": ours, "alternatives": alternatives}
        if not alternatives:
            n_c = len(compared)
            on = "the one day" if n_c == 1 else "both days" if n_c == 2 else f"all {n_c} days"
            on_es = "el único día" if n_c == 1 else "los dos días" if n_c == 2 else f"los {n_c} días"
            hindsight["sentence"] = tr(f"What we showed first was also the fastest option on {on} we could compare.",
                                       f"Lo que te mostramos primero fue también la opción más rápida en {on_es} que "
                                       "pudimos comparar.")
        else:
            a = alternatives[0]
            hindsight["sentence"] = tr(
                f"What we showed first was the fastest on {ours} of {_plural(len(compared), 'day')}; "
                f"{a['summary']} would have been {a['avg_saved_min']:.0f} min quicker on {_plural(a['days'], 'day')}.",
                f"Lo que te mostramos primero fue lo más rápido en {ours} de {_days(len(compared))}; "
                f"{a['summary']} te habría ahorrado {a['avg_saved_min']:.0f} min en {_days(a['days'])}.")
    mean_actual, mean_p50 = fmean(actual), fmean(p50)
    if set(promises) == {"p90"}:
        against = tr("our 9-in-10 time", "nuestro tiempo de 9 de cada 10")
    elif set(promises) == {"deadline"}:
        deadlines = {_clock(d["arrive_by"]) for d in scored}
        if len(deadlines) == 1:
            at = deadlines.pop()
            against = tr(f"your {at} arrival", f"tu llegada a las {at}")
        else:
            against = tr("your arrival time", "tu hora de llegada")
    else:
        against = tr("what we promised", "lo que prometimos")
    tail = (tr(f"it was late against {against} on {len(late)} of {_plural(n, 'day')}.",
               f"llegó tarde respecto a {against} {len(late)} de {_days(n)}.") if late
            else tr(f"it was never late against {against} ({_plural(n, 'day')}).",
                    f"nunca llegó tarde respecto a {against} ({_days(n)})."))
    headline = tr(f"Your {label} trip took {mean_actual:.0f} min on average (we said {mean_p50:.0f}); {tail}",
                  f"Tu viaje {label} tardó {mean_actual:.0f} min de media (dijimos {mean_p50:.0f}); {tail}")
    return {"days": n, "mean_actual_min": round(mean_actual, 1), "median_actual_min": round(median(actual), 1),
            "mean_p50_min": round(mean_p50, 1), "mean_p90_min": round(fmean(d["predicted"]["p90"] for d in scored), 1),
            "late_days": len(late), "late_dates": [d["date"] for d in late], "promise": dict(promises),
            "said": round(fmean(d["said"] for d in scored), 3), "happened": round(1 - len(late) / n, 3),
            "worst": worst, "hindsight": hindsight, "headline": headline}


def _empty_message(trip: dict | None, nxt: float | None, pending: list[dict], days: list[dict], now: float) -> str | None:
    if pending:
        first = min(p["score_after"] for p in pending)
        ready = first + SCORE_EVERY_S
        h = scorecard.SCORE_DELAY_S // 3600
        return tr(f"Planned {_when(pending[0]['depart'], now)}; we check it against what ran about "
                  f"{h} hours after the trip, so the first result comes {_when(ready, now)}.",
                  f"Planificado {_when(pending[0]['depart'], now)}; lo comparamos con lo que circuló unas {h} horas "
                  f"después del viaje, así que el primer resultado llega {_when(ready, now)}.")
    if trip and nxt:
        h = scorecard.SCORE_DELAY_S // 3600
        return tr(f"We'll start scoring this trip {_when(nxt, now)}: we plan it then and check it against what ran about "
                  f"{h} hours after the trip.",
                  f"Empezaremos a puntuar este viaje {_when(nxt, now)}: lo planificamos entonces y lo comparamos con lo "
                  f"que circuló unas {h} horas después del viaje.")
    if trip:
        return tr("This trip is tracked but no running day is coming up in the next two weeks.",
                  "Este viaje está en seguimiento, pero no le toca ningún día en las próximas dos semanas.")
    if days:
        return tr("None of the plans for this trip could be checked against the logs.",
                  "Ninguno de los planes de este viaje se pudo comparar con los registros.")
    return tr("No plans for this trip in this window. Track it daily and we'll plan it at your usual time and check each day.",
              "No hay planes de este viaje en este periodo. Síguelo a diario y lo planificaremos a tu hora habitual y lo "
              "comprobaremos cada día.")


def _trip_report(conn, t: dict, since: float, now: float, track_row: dict | None) -> dict:
    key = scorecard.trip_key(t["from"]["lat"], t["from"]["lon"], t["to"]["lat"], t["to"]["lon"])
    plans = [dict(r) for r in conn.execute("SELECT * FROM served_plans WHERE trip_key=? AND depart>=? AND served_at<=? "
                                           "ORDER BY depart", (key, since, now))] if conn else []
    its = defaultdict(list)
    ids = [p["id"] for p in plans]
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        for r in conn.execute(f"SELECT {scorecard.ITINERARY_COLUMNS} FROM served_itineraries i WHERE i.rank < {scorecard.PIN_RANK} AND i.plan_id IN "
                              f"({','.join('?' * len(chunk))}) ORDER BY i.rank", chunk):
            its[r["plan_id"]].append(dict(r))
    by_day = defaultdict(list)
    for p in plans:
        by_day[_local(p["depart"]).date()].append(p)
    days = []
    for day in sorted(by_day):
        p = _pick(by_day[day])
        days.append(_day_item(p, its[p["id"]], len(by_day[day]) - 1))
    label = t.get("label") or \
        f"{t['from'].get('name') or tr('start', 'origen')} → {t['to'].get('name') or tr('destination', 'destino')}"
    summary = summarise(label, days)
    pending = [d for d in days if d["status"] == "pending"]
    nxt = next_serve(track_row, now) if track_row else None
    counts = Counter(d["status"] for d in days)
    return {
        "key": key, "label": label, "from": t["from"], "to": t["to"],
        "tracked": {k: track_row[k] for k in ("at_time", "mode", "days", "skip_holidays", "created_at", "last_served_date",
                                              "last_served_at", "last_status")} if track_row else None,
        "next_serve_at": nxt,
        "state": "ready" if summary else "waiting" if pending else "empty",
        "headline": summary["headline"] if summary else None,
        "message": None if summary else _empty_message(track_row, nxt, pending, days, now),
        "note": (_empty_message(track_row, nxt, pending, days, now) if summary and pending
                 else tr(f"Next planned {_when(nxt, now)}.", f"Próximo plan {_when(nxt, now)}.") if summary and nxt else None),
        "summary": summary,
        "history": days,
        "counts": {"plans": len(plans), "days": len(days), "scored": counts["scored"], "pending": counts["pending"],
                   "unscorable": counts["unscorable"],
                   "partly_observed": sum(1 for d in days if d.get("partly_observed") and d["status"] == "scored")},
    }


def _trip_from_tracked(r: dict) -> dict:
    """A tracked trip the browser didn't send (its saved places changed since): named by its places, since its
    label ("Home → Work") may now mean another trip."""
    label = f"{r['from_name']} → {r['to_name']}" if r["from_name"] and r["to_name"] else r["label"]
    return {"from": {"lat": r["from_lat"], "lon": r["from_lon"], "name": r["from_name"]},
            "to": {"lat": r["to_lat"], "lon": r["to_lon"], "name": r["to_name"]}, "label": label}


def report(trips: list[dict], days: float = 30, path=None, now: float | None = None,
           include_tracked: bool = True) -> dict:
    """The commute report for the browser's trips ({from: {lat, lon, name}, to: {...}, label}), plus every tracked trip
    the browser didn't send (include_tracked), over the Madrid days since `days` days ago."""
    now = time.time() if now is None else float(now)
    days = max(1, min(float(days), scorecard.KEEP_DAYS))
    since_day = _local(now).date() - timedelta(days=int(days) - 1)
    since = datetime.combine(since_day, dtime(0), tzinfo=TZ).timestamp()
    conn = _readonly(path)
    try:
        rows = {r["trip_key"]: r for r in tracked(conn=conn)} if conn else {}
        wanted, seen = [], set()
        for t in trips[:MAX_TRIPS]:
            if not isinstance(t, dict):
                raise ValueError("each trip must be an object: {from: {lat, lon}, to: {lat, lon}}")
            o = _point(t.get("from") or {}, "from")
            d = _point(t.get("to") or {}, "to")
            key = scorecard.trip_key(o[0], o[1], d[0], d[1])
            if key in seen:
                continue
            seen.add(key)
            wanted.append({"from": {"lat": o[0], "lon": o[1], "name": o[2]}, "to": {"lat": d[0], "lon": d[1], "name": d[2]},
                           "label": (str(t["label"])[:80] if t.get("label") else None), "_key": key, "_sent": True})
        if include_tracked:
            for key, r in rows.items():
                if key not in seen:
                    wanted.append({**_trip_from_tracked(r), "_key": key, "_sent": False})
        out = []
        for t in wanted:
            rep = _trip_report(conn, t, since, now, rows.get(t["_key"]))
            rep["sent"] = t["_sent"]
            out.append(rep)
    finally:
        if conn:
            conn.close()
    return {"now": now, "days": days, "since": since, "since_date": since_day.isoformat(),
            "today": _local(now).date().isoformat(), "max_tracked": MAX_TRACKED, "n_tracked": len(rows),
            "score_delay_h": scorecard.SCORE_DELAY_S / 3600, "trips": out,
            "notes": [tr("One plan per day: the one planned at your usual time when the trip is tracked, else the first "
                         "you asked for. Each is replayed on the trains and buses the logger recorded, with walks and "
                         "changes at their planned time.",
                         "Un plan por día: el planificado a tu hora habitual si el viaje está en seguimiento; si no, el "
                         "primero que pediste. Cada uno se repite sobre los trenes y autobuses que grabó el registrador, "
                         "con los trayectos a pie y los transbordos a su hora prevista."),
                      tr("Late means later than our 9-in-10 time (p90), or after your arrival time for an arrive-by trip.",
                         "Tarde significa después de nuestro tiempo de 9 de cada 10 (p90), o después de tu hora de "
                         "llegada en un viaje con hora de llegada.")]}


def parse_trips(spec: str) -> list[dict]:
    """'lat,lon>lat,lon;lat,lon>lat,lon' (the GET form) as report trips."""
    out = []
    for part in (spec or "").split(";"):
        if not part.strip():
            continue
        try:
            a, b = part.split(">")
            (o_lat, o_lon), (d_lat, d_lon) = (map(float, x.split(",")) for x in (a, b))
        except ValueError:
            raise ValueError(f"bad trip {part!r}: want lat,lon>lat,lon") from None
        out.append({"from": {"lat": o_lat, "lon": o_lon}, "to": {"lat": d_lat, "lon": d_lon}})
    return out
