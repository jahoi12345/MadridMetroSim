"""What the planner knows about a trip's conditions beyond the timetable, read from the logger's database by the
server and handed to planner.plan / planner.evaluate: big events (routing/event_crowds.py), the weather
(routing/weather_walks.py) and live disruptions (routing/disruptions.py). Each part is optional; an empty
Conditions plans exactly as without."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Conditions:
    events: list = field(default_factory=list)
    weather: dict | None = None
    disruptions: list = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.events or self.weather or self.disruptions)


def load(conn, start_ts: float, now: float | None = None) -> Conditions:
    """The conditions of a plan starting at start_ts (now: the current time, for the weather's "current
    conditions within the hour" and the live disruptions)."""
    from madridsim.routing import disruptions, event_crowds, weather_walks

    c = Conditions()
    if conn is None:
        return c
    c.events = event_crowds.load(conn, start_ts, now)
    c.weather = weather_walks.load(conn, start_ts, now)
    c.disruptions = disruptions.load(conn, start_ts, now)
    return c
