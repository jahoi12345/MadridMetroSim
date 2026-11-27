import math
from pathlib import Path

import pytest

from madridsim import config, trains
from madridsim.logger.metro import parse_boards

pytestmark = pytest.mark.skipif(
    not (config.LAYERS_DIR / "metro_tramos.geojson").exists(), reason="needs `madridsim download` (CRTM layers)"
)
FIXTURE = Path(__file__).parent / "fixtures" / "teleindicadores_sample.xml"


@pytest.fixture(autouse=True)
def uncalibrated(monkeypatch, tmp_path):
    monkeypatch.setattr(trains, "RUN_TIMES_PATH", tmp_path / "none.json")
    trains.load_routes.cache_clear()
    yield
    trains.load_routes.cache_clear()


def test_sections_chain_into_one_route():
    r = trains.load_routes()["10:HOSPITAL_INFANTA_SOFIA"]
    assert r.stations[0] == "PUERTA DEL SUR" and r.stations[-1] == "HOSPITAL INFANTA SOFIA"
    assert [r.stations[i] for i in r.section_breaks] == ["TRES OLIVOS"]
    assert r.cum_s == sorted(r.cum_s) and len(r.segments) == len(r.stations) - 1


def test_loops_close():
    r = trains.load_routes()["12:12-1"]
    assert r.circular and r.stations[0] == r.stations[-1]


def test_line12_direction_labels():
    by_line = {"12": [trains.load_routes()["12:12-1"], trains.load_routes()["12:12-2"]]}
    r1, _ = trains._route_for_board(by_line, "12", "PARQUE OESTE", "MANUELA MALASANA")
    r2, _ = trains._route_for_board(by_line, "12", "PARQUE OESTE", "LORANCA")
    assert (r1.id, r2.id) == ("12:12-1", "12:12-2")


def _loop_by_line(line):
    routes = trains.load_routes()
    return {line: [routes[f"{line}:{line}-1"], routes[f"{line}:{line}-2"]]}


def _line6_label(route, k):
    """What Metro's Line 6 displays show at station k of `route`: "Lucero" on 6-1 and "Laguna" on 6-2, except
    at those two stations themselves (both of Lucero's platforms show Laguna, both of Laguna's Lucero)."""
    station = route.stations[k]
    if station in ("LUCERO", "LAGUNA"):
        return "Laguna" if station == "LUCERO" else "Lucero"
    return "Lucero" if route.id == "6:6-1" else "Laguna"


def test_line6_platforms_are_the_two_directions():
    by_line = _loop_by_line("6")
    pick = lambda station, dest, platform=None: trains._route_for_board(by_line, "6", station, dest, platform)  # noqa: E731
    # Real feed values (metro_latest 2026-10-27): platform 1 "Lucero", platform 2 "Laguna" at every other station.
    for station in ("OPORTO", "MONCLOA", "CUATRO CAMINOS", "LEGAZPI"):
        (r1, i1), (r2, i2) = pick(station, "LUCERO", "1"), pick(station, "LAGUNA", "2")
        assert (r1.id, r2.id) == ("6:6-1", "6:6-2")
        assert r1.stations[i1] == r2.stations[i2] == station
        assert pick(station, "LUCERO")[0].id == "6:6-1" and pick(station, "LAGUNA")[0].id == "6:6-2"  # no platform: the label
    # Where both platforms show the same label, the platform tells them apart.
    for station, dest in (("LUCERO", "LAGUNA"), ("LAGUNA", "LUCERO")):
        assert (pick(station, dest, "1")[0].id, pick(station, dest, "2")[0].id) == ("6:6-1", "6:6-2")
    by12 = _loop_by_line("12")
    assert [trains._route_for_board(by12, "12", "MANUELA MALASANA", "LORANCA", p)[0].id for p in ("1", "2")] == ["12:12-1", "12:12-2"]
    assert [trains._route_for_board(by12, "12", "LORANCA", "MANUELA MALASANA", p)[0].id for p in ("1", "2")] == ["12:12-1", "12:12-2"]


