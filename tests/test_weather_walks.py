import sqlite3
from datetime import datetime

import pytest

from madridsim import config
from madridsim.routing import weather_walks as ww
from madridsim.routing.conditions import Conditions
from madridsim.routing.prefs import Prefs

needs_gtfs = pytest.mark.skipif(not (config.GTFS_DIR / "emt" / "trips.txt").exists(), reason="needs downloaded GTFS")
HOUR = datetime(2026, 11, 12, 18).timestamp()


def row(p=0.0, code=3, temp=15.0, point="centre", ts=HOUR, basis="forecast"):
    return {"point": point, "ts": ts, "temperature_c": temp, "precipitation_mm": p, "rain_mm": p, "weather_code": code,
            "wind_kmh": 5, "source": "forecast", "basis": basis}


def test_classify():
    assert ww.classify(row()) is None
    assert ww.classify(row(0.6, 61)) == "rain" and ww.classify(row(0.2, 80)) == "rain" and ww.classify(row(0.2, 3)) is None
    assert ww.classify(row(5.0, 63)) == "heavy_rain" and ww.classify(row(0.3, 73)) == "snow"
    assert ww.classify(row(temp=33)) == "heat" and ww.classify(row(temp=38)) == "extreme_heat"


def _db():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE weather_hourly (point, ts, temperature_c, precipitation_mm, rain_mm, weather_code, wind_kmh, source, updated_at)")
    for pt in ("centre", "north", "south"):
        conn.execute("INSERT INTO weather_hourly VALUES (?,?,?,?,?,?,?,?,?)", (pt, HOUR, 14.0, 3.0, 3.0, 63, 10.0, "forecast", 0))
    return conn


def test_forecast_for_the_trip_hour_else_current_within_the_hour():
    conn = _db()
    got = ww.load(conn, HOUR + 1200, now=HOUR - 5 * 3600)
    assert got["centre"]["basis"] == "forecast" and got["north"]["precipitation_mm"] == 3.0
    cur = ww.load(conn, HOUR + 3600 + 600, now=HOUR + 3600)  # no row for 19:00, leaving within the hour
    assert cur["centre"]["basis"] == "current"
    assert ww.load(conn, HOUR + 5 * 3600, now=HOUR) is None  # later, nothing logged: nothing applies
    assert ww.load(None, HOUR) is None
    conn.execute("UPDATE weather_hourly SET source = 'archive'")
    assert ww.load(conn, HOUR, now=HOUR + 86400)["south"]["basis"] == "observed"


def test_rain_slows_walks_and_penalizes_walking_outside():
    wx = ww.at({"centre": row(3.0, 63)}, 40.42, -3.70)
    assert wx["kind"] == "rain" and wx["walk_factor"] == 0.95
    p = ww.adjust_prefs(None, wx)
    assert p.walk_speed == pytest.approx(1.30 * 0.95)
    assert ww.adjust_prefs(Prefs(walk_speed=1.0, fewer_changes=True), wx).fewer_changes
    assert ww.adjust_prefs(None, None) is None
    it = {"legs": [{"type": "walk", "seconds": 600, "entry_s": 60}, {"type": "transfer", "kind": "interchange", "seconds": 120},
                   {"type": "transfer", "kind": "walk", "seconds": 240}, {"type": "walk", "seconds": 300}]}
    ww.annotate(it, wx)
    assert it["weather_walk"]["minutes"] == 18.0 and it["context_penalty_min"] == 9.0
    note = ww.service_note({**wx, "basis": "forecast"})[0]
    assert note["kind"] == "weather" and note["text"].startswith("Raining (3.0 mm/h, forecast for 18:00): options with less walking first")
    assert ww.at({"centre": row()}, 40.42, -3.70) is None


@needs_gtfs
def test_plan_in_heavy_rain_ranks_less_walking_first():
    from madridsim.routing.planner import plan
    o, d = (40.4169, -3.7035), (40.4450, -3.6920)
    dry = plan(*o, *d, HOUR, runs=200)
    wet = plan(*o, *d, HOUR, runs=200, conditions=Conditions(weather={"centre": row(6.0, 65)}))
    assert wet["service_notes"][-1]["kind"] == "weather" and "prefs" not in wet
    assert all("weather_walk" in it for it in wet["itineraries"])
    # the same walks take longer, and the first option walks no further than in dry weather
    assert wet["itineraries"][0]["walk_m"] <= dry["itineraries"][0]["walk_m"]
