"""Door-to-door planning: walk to nearby stops (Metro through its exits), RAPTOR, walk to the destination.

Returns itineraries as legs (walk / ride / transfer) with planned times and map geometry, each
evaluated by the Monte Carlo model for its spread of arrival times.
"""

import math
from collections import defaultdict
from dataclasses import replace
from datetime import date, datetime, time, timedelta

from madridsim.i18n import dec, tr
from madridsim.routing import alerts as service_alerts
from madridsim.routing import backup, carriage_advice, crowding, disruptions, event_crowds, fares, night, weather_walks
from madridsim.routing import measured, transfers, walk
from madridsim.routing import prefs as preferences
from madridsim.routing.live import LiveData, fresh_feeds, later_waits, live_waits
from madridsim.routing.model import FreqRoute, TransferWalk, _metres, get_model, metro_topology, transfer_walk
from madridsim.routing.montecarlo import Distributions, simulate
from madridsim.routing.raptor import Label, raptor, reconstruct

MAX_ACCESS_M = 1200
DIRECT_WALK_MAX_M = 3000
USER_TRANSFER_MAX_M = 3000  # a walk between two rides in a route you specify (the planner's own: MAX_TRANSFER_WALK_M)
# Every journey that's faster at all is kept as a candidate: the Monte Carlo ranking decides, so near-ties
# (e.g. a change that saves 40 s of planned time but may be more reliable) must reach it.
MIN_IMPROVEMENT_S = 0
MAX_SEARCHES = 8  # RAPTOR runs per plan: the first, then alternatives with one leg blocked at a time
MAX_CANDIDATES = 10
MAX_ITINERARIES = 5
LIVE_WINDOW_S = 5 * 60  # "leave now": a plan departing within this of the live data's time uses it for the first boarding
LIVE_NOTE = ("The first boarding uses live arrival times (Metro platform displays, EMT estimates) where available, "
             "with about a minute of uncertainty; a later ride reached within about 10 minutes (30 at a logged bus "
             "stop) is timed with the trains the displays show coming or the bus estimates, less certain the further "
             "ahead; other rides use the expected wait")
# A timetabled train scheduled this long before you reach the platform may still be there, running late: the
# simulation gets it too. Logged Cercanías delays at boarding: 90% under 16 min; at the fitted lateness (late 9 in
# 10 times, 6-7 min on average when late) one is over 30 min late under 1% of the time.
LATE_LOOKBACK_S = 30 * 60
LATER_LIVE_MIN_SHARE = 0.5  # a later ride says live: true when at least this share of the simulated runs boarded a vehicle live data shows


def wants_live(depart_ts: float, now: float, arrive_by: float | None = None, use_live: bool | None = None) -> bool:
    """Should a plan use live arrivals? When asked (use_live), else only for "leave now": no deadline and a
    departure within LIVE_WINDOW_S of `now`. Plans for later and arrive-by plans keep expected waits."""
    if use_live is not None:
        return use_live
    return arrive_by is None and abs(depart_ts - now) <= LIVE_WINDOW_S


def service_day_start(day: date) -> datetime:
    """The time origin of a service day's GTFS times: "noon minus 12h" in local time (GTFS reference). It is local
    midnight except on the two clock-change days: on the autumn one (25-hour day) it is 01:00 summer time, an
    hour after midnight, on the spring one (23-hour day) 23:00 of the day before, so that 08:00 in the timetable
    is 08:00 on the clock either way. Returned timezone-aware, at the noon's UTC offset: its date() is the service
    day and its timestamp() the origin, so `start.timestamp() + seconds` is the instant of a GTFS time."""
    noon = datetime.combine(day, time(12)).astimezone()  # local noon, with the offset in force then
    return noon - timedelta(hours=12)


def service_time(ts: float) -> tuple[datetime, float]:
    """(start of the service day, seconds since it): the GTFS clock, see `service_day_start`. Before 04:00 on the
    clock belongs to the previous service day, as hours 24-27 of it. From 04:00 on, the seconds equal the wall
    clock's, on clock-change days too; in the night of a change they count the time elapsed, as GTFS does (on the
    autumn night the second 02:30 is 27:30 of the day before)."""
    dt = datetime.fromtimestamp(ts)
    day = dt.date() - timedelta(days=1) if dt.hour < 4 else dt.date()
    start = service_day_start(day)
    return start, ts - start.timestamp()


def _via(stop, i):
    """The name of the exit a walk uses at access point i of a stop, or None at a stop's own location."""
    label = stop.access[i][2]
    return label if stop.station_key and label != transfers.STOP_LABEL else None


def _walk_options(model, lat, lon, reverse=False, stop_ids=None, max_m=MAX_ACCESS_M):
    """Walks between a point and nearby stops (or `stop_ids`), through each of their access points:
    stop -> [(seconds, metres, path, via, on_network, access index, walk seconds)], fastest first.
    seconds includes street-to-platform; walk seconds is the street part alone."""
    deg = max_m / 85_000
    targets = []
    for s in (model.stops[i] for i in stop_ids) if stop_ids else model.stops.values():
        if not stop_ids and (abs(s.lat - lat) > deg * 1.5 or abs(s.lon - lon) > deg * 1.5):
            continue
        for i, (a, b, label) in enumerate(s.access):
            targets.append((f"{s.id}#{i}", a, b))
    out: dict[str, list] = defaultdict(list)
    for key, (metres, path, on) in walk.walks_from(lat, lon, targets, max_m, reverse=reverse).items():
        sid, i = key.rsplit("#", 1)
        stop, i = model.stops[sid], int(i)
        walk_s = metres / transfers.WALK_SPEED_MS * preferences.walk_factor(model)  # the request's walking speed
        sec = walk_s + preferences.entry_seconds(model, stop, stop.access[i])
        out[sid].append((sec, metres, path, _via(stop, i), on, i, walk_s))
    for opts in out.values():
        opts.sort(key=lambda o: o[0])
    return out


