"""Which way a Metro ride goes, and how often its trains come: Lines 7, 9 and 10 run as two sections where trains
change (Estadio Metropolitano, Puerta de Arganda, Tres Olivos), and Lines 6 and 12 are loops (model._metro)."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from madridsim import config
from madridsim.analysis.backtest import metro_route_for
from madridsim.routing import live
from madridsim.routing.live import LiveData
from madridsim.routing.measured import adjust, measured_offsets
from madridsim.routing.model import FreqBand, FreqRoute, Model, Stop, metro_topology
from madridsim.trains import Route

NEEDS_DATA = pytest.mark.skipif(not (config.GTFS_DIR / "metro" / "frequencies.txt").exists()
                                or not (config.LAYERS_DIR / "metro_tramos.geojson").exists(), reason="needs Metro GTFS and layers")
WEDNESDAY, SUNDAY = date(2026, 11, 11), date(2026, 11, 15)


def _metro(model, line):
    return {r.id: r for r in model.routes if r.mode == "metro" and r.line == line}


def _at(route, secs):
    return route.band_for(secs).headway


# ---------- the model, from the real network ----------

@NEEDS_DATA
def test_branch_lines_are_a_route_per_section_with_its_own_headsign_and_timetable():
    from madridsim.routing.model import get_model

    m = get_model(WEDNESDAY)
    nine = _metro(m, "9")
    trunk, branch = nine["metro:9:ARGANDA_DEL_REY@0"], nine["metro:9:ARGANDA_DEL_REY@23"]
    assert (trunk.stops[0], trunk.stops[-1]) == ("M:PACO DE LUCIA|9", "M:PUERTA DE ARGANDA|9")
    # The branch starts at its own platform's stop where the exit table has sections (Puerta de Arganda 9B).
    assert branch.stops[0] in ("M:PUERTA DE ARGANDA|9", "M:PUERTA DE ARGANDA|9B")
    assert branch.stops[-1] == "M:ARGANDA DEL REY|9"
    # The trunk's trains go to Puerta de Arganda; its platforms are signed for the line's end.
    assert (trunk.headsign, trunk.direction) == ("Puerta de Arganda", "Arganda del Rey")
    assert (branch.headsign, branch.direction) == ("Arganda del Rey", None)
    back = nine["metro:9:PACO_DE_LUCIA@0"]  # Arganda del Rey -> Puerta de Arganda
    assert (back.headsign, back.direction) == ("Puerta de Arganda", "Paco de Lucía")
    # Weekday GTFS: 5.5 min on the trunk from 09:30 to 20:00, 10.5 min on the branch from 10:00 to 14:00.
    assert (_at(trunk, 12 * 3600), _at(branch, 12 * 3600), _at(back, 12 * 3600)) == (330, 630, 630)
    for line, at in (("7", "ESTADIO METROPOLITANO"), ("10", "TRES OLIVOS")):
        ends = {(r.stops[0], r.stops[-1]) for r in _metro(m, line).values()}
        # The break station's stop is the line's, or a section's own where the exit table has sections (|7b).
        assert len(ends) == 4 and all(any(x.startswith(f"M:{at}|{line}") for x in e) for e in ends)
    ten = _metro(m, "10")
    north = next(r for r in ten.values() if r.stops[0] == "M:TRES OLIVOS|10" and r.stops[-1] != "M:PUERTA DEL SUR|10")
    assert (north.headsign, north.direction) == ("Hospital Infanta Sofía", None)
    south = next(r for r in ten.values() if r.stops[-1] == "M:TRES OLIVOS|10" and r.stops[0] == "M:PUERTA DEL SUR|10")
    assert (south.headsign, south.direction) == ("Tres Olivos", "Hospital Infanta Sofía")
    assert (_at(south, 12 * 3600), _at(north, 12 * 3600)) == (300, 360)  # 10A every 5 min, 10B every 6


@NEEDS_DATA
def test_no_metro_route_runs_through_a_section_break():
    from madridsim.routing.model import get_model
    from madridsim.trains import load_routes

    m = get_model(WEDNESDAY)
    for r in m.routes:
        if (topo := metro_topology(r)) is None:
            continue
        t = load_routes()[topo[0]]
        assert not any(topo[1] < b < topo[1] + len(r.stops) - 1 for b in t.section_breaks), r.id
        assert [s.split(":", 1)[1].rsplit("|", 1)[0] for s in r.stops[:len(t.stations)]] == \
            (t.stations[topo[1]:topo[1] + len(r.stops)] if not t.circular else t.stations)


@NEEDS_DATA
def test_loops_are_named_by_platform_with_what_the_displays_say():
    from madridsim.routing.model import get_model

    m = get_model(SUNDAY)
    for line, labels in (("6", {"1": "Lucero", "2": "Laguna"}), ("12", {"1": "Manuela Malasaña", "2": "Loranca"})):
        loops = _metro(m, line)
        one, two = loops[f"metro:{line}:{line}-1"], loops[f"metro:{line}:{line}-2"]
        assert (one.headsign, one.direction) == ("Andén 1", labels["1"])
        assert (two.headsign, two.direction) == ("Andén 2", labels["2"])
        assert {one.circular, two.circular} == {"clockwise", "anticlockwise"}


@NEEDS_DATA
def test_a_ride_onto_the_arganda_section_changes_at_puerta_de_arganda():
    from madridsim.gtfs.network import load_network
    from madridsim.routing.planner import plan

    net = load_network()
    a, b = net.stations["VICALVARO"], net.stations["RIVAS FUTURA"]
    noon = datetime(2026, 11, 11, 12, 0, tzinfo=ZoneInfo("Europe/Madrid")).timestamp()
    got = plan(a.lat, a.lon, b.lat, b.lon, noon, runs=20)
    it = next(it for it in got["itineraries"] if it["summary"] == "Metro 9 → Metro 9")
    first, second = [l for l in it["legs"] if l["type"] == "ride"]
    assert (first["from"], first["to"], first["headsign"], first["direction"], first["headway"]) == \
        ("Vicálvaro", "Puerta de Arganda", "Puerta de Arganda", "Arganda del Rey", 330)
    assert (second["from"], second["to"], second["headsign"], second["headway"]) == \
        ("Puerta de Arganda", "Rivas Futura", "Arganda del Rey", 630)
    assert "direction" not in second
    # No single Line 9 ride from Vicálvaro to Rivas: that train doesn't exist.
    assert not any(l["type"] == "ride" and l["from"] == "Vicálvaro" and l["to"] == "Rivas Futura"
                   for it in got["itineraries"] for l in it["legs"])


@NEEDS_DATA
@pytest.mark.parametrize("line, station, boards", [
    # What the platform displays at the breaks say (logged 2026-10-22..11-11) and whose trains they show, measured
    # by following arrivals to the next station (trains._arriving_at_break): at Puerta de Arganda, platform 1
    # "Arganda del Rey" = the 9B trains, platform 2 "Paco de Lucía" = the trunk trains, which end there and turn back.
    ("9", "Puerta de Arganda", {("1", "Arganda del Rey"): ("Arganda del Rey", "M:RIVAS URBANIZACIONES|9"),
                                ("2", "Paco de Lucía"): ("Paco de Lucía", "M:SAN CIPRIANO|9")}),
    ("7", "Estadio Metropolitano", {("1", "Pitis"): ("Pitis", "M:LAS MUSAS|7"),
                                    ("2", "Hospital del Henares"): ("Hospital del Henares", "M:BARRIO DEL PUERTO|7")}),
    ("10", "Tres Olivos", {("1", "Hospital Infanta Sofía"): ("Hospital Infanta Sofía", "M:MONTECARMELO|10"),
                           ("2", "Puerta del Sur"): ("Puerta del Sur", "M:FUENCARRAL|10")}),
])
def test_a_display_where_trains_change_times_the_rides_leaving_that_way(line, station, boards):
    """A ride boarding where trains change takes its live wait from the display of its own section's platform, never
    from the trains that end there (on the real network, as the planner builds it)."""
    from madridsim.routing.model import get_model

    m = get_model(WEDNESDAY)
    for (platform, label), (headsign, next_stop) in boards.items():
        b = {"line": line, "station_name": station, "platform": platform, "destination": label, "next_min": 3,
             "following_min": None, "issued_at": NOW, "polled_at": NOW}
        w = live.live_waits(m, LiveData(NOW, [b]), 0.0)
        assert len(w) == 1, (label, w)
        (ri, stop), lw = next(iter(w.items()))
        r = m.routes[ri]
        pos = r.stops.index(stop)
        assert stop.startswith(f"M:{station.upper().replace('Í', 'I')}|") and pos == 0, (label, r.id, stop)
        assert (r.headsign, r.direction, r.stops[1]) == (headsign, None, next_stop), (label, r.id)
        assert lw.times[0] == NOW + 180


# ---------- live boards on a split route (toy) ----------

H = 600
NOW = 8 * 3600 - 900
LINE = ["P", "Q", "R", "S", "T"]  # trains change at R


def _split_model():
    """Topology P - Q - R | R - S - T (trains change at R), as model._metro builds it: two FreqRoutes."""
    band = lambda off: [FreqBand(6 * 3600, 23 * 3600, H, off)]  # noqa: E731
    routes = [
        FreqRoute("metro:3:T@0", "metro", "3", "#0f0", "#fff", "R", ["M:P|3", "M:Q|3", "M:R|3"], band([0, 120, 240]),
                  topo="3:T", topo_start=0, direction="T"),
        FreqRoute("metro:3:T@2", "metro", "3", "#0f0", "#fff", "T", ["M:R|3", "M:S|3", "M:T|3"], band([0, 120, 240]),
                  topo="3:T", topo_start=2),
    ]
    by_stop = {}
    for ri, r in enumerate(routes):
        for pos, s in enumerate(r.stops):
            by_stop.setdefault(s, []).append((ri, pos))
    stops = {s: Stop(s, s, 40.0, -3.0, "metro") for r in routes for s in r.stops}
    topo = Route("3:T", "3", "metro", "T", False, LINE, LINE, [120.0 * k for k in range(len(LINE))], section_breaks=[2])
    return Model("2026-10-22", "weekday", stops, routes, by_stop, {}, []), {topo.id: topo}


def _b(station, minutes):
    return {"line": "3", "station_name": station, "destination": "T", "next_min": minutes, "following_min": None,
            "issued_at": NOW, "polled_at": NOW}


def test_boards_on_a_split_route_time_the_section_their_station_boards():
    model, topo = _split_model()
    w = live.live_waits(model, LiveData(NOW, [_b("Q", 3), _b("R", 4), _b("S", 2)]), 0.0, routes=topo)
    # Q is on the first section; R, where trains change, shows the trains leaving it: the second section's.
    assert set(w) == {(0, "M:Q|3"), (1, "M:R|3"), (1, "M:S|3")}
    assert w[(1, "M:S|3")].times[0] == NOW + 120


def test_trains_seen_upstream_are_projected_within_their_section_only():
    model, topo = _split_model()
    w = live.later_waits(model, LiveData(NOW, [_b("P", 1), _b("R", 5)]), 0.0, routes=topo)
    assert w[(1, "M:S|3")].times[0] == pytest.approx(NOW + 300 + 120 * live.RUN_SCALE)  # R's train, not P's
    assert w[(0, "M:Q|3")].times[0] == pytest.approx(NOW + 60 + 120 * live.RUN_SCALE)


# ---------- measured headways and hop times on a split route ----------

def test_measured_hop_times_line_up_with_the_section():
    info = {"n": 4, "hops": {"2": {"all": [100, 150.0, 5]}, "3": {"all": [100, 90.0, 5]}}}
    assert measured_offsets([0.0, 120.0, 240.0], info, "day", start=2) == ([0.0, 150.0, 240.0], 2)
    assert measured_offsets([0.0, 120.0, 240.0], info, "day") == ([0.0, 120.0, 240.0], 0)


def test_only_the_trunk_takes_the_lines_logged_gaps():
    model, _ = _split_model()
    long_trunk = FreqRoute("metro:3:T@0", "metro", "3", "#0f0", "#fff", "R", ["M:O|3", "M:P|3", "M:Q|3", "M:R|3"],
                           [FreqBand(7 * 3600, 10 * 3600, H, [0, 120, 240, 360])], topo="3:T", topo_start=0)
    branch = FreqRoute("metro:3:T@3", "metro", "3", "#0f0", "#fff", "T", ["M:R|3", "M:S|3", "M:T|3"],
                       [FreqBand(7 * 3600, 10 * 3600, 900, [0, 120, 240])], topo="3:T", topo_start=3)
    m = Model("2026-10-22", "weekday", {}, [long_trunk, branch], {}, {}, [])
    cells = {f"weekday|3|{s}": {f"2026-10-{20 + d}": [5, 5 * 200.0] for d in range(5)} for s in range(84, 120)}
    got = adjust(m, {"built_at": 1.0, "cells": cells})
    assert [r.bands[0].headway for r in got.routes] == [200.0, 900]


# ---------- the backtest finds a leg's direction ----------

def test_backtest_finds_a_loop_leg_by_its_platform():
    stations = ["A", "B", "C", "D", "A"]
    loop = lambda sec, st: Route(f"6:{sec}", "6", "metro", f"Loop {sec}", True, st, st, [60.0 * k for k in range(5)])  # noqa: E731
    routes = {r.id: r for r in (loop("6-1", stations), loop("6-2", stations[::-1]))}
    leg = {"line": "6", "from_stop": "M:B|6", "to_stop": "M:C|6"}
    for headsign, want in (("Andén 1", "6:6-1"), ("Andén 2", "6:6-2"), ("Loop 6-2", "6:6-2")):
        assert metro_route_for(routes, {**leg, "headsign": headsign})[0].id == want


@NEEDS_DATA
def test_metro_ligero_headsigns_are_written_as_the_stations_are():
    from madridsim.routing.model import get_model

    heads = {(r.line, r.headsign) for r in get_model(WEDNESDAY).routes if r.mode == "metro_ligero"}
    assert {("ML1", "Pinar de Chamartín"), ("ML1", "Las Tablas"), ("ML3", "Colonia Jardín")} <= heads
    assert not any(h.isupper() for _, h in heads)


def test_a_rider_ready_after_a_bands_last_train_takes_the_next_bands_first():
    from madridsim.routing.raptor import raptor

    # Every 10 min until 22:00 (first stop), then every 15; A -> B 2 min. Ready at A at 21:59: the 21:58 train
    # left, the band's next would leave A after 22:00, so it's the next band's.
    route = FreqRoute("metro:8:B", "metro", "8", "#f0f", "#fff", "B", ["M:A|8", "M:B|8"],
                      [FreqBand(6 * 3600, 22 * 3600, 600, [0, 120]), FreqBand(22 * 3600, 24 * 3600, 900, [0, 120])])
    m = Model("2026-11-15", "sunday", {s: Stop(s, s, 40.0, -3.0, "metro") for s in route.stops}, [route],
              {"M:A|8": [(0, 0)], "M:B|8": [(0, 1)]}, {}, [])
    _, by_round, _ = raptor(m, {"M:A|8": 22 * 3600 - 60}, {"M:B|8": 0})
    assert by_round[0] == 22 * 3600 - 60 + 450 + 120


# ---------- each section's own platform where trains change (exit_times.json "sections") ----------

def _em_row(exit, lat, lon, seconds, stepfree=None):
    return {"exit": exit, "lat": lat, "lon": lon, "seconds": seconds, "source": "graph", "stepfree": stepfree}


def _em_rows(extra, lift_sf):
    return [_em_row("Estadio Metropolitano", 40.433835, -3.601016, 86 + extra),
            _em_row("Estocolmo", 40.432984, -3.601655, 134 + extra),
            _em_row("Ascensor", 40.432907, -3.601524, 162 + extra,
                    {"seconds": lift_sf, "min": lift_sf, "max": lift_sf, "how": "lift", "platforms": "all", "source": "graph"})]


@pytest.fixture
def sectioned_table(tmp_path, monkeypatch):
    """The exit table with Estadio Metropolitano's two Line 7 platforms timed apart, as scripts/build_exit_times.py
    writes them (7a from the line's platform, 7b from its own, 27 s further in; the 2026-11-11 trial build)."""
    import json

    from madridsim.routing import transfers

    table = json.loads(transfers.EXIT_TIMES.read_text())
    em = table["stations"]["ESTADIO METROPOLITANO"]
    em["sections"] = {"7": {"7a": _em_rows(0, 179), "7b": _em_rows(27, 214)}}
    em["sections"]["7"]["7b"][1]["seconds"] = 160  # Estocolmo: 26 s further (rounding in the build)
    path = tmp_path / "exit_times.json"
    path.write_text(json.dumps(table))
    monkeypatch.setattr(transfers, "EXIT_TIMES", path)
    transfers._exit_times.cache_clear()
    yield
    monkeypatch.undo()
    transfers._exit_times.cache_clear()


def test_section_rows_and_fallback(sectioned_table):
    from madridsim.routing import transfers

    em = "ESTADIO METROPOLITANO"
    assert transfers.entry_seconds("metro", em, "7", "Estocolmo") == 134  # the line's rows (7a)
    assert transfers.entry_seconds("metro", em, "7", "Estocolmo", section="7b") == 160
    assert transfers.entry_seconds("metro", em, "7", "Estocolmo", section="7a") == 134
    assert transfers.stepfree_exit("metro", em, "7", "Ascensor", section="7b")["seconds"] == 214
    # No section entry: the line's rows.
    assert transfers.entry_seconds("metro", "PITIS", "7", None, section="7a") == transfers.entry_seconds("metro", "PITIS", "7")
    assert transfers.section_change_seconds(em, "7", None, "7b") == 30  # 26 s apart; SECTION_CHANGE_MIN_S


@NEEDS_DATA
def test_a_7b_ride_ends_on_7bs_own_platform(sectioned_table, monkeypatch):
    from madridsim.routing import planner
    from madridsim.routing.model import build_model

    m = build_model(WEDNESDAY)
    seven_b = [r for r in m.routes if r.mode == "metro" and r.line == "7" and "M:HENARES|7" in r.stops]
    assert len(seven_b) == 2 and {s for r in seven_b for s in (r.stops[0], r.stops[-1]) if "ESTADIO" in s} == \
        {"M:ESTADIO METROPOLITANO|7b"}
    trunk = [r for r in m.routes if r.mode == "metro" and r.line == "7" and "M:PITIS|7" in r.stops]
    assert all("M:ESTADIO METROPOLITANO|7" in r.stops for r in trunk)
    assert m.stops["M:ESTADIO METROPOLITANO|7b"].section == "7b" and m.stops["M:ESTADIO METROPOLITANO|7"].section is None
    # Changing trains there: from one platform to the other.
    assert ("M:ESTADIO METROPOLITANO|7b", 30.0, "interchange") in [f[:3] for f in m.footpaths["M:ESTADIO METROPOLITANO|7"]]

    monkeypatch.setattr(planner, "get_model", lambda day: m)
    monkeypatch.setattr(planner.measured, "adjust", lambda model, snapshot=None: model)
    puerto = m.stops["M:BARRIO DEL PUERTO|7"]  # first stop of 7b
    estocolmo = next(a for a in m.stops["M:ESTADIO METROPOLITANO|7b"].access if a[2] == "Estocolmo")
    noon = datetime(2026, 11, 11, 12, 0, tzinfo=ZoneInfo("Europe/Madrid")).timestamp()
    got = planner.plan(puerto.lat, puerto.lon, estocolmo[0] + 0.0001, estocolmo[1], noon, runs=10)
    it = next(it for it in got["itineraries"] if it["summary"] == "Metro 7")
    ride = next(l for l in it["legs"] if l["type"] == "ride")
    assert ride["to_stop"] == "M:ESTADIO METROPOLITANO|7b"
    assert (it["legs"][-1]["via"], it["legs"][-1]["entry_s"]) == ("Estocolmo", 160)

    # A ride you specify from the line's stop list (one Estadio Metropolitano) boards 7b's platform.
    stops = [s["id"] for s in planner.line_stops(WEDNESDAY, "metro", "7")]
    assert "M:ESTADIO METROPOLITANO|7" in stops and "M:ESTADIO METROPOLITANO|7b" not in stops
    done = planner.evaluate(estocolmo[0], estocolmo[1], puerto.lat, puerto.lon, noon,
                            [{"mode": "metro", "line": "7", "from_stop": "M:ESTADIO METROPOLITANO|7", "to_stop": "M:BARRIO DEL PUERTO|7"}],
                            runs=10)
    assert next(l for l in done["itinerary"]["legs"] if l["type"] == "ride")["from_stop"] == "M:ESTADIO METROPOLITANO|7b"
