"""BiciMAD stations and their live counts (routing/bicimad.py), for maps and checking the feed.

    GET /api/bicimad/stations   {at, source ("logger" | "gbfs" | null), stations: [{id, name, lat, lon, capacity,
                                bikes, docks, can_rent, can_return}]}  (counts null when no live data)
"""

from __future__ import annotations

from fastapi import APIRouter

from madridsim.routing import bicimad

router = APIRouter()


@router.get("/api/bicimad/stations")
def bike_stations():
    avail = bicimad.availability()
    out = []
    for s in bicimad.stations():
        c = avail.counts.get(s.id) if avail else None
        out.append({"id": s.id, "name": s.name, "lat": s.lat, "lon": s.lon, "capacity": s.capacity,
                    "bikes": c.bikes if c else None, "docks": c.docks if c else None,
                    "can_rent": c.can_rent if c else None, "can_return": c.can_return if c else None})
    return {"at": avail.at if avail else None, "source": avail.source if avail else None, "stations": out}