# Exits have opening hours (every exit opens at 06:00; some, e.g. those through a Renfe station, close at
# 00:30 while the Metro runs to 01:30). A walk only uses an exit open when you pass through it.

def _way_in(model, sid, opts, t):
    """Leaving the start at t: the fastest way into stop sid through an access point open when you reach it,
    as (seconds, metres, path, via, on_network), or None."""
    stop = model.stops[sid]
    return next((o[:5] for o in opts if stop.open_at(o[5], t + o[6])), None)


def _way_out(model, sid, opts, t):
    """Off a vehicle at stop sid at t: the fastest way out through an access point open when you get from
    the platform to it, as (seconds, metres, path, via, on_network), or None."""
    stop = model.stops[sid]
    return next((o[:5] for o in opts if stop.open_at(o[5], t + o[0] - o[6], leaving=True)), None)


def _access(model, options, t0):
    """stop -> way in for a start at t0 (stops with every access point closed are left out)."""
    out = {sid: _way_in(model, sid, opts, t0) for sid, opts in options.items()}
    return {sid: w for sid, w in out.items() if w}


def _egress(model, options):
    """stop -> seconds to the destination for RAPTOR: a number when it doesn't depend on the time, else a
    function of the arrival time returning seconds or None (every way out closed)."""
    out = {}
    for sid, opts in options.items():
        stop = model.stops[sid]
        if all(i >= len(stop.hours) or stop.hours[i] is None for *_, i, _ in opts):
            out[sid] = opts[0][0]
        else:
            out[sid] = lambda t, sid=sid, opts=opts: (w := _way_out(model, sid, opts, t)) and w[0]
    return out


