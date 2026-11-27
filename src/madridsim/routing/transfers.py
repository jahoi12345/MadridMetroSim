"""Station access and transfer times: the single place the router (and the Monte Carlo model) asks
"how long does it take to get from the street to a platform" or "from one line's platform to another".

Both come from exit_times.json (built by scripts/build_exit_times.py; docs/transfer_times.md).
- Street to platform, per station, line and exit: Metro and Metro Ligero from the station's walking graph where
  it has one, else an estimate from the CRTM layers; Cercanias only where a walking graph draws its platforms
  (line "C"). Anything else uses the flat defaults below.
- Platform to platform, per station and pair of lines (any modes): from the station's walking graph. Without
  one, a change between modes goes out through an exit both use and back in; a Metro line change keeps the
  flat default.
"""

import json
import math
from functools import lru_cache
from pathlib import Path

# Street (an exit) to platform, by mode, where the table has no time. Metro platforms are typically 1-3
# levels down; most Metro Ligero stops are on the street. Cercanias has no layers of its own (no exits,
# no depths), so its stations without a walking graph keep this guess.
ENTRY_S = {"metro": 90, "metro_ligero": 30, "cercanias": 90, "emt": 0}

# Walking from one Metro line's platform to another's inside the same station, where no walking graph
# covers both lines (every interchange station has one; Noviciado - Plaza de Espana's passage doesn't).
METRO_INTERCHANGE_S = 240

# Walking between separate stops (bus stop to bus stop, bus stop to a station exit, ...).
WALK_SPEED_MS = 1.3
STREET_DETOUR = 1.3  # crow-fly distance -> street distance, when no street network path is used
MAX_TRANSFER_WALK_M = 350


EXIT_TIMES = Path(__file__).with_name("exit_times.json")
EXIT_MATCH_M = 60  # an exit of the same name this close is the one the table means
STOP_LABEL = "stop"  # Stop.access label of a stop's own location (not one of its station's exits)


@lru_cache(maxsize=1)
def _exit_times() -> dict:
    try:
        return json.loads(EXIT_TIMES.read_text())["stations"]
    except (OSError, ValueError, KeyError):
        return {}


def table_line(mode: str, line: str | None) -> str | None:
    """The table's name for a stop's line: Cercanias stops are "C" (a stop serves several lines, and the
    walking graphs draw the platforms, not the lines); Metro and Metro Ligero lines as they are ("ML2")."""
    return "C" if mode == "cercanias" else line


def _rows(mode: str, station_key: str | None, line: str | None, section: str | None = None) -> list[dict]:
    """The table's exit rows for a line at a station. `section`: a CRTM section code ("7b", "9B") of a line whose
    trains change at the station (Estadio Metropolitano, Puerta de Arganda): each section's platform has its own
    times (`sections`); a station or section without them uses the line's."""
    if not station_key or mode not in ("metro", "metro_ligero", "cercanias"):
        return []
    table = _exit_times().get(station_key, {})
    if section and (rows := table.get("sections", {}).get(table_line(mode, line), {}).get(section)):
        return rows
    return table.get("lines", {}).get(table_line(mode, line)) or []


def has_section(station_key: str | None, line: str | None, section: str | None) -> bool:
    """Does the table time this section's platform at this station on its own (`_rows`)?"""
    return bool(station_key and section and _exit_times().get(station_key, {}).get("sections", {}).get(line, {}).get(section))


def section_change_seconds(station_key: str, line: str, a: str | None, b: str | None) -> float:
    """From one section's platform to the other's at a station where trains change (a or b None: the line's
    platform): how much further one is than the other from an exit both use, the least over the exits, and at
    least SECTION_CHANGE_MIN_S. The table has no platform-to-platform time for these; where the two are timed
    alike they are the two faces of one island (Puerta de Arganda: 9A and 9B), so it's a walk across."""
    ra, rb = _rows("metro", station_key, line, a), _rows("metro", station_key, line, b)
    gaps = [abs(x["seconds"] - y["seconds"]) for x in ra for y in rb if x["exit"] == y["exit"]]
    return float(max(min(gaps) if gaps else 0.0, SECTION_CHANGE_MIN_S))


SECTION_CHANGE_MIN_S = 30  # across an island platform to the other section's train: a few metres and the doors


def _metres(r: dict, lat: float, lon: float) -> float:
    return math.hypot((r["lat"] - lat) * 111_320, (r["lon"] - lon) * 111_320 * math.cos(math.radians(lat)))


def exit_row(mode: str, station_key: str | None, line: str | None,
             exit: tuple[float, float, str] | str, section: str | None = None) -> dict | None:
    """The table's row for this exit ((lat, lon, name) as in Stop.access, or just the name), or None."""
    lat, lon, name = exit if isinstance(exit, tuple) else (None, None, exit)
    same = [r for r in _rows(mode, station_key, line, section) if r["exit"] == name]
    if lat is not None:
        same = sorted((r for r in same if _metres(r, lat, lon) <= EXIT_MATCH_M), key=lambda r: _metres(r, lat, lon))
    return same[0] if same else None


def surface_stop(mode: str, station_key: str | None, line: str | None) -> bool:
    """Is every platform of this station's line at street level (so the stop itself is a way in)?"""
    return table_line(mode, line) in _exit_times().get(station_key, {}).get("surface_lines", ()) if station_key else False