def test_a_line6_train_is_followed_round_the_loop_in_its_direction():
    """One train each way round Line 6, through Laguna (where the loop's coordinate wraps), with every board
    but Carpetana's (none in the feed): each poll shows each train once, on its own direction, moving on."""
    routes = trains.load_routes()
    now0 = 1_000_000.0
    seen = {"6:6-1": [], "6:6-2": []}
    for step in range(40):
        now = now0 + 30 * step
        boards = []
        for rid, platform in (("6:6-1", "1"), ("6:6-2", "2")):
            r = routes[rid]
            x = (r.total_s - 600 + 30 * step) % r.total_s  # 10 min before Laguna, then on past it
            for k in range(1, len(r.stations)):
                if r.stations[k] == "CARPETANA":
                    continue
                eta = (r.cum_s[k] - x) % r.total_s
                minutes = math.ceil(eta / 60)
                boards.append({"line": "6", "station_name": r.names[k], "platform": platform,
                               "destination": _line6_label(r, k), "next_min": minutes, "following_min": None,
                               "issued_at": now - (minutes * 60 - eta)})
        est = trains.estimate_trains(boards, now)
        assert sorted(t["route"] for t in est) == ["6:6-1", "6:6-2"], step
        for t in est:
            seen[t["route"]].append(t["x"])
    for rid, xs in seen.items():
        total = routes[rid].total_s
        steps = [(b - a) % total for a, b in zip(xs, xs[1:])]
        assert all(0 <= s <= 60 for s in steps), (rid, steps)  # never backwards, never a jump
        assert xs[0] > xs[-1]  # wrapped round at Laguna


def test_one_train_seen_by_many_boards_is_one_marker():
    route = trains.load_routes()["1:VALDECARROS"]
    i = route.stations.index("SOL")
    now = 1_000_000.0
    # A train 30 s from Sol: Sol shows 0-1 min, the next stations show it further away.
    boards = []
    for k, minutes in ((i, 1), (i + 1, 3), (i + 2, 5)):
        boards.append({"line": "1", "station_name": route.names[k], "destination": "Valdecarros",
                       "next_min": minutes, "following_min": None, "issued_at": now - 30})
    found = [t for t in trains.estimate_trains(boards, now) if t["route"] == route.id]
    assert len(found) == 1 and found[0]["next_station"] == i


def _board_at(route, k, eta, now):
    """A board at station k of `route` whose nearest train is `eta` seconds away, shown in `proximo`:
    whole minutes rounded up, issued early enough to land on `eta`."""
    minutes = math.ceil(eta / 60)
    return {"line": route.line, "station_name": route.names[k], "destination": route.destination,
            "next_min": minutes, "following_min": None, "issued_at": now - (minutes * 60 - eta)}


def test_siguiente_is_the_nearest_train_while_proximo_is_blank():
    route = trains.load_routes()["1:VALDECARROS"]
    i = route.stations.index("SOL")
    now = 1_000_000.0
    in_proximo = _board_at(route, i, 40, now)
    in_siguiente = {**in_proximo, "next_min": None, "following_min": in_proximo["next_min"]}
    expected = trains.estimate_trains([in_proximo], now)
    assert len(expected) == 1
    assert trains.estimate_trains([in_siguiente], now) == expected
    assert trains.estimate_trains([{**in_proximo, "following_min": 5}], now) == expected  # proximo wins
    assert trains.estimate_trains([{**in_proximo, "next_min": None}], now) == []  # nothing shown


def test_two_boards_a_minute_and_a_half_apart_report_one_train():
    route = trains.load_routes()["1:VALDECARROS"]
    i = route.stations.index("SOL")
    run = route.cum_s[i + 1] - route.cum_s[i]
    assert run >= 80
    now = 1_000_000.0
    # Sol puts the train 30 s out; the next board, with its own whole-minute error, 100 s further on.
    boards = [_board_at(route, i, 30, now), _board_at(route, i + 1, run - 70, now)]
    assert len([t for t in trains.estimate_trains(boards, now) if t["route"] == route.id]) == 1
    # Boards three stations apart are different trains.
    assert route.cum_s[i + 3] - route.cum_s[i] > 2 * trains.SAME_TRAIN_S
    boards = [_board_at(route, i, 30, now), _board_at(route, i + 3, 30, now)]
    assert len([t for t in trains.estimate_trains(boards, now) if t["route"] == route.id]) == 2


