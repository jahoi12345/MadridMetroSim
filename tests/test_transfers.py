import json

import pytest

from madridsim.routing import transfers


@pytest.fixture(scope="module")
def table():
    return json.loads(transfers.EXIT_TIMES.read_text())["stations"]


def test_other_modes_keep_flat_defaults():
    assert transfers.entry_seconds("emt") == 0
    # Delicias has no walking graph drawing the Cercanias platforms, and Cercanias has no layers: the flat guess.
    assert transfers.entry_seconds("cercanias", "DELICIAS", "C1") == transfers.ENTRY_S["cercanias"]
    assert transfers.entry_seconds("cercanias", None, "C3") == transfers.ENTRY_S["cercanias"]


def test_unknown_metro_station_falls_back_to_flat_default():
    assert transfers.entry_seconds("metro") == transfers.ENTRY_S["metro"]
    assert transfers.entry_seconds("metro", "NO SUCH STATION", "1") == transfers.ENTRY_S["metro"]


def test_exit_by_position_and_name(table):
    row = next(r for r in table["CUATRO CAMINOS"]["lines"]["6"] if r["exit"] == "Santa Engracia")
    assert row["source"] == "graph"
    exit_ = (row["lat"] + 0.0001, row["lon"], "Santa Engracia")  # about 11 m away: still that exit
    assert transfers.entry_seconds("metro", "CUATRO CAMINOS", "6", exit_) == row["seconds"]
    assert transfers.entry_seconds("metro", "CUATRO CAMINOS", "6", "Santa Engracia") == row["seconds"]