def entry_seconds(mode: str, station_key: str | None = None, line: str | None = None,
                  exit: tuple[float, float, str] | str | None = None, section: str | None = None) -> float:
    """Street to platform (and platform to street) for a stop of this mode.

    Give its station and line, and the exit used if known: (lat, lon, name) as in Stop.access, or just the
    name. Without an exit, or one the table doesn't know, the station and line's middle exit time is used;
    without a table entry, or through the stop's own location (STOP_LABEL), the flat default for the mode.
    `section`: as `_rows`."""
    rows = _rows(mode, station_key, line, section)
    name = exit[2] if isinstance(exit, tuple) else exit
    if not rows or name == STOP_LABEL:
        return ENTRY_S.get(mode, 0)
    if exit is not None and (row := exit_row(mode, station_key, line, exit, section)):
        return row["seconds"]
    times = sorted(r["seconds"] for r in rows)
    return times[len(times) // 2]


def interchange_seconds(station_key: str, from_mode: str, from_line: str, to_mode: str, to_line: str) -> float:
    """Platform to platform between two lines (of any modes) at the same station, or at stations joined
    underground (the walking graph of Embajadores also draws Acacias)."""
    a, b = table_line(from_mode, from_line), table_line(to_mode, to_line)
    change = _exit_times().get(station_key, {}).get("changes", {}).get(a, {}).get(b)
    if change:
        return change["seconds"]
    if from_mode == "metro" and to_mode == "metro":
        return METRO_INTERCHANGE_S
    # No graph (Las Tablas, Line 10 - Metro Ligero 1): up to an exit both use and back down, on foot (a
    # lift exit's time is by lift).
    rows_b = _rows(to_mode, station_key, to_line)
    via = [ra["seconds"] + rb["seconds"] for ra in _rows(from_mode, station_key, from_line) for rb in rows_b
           if ra["exit"] == rb["exit"] and "ascensor" not in ra["exit"].lower()
           and _metres(ra, rb["lat"], rb["lon"]) <= EXIT_MATCH_M]
    return min(via) if via else METRO_INTERCHANGE_S


def metro_interchange_seconds(station_key: str, from_line: str, to_line: str) -> float:
    """Platform to platform between two Metro lines at the same station."""
    return interchange_seconds(station_key, "metro", from_line, "metro", to_line)


def walk_seconds(metres: float, crow_fly: bool = True) -> float:
    return metres * (STREET_DETOUR if crow_fly else 1.0) / WALK_SPEED_MS


def stations_with_line(line: str) -> list[str]:
    """Station keys the table has platform-to-exit times for on this line ("C": walking graphs that draw the
    Cercanias platforms)."""
    return sorted(k for k, t in _exit_times().items() if t.get("lines", {}).get(line))


def change_source(a, b, kind: str) -> str:
    """Where a change's time comes from, for the itinerary (a, b: the model's Stops; kind: the footpath's):
    "station_model" (platform to platform on the station's walking graph, exit_times.json `changes`),
    "timetable" (the feed's official minimum transfer time), "street" (a walk on the street network between
    exits or stops) or "default" (a flat or via-an-exit estimate)."""
    if kind == "transfer":
        return "timetable"
    if kind == "walk":
        return "street"
    if a.station_key:  # the table of the station you change from (interchange_seconds; joined stations too)
        ta, tb = table_line(a.mode, a.line), table_line(b.mode, b.line)
        if _exit_times().get(a.station_key, {}).get("changes", {}).get(ta, {}).get(tb):
            return "station_model"
    return "default"


# ---------- step-free (routing/prefs.py): exit_times.json "stepfree" rows and "changes_stepfree" ----------

def stepfree_exit(mode: str, station_key: str | None, line: str | None,
                  exit: tuple[float, float, str] | str, section: str | None = None) -> dict | None:
    """How this exit reaches the line's platforms without stairs or escalators ({seconds, how, source, platforms?,
    graph?}, see scripts/build_exit_times.py), or None (not step-free, or the table doesn't know the exit)."""
    row = exit_row(mode, station_key, line, exit, section)
    return row.get("stepfree") if row else None


def crtm_accessible(station_key: str | None) -> int:
    """How many of the station's exits CRTM flags accessible (ACCESOMINUSVALIDOS A, S or R)."""
    return _exit_times().get(station_key, {}).get("crtm_accessible", 0) if station_key else 0


def interchange_stepfree(station_key: str, from_mode: str, from_line: str, to_mode: str,
                         to_line: str) -> tuple[float, str, dict | None] | None:
    """A line change without stairs or escalators: (seconds, status, the graph's figures or None), or None when
    it isn't possible as far as the data says. status:
    - "station_model": by lift or level floor between every pair of the two lines' platforms on the walking graph;
    - "station_model_some": only between some pairs (it depends on the platforms you arrive at and leave from);
    - "not_verified": no step-free route is known either way, at a station CRTM lists accessible exits for: the
      walking graph doesn't cover the pair, or covers it without finding a route (its drawn lifts may be
      incomplete: Moncloa's, Avenida de América's); the ordinary change time is used.
    None: the station has no exit CRTM flags accessible and no step-free route on a walking graph."""
    a, b = table_line(from_mode, from_line), table_line(to_mode, to_line)
    table = _exit_times().get(station_key, {})
    got = table.get("changes_stepfree", {}).get(a, {}).get(b)
    if got:
        return got["seconds"], "station_model" if got.get("platforms") == "all" else "station_model_some", got
    if crtm_accessible(station_key) == 0:
        return None
    return interchange_seconds(station_key, from_mode, from_line, to_mode, to_line), "not_verified", None
