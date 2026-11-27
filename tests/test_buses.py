import time

from fastapi.testclient import TestClient

from madridsim import config
from madridsim.logger import store
from madridsim.logger.emt import arrival_rows


def test_arrival_rows_keep_bus_position():
    body = {"data": [{"Arrive": [{"line": "14", "destination": "CONDE DE CASAL", "bus": 5574, "estimateArrive": 120,
                                  "DistanceBus": 400, "geometry": {"type": "Point", "coordinates": [-3.6944, 40.4150]}}]}]}
    (row,) = arrival_rows(1, 1000.0, "77", body)
    assert row[-2:] == (40.4150, -3.6944)


def test_buses_endpoint_latest_position_per_bus(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.sqlite")
    conn = store.connect(config.DB_PATH)
    now = time.time()
    rows = [  # bus 1 seen by two stops; the later report wins. Bus 2's report is too old.
        (1, now - 60, "77", "14", "A", "1", 300, 900, 40.41, -3.69),
        (2, now - 20, "78", "14", "A", "1", 60, 200, 40.42, -3.68),
        (3, now - 600, "78", "27", "B", "2", 30, 100, 40.43, -3.67),
        (2, now - 20, "78", "27", "B", None, 999999, None, None, None),  # no estimate: ignored
    ]
    conn.executemany("INSERT INTO emt_arrivals (poll_id, polled_at, stop_id, line, destination, bus_id, estimate_s,"
                     " distance_m, lat, lon) VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    from madridsim.api.server import app

    data = TestClient(app).get("/api/buses").json()
    assert [(b["bus"], b["lat"], b["stop_id"]) for b in data["buses"]] == [("1", 40.42, "78")]
    assert data["polled_stops"] == 2


def test_simplify_drops_points_on_the_line_and_keeps_corners():
    from madridsim.gtfs.bus_lines import simplify

    line = [(40.0, -3.7), (40.0, -3.699), (40.0, -3.698), (40.001, -3.698)]
    assert simplify(line) == [(40.0, -3.7), (40.0, -3.698), (40.001, -3.698)]


def test_bus_lines_endpoint_reads_shapes_per_direction(tmp_path, monkeypatch):
    from madridsim.gtfs.bus_lines import load_bus_lines

    emt = tmp_path / "emt"
    emt.mkdir()
    (emt / "routes.txt").write_text("route_id,route_short_name,route_long_name,route_color\n"
                                    "001,1,Cristo Rey - Prosperidad,0178BC\n")
    (emt / "trips.txt").write_text("route_id,trip_id,trip_headsign,shape_id\n"
                                   "001,a1,Prosperidad,001_A\n001,a2,Prosperidad,001_A\n001,b1,Cristo Rey,001_B\n")
    (emt / "shapes.txt").write_text("shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence\n"
                                    "001_A,40.0,-3.70,2\n001_A,40.0,-3.71,1\n001_A,40.0,-3.69,3\n"  # out of order, collinear
                                    "001_B,40.0,-3.69,1\n001_B,40.001,-3.69,2\n")
    monkeypatch.setattr(config, "GTFS_DIR", tmp_path)
    load_bus_lines.cache_clear()
    try:
        from madridsim.api.server import app

        (line,) = TestClient(app).get("/api/bus-lines").json()["lines"]
    finally:
        load_bus_lines.cache_clear()
    assert (line["line"], line["name"], line["color"]) == ("1", "Cristo Rey - Prosperidad", "#0178BC")
    assert [(d["to"], d["path"]) for d in line["dirs"]] == [
        ("Prosperidad", [[40.0, -3.71], [40.0, -3.69]]),  # sorted by sequence, middle point thinned away
        ("Cristo Rey", [[40.0, -3.69], [40.001, -3.69]]),
    ]