def plan(o_lat, o_lon, d_lat, d_lon, depart_ts: float, arrive_by: float | None = None, runs: int = 1000,
         dists: Distributions | None = None, live: LiveData | None = None, use_live: bool | None = None,
         alerts: "service_alerts.AlertBook | None" = None, prefs: "preferences.Prefs | None" = None,
         conditions=None) -> dict:
    """conditions: routing/conditions.Conditions (events, weather, live disruptions) for the notes and ranking.
    alerts: active service alerts (routing/alerts.py), shown on the rides they touch, ranked against and
    simulated wider.
    prefs: travel preferences (routing/prefs.py): walking speed, fewer changes, less walking, modes to avoid,
    step-free. The search runs on a view of the model with them, the simulation on a copy of `dists`, and the
    ranking adds each option's pref_penalty_min. None (or the defaults) plans exactly as without.
    live: current Metro boards and EMT estimates. When `wants_live` (asked for with use_live, else a plan
    leaving about now) the first boarding takes its wait from them, and the simulation times later boardings
    with the vehicles they show coming (`later_waits`); the legs concerned carry live: true (see _finish)."""
    midnight, t0 = service_time(depart_ts)
    # Rain, snow or heat (routing/weather_walks.py): walks a little slower (through the preferences' walking
    # speed), and options with less walking outside rank higher. `asked` keeps the request's own preferences.
    wx = weather_walks.at(conditions.weather if conditions else None, (o_lat + d_lat) / 2, (o_lon + d_lon) / 2)
    asked, prefs = prefs, weather_walks.adjust_prefs(prefs, wx)
    # night.clip: the Metro's last departures at 01:30 (and Line 6's early closing), not the GTFS's 02:00
    model = preferences.view(night.clip(measured.adjust(get_model(midnight.date()))), prefs)
    dists = dists or Distributions.default()
    if prefs:
        dists = prefs.dists(dists)  # a per-request copy at the chosen walking speed (the shared one is untouched)
    access = _access(model, _walk_options(model, o_lat, o_lon), t0)
    egress_opts = _walk_options(model, d_lat, d_lon, reverse=True)
    sources = {s: t0 + v[0] for s, v in access.items()}
    egress_s = _egress(model, egress_opts)
    use = bool(live) and wants_live(depart_ts, live.now, arrive_by, use_live)
    waits = live_waits(model, live, midnight.timestamp()) if use else None
    later = later_waits(model, live, midnight.timestamp()) if use else None
    feeds = fresh_feeds(live) if use else None  # for the first ride's live_reason

    itineraries = _search(model, midnight, t0, access, egress_opts, sources, egress_s, prefs, waits, later, feeds,
                          near_too=bool(wx))
    contexts = {}  # id(itinerary) -> (model, midnight) of a search on another service day
    if night.NIGHT_GAP_S[0] <= t0 < night.NIGHT_GAP_S[1]:
        # 04:00-06:00 belongs to the new service day, but the night buses (and any train still running) are in the
        # previous day's timetable as hours 28-29: search that day too.
        p_mid = service_day_start(midnight.date() - timedelta(days=1))
        p_model = preferences.view(night.clip(measured.adjust(get_model(p_mid.date()))), prefs)
        p_t0 = depart_ts - p_mid.timestamp()
        p_access = _access(p_model, _walk_options(p_model, o_lat, o_lon), p_t0)
        p_egress = _walk_options(p_model, d_lat, d_lon, reverse=True)
        found = _search(p_model, p_mid, p_t0, p_access, p_egress, {s: p_t0 + v[0] for s, v in p_access.items()},
                        _egress(p_model, p_egress), prefs, near_too=bool(wx))
        contexts.update({id(it): (p_model, p_mid) for it in found})
        itineraries += found

    direct = walk.walks_from(o_lat, o_lon, [("dest", d_lat, d_lon)], DIRECT_WALK_MAX_M).get("dest")
    if direct:
        metres, path, _ = direct
        sec = metres / transfers.WALK_SPEED_MS * preferences.walk_factor(model)
        itineraries.append({"legs": [_walk_leg("Start", "Destination", metres, sec, path, midnight, t0)],
                            "summary": "Walk"})
    if prefs and prefs.bicimad and not prefs.step_free:
        # BiciMAD bike legs (routing/bicimad.py): bike only, bike to the train, train then bike. Live bike and dock
        # counts for a leave-now plan. Simulated and ranked below like every other option.
        from madridsim.routing import bicimad
        itineraries += bicimad.options(model, o_lat, o_lon, d_lat, d_lon, midnight, t0, depart_ts, access=access,
                                       egress_opts=egress_opts, waits=waits, later=later, feeds=feeds,
                                       arrive_by=arrive_by, use_live=use_live)

    for it in itineraries:
        service_alerts.annotate(it, alerts)
        _finish(it, depart_ts, dists, runs, arrive_by)
        fares.annotate(it, model)  # it["fare"]: single tickets and the Abono zone covering it
        night.annotate(it, *contexts.get(id(it), (model, midnight)))  # last trains of a late plan; a penalty when one is at risk
        if conditions:
            event_crowds.annotate(it, conditions.events, contexts.get(id(it), (model,))[0])  # crowds at event stations
            weather_walks.annotate(it, wx)  # rain / heat: minutes walked outside rank as more
            disruptions.annotate(it, conditions.disruptions, model)  # a line the live displays show stalled
        crowding.annotate(it)  # a rough busy / quiet per ride (shown only, not ranked)
        if prefs:
            if prefs.step_free:
                preferences.annotate(it, model)  # how each walk and change is step-free, and on what evidence
            preferences.penalize(it, prefs)  # pref_penalty_min: fewer changes, less walking, unverified step-free
    itineraries = night.drop_closed(itineraries, midnight)  # a loop line's ride after it has closed
    # One option per sequence of lines (variants that only differ in which stop you walk to): the most reliable.
    by_lines: dict[str, dict] = {}
    for it in itineraries:
        cur = by_lines.get(it["summary"])
        if cur is None or service_alerts.variant_key(it) < service_alerts.variant_key(cur):
            by_lines[it["summary"]] = it
    itineraries = list(by_lines.values())
    # Drop options far slower than the fastest (e.g. a night bus hours later).
    if itineraries:
        fastest = min(it["planned"]["minutes"] for it in itineraries)
        itineraries = [it for it in itineraries if it["planned"]["minutes"] <= 2 * fastest + 30]
    # Most reliable first: by chance of arriving on time (if a deadline was given), then worst-case time.
    # An option riding a line under a service alert is ranked as if slower (service_alerts.rank_key).
    itineraries.sort(key=service_alerts.rank_key)
    itineraries = service_alerts.truncate(itineraries, MAX_ITINERARIES)
    # What to do if you miss a ride of the top options (backup.alternative), searched from where you'd be.
    backup.alternatives(itineraries[:backup.TOP], model, midnight, d_lat, d_lon, dists, alerts)
    notes = [LIVE_NOTE] if any(l.get("live") for it in itineraries for l in it["legs"]) else []
    if asked and not math.isclose(asked.walk_speed, preferences.DEFAULT_SPEED):
        notes.append(tr(f"Walks and in-station times at your walking speed, {asked.walk_speed:.2f} m/s (the model's "
                        f"is {preferences.DEFAULT_SPEED:.2f})",
                        f"Trayectos a pie y tiempos dentro de las estaciones a tu velocidad, {dec(f'{asked.walk_speed:.2f}')} m/s "
                        f"(la del modelo es {dec(f'{preferences.DEFAULT_SPEED:.2f}')})"))
    service_alerts.explain(itineraries)
    notes += service_alerts.notes(itineraries)
    if any(it.get("bike") for it in itineraries):
        from madridsim.routing import bicimad
        notes += bicimad.notes(itineraries)
    if any(it.get("fare", {}).get("tickets") for it in itineraries):
        notes.insert(0, fares.note())  # before the live note (which is last when there is one)
    if any(l.get("crowd") for it in itineraries for l in it["legs"]):
        notes.insert(0, crowding.note())
    return {
        "service_date": model.service_date, "day_type": model.day_type, "depart": depart_ts, "arrive_by": arrive_by,
        "itineraries": itineraries, "assumptions": model.assumptions + dists.notes + notes,
        "access_stops": len(access), "egress_stops": len(egress_opts),
        "service_notes": night.service_notes(model, midnight, t0, itineraries)
        + (event_crowds.service_notes(itineraries, conditions.events) if conditions else []) + weather_walks.service_note(wx)
        + (disruptions.service_notes(itineraries, conditions.disruptions) if conditions else []),
        **({"prefs": asked.public()} if asked and not asked.is_default() else {}),
    }


def _search(model, midnight, t0, access, egress_opts, sources, egress_s, prefs, waits=None, later=None, feeds=None,
            near_too: bool = False) -> list:
    """The candidate journeys on one service day's model, as itineraries (before simulation). near_too: also
    search from and to nearby stops only, as for less walking (in rain or heat)."""
    itineraries = []
    if sources and egress_s:
        found = _candidates(model, sources, egress_s, waits)
        if (prefs and prefs.less_walking) or near_too:
            # Less walking: a second search from and to stops within a short walk only (a bus to the Metro
            # instead of a long walk to it); the ranking then weighs the walking.
            near = preferences.LESS_WALK_ACCESS_M
            src = {s: t for s, t in sources.items() if access[s][1] <= near}
            egr = {s: e for s, e in egress_s.items() if egress_opts[s][0][1] <= near}
            seen = {_rides_key(c) for c, _ in found}
            if src and egr:
                found += [(c, s) for c, s in _candidates(model, src, egr, waits) if _rides_key(c) not in seen]
        for chain, stop in found:
            way_out = _way_out(model, stop, egress_opts[stop], chain[-1][1].time)
            itineraries.append(_itinerary(model, chain, access, way_out, midnight, t0, waits, later, feeds))
    return itineraries


def _rides_key(chain) -> tuple:
    return tuple((lab.route, lab.board_pos, lab.alight_pos) for _, lab in chain if lab.kind == "ride")


