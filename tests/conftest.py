import pytest

from madridsim import config
from madridsim.routing import measured


@pytest.fixture(autouse=True)
def no_measured_headways(monkeypatch):
    """Tests plan with the published headways, whatever the logger has recorded on this machine."""
    monkeypatch.setattr(measured, "current", lambda: {"built_at": 0.0, "cells": {}})


@pytest.fixture(autouse=True)
def scorecard_in_tmp(tmp_path, monkeypatch):
    """Plans served during tests go to a scratch scorecard, never data/scorecard.sqlite."""
    monkeypatch.setenv("MADRIDSIM_SCORECARD", str(tmp_path / "scorecard.sqlite"))


def _write(path, *lines):
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


@pytest.fixture
def emt_feed(tmp_path, monkeypatch):
    """A tiny EMT GTFS feed in tmp_path that config.GTFS_DIR points at.

    Line 1 is route 001 but the line named 001 is route 361 (as in the real feed); three line-27 trips repeat
    one band; the 27's Saturday and the dated service XX (added on 2026-11-07) have their own bands."""
    from madridsim.api import server
    from madridsim.gtfs import emt_schedule

    feed = tmp_path / "emt"
    feed.mkdir()
    blue = "0178BC,FFFFFF"
    _write(feed / "routes.txt",
           "route_id,agency_id,route_short_name,route_long_name,route_desc,route_type,route_url,route_color,route_text_color",
           f"001,EMT,1,Plaza de Cristo Rey - Prosperidad,,3,,{blue}",
           f"361,EMT,001,Estacion de Atocha - Moncloa,,3,,{blue}",
           f"027,EMT,27,Glorieta de Embajadores - Plaza de Castilla,,3,,{blue}",
           f"067,EMT,67,Barrio Peñagrande - Cuatro Caminos,,3,,{blue}")
    _write(feed / "trips.txt",
           "route_id,service_id,trip_id,trip_headsign,direction_id",
           "001,LA,T1,Cristo Rey,1", "361,LA,T001,Moncloa,0", "361,LA,T001b,Estacion Atocha,1",
           "027,LA,T27a,Plaza Castilla,1", "027,LA,T27b,Plaza Castilla,1", "027,LA,T27c,Plaza Castilla,1",
           "027,LA,T27n,Castilla Norte,1",
           "027,LA,TA,Argüelles,0", "027,SA,S27,Plaza Castilla,1", "027,XX,X27,Argüelles,0",
           "067,LA,T67,Bo Penagrande,1")
    _write(feed / "frequencies.txt",
           "trip_id,start_time,end_time,headway_secs",
           "T1,7:00:00,7:59:59,960", "T001,7:00:00,7:59:59,480", "T001b,7:00:00,7:59:59,540",
           "T27a,7:00:00,11:59:59,360", "T27a,24:00:00,25:59:59,1800",
           "T27b,7:00:00,11:59:59,360", "T27c,7:00:00,11:59:59,360", "T27n,7:00:00,11:59:59,600",
           "TA,7:00:00,11:59:59,420", "S27,7:00:00,11:59:59,720", "X27,9:00:00,9:59:59,600",
           "T67,7:00:00,11:59:59,480")
    _write(feed / "calendar.txt",
           "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date",
           "LA,1,1,1,1,1,0,0,20260101,20261231", "SA,0,0,0,0,0,1,0,20260101,20261231")
    _write(feed / "calendar_dates.txt", "service_id,date,exception_type", "XX,20261107,1")
    _write(feed / "stops.txt",
           "stop_id,stop_name,stop_lat,stop_lon",
           "S1,Plaza de Castilla,40.4660,-3.6890", "S2,Embajadores,40.4040,-3.7010")
    monkeypatch.setattr(config, "GTFS_DIR", tmp_path)
    caches = (emt_schedule.load_bands, emt_schedule.bus_line_info, emt_schedule._services_on, emt_schedule._headsigns,
              emt_schedule._direction, server._emt_stops)
    for cache in caches:
        cache.cache_clear()
    yield feed
    for cache in caches:
        cache.cache_clear()