def test_board_covers_the_stations_upstream_that_have_no_board():
    # Line 10 towards Puerta del Sur: Santiago Bernabéu has no board in Metro's feed, so Nuevos
    # Ministerios' nearest train can be anywhere back to Cuzco.
    route = trains.load_routes()["10:PUERTA_DEL_SUR"]
    cuzco, bernabeu, nm = (route.stations.index(s) for s in ("CUZCO", "SANTIAGO BERNABEU", "NUEVOS MINISTERIOS"))
    assert (cuzco, bernabeu) == (nm - 2, nm - 1)
    now = 1_000_000.0
    from_nm = lambda boards: [t for t in trains.estimate_trains(boards, now) if t["route"] == route.id and t["next_station"] == nm]  # noqa: E731
    span = route.cum_s[nm] - route.cum_s[cuzco]
    eta = span - 10  # between Cuzco and Santiago Bernabéu: further than one hop from Nuevos Ministerios
    assert eta > route.cum_s[nm] - route.cum_s[bernabeu] + trains.SEGMENT_SLACK_S
    found = from_nm([_board_at(route, nm, eta, now)])
    assert len(found) == 1 and route.cum_s[cuzco] <= found[0]["x"] < route.cum_s[bernabeu]
    # Were there a board at Santiago Bernabéu, it would report that train, not Nuevos Ministerios.
    assert from_nm([_board_at(route, nm, eta, now), _board_at(route, bernabeu, 200, now)]) == []
    # Cuzco's board covers the trains before Cuzco, so the stretch ends there.
    beyond = span + trains.SEGMENT_SLACK_S + 20
    assert len(from_nm([_board_at(route, nm, beyond, now)])) == 1
    assert from_nm([_board_at(route, nm, beyond, now), _board_at(route, cuzco, 30, now)]) == []


@pytest.mark.parametrize("line, station, label, other_label, comes_from", [
    # Puerta de Arganda: "Arganda del Rey" (platform 1) shows the 9B trains, which arrive from Rivas Urbanizaciones;
    # "Paco de Lucía" (platform 2) the trunk trains, which arrive from San Cipriano and turn back.
    ("9", "PUERTA DE ARGANDA", "Arganda del Rey", "Paco de Lucía", ("RIVAS URBANIZACIONES", "SAN CIPRIANO")),
    ("7", "ESTADIO METROPOLITANO", "Pitis", "Hospital del Henares", ("LAS MUSAS", "BARRIO DEL PUERTO")),
    ("10", "TRES OLIVOS", "Hospital Infanta Sofía", "Puerta del Sur", ("MONTECARMELO", "FUENCARRAL")),
])
def test_a_board_where_trains_change_shows_trains_on_the_other_track(line, station, label, other_label, comes_from):
    """Each platform where trains change serves one section: its trains arrive on it and leave from it. The board
    labelled with a direction counts down to trains that leave that way, so they approach on the other direction's
    route; drawing them on the hop into the station along the label's route put them on the other section's track."""
    routes = trains.load_routes()
    now = 1_000_000.0
    for lab, prev in ((label, comes_from[0]), (other_label, comes_from[1])):
        board = {"line": line, "station_name": station.title(), "destination": lab, "next_min": 1,
                 "following_min": None, "issued_at": now - 30}
        found = trains.estimate_trains([board], now)
        assert len(found) == 1, (lab, found)
        r = routes[found[0]["route"]]
        k = found[0]["next_station"]
        assert r.stations[k] == station and r.stations[k - 1] == prev, (lab, r.id, r.stations[k - 1])
        assert k in r.section_breaks
        assert r.cum_s[k - 1] <= found[0]["x"] <= r.cum_s[k]