def _candidates(model, sources, egress_s, live=None):
    """Candidate journeys for the Monte Carlo ranking.

    RAPTOR returns only the fastest journey for each number of vehicles, so a slightly slower but more
    reliable option (Metro 3 -> Metro 1 losing to Metro 3 -> a tight Cercanías connection) never appears.
    Alternatives are generated by blocking one leg of each journey found at a time (its boarding, and
    any route offering the same ride), breadth first, so options differ in one leg rather than wholesale.
    """
    found, seen, queue, tried = [], set(), [frozenset()], set()
    while queue and len(tried) < MAX_SEARCHES and len(found) < MAX_CANDIDATES:
        block = queue.pop(0)
        if block in tried:
            continue
        tried.add(block)
        labels, by_round, ends = raptor(model, sources, egress_s, no_boarding=block, live=live)
        best = math.inf
        for k, (arr, end) in enumerate(zip(by_round, ends), start=1):
            if end is None or arr >= best - MIN_IMPROVEMENT_S:
                continue
            best = arr
            stop, last = end
            chain = reconstruct(model, labels, k, stop, last)
            rides = [(lab.route, lab.board_pos, lab.alight_pos) for _, lab in chain if lab.kind == "ride"]
            if not rides or tuple(rides) in seen or _same_line_twice(model, [r for r, _, _ in rides]):
                continue  # duplicate, or rides the same line twice (an artefact of blocking)
            seen.add(tuple(rides))
            found.append((chain, stop))
            for leg in _leg_corridors(model, chain):
                queue.append(block | leg)
    return found


def _same_line_twice(model, route_ids: list[int]) -> bool:
    """Does a journey ride one line twice? Two sections of one way along a line don't count: Line 9 to Rivas
    changes trains at Puerta de Arganda (model._metro). Out along one direction and back along the other does."""
    seen: dict[tuple, set] = {}
    for ri in route_ids:
        r = model.routes[ri]
        topo = metro_topology(r) or (None, ri)
        got = seen.setdefault((r.mode, r.line), set())
        if got and (topo[0] is None or topo in got or {t for t, _ in got} != {topo[0]}):
            return True
        got.add(topo)
    return False


def _leg_corridors(model, chain) -> list[frozenset]:
    """For each ride: the (route, boarding stop) pairs offering that same ride (any route between the same
    two stops in order), so a search with them blocked has to do that leg differently."""
    out = []
    for stop, lab in chain:
        if lab.kind != "ride":
            continue
        board = model.routes[lab.route].stops[lab.board_pos]
        later = {ri: pos for ri, pos in model.routes_by_stop.get(stop, ())}
        out.append(frozenset((ri, board) for ri, pos in model.routes_by_stop.get(board, ()) if later.get(ri, -1) > pos))
    return out


def _ts(midnight: datetime, secs: float) -> float:
    """Instant of `secs` on the GTFS clock of the service day that starts at `midnight` (from `service_time`)."""
    return midnight.timestamp() + secs


def _walk_leg(frm, to, metres, seconds, path, midnight, start, **extra):
    return {"type": "walk", "from": frm, "to": to, "metres": round(metres), "seconds": round(seconds),
            "depart": _ts(midnight, start), "arrive": _ts(midnight, start + seconds), "path": path, **extra}


def _no_live_reason(route, key, waits, later, feeds) -> str:
    """Why a leave-now plan's first ride keeps the expected wait (its leg's live_reason, for the route card):
    no_feed: a line the live data doesn't cover (Cercanías and Metro Ligero are timetabled);
    feed_down: no fresh Metro boards / EMT estimates at all right now;
    after_listed: the stop's display or estimates show vehicles, but you reach it after them (a long walk);
    no_reading: no fresh reading for this line and direction at this stop (some Metro termini, e.g. Moncloa
    on line 3, rarely publish a display; EMT is polled at a sample of stops)."""
    if not isinstance(route, FreqRoute) or route.mode not in feeds:
        return "no_feed"
    if not feeds[route.mode]:
        return "feed_down"
    if key in waits or key in (later or {}):
        return "after_listed"
    return "no_reading"