def test_without_exit_uses_the_middle_exit_time(table):
    times = sorted(r["seconds"] for r in table["TRIBUNAL"]["lines"]["10"])
    assert transfers.entry_seconds("metro", "TRIBUNAL", "10") == times[len(times) // 2]
    # An exit the table doesn't know (e.g. the station point used when CRTM lists no exits): the same.
    assert transfers.entry_seconds("metro", "TRIBUNAL", "10", (40.0, -3.0, "station")) == times[len(times) // 2]


def test_deep_line_takes_longer_than_shallow_one_at_the_same_exit():
    # Cuatro Caminos: Line 6 is about 49 m down, Line 1 about 8 m.
    assert transfers.entry_seconds("metro", "CUATRO CAMINOS", "6", "Santa Engracia") > \
        2 * transfers.entry_seconds("metro", "CUATRO CAMINOS", "1", "Santa Engracia")


def test_every_metro_station_with_exits_has_times(table):
    from madridsim.gtfs.network import load_exits, load_network
    net = load_network()
    with_exits = {e["station_key"] for e in load_exits()[0]}
    metro = {k for k, s in net.stations.items() if any(not l.startswith("ML") for l in s.lines)}
    missing = sorted((metro & with_exits) - set(table))
    assert not missing, missing


def test_cercanias_exit_from_a_walking_graph(table):
    # Principe Pio's graph draws the Cercanias platforms; Cercanias stops' lines ("C10") all read line "C".
    row = next(r for r in table["PRINCIPE PIO"]["lines"]["C"] if r["exit"] == "Arcadas")
    assert row["source"] == "graph"
    assert transfers.entry_seconds("cercanias", "PRINCIPE PIO", "C10", (row["lat"], row["lon"], "Arcadas")) == row["seconds"]
    assert transfers.entry_seconds("cercanias", "PRINCIPE PIO", "C1", "Arcadas") == row["seconds"]
    # Through the stop's own point (Renfe's own entrances, in no layer): the flat guess, not a graph time.
    assert transfers.entry_seconds("cercanias", "PRINCIPE PIO", "C10", (40.42, -3.72, transfers.STOP_LABEL)) == 90
    assert "C" not in table["DELICIAS"]["lines"] and all(r["source"] == "graph" for t in table.values() for r in t["lines"].get("C", ()))
    # The big interchanges' graphs draw their Renfe platforms too (Albert's Sol and Nuevos Ministerios models, the
    # Chamartin drawing's underpasses).
    for key in ("SOL", "NUEVOS MINISTERIOS", "CHAMARTIN"):
        assert table[key]["lines"]["C"] and {"C"} < set(table[key]["changes"])


INSIDE_NAMES = ("Correspondencia RENFE", "Correspondencia L8-RENFE", "Correspondencia Autobuses", "  correspondencia renfe",
                "Ascensor no acceso independiente")


def test_passages_inside_are_no_street_exits(table):
    # CRTM lists passages into the Renfe station or a bus interchange, and a lift reached from inside another
    # building, among the accesses: the router never walks to or from them as a way in from the street.
    from madridsim.gtfs.network import internal_access, load_exits

    assert all(internal_access(n) for n in INSIDE_NAMES)
    assert not any(internal_access(n) for n in ("RENFE", "Acceso RENFE", "Ascensor exterior RENFE", "Edificio acceso RENFE - "
                                                "Arcadas Nuevos Ministerios", "Terminal Autobús - RENFE", "Autobuses"))
    inside = [(k, l, r["exit"]) for k, t in table.items() for l, rows in t["lines"].items() for r in rows
              if internal_access(r["exit"])]
    assert not inside, inside
    street, rejected = load_exits()
    assert not [e for e in street if internal_access(e["name"])]
    assert {"Correspondencia RENFE", "Ascensor no acceso independiente"} <= {r["exit"] for r in rejected if r.get("internal")}
    # Every station and line keeps a street exit.
    assert all(rows for t in table.values() for rows in t["lines"].values())
    # Metro to Cercanias changes are timed platform to platform on the walking graphs, without them.
    for key, a in (("NUEVOS MINISTERIOS", "10"), ("PRINCIPE PIO", "6"), ("PUERTA DE ARGANDA", "9")):
        assert table[key]["changes"][a]["C"]["seconds"] < 300


def test_puerta_de_arganda_bus_terminal_doors_are_the_graph_entrance(table):
    # CRTM's "Terminal Autobús - RENFE" and "Terminal de Autobuses" are one doorway, 5 m apart; the drawing has
    # it once, as "Terminal de Autobuses" (build_exit_times.EXIT_ALIASES): neither is a cheaper CRTM guess.
    for line in ("9", "C"):
        rows = {r["exit"]: r for r in table["PUERTA DE ARGANDA"]["lines"][line]}
        assert set(rows) == {"Terminal de Autobuses", "Terminal Autobús - RENFE"}
        assert all(r["source"] == "graph" for r in rows.values())
        assert rows["Terminal Autobús - RENFE"]["seconds"] == rows["Terminal de Autobuses"]["seconds"]
        # The lift "no acceso independiente" is reached through that door: its step-free route is the door's.
        assert all(r["stepfree"]["via"] == "Ascensor no acceso independiente" and r["stepfree"]["how"] == "lift"
                   for r in rows.values())
    assert table["PUERTA DE ARGANDA"]["crtm_accessible"] == 1


def test_metro_ligero_exits(table):
    # Fuente de la Mora: an underground ML1 stop with exits on two streets, from the CRTM layers.
    rows = {r["exit"]: r for r in table["FUENTE DE LA MORA"]["lines"]["ML1"]}
    assert {r["source"] for r in rows.values()} == {"crtm"}
    far, near = rows["Avda. Fuente de la Mora"], rows["Camino Fuente de la Mora"]
    assert transfers.entry_seconds("metro_ligero", "FUENTE DE LA MORA", "ML1", "Camino Fuente de la Mora") == near["seconds"]
    assert near["seconds"] < far["seconds"]
    # Pinar de Chamartin's graph draws ML1: graph times there.
    assert {r["source"] for r in table["PINAR DE CHAMARTIN"]["lines"]["ML1"]} == {"graph"}
    # A surface stop is a way in itself; one without exits in the table keeps the flat default.
    assert transfers.surface_stop("metro_ligero", "ANTONIO SAURA", "ML1")
    assert not transfers.surface_stop("metro_ligero", "FUENTE DE LA MORA", "ML1")
    assert transfers.entry_seconds("metro_ligero", "CIUDAD DEL CINE", "ML3") == transfers.ENTRY_S["metro_ligero"]


@pytest.mark.parametrize("station,a,b", [("MONCLOA", "3", "6"), ("MONCLOA", "6", "3"),
                                         ("AVENIDA DE AMERICA", "4", "9"), ("SOL", "1", "3")])
def test_line_change_from_the_walking_graph(table, station, a, b):
    change = table[station]["changes"][a][b]
    got = transfers.metro_interchange_seconds(station, a, b)
    assert got == change["seconds"] and change["min"] <= got <= change["max"]
    assert got != transfers.METRO_INTERCHANGE_S


def test_line_change_times_are_plausible(table):
    # Moncloa's Lines 3 and 6 are stacked a floor apart; Cuatro Caminos' Line 6 is about 40 m below Line 1.
    assert transfers.metro_interchange_seconds("MONCLOA", "6", "3") < 120
    assert transfers.metro_interchange_seconds("CUATRO CAMINOS", "1", "6") > 240
    # Nuevos Ministerios: Lines 8 and 10 share platforms, Line 6 is a long way off.
    assert transfers.metro_interchange_seconds("NUEVOS MINISTERIOS", "10", "8") < \
        transfers.metro_interchange_seconds("NUEVOS MINISTERIOS", "6", "8")
    times = [c["seconds"] for t in table.values() for d in t.get("changes", {}).values() for c in d.values()]
    assert all(0 <= x <= 600 for x in times)


def test_every_metro_line_change_has_a_graph(table):
    from madridsim.gtfs.network import load_network
    missing = []
    for k, st in load_network().stations.items():
        metro = sorted(l for l in st.lines if not l.startswith("ML"))
        missing += [(k, a, b) for a in metro for b in metro if a != b and b not in table.get(k, {}).get("changes", {}).get(a, {})]
    assert not missing, missing


def test_line_change_fallbacks():
    # No graph covers Noviciado's passage to Plaza de Espana: the flat default.
    assert transfers.metro_interchange_seconds("NOVICIADO", "2", "3") == transfers.METRO_INTERCHANGE_S
    assert transfers.metro_interchange_seconds("NO SUCH STATION", "1", "2") == transfers.METRO_INTERCHANGE_S
    # Joined underground: Embajadores' graph also draws Acacias (Line 5).
    assert transfers.metro_interchange_seconds("ACACIAS", "5", "3") == transfers.metro_interchange_seconds("EMBAJADORES", "5", "3")
    # Las Tablas has no graph: Line 10 to Metro Ligero 1 goes up to a shared street exit (not a lift) and down.
    got = transfers.interchange_seconds("LAS TABLAS", "metro", "10", "metro_ligero", "ML1")
    assert transfers.entry_seconds("metro", "LAS TABLAS", "10", "Palas de Rey") <= got < transfers.METRO_INTERCHANGE_S


def test_cross_mode_changes_from_graphs():
    assert transfers.interchange_seconds("PRINCIPE PIO", "cercanias", "C10", "metro", "6") < 120
    assert transfers.interchange_seconds("COLONIA JARDIN", "metro_ligero", "ML2", "metro_ligero", "ML3") == 0  # one platform
    assert transfers.interchange_seconds("PINAR DE CHAMARTIN", "metro", "1", "metro_ligero", "ML1") < 150


def test_rail_stops_join_their_station():
    from datetime import date

    from madridsim.routing.model import get_model

    m = get_model(date(2026, 10, 22))
    pio = next(s for s in m.stops.values() if s.mode == "cercanias" and s.name == "Madrid-Príncipe Pío")
    assert pio.station_key == "PRINCIPE PIO"
    assert pio.access[0][2] == transfers.STOP_LABEL and "Arcadas" in {a[2] for a in pio.access}
    assert len(pio.hours) == len(pio.access)
    ix = {b: (sec, kind) for b, sec, kind, _ in m.footpaths[pio.id]}
    assert ix["M:PRINCIPE PIO|6"] == (transfers.interchange_seconds("PRINCIPE PIO", "cercanias", "C", "metro", "6"), "interchange")
    # An underground Metro Ligero stop is entered through its exits only, a surface one also at the stop.
    fdm = next(s for s in m.stops.values() if s.mode == "metro_ligero" and s.station_key == "FUENTE DE LA MORA")
    assert transfers.STOP_LABEL not in {a[2] for a in fdm.access} and len(fdm.access) >= 2
    saura = next(s for s in m.stops.values() if s.mode == "metro_ligero" and s.station_key == "ANTONIO SAURA")
    assert saura.access[0][2] == transfers.STOP_LABEL
    # Delicias' Cercanias isn't drawn: still a lone point, changing to the Metro on the street.
    dl = next(s for s in m.stops.values() if s.mode == "cercanias" and s.name == "Delicias")
    assert dl.station_key is None and any(kind == "walk" for b, _, kind, _ in m.footpaths[dl.id] if b.startswith("M:DELICIAS|"))
    # Sol's is (Albert's model): it joins the station and changes inside it.
    sol = next(s for s in m.stops.values() if s.mode == "cercanias" and s.name == "Sol")
    ix = {b: (sec, kind) for b, sec, kind, _ in m.footpaths[sol.id]}
    assert sol.station_key == "SOL" and ix["M:SOL|1"] == (transfers.interchange_seconds("SOL", "cercanias", "C", "metro", "1"), "interchange")


def test_section_change_is_at_least_a_walk_across():
    # Puerta de Arganda: 9A and 9B stop at the two faces of one island, timed alike from every exit.
    from madridsim.routing import transfers
    assert transfers.section_change_seconds("PUERTA DE ARGANDA", "9", "9A", "9B") == transfers.SECTION_CHANGE_MIN_S