def test_calibration_times_the_hop_into_a_break_with_the_arriving_trains():
    """San Cipriano -> Puerta de Arganda is timed by the trunk trains, which show on the "Paco de Lucía" board there,
    not by the 9B trains the "Arganda del Rey" board shows."""
    snaps = []
    for k in range(trains.MIN_SAMPLES):
        now = 1_000_000.0 + 1000 * k
        b = lambda st, dest, eta: {"line": "9", "station_name": st, "destination": dest, "next_min": 1,  # noqa: E731
                                   "following_min": None, "issued_at": now - 60 + eta}
        snaps.append((now, [b("San Cipriano", "Arganda del Rey", 0), b("Puerta de Arganda", "Paco de Lucía", 140),
                            b("Puerta de Arganda", "Arganda del Rey", 40)]))
    got = trains.calibrate(snaps)
    fwd = trains._load_routes_uncalibrated()["9:ARGANDA_DEL_REY"]
    i = fwd.stations.index("PUERTA DE ARGANDA")
    assert got["9:ARGANDA_DEL_REY"]["runs"][str(i)] == 140.0


def test_estimates_from_real_capture_are_plausible():
    boards = parse_boards(FIXTURE.read_bytes())
    now = max(b["issued_at"] for b in boards)
    est = trains.estimate_trains(boards, now)
    routes = trains.load_routes()
    assert 30 <= len(est) <= 120
    for t in est:
        r = routes[t["route"]]
        assert 0 <= t["x"] <= r.total_s


def test_same_name_stations_stay_separate():
    from madridsim.gtfs.network import load_network, station_key

    net = load_network()
    alc, parla = net.stations["REYES CATOLICOS"], net.stations[station_key("metro_ligero", "Reyes Católicos")]
    assert alc is not parla and abs(alc.lat - parla.lat) > 0.2


def test_station_dots_sit_on_their_lines():
    points, paths = trains.station_points(), trains.line_paths()
    for station, by_line in points.items():
        for line, (lat, lon) in by_line.items():
            ends = [p for seg in paths[line] for p in (seg[0], seg[-1])]
            nearest = min(abs(lat - a) + abs(lon - b) for a, b in ends)
            assert nearest < 0.0003, (station, line)  # ~30 m (sections meet slightly apart)


def test_every_exit_maps_to_a_station():
    from madridsim.gtfs.network import load_exits

    exits, rejected = load_exits()
    # Only the underground links, and the passages and lifts inside that CRTM lists as accesses (network.internal_access;
    # 767 street exits since the doors into other buildings, INTERNAL_BY_STATION, joined them on 11 Nov 2026)
    assert len(exits) > 760 and all(r.get("link") or r.get("internal") for r in rejected)


def test_underground_links_are_interchanges_not_exits():
    from datetime import date

    from madridsim.gtfs.network import load_exits, station_links
    from madridsim.routing.model import get_model

    exits, _ = load_exits()
    assert not [e for e in exits if "ficticio" in e["name"].lower() or "utm" in e["name"].lower()]
    assert station_links() == [("ACACIAS", "EMBAJADORES"), ("NOVICIADO", "PLAZA DE ESPANA")]
    m = get_model(date(2026, 10, 22))
    kinds = {b: kind for b, _, kind, _ in m.footpaths["M:NOVICIADO|2"]}
    assert kinds.get("M:PLAZA DE ESPANA|3") == "interchange"


def test_merged_gap_flagged_from_neighbouring_station():
    from madridsim.analysis.headways import flag_merged

    route = trains.load_routes()["1:VALDECARROS"]
    i = route.stations.index("TRIBUNAL")
    run = route.cum_s[i] - route.cum_s[i - 1]
    prev_name, here = route.names[i - 1], route.names[i]
    rec = lambda name, at, hw: {"line": "1", "station_name": name, "destination": "Valdecarros", "arrived_at": at, "headway_s": hw}  # noqa: E731
    records = [
        rec(here, 1000.0, None), rec(here, 1480.0, 480.0),  # an 8-minute gap at Tribunal...
        rec(prev_name, 1240.0 - run, 240.0),  # ...but the station before saw a train due at Tribunal at 1240
        rec(here, 1720.0, 240.0),  # a normal 4-minute gap
    ]
    flags = [r["merged"] for r in flag_merged(records)]
    assert flags == [False, True, False, False]