def _itinerary(model, chain, access, egress_info, midnight, t0, live=None, later=None, feeds=None) -> dict:
    """feeds: for a leave-now plan, which live feeds have fresh data ({"metro": bool, "emt": bool}); the first
    ride then says why it is not timed live (live_reason) when it isn't. None: no live data asked for."""
    legs = []
    first_ride = True
    first_stop = chain[0][0]
    sec, metres, path, via, _ = access[first_stop]
    st = model.stops[first_stop]
    legs.append(_walk_leg("Start", st.name, metres, sec, path, midnight, t0, via=via, mode_to=st.mode,
                          entry_s=preferences.entry_seconds(model, st, via or transfers.STOP_LABEL)))
    clock = t0 + sec
    for stop, lab in chain[1:]:
        if lab.kind == "walk":
            a, b = model.stops[lab.from_stop], model.stops[stop]
            path, via = [(a.lat, a.lon), (b.lat, b.lon)], {}
            if lab.access_pair:  # on streets: out through exit i, in through entrance j
                p, q = a.access[lab.access_pair[0]], b.access[lab.access_pair[1]]
                w = walk.walks_from(p[0], p[1], [("x", q[0], q[1])], max(transfers.MAX_TRANSFER_WALK_M, lab.metres)).get("x")
                path = w[1] if w else [(p[0], p[1]), (q[0], q[1])]
                via = {"via_from": _via(a, lab.access_pair[0]), "via_to": _via(b, lab.access_pair[1])}
            legs.append({"type": "transfer", "kind": lab.walk_kind, "from": a.name, "to": b.name,
                         "metres": round(lab.metres), "seconds": round(lab.seconds),
                         "depart": _ts(midnight, clock), "arrive": _ts(midnight, clock + lab.seconds),
                         "path": path, "source": transfers.change_source(a, b, lab.walk_kind), **via})
            clock += lab.seconds
            continue
        route = model.routes[lab.route]
        board, alight = model.stops[route.stops[lab.board_pos]], model.stops[stop]
        leg = {"type": "ride", "mode": route.mode, "line": route.line, "color": route.color,
               "from_stop": board.id, "to_stop": alight.id,
               "text_color": route.text_color, "headsign": route.headsign,
               "from": board.name, "to": alight.name, "stops": lab.alight_pos - lab.board_pos,
               "ready": _ts(midnight, clock), "depart": _ts(midnight, lab.board_time), "arrive": _ts(midnight, lab.time),
               "path": _ride_path(model, route, lab.board_pos, lab.alight_pos)}
        # Metro: what the platform signs / displays say where that isn't the headsign, and a loop's sense (model._metro).
        if getattr(route, "direction", None):
            leg["direction"] = route.direction
        if getattr(route, "circular", None):
            leg["circular"] = route.circular
        if isinstance(route, FreqRoute):
            t_start, band_i = lab.vehicle
            band = route.bands[band_i]
            leg.update(kind="frequency", headway=band.headway, wait=round(lab.wait),
                       ride_seconds=band.offsets[lab.alight_pos] - band.offsets[lab.board_pos])
            if lab.live:  # `_live` feeds the simulation and is dropped from the response by _finish
                leg.update(live=True, _live=live[(lab.route, board.id)].shifted(midnight.timestamp()))
            elif later and (lab.route, board.id) in later:  # a later boarding: the simulation's runs reach it at varied times
                leg["_live"] = later[(lab.route, board.id)].shifted(midnight.timestamp())
        else:
            # Any timetabled train running between these two stops will do (e.g. C2, C3, C4, C7, C8 and C10
            # all run Atocha -> Nuevos Ministerios), so the simulation can catch whichever comes first. Trains
            # scheduled up to LATE_LOOKBACK_S before you're there are listed too (`earlier_departures`): running
            # late, they may not have left yet (in the backtest, a third of Cercanías boardings were such a train).
            deps, earlier, also = [], [], set()
            alight_pos = {ri: pos for ri, pos in model.routes_by_stop.get(stop, ())}
            for ri, pos in model.routes_by_stop.get(board.id, ()):
                other = model.routes[ri]
                j = alight_pos.get(ri, -1)
                if isinstance(other, FreqRoute) or j <= pos:
                    continue
                for trip_id, arr, dep in other.trips:
                    if dep[pos] >= clock - 60:
                        deps.append((dep[pos], arr[j], other.line))
                    elif dep[pos] >= clock - LATE_LOOKBACK_S:
                        earlier.append((dep[pos], arr[j], other.line))
                if other.line != route.line:
                    also.add(other.line)
            deps = sorted(deps)[:12]
            earlier.sort()
            # each train's line too, for montecarlo.sample_lateness when lateness is correlated by line (late_corr)
            leg.update(kind="timetable", wait=round(lab.board_time - clock), also=sorted(also),
                       departures=[(_ts(midnight, d), _ts(midnight, a)) for d, a, _ in deps],
                       departure_lines=[line for *_, line in deps],
                       earlier_departures=[(_ts(midnight, d), _ts(midnight, a)) for d, a, _ in earlier],
                       earlier_departure_lines=[line for *_, line in earlier])
        if first_ride and feeds is not None and not leg.get("live"):
            leg["live_reason"] = _no_live_reason(route, (lab.route, board.id), live or {}, later, feeds)
        first_ride = False
        legs.append(leg)
        clock = lab.time
    sec, metres, path, via, _ = egress_info
    last = model.stops[chain[-1][0]]
    legs.append(_walk_leg(last.name, "Destination", metres, sec, path, midnight, clock, via=via, mode_from=last.mode,
                          entry_s=preferences.entry_seconds(model, last, via or transfers.STOP_LABEL)))
    rides = [l for l in legs if l["type"] == "ride"]
    summary = " → ".join(f"{'Metro ' if r['mode'] == 'metro' else ''}{r['line']}" for r in rides) or "Walk"
    return {"legs": legs, "summary": summary}


def _ride_path(model, route, a, b):
    if route.shapes:
        pts = []
        for i in range(a + 1, b + 1):
            seg = route.shapes[i] if i < len(route.shapes) else []
            pts.extend(seg if not pts else seg[1:])
        if pts:
            # Bus and train shapes run along the street or track, metres from the stop: start and end at the
            # stops themselves so the walk legs join the ride.
            first, last = (model.stops.get(route.stops[k]) for k in (a, b))
            if first and _metres(pts[0], (first.lat, first.lon)) > 1:
                pts.insert(0, (first.lat, first.lon))
            if last and _metres(pts[-1], (last.lat, last.lon)) > 1:
                pts.append((last.lat, last.lon))
            return pts
    return [(model.stops[s].lat, model.stops[s].lon) for s in route.stops[a:b + 1] if s in model.stops]


def _finish(it: dict, depart_ts: float, dists: Distributions, runs: int, arrive_by: float | None) -> dict:
    it["planned"] = {"depart": it["legs"][0]["depart"], "arrive": it["legs"][-1]["arrive"],
                     "minutes": round((it["legs"][-1]["arrive"] - it["legs"][0]["depart"]) / 60, 1)}
    it["walk_m"] = round(sum(l.get("metres", 0) for l in it["legs"] if l["type"] in ("walk", "transfer")))
    it["vehicles"] = sum(1 for l in it["legs"] if l["type"] == "ride")
    stats: list = []  # per-leg catch stats for the backup plans (routing/backup.py)
    it["sim"] = simulate(it["legs"], depart_ts, dists, runs=runs, arrive_by=arrive_by, leg_stats=stats)
    backup.assess(it, stats, depart_ts, dists, runs, arrive_by)  # before `_live` is dropped below
    carriage_advice.annotate(it)
    for leg in it["legs"]:
        lw = leg.pop("_live", None)
        if lw is not None and lw.used is not None and (lw.used > 0 or leg.get("live")):
            # Share of runs that boarded a vehicle the live data shows.
            leg["live_share"] = round(lw.used, 2)
            if lw.used >= LATER_LIVE_MIN_SHARE:
                leg["live"] = True
            # A live leg's wait ("next train in ~N min"): the median over every run, whichever vehicle it caught.
            # (The median of only the runs that caught a listed vehicle said ~1 min when 3% of them did.)
            if leg.get("live") and lw.all_wait is not None:
                leg["live_wait"] = round(lw.all_wait)
        if leg.get("live"):
            leg.pop("live_reason", None)  # a first ride timed live after all, from the trains seen upstream
    return it


# ---------- user-specified journeys ----------

MODE_LABEL = {"metro": "Metro", "metro_ligero": "Metro Ligero", "cercanias": "Cercanías", "emt": "Bus"}
MODE_LABEL_ES = {"metro": "Metro", "metro_ligero": "Metro Ligero", "cercanias": "Cercanías", "emt": "Autobús"}


class RouteSpecError(ValueError):
    pass


def lines(day) -> list[dict]:
    """Every line running on the service day, for the route builder."""
    model = get_model(day)
    seen = {}
    for r in model.routes:
        key = (r.mode, r.line)
        if key not in seen:
            seen[key] = {"mode": r.mode, "line": r.line, "label": f"{MODE_LABEL.get(r.mode, r.mode)} {r.line}",
                         "color": r.color, "text_color": r.text_color}
    order = {"metro": 0, "metro_ligero": 1, "cercanias": 2, "emt": 3}
    num = lambda l: (int("".join(c for c in l if c.isdigit()) or 0), l)  # noqa: E731
    return sorted(seen.values(), key=lambda x: (order.get(x["mode"], 9), num(x["line"])))


def line_stops(day, mode: str, line: str) -> list[dict]:
    """Stops served by a line (all directions and variants), in route order of its longest variant."""
    model = get_model(day)
    variants = sorted((r for r in model.routes if r.mode == mode and r.line == line), key=lambda r: -len(r.stops))
    out, seen = [], set()
    for r in variants:
        for sid in r.stops:
            if sid not in seen and sid in model.stops:
                seen.add(sid)
                if _line_stop(model, model.stops[sid]) != sid:
                    continue  # a branch's own platform where trains change: listed once, as the line's stop (evaluate)
                out.append({"id": sid, "name": model.stops[sid].name})
    return out


def _line_stop(model, stop) -> str:
    """The line's stop at a station for a section's own platform stop (model._metro), else the stop itself."""
    base = f"M:{stop.station_key}|{stop.line}"
    return base if stop.section and base in model.stops else stop.id


def _section_platforms(model, mode, line, board_id, alight_id) -> tuple[str, str]:
    """A ride you specify between a line's stops, onto the platforms its trains use: at a station where trains
    change and each section's platform is a stop of its own (Line 7 at Estadio Metropolitano), the stop you gave
    may be the other section's."""
    def options(sid):
        st = model.stops[sid]
        base = _line_stop(model, st)
        return [sid] + [o for o in model.stops if o != sid and (o == base or (
            model.stops[o].section and _line_stop(model, model.stops[o]) == base))] if st.mode == "metro" else [sid]
    for a in options(board_id):
        for b in options(alight_id):
            for ri, pos in model.routes_by_stop.get(a, ()):
                r = model.routes[ri]
                if r.mode == mode and r.line == line and b in r.stops[pos + 1:]:
                    return a, b
    return board_id, alight_id


def _walk_to_stop(model, lat, lon, stop_id, at, reverse=False):
    """The walk between a point and one stop through its fastest access point open at the time: leaving the
    point at `at`, or (reverse) getting off at the stop at `at`."""
    stop = model.stops[stop_id]
    opts = _walk_options(model, lat, lon, reverse, stop_ids=[stop_id], max_m=6000).get(stop_id)
    if not opts:
        raise RouteSpecError(tr(f"{stop.name} is more than 6 km from that point", f"{stop.name} está a más de 6 km de ese punto"))
    way = _way_out(model, stop_id, opts, at) if reverse else _way_in(model, stop_id, opts, at)
    if way is None:
        raise RouteSpecError(tr(f"Every exit of {stop.name} is closed at that time",
                                f"Todas las salidas de {stop.name} están cerradas a esa hora"))
    return way


def _transfer(model, a_id, b_id, t):
    """(seconds, kind, metres, (exit, entrance) or None) to get from one stop to another between two rides,
    starting at t."""
    for other, sec, kind, metres in model.footpaths.get(a_id, ()):
        if other == b_id:
            if not isinstance(sec, TransferWalk):
                return sec, kind, metres, None
            o = sec.best(t)
            if o:
                return o[0], kind, o[1], (o[2], o[3])
    a, b = model.stops[a_id], model.stops[b_id]
    # At the request's walking speed (preferences.scaled; the view's footpaths above have it already).
    if a.station_key and a.station_key == b.station_key:
        sec = transfers.interchange_seconds(a.station_key, a.mode, a.line, b.mode, b.line)
        return preferences.scaled(sec, model), "interchange", 0.0, None
    # Further apart than the planner's transfer walks (a route you specify may walk further): on streets too.
    street = lambda p, q: (w := walk.walks_from(*p, [("x", *q)], USER_TRANSFER_MAX_M).get("x")) and w[0]  # noqa: E731
    tw = transfer_walk(a, b, street)
    o = tw.best(t) if tw else None
    if o is None:
        raise RouteSpecError(tr(f"Can't walk from {a.name} to {b.name} (over {USER_TRANSFER_MAX_M // 1000} km, or every way is closed)",
                                f"No se puede ir a pie de {a.name} a {b.name} (más de {USER_TRANSFER_MAX_M // 1000} km, o "
                                "todos los caminos están cerrados)"))
    return preferences.scaled(o[0], model), "walk", o[1], (o[2], o[3])


def _board(model, mode, line, board_id, alight_id, ready):
    """Fastest vehicle of `line` from board to alight for a passenger ready at `ready`: a Label, or None."""
    best = None
    for ri, pos in model.routes_by_stop.get(board_id, ()):
        route = model.routes[ri]
        if route.mode != mode or route.line != line:
            continue
        j = next((k for k in range(pos + 1, len(route.stops)) if route.stops[k] == alight_id), None)
        if j is None:
            continue
        if isinstance(route, FreqRoute):
            b = route.band_for(ready - route.bands[0].offsets[pos])
            if b is None:
                continue
            board = max(ready + b.headway / 2, b.start + b.offsets[pos])
            t0 = board - b.offsets[pos]
            if t0 >= b.end:  # past the band's last vehicle: the next band's (as raptor._scan_freq)
                b = route.band_for(t0)
                if b is None:
                    continue
                board = max(ready + b.headway / 2, b.start + b.offsets[pos])
                t0 = board - b.offsets[pos]
            lab = Label("ride", ri, pos, j, board, t0 + b.offsets[j], (t0, route.bands.index(b)), board - ready)
        else:
            k = route.earliest_trip(pos, ready)
            if k is None:
                continue
            lab = Label("ride", ri, pos, j, route.trips[k][2][pos], route.trips[k][1][j], k)
        if best is None or lab.time < best.time:
            best = lab
    return best


def evaluate(o_lat, o_lon, d_lat, d_lon, depart_ts: float, rides: list[dict], arrive_by: float | None = None,
             runs: int = 1000, dists: Distributions | None = None, alerts: "service_alerts.AlertBook | None" = None,
             prefs: "preferences.Prefs | None" = None, conditions=None) -> dict:
    """Time a journey the user specifies (rides in order: mode, line, from_stop, to_stop) the same way the
    planner times its own: walk there, board the next vehicle, change, walk to the destination, simulate.
    prefs: the walking speed times it; with step_free each walk and change says whether (and how) it is
    step-free, with a warning for those that aren't known to be (the route is yours: it isn't refused)."""
    if not rides:
        raise RouteSpecError(tr("Add at least one ride", "Añade al menos un viaje"))
    midnight, t0 = service_time(depart_ts)
    # rain / heat walk a little slower here too, as in the plan it is compared with (routing/weather_walks.py)
    wx = weather_walks.at(conditions.weather if conditions else None, (o_lat + d_lat) / 2, (o_lon + d_lon) / 2)
    prefs = weather_walks.adjust_prefs(prefs, wx)
    base = night.clip(measured.adjust(get_model(midnight.date())))
    model = preferences.view(base, preferences.Prefs(walk_speed=prefs.walk_speed) if prefs else None)
    dists = dists or Distributions.default()
    if prefs:
        dists = prefs.dists(dists)
    for r in rides:
        for k in ("from_stop", "to_stop"):
            if r.get(k) not in model.stops:
                raise RouteSpecError(tr(f"Unknown stop {r.get(k)!r}", f"Parada desconocida {r.get(k)!r}"))
    rides = [{**r, **dict(zip(("from_stop", "to_stop"), _section_platforms(model, r["mode"], r["line"], r["from_stop"],
                                                                           r["to_stop"])))} for r in rides]
    first, last = rides[0]["from_stop"], rides[-1]["to_stop"]
    # Step-free: the walks to the first stop and from the last go through a step-free entrance where the stop has
    # one (else the fastest, and the card says it isn't known to be step-free).
    walks = preferences.view(base, replace(prefs, fewer_changes=False, less_walking=False, avoid=frozenset())) \
        if prefs and prefs.step_free else model

    def walk_to(lat, lon, stop_id, at, reverse=False):
        if walks is not model and walks.stops[stop_id].access:
            try:
                return _walk_to_stop(walks, lat, lon, stop_id, at, reverse)
            except RouteSpecError:
                pass
        return _walk_to_stop(model, lat, lon, stop_id, at, reverse)

    acc = walk_to(o_lat, o_lon, first, t0)
    clock = t0 + acc[0]
    chain = [(first, Label("access", time=clock))]
    prev = first
    for n, r in enumerate(rides, start=1):
        if r["from_stop"] != prev:
            sec, kind, metres, pair = _transfer(model, prev, r["from_stop"], clock)
            clock += sec
            chain.append((r["from_stop"], Label("walk", time=clock, from_stop=prev, seconds=sec, walk_kind=kind, metres=metres,
                                                access_pair=pair)))
        lab = _board(model, r["mode"], r["line"], r["from_stop"], r["to_stop"], clock)
        if lab is None:
            a, b = model.stops[r["from_stop"]].name, model.stops[r["to_stop"]].name
            raise RouteSpecError(tr(f"Ride {n}: {MODE_LABEL.get(r['mode'], '')} {r['line']} doesn't run from {a} to {b} "
                                    "in that direction at that time",
                                    f"Viaje {n}: {MODE_LABEL_ES.get(r['mode'], '')} {r['line']} no va de {a} a {b} "
                                    "en ese sentido a esa hora"))
        chain.append((r["to_stop"], lab))
        clock, prev = lab.time, r["to_stop"]
    egr = walk_to(d_lat, d_lon, last, clock, reverse=True)
    it = _itinerary(walks, chain, {first: acc}, egr, midnight, t0)
    it["custom"] = True
    it["warnings"] = [tr(f"Long walk: {round(l['metres'])} m from {l['from'] if l['from'] != 'Start' else 'the start'} to "
                         f"{l['to'] if l['to'] != 'Destination' else 'the destination'}",
                         f"Trayecto a pie largo: {round(l['metres'])} m desde {l['from'] if l['from'] != 'Start' else 'el origen'} "
                         f"hasta {l['to'] if l['to'] != 'Destination' else 'el destino'}")
                      for l in it["legs"] if l["type"] == "walk" and l["metres"] > 1500]
    service_alerts.annotate(it, alerts)
    if it.get("alert_reason"):
        it["alert_note"] = it["alert_reason"]
    done = _finish(it, depart_ts, dists, runs, arrive_by)
    fares.annotate(done, model)
    night.annotate(done, model, midnight)
    if conditions:
        event_crowds.annotate(done, conditions.events, model)
        weather_walks.annotate(done, wx)
        disruptions.annotate(done, conditions.disruptions, model)
    crowding.annotate(done)
    if prefs and prefs.step_free:
        preferences.annotate(done, model, base)
        done["warnings"] += [tr(f"Not known to be step-free: {l['step_free']['text']}",
                                f"No consta que sea sin escalones: {l['step_free']['text']}") for l in done["legs"]
                             if l.get("step_free", {}).get("level") == "no"]
    backup.alternatives([done], model, midnight, d_lat, d_lon, dists, alerts)
    sf_note = [preferences.STEP_FREE_NOTE] if prefs and prefs.step_free else []
    notes = night.service_notes(model, midnight, t0, [done]) + weather_walks.service_note(wx)
    if conditions:
        notes += event_crowds.service_notes([done], conditions.events) + disruptions.service_notes([done], conditions.disruptions)
    return {"itinerary": done, "assumptions": model.assumptions + dists.notes + service_alerts.notes([done]) + sf_note
            + [fares.note(), crowding.note()], "service_notes": notes}


# ---------- probing other departure times (routing/no_service.py) ----------

class Probe:
    """Quick searches between two points at other departure times, without the simulation: is there any journey
    with a ride leaving at t, and how far can you get? The walks to and from the stops are computed once per
    service day (only the exits' opening hours depend on the time)."""

    def __init__(self, o_lat, o_lon, d_lat, d_lon, prefs: "preferences.Prefs | None" = None):
        self.o, self.d, self.prefs = (o_lat, o_lon), (d_lat, d_lon), prefs
        self._days: dict = {}

    def _day(self, midnight):
        key = midnight.date()
        if key not in self._days:
            model = preferences.view(night.clip(measured.adjust(get_model(key))), self.prefs)
            self._days[key] = (model, _walk_options(model, *self.o), _walk_options(model, *self.d, reverse=True))
        return self._days[key]

    def _contexts(self, depart_ts):
        midnight, t0 = service_time(depart_ts)
        out = [(midnight, t0)]
        if night.NIGHT_GAP_S[0] <= t0 < night.NIGHT_GAP_S[1]:  # as plan(): the night buses' last hours
            p = service_day_start(midnight.date() - timedelta(days=1))
            out.append((p, depart_ts - p.timestamp()))
        return out

    def first(self, depart_ts: float) -> dict | None:
        """The earliest-arriving journey with a ride leaving at depart_ts, as an itinerary (not simulated)."""
        best = None
        for midnight, t0 in self._contexts(depart_ts):
            model, o_opts, d_opts = self._day(midnight)
            access = _access(model, o_opts, t0)
            egress = _egress(model, d_opts)
            if not access or not egress:
                continue
            labels, by_round, ends = raptor(model, {s: t0 + v[0] for s, v in access.items()}, egress)
            found = [(arr, k, end) for k, (arr, end) in enumerate(zip(by_round, ends), start=1)
                     if end is not None and math.isfinite(arr)]
            if not found:
                continue
            arr, k, end = min(found, key=lambda x: (x[0], x[1]))
            stop, last = end
            chain = reconstruct(model, labels, k, stop, last)
            if not any(lab.kind == "ride" for _, lab in chain):
                continue
            way_out = _way_out(model, stop, d_opts[stop], chain[-1][1].time)
            if way_out is None:
                continue
            it = _itinerary(model, chain, access, way_out, midnight, t0)
            it = night.drop_closed([it], midnight)
            if it and (best is None or it[0]["legs"][-1]["arrive"] < best["legs"][-1]["arrive"]):
                best = it[0]
        return best

    def furthest(self, depart_ts: float, horizon_s: float = 3 * 3600) -> dict | None:
        """The stop reachable by riding from depart_ts (within horizon_s) that is nearest the destination:
        {stop, name, lat, lon, arrive, rides: [{mode, line, from, to, depart, arrive}], left_m, start_m}."""
        midnight, t0 = service_time(depart_ts)
        model, o_opts, _ = self._day(midnight)
        access = _access(model, o_opts, t0)
        if not access:
            return None
        labels, _, _ = raptor(model, {s: t0 + v[0] for s, v in access.items()}, {})
        best = None
        for k in range(1, len(labels)):
            for sid, lab in labels[k].items():
                if lab.kind != "ride" or lab.time > t0 + horizon_s or sid not in model.stops:
                    continue
                s = model.stops[sid]
                dist = _metres((s.lat, s.lon), self.d)
                if best is None or dist < best[0]:
                    best = (dist, k, sid)
        if best is None:
            return None
        dist, k, sid = best
        chain = reconstruct(model, labels, k, sid)
        rides = []
        for stop, lab in chain:
            if lab.kind != "ride":
                continue
            r = model.routes[lab.route]
            rides.append({"mode": r.mode, "line": r.line, "color": r.color, "text_color": r.text_color,
                          "from": model.stops[r.stops[lab.board_pos]].name, "to": model.stops[stop].name,
                          "depart": _ts(midnight, lab.board_time), "arrive": _ts(midnight, lab.time)})
        s = model.stops[sid]
        return {"stop": sid, "name": s.name, "lat": s.lat, "lon": s.lon, "arrive": _ts(midnight, chain[-1][1].time),
                "rides": rides, "left_m": round(dist), "start_m": round(_metres(self.o, self.d))}
