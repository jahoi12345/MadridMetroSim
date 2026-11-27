# Reliability: buses and Cercanías Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The Reliability tab gets a Metro | Cercanías | Buses switch; buses show the wait between buses against the EMT timetable (partial coverage marked), Cercanías shows how late trains run.

**Architecture:** Two new analysis paths feed two new endpoints (`/api/reliability/buses`, `/api/reliability/cercanias`) whose shapes mirror `/api/headways`, so the existing table, histogram and hourly-chart components are reused with a `kind` prop. Metro keeps its own endpoint and rendering. No logger change.

**Tech Stack:** Python 3.12 / FastAPI / SQLite / pytest (run with `uv run pytest`); React 19 + zustand + plain CSS built by Vite (`npm --prefix web run build`). No JS test runner exists and none may be added.

**Spec:** `docs/superpowers/specs/2026-10-22-reliability-buses-cercanias-design.md` (read it first; it holds the data findings behind every number below).

## Global Constraints

- **Never commit.** This repo is never committed to (standing user rule). Leave all changes in the working tree; there are no commit steps below.
- No new dependencies, Python or JS. Plain CSS only; reuse the `.seg` segmented control already in `styles.css`.
- Metro is untouched: do not edit `headways()`/`_headways()` in `api/server.py`, or Metro's numbers, columns, ids (`#gaps-detail`, `#gap-back`, `#gap-hours`) or markup.
- No logger or Oracle-server change. Bus stop success is inferred from global poll continuity, never from a stop column.
- EMT lines match the timetable by `route_short_name`, never by `route_id` (`001` is line 1's route id; the line named `001` is route 361). A band's `headway_secs` is the line's gap; never divide it by the number of trips.
- Copy is plain and sparse, like the existing tab. Bus mode must say, in both views: "Buses are timed only at the N stops we poll, so each line is seen at some of its stops, not all" with N from the API.
- Thresholds (spec values): arrival if last estimate ≤ 120 s; polling unbroken 180 s after it; successive polls ≤ 30 s apart; visit split at 1200 s; gaps over 3600 s dropped; Cercanías "5+ min late" = 300 s, "within a minute" = under `delays.ON_TIME_S` (60 s).
- Tests that read the bus or Renfe logs for a fixed date pass `hours=100000`, so the window includes the data whenever the test runs.

## Review Focus

Inputs the spec implies but its feature list does not exercise; each has a pinning test or scripted check in the named task.

1. A bus line the timetable has no band for (night lines like `N1`, a time outside every band): "vs timetable" is a dash, ordering still works with non-numeric codes (T1, T3).
2. No data at all (database missing, tables empty, no EMT credentials, no Renfe rows): endpoints return `lines: []`, the UI shows a plain "nothing timed yet" message (T3, T4, T6, T7).
3. A window longer than the data (7 and 30 days with about one day logged): the note says how much data there is; no error (T3, T4, T6, T7).
4. A line with one or two observations: figures render, irregularity 0.00 shows, the line is left out of the "most/least" sentence (T3, T4).
5. Switching mode or line while a response is in flight: a stale response must not replace the current view (T6 scripted check).

---

### Task 1: EMT timetable lookup

**Files:**
- Create: `src/madridsim/gtfs/emt_schedule.py`
- Modify: `tests/conftest.py` (add the `emt_feed` fixture)
- Test: `tests/test_bus_schedule.py`

**Interfaces:**
- Produces (T3 consumes):
  - `bus_scheduled_headway(line: str, destination: str, ts: float) -> int | None`: the scheduled gap in seconds for that EMT line (short name) towards that destination (API text, any case/accents) at that local timestamp, or `None`.
  - `bus_line_info() -> dict[str, dict[str, str]]`: short name → `{"long_name", "color", "text_color"}`, colours `#`-prefixed.
  - `load_bands() -> dict[str, dict[tuple[str, str], list[tuple[int, int, int]]]]`: service_id → (short name, `normalize(trip_headsign)`) → sorted `(start_s, end_s, headway_s)`; duplicate bands collapsed. `_services_on(day: date) -> frozenset[str]`: the active service ids for a date (wraps `active_services`). All four are `lru_cache`d; the `emt_feed` fixture clears them.

- [ ] **Step 1: Add the `emt_feed` fixture to `tests/conftest.py`.** It writes a tiny feed into `tmp_path`, points `config.GTFS_DIR` at it (`monkeypatch`) and clears the caches of `load_bands`, `bus_line_info`, the per-date service cache and `api.server._emt_stops`. Content:
  - `routes.txt`: route `001` short `1` "Plaza de Cristo Rey - Prosperidad"; route `361` short `001` "Estacion de Atocha - Moncloa"; route `027` short `27` "Glorieta de Embajadores - Plaza de Castilla"; all colour `0178BC`, text `FFFFFF`.
  - `trips.txt` (route, service, trip, headsign): `001,LA,T1,Cristo Rey`; `361,LA,T001,Moncloa`; `027,LA,T27a/T27b/T27c,Plaza Castilla`; `027,LA,TA,Argüelles`; `027,SA,S27,Plaza Castilla`; `027,XX,X27,Argüelles`.
  - `frequencies.txt` (start, end, headway): T1 `7:00:00,7:59:59,960`; T001 `7:00:00,7:59:59,480`; T27a/b/c `7:00:00,11:59:59,360` and T27a also `24:00:00,25:59:59,1800`; TA `7:00:00,11:59:59,420`; S27 `7:00:00,11:59:59,720`; X27 `9:00:00,9:59:59,600`.
  - `calendar.txt`: `LA` Mon–Fri and `SA` Sat, 20260101–20261231. `calendar_dates.txt`: `XX,20261107,1`. `stops.txt`: `S1` "Plaza de Castilla", `S2` "Embajadores" with coordinates.

- [ ] **Step 2: Write the failing tests** in `tests/test_bus_schedule.py`. Times are `datetime(...).timestamp()` (local). Assertions:

```python
def test_line_is_matched_by_short_name_not_route_id(emt_feed):
    assert bus_scheduled_headway("1", "CRISTO REY", THU_0730) == 960
    assert bus_scheduled_headway("001", "MONCLOA", THU_0730) == 480

def test_destination_ignores_case_and_accents(emt_feed):
    assert bus_scheduled_headway("27", "plaza castilla", THU_0800) == 360
    assert bus_scheduled_headway("27", "ARGUELLES", THU_0800) == 420

def test_trips_repeating_one_band_do_not_divide_the_headway(emt_feed):
    assert bus_scheduled_headway("27", "PLAZA CASTILLA", THU_0800) == 360  # three trips, still 360

def test_service_follows_the_day_and_calendar_exceptions(emt_feed):
    assert bus_scheduled_headway("27", "PLAZA CASTILLA", SAT_0800) == 720
    assert bus_scheduled_headway("27", "ARGUELLES", datetime(2026, 11, 7, 9, 30).timestamp()) == 600

def test_after_midnight_belongs_to_the_previous_service_day(emt_feed):
    assert bus_scheduled_headway("27", "PLAZA CASTILLA", datetime(2026, 10, 23, 0, 30).timestamp()) == 1800

def test_band_edges_and_misses_give_none(emt_feed):
    assert bus_scheduled_headway("27", "PLAZA CASTILLA", datetime(2026, 10, 22, 7, 59, 59).timestamp()) == 360
    assert bus_scheduled_headway("27", "PLAZA CASTILLA", datetime(2026, 10, 22, 12, 0, 0).timestamp()) is None
    assert bus_scheduled_headway("N1", "PLAZA CASTILLA", THU_0800) is None
    assert bus_scheduled_headway("27", "NOWHERE", THU_0800) is None
    assert bus_scheduled_headway("27", "PLAZA CASTILLA", datetime(2025, 10, 22, 8, 0).timestamp()) is None  # before the calendar starts

def test_bus_line_info(emt_feed):
    assert bus_line_info()["001"] == {"long_name": "Estacion de Atocha - Moncloa", "color": "#0178BC", "text_color": "#FFFFFF"}
    assert bus_line_info()["1"]["long_name"] == "Plaza de Cristo Rey - Prosperidad"
```

- [ ] **Step 3: Run `uv run pytest tests/test_bus_schedule.py -q`; expect FAIL (module missing).**

- [ ] **Step 4: Implement `emt_schedule.py`.** Rules: service day = local date, minus one day when the hour is before 04:00, with seconds-of-day then ≥ 86400 (same rule as `api/server.py: day_type`); a band covers `start_s <= secs < end_s + 1`; active services for a date come from `routing.model.active_services(feed, day)` (import inside the function to avoid an import cycle), cached per date; a lookup unions the bands of all active services (checked: no line/direction has bands in two active services); parse times with `_hms` semantics (hours may be 24+ and unpadded, as in `gtfs/network.py`); normalize headsigns and destinations with `gtfs.network.normalize`. Read `frequencies.txt` once into `load_bands`.

- [ ] **Step 5: Run the tests; expect 7 PASS.** Then `uv run pytest -q`; expect all pass.

---

### Task 2: Bus arrivals and gaps

**Files:**
- Create: `src/madridsim/analysis/bus_gaps.py`
- Modify: `src/madridsim/analysis/headways.py:43` (`_has_gap` gains `max_gap: float = MAX_POLL_GAP_S`, used in place of the constant; existing callers unchanged)
- Test: `tests/test_bus_gaps.py`

**Interfaces:**
- Consumes: `analysis.headways._has_gap(poll_times, t0, t1, max_gap)`; `logger.store.connect/record_poll`.
- Produces (T3 consumes):
  - Constants: `ARRIVAL_MAX_ESTIMATE_S = 120`, `CONFIRM_WINDOW_S = 180`, `MAX_POLL_SPACING_S = 30`, `VISIT_SPLIT_S = 1200`, `STOP_ROUND_S = 90` (a stop is polled about every 74 s, p90 88 s; a bus is gone by the next poll), `MAX_BUS_GAP_S = 3600`.
  - `@dataclass(frozen=True) class Visit: stop_id: str; line: str; destination: str | None; bus_id: str; last_seen: float; last_estimate: int`
  - `find_visits(rows: Iterable[tuple]) -> list[Visit]`: rows are `(stop_id, line, destination, bus_id, polled_at, estimate_s)` ordered by `(stop_id, line, bus_id, polled_at)`; rows with no bus or no estimate are skipped; a new visit starts when the key changes or `polled_at` is more than `VISIT_SPLIT_S` after the previous sighting; the Visit holds the last sighting.
  - `polled_through(poll_times: list[float], failed: dict[str, list[float]], stop_id: str, t0: float, t1: float) -> bool`: true when successful polls (any stop, sorted) are never more than `MAX_POLL_SPACING_S` apart across `[t0, t1]` and no failed poll naming `stop_id` lies inside it.
  - `classify(visits, poll_times, failed, now) -> tuple[list[dict], list[dict]]`: `(arrivals, untimed)`. Arrival dict: `{"stop_id","line","destination","bus_id","arrived_at"}`, for a visit with `last_estimate <= 120` and `polled_through(last_seen, last_seen + 180)`; `arrived_at = last_seen + min(last_estimate, STOP_ROUND_S)`. Untimed dict `{"stop_id","line","destination","projected_at"}` for a visit with `last_estimate > 120`, `last_seen + 180 <= now` and polling unbroken (a bus that left the list early; `projected_at = last_seen + last_estimate`). Everything else (still approaching, polling broken) is neither.
  - `bus_gaps(arrivals, untimed, poll_times, failed) -> tuple[list[dict], dict[str, int]]`: gaps between consecutive arrivals of one (stop, line, destination), as `{"stop_id","line","destination","arrived_at"` (the later arrival)`,"gap_s"}`; `dropped` counts `{"not_positive", "too_long", "outage", "untimed_bus"}` (a gap is dropped for the first reason that applies, in that order; `untimed_bus` = an untimed visit of the same stop, line and destination has `a < projected_at < b`).
  - `stored_bus_gaps(conn, since: float, now: float | None = None) -> tuple[list[dict], dict[str, int]]`: reads `emt_arrivals` (`polled_at >= since`, bus_id not null, ordered as `find_visits` needs), successful EMT poll times, and failed EMT polls (parse the stop id from `error`, which begins `stop <id>:`); keeps gaps whose `arrived_at >= since`.

- [ ] **Step 1: Write the failing tests** in `tests/test_bus_gaps.py`. Shared: `POLLS = [i * 3.7 for i in range(2000)]` (an unbroken log) and a `_visit(**kw)` helper with defaults stop `S1`, line `27`, destination `PLAZA CASTILLA`, bus `1`, `last_seen=100.0`, `last_estimate=60`. Tests and their assertions:

```python
def test_find_visits_keeps_the_last_sighting():
    rows = [("S1","27","D","1",100.0,300), ("S1","27","D","1",174.0,200), ("S1","27","D","1",250.0,120)]
    assert find_visits(rows) == [Visit("S1","27","D","1",250.0,120)]
# also: same bus seen 1201 s apart -> two visits; a row with bus None or estimate None is skipped

def test_visit_ending_close_to_the_stop_is_an_arrival_timed_from_its_last_estimate():
    arrivals, untimed = classify([_visit()], POLLS, {}, now=1000.0)
    assert [a["arrived_at"] for a in arrivals] == [160.0] and untimed == []

def test_arrival_time_is_capped_at_one_polling_round():   # estimate 120 -> 100 + 90
    assert classify([_visit(last_estimate=120)], POLLS, {}, now=1000.0)[0][0]["arrived_at"] == 190.0

def test_visit_ending_with_more_than_120_s_to_go_is_remembered_not_counted():
    arrivals, untimed = classify([_visit(last_estimate=300)], POLLS, {}, now=1000.0)
    assert arrivals == [] and untimed == [{"stop_id":"S1","line":"27","destination":"PLAZA CASTILLA","projected_at":400.0}]

def test_still_approaching_counts_as_neither():
    assert classify([_visit(last_seen=950.0)], POLLS, {}, now=1000.0) == ([], [])

def test_last_bus_of_the_night_is_confirmed_although_the_stop_returned_no_buses_afterwards():
    # no emt rows exist after the visit; the global poll log carries on, so the arrival stands
    assert len(classify([_visit()], POLLS, {}, now=1000.0)[0]) == 1

def test_polling_outage_after_the_last_sighting_means_no_arrival():
    holey = [p for p in POLLS if not 130 < p < 200]
    assert classify([_visit()], holey, {}, now=1000.0) == ([], [])

def test_a_failed_poll_blocks_only_its_own_stop():
    assert classify([_visit()], POLLS, {"S1": [150.0]}, now=1000.0) == ([], [])
    assert len(classify([_visit()], POLLS, {"S2": [150.0]}, now=1000.0)[0]) == 1
```
  Gap tests (`_arr(t, stop="S1", line="27", dest="D")` builds an arrival dict): consecutive arrivals of one (stop, line, destination) give `gap_s` 600 each while another destination's arrival between them is ignored; `[_arr(100), _arr(3701)]` → `([], {"too_long": 1, ...})`; an arrival pair across a 70 s polling hole → `outage: 1`; an untimed `projected_at=400` at the same stop/line/destination between arrivals 100 and 700 → `untimed_bus: 1`, while one at another stop, or at 800, leaves the gap; equal arrival times → `not_positive: 1`; with nothing dropped the dict still has all four keys at 0.
  Database test: `test_stored_bus_gaps_reads_the_logger_tables(tmp_path)`: `store.connect(tmp_path/"t.sqlite")`; 40 minutes of successful `emt` polls every 3.7 s via `record_poll`; three line-27 buses at stop S1 whose last sightings (estimate 0) are 600 s apart; assert `[g["gap_s"] for g in gaps] == [600.0, 600.0]` and all `dropped` values 0. A second case adds a failed poll `error="stop S1: HTTPStatusError(...)"` between the last two arrivals and asserts one gap and `dropped["outage"] == 1`.

- [ ] **Step 2: Run `uv run pytest tests/test_bus_gaps.py -q`; expect FAIL (module missing).**

- [ ] **Step 3: Add `max_gap` to `_has_gap` in `headways.py`**; run `uv run pytest tests/test_headways.py tests/test_wait_check.py -q`; expect unchanged PASS.

- [ ] **Step 4: Implement `bus_gaps.py`** per the Interfaces. `polled_through` uses `_has_gap(poll_times, t0, t1, MAX_POLL_SPACING_S)` plus a `bisect` over `failed[stop_id]`.

- [ ] **Step 5: Run the tests; expect PASS.** Then measure on the real data and keep the numbers for the final report: run `stored_bus_gaps(conn, 0)` against `data/logger.sqlite` and print gaps kept and the `dropped` counts (expected: thousands kept, `outage` near 0 today).

---

### Task 3: Buses payload and endpoint

**Files:**
- Create: `src/madridsim/api/reliability.py`
- Modify: `src/madridsim/api/server.py` (a 60-second cache helper and the endpoint, after the buses section near `/api/bus-lines`); `README.md` (add `api/reliability.py`, `analysis/bus_gaps.py`, `gtfs/emt_schedule.py` to the layout list near line 111–117)
- Test: `tests/test_reliability_buses.py`

**Interfaces:**
- Consumes: `bus_scheduled_headway`, `bus_line_info` (T1); `stored_bus_gaps` (T2); `analysis.headways.summarize`; `server._emt_stops()`.
- Produces (T4 and T6 consume): in `api/server.py`, `_reliability_cache: dict` and `_cached(key: tuple, build: Callable[[], dict]) -> dict` (60 s, keyed by (mode, hours, line), like `_headway_cache`); and `GET /api/reliability/buses?hours=24&line=<code>`:
  - `buses_payload(conn, hours: float, line: str | None, stop_names: dict[str, str], now: float) -> dict` in `api/reliability.py`.
  - No `line`: `{"hours","now","records","stops_polled","since","lines":[{"line","color","text_color","long_name","stops","n","mean","median","p10","p90","cv","ratio_median"}]}`. `records` = gaps kept; `stops_polled` = distinct `stop_id` in `emt_arrivals` within the window; `since` = first successful EMT poll ever logged (epoch s) or `None`; `stops` = distinct stops that line has gaps at; `ratio_median` = median of gap ÷ scheduled over gaps that have a timetable, else `None`. Unknown line colours default to `#0178BC` / `#FFFFFF`. Numeric lines first (by number, then text), lettered codes after.
  - With `line`: `{"hours","now","line","records","stops_polled","since","color","text_color","long_name","summary","histogram","hourly","stations"}`. `summary` = the row fields above (incl. `ratio_median`) or `None` when no gaps; `histogram` = `[{"bin_start_s","count"}]` in 30 s bins, last bin 59 holds ≥ 29.5 min (as `/api/headways`); `hourly` = `[{"hour","n","median","p10","p90","scheduled_s"}]` by local hour of `arrived_at`, `scheduled_s` = median of that hour's scheduled gaps or `None`; `stations` = per (stop, destination) with ≥ 3 gaps, `[{"station_key": stop_id, "station_name", "destination", "n","median","cv", ...}]` sorted by cv descending, names from `stop_names`.
  - No database or no EMT data: `{"hours","now","records":0,"stops_polled":0,"since":None,"lines":[]}` (detail form: `summary: None`, empty lists).

- [ ] **Step 1: Write the failing tests** in `tests/test_reliability_buses.py`. Fixture `bus_log(tmp_path, monkeypatch, emt_feed)`: `config.DB_PATH` → a tmp sqlite; 2 hours of successful `emt` polls from Thu 2026-10-22 08:00 every 3.7 s; a helper `add_bus(stop, line, dest, bus, arrive_at)` inserting a last sighting at `arrive_at - 20` with estimate 20; line `27` → `PLAZA CASTILLA` at stops `S1` and `S2`, one bus every 600 s; line `001` → `MONCLOA` at `S1` every 480 s; line `N1` → `PLAZA CASTILLA` at `S1` every 900 s; clear `server._reliability_cache`. Requests use `hours=100000`. Tests:

```python
def test_summary_lists_lines_with_gap_stats_and_timetable_ratio(bus_log):
    data = client.get("/api/reliability/buses?hours=100000").json()
    row = {r["line"]: r for r in data["lines"]}["27"]
    assert (data["stops_polled"], row["stops"], row["median"]) == (2, 2, 600)
    assert row["ratio_median"] == pytest.approx(600 / 360)
    assert row["color"] == "#0178BC" and data["since"] == pytest.approx(T0, abs=5)

def test_line_without_a_timetable_has_no_ratio_and_lettered_codes_sort_last(bus_log):
    rows = client.get(...).json()["lines"]
    assert {r["line"]: r for r in rows}["N1"]["ratio_median"] is None
    assert [r["line"] for r in rows][-1] == "N1"

def test_001_and_1_are_different_lines(bus_log):
    detail = client.get("/api/reliability/buses?hours=100000&line=1").json()
    assert detail["records"] == 0 and detail["summary"] is None   # only 001 has data in this log

def test_detail_has_histogram_hourly_timetable_and_stop_names(bus_log):
    d = client.get("/api/reliability/buses?hours=100000&line=27").json()
    assert d["summary"]["ratio_median"] == pytest.approx(600 / 360)
    assert sum(b["count"] for b in d["histogram"]) == d["summary"]["n"]
    assert d["hourly"][0]["scheduled_s"] == 360
    assert d["stations"][0]["station_name"] in {"Plaza de Castilla", "Embajadores"}

def test_a_line_with_one_gap_reports_without_error(bus_log):   # add one pair of buses on line 14
    row = ...; assert (row["n"], row["cv"]) == (1, 0.0)

def test_no_database_or_no_emt_rows_gives_an_empty_list(tmp_path, monkeypatch):
    # DB_PATH missing, then an empty database
    assert client.get("/api/reliability/buses").json()["lines"] == []

@pytest.mark.skipif(<no emt rows in config.DB_PATH>, reason="needs logged EMT data")
def test_real_log_gives_plausible_lines():
    data = buses_payload(conn, 100000, None, {}, time.time())
    assert data["lines"] and all(30 <= r["median"] <= 3600 for r in data["lines"])
```

- [ ] **Step 2: Run `uv run pytest tests/test_reliability_buses.py -q`; expect FAIL.**
- [ ] **Step 3: Implement `buses_payload`** in `api/reliability.py` (pure: takes the connection and `stop_names`) and, in `server.py`, a small `_cached(key, build)` helper with `_reliability_cache: dict` (60 s, like `_headway_cache`) and the `/api/reliability/buses` route (opens `_db()`, returns the empty form when it is `None`, passes `{id: s["name"] for id, s in _emt_stops().items()}`).
- [ ] **Step 4: Run the tests; expect PASS.** Then `uv run pytest -q`; expect all pass.
- [ ] **Step 5: Check against live data.** Restart the server (kill the process on port 8001, `preview_start` `web-8001`), then `curl "localhost:8001/api/reliability/buses?hours=24"`: expect `stops_polled` ≈ 20, line 27's `ratio_median` between 0.8 and 1.7 (spec sample: observed 5.5–9.4 min vs 6.0), `001` and `1` as separate rows. Time the 24 h request uncached; multiply by 7 and by 30. If the 30-day figure exceeds about 10 s, stop and report it instead of touching the logger.

---

### Task 4: Cercanías lateness payload and endpoint

**Files:**
- Create: `src/madridsim/analysis/lateness.py`
- Modify: `src/madridsim/api/reliability.py` (add `cercanias_payload`), `src/madridsim/api/server.py` (endpoint), `README.md` (layout line for `analysis/lateness.py`)
- Test: `tests/test_lateness.py`

**Interfaces:**
- Consumes: `analysis.delays.stored_delays(conn, since, trip_ids=None)` (visit dicts `{"trip_id","stop_id","day","delay_s","scheduled"}`, delay already clipped to 0..3600), `delays.ON_TIME_S`, `headways.summarize`, `_cached` (T3).
- Produces (T7 consumes):
  - `lateness.LATE_S = 300`
  - `trip_lines() -> dict[str, str]`: trip_id → `route_short_name` from `data/gtfs/cercanias/trips.txt` + `routes.txt` (cached). `line_info() -> dict[str, dict[str, str]]`: short name → `{"color","text_color"}` (`#`-prefixed, from `routes.txt`).
  - `line_stats(delays: list[float]) -> dict`: `{"n","median","p10","p90","on_time","late5"}`; `on_time` = share under 60 s, `late5` = share ≥ 300 s (both fractions 0–1).
  - `by_line(visits: list[dict], lines: dict[str, str]) -> dict[str, list[dict]]`: groups visits by line name; visits whose trip is not in `lines` are skipped.
  - `lateness_histogram(delays: list[float]) -> list[dict]`: `[{"bin_start_s","count"}]`, one-minute bins, bin index `min(delay // 60, 15)`.
  - `lateness_hourly(visits: list[dict]) -> list[dict]`: `[{"hour","n","median","p10","p90"}]` by the local hour of `visit["scheduled"]`.
  - `cercanias_payload(conn, hours: float, line: str | None, now: float) -> dict`; `GET /api/reliability/cercanias?hours=24&line=C5`. No `line`: `{"hours","now","records","since","lines":[{"line","color","text_color","n","median","p10","p90","on_time","late5"}]}` ordered naturally (`C1, C2, C4, C4a, C4b, C5, C7, C8a, C8b, C10`). With `line`: `{"hours","now","line","records","since","color","text_color","summary","histogram","hourly"}` (`summary` is `line_stats` or `None`). `since` = first successful `renfe_trip_updates` poll (epoch s) or `None`. Empty data: `lines: []`.

- [ ] **Step 1: Write the failing tests** in `tests/test_lateness.py`. `line_stats`, `lateness_histogram`, `lateness_hourly` and `by_line` are tested directly; the `test_payload_*`, one-visit and empty-log tests go through `TestClient(app).get("/api/reliability/cercanias?hours=100000...")` like T3 (the `renfe_log` fixture points `config.DB_PATH` at the tmp database and clears `server._reliability_cache`):

```python
def test_line_stats_shares():
    s = line_stats([0, 30, 59, 60, 299, 300, 900])
    assert (s["n"], s["median"], s["on_time"], s["late5"]) == (7, 60, 3 / 7, 2 / 7)

def test_histogram_uses_one_minute_bins_and_caps_at_fifteen():
    got = {b["bin_start_s"]: b["count"] for b in lateness_histogram([0, 59, 60, 899, 900, 3600])}
    assert got == {0: 2, 60: 1, 840: 1, 900: 2}

def test_hourly_groups_by_local_hour_of_the_scheduled_time():
    # visits scheduled 08:10, 08:50 and 09:05 local
    assert [(h["hour"], h["n"]) for h in lateness_hourly(visits)] == [(8, 2), (9, 1)]

def test_visits_of_unknown_trips_are_skipped():
    assert by_line([{"trip_id": "T1", ...}, {"trip_id": "other", ...}], {"T1": "C5"}) == {"C5": [first]}

def test_payload_orders_lines_naturally_and_carries_colours(renfe_log):
    assert [r["line"] for r in payload["lines"]] == ["C1", "C2", "C4a", "C10"]
    assert payload["lines"][0]["color"] == "#75B6E0" and payload["since"] == pytest.approx(T0, abs=5)

def test_payload_for_one_line_has_summary_histogram_hourly(renfe_log): ...
def test_a_line_with_one_visit_reports_without_error(renfe_log): assert row["n"] == 1 and row["median"] == 120
def test_empty_log_gives_no_lines(tmp_path): payload["lines"] == [] and payload["since"] is None

@pytest.mark.skipif(<no Renfe rows in config.DB_PATH>, reason="needs logged Renfe data")
def test_real_log_shares_are_fractions():
    assert all(0 <= r["late5"] <= 1 and 0 <= r["on_time"] <= 1 for r in cercanias_payload(conn, 100000, None, time.time())["lines"])
```
  `renfe_log` fixture: tmp sqlite via `store.connect`; `monkeypatch.setattr(delays, "madrid_trip_ids", ...)` and `lateness.trip_lines` / `line_info` to a small map (`T1→C1`, `T2→C2`, `T3→C4a`, `T4→C10`); insert `renfe_trip_updates` rows per visit as `(poll_id, feed_ts=arrival-30, trip, route, date, stop, seq, arrival_time=arrival, arrival_delay=delay, None, None)`, plus successful `renfe_trip_updates` polls for `since`.

- [ ] **Step 2: Run `uv run pytest tests/test_lateness.py -q`; expect FAIL.**
- [ ] **Step 3: Implement `lateness.py`, `cercanias_payload` and the endpoint** (reuse `_cached`; empty form when `_db()` is `None`).
- [ ] **Step 4: Run the tests; expect PASS.** Then `uv run pytest -q`; expect all pass.
- [ ] **Step 5: Check against live data and time it.** After restarting the server, `curl "localhost:8001/api/reliability/cercanias?hours=24"`: expect about 11 lines, C1's `late5` far below the others (spec: C1 7%, others 42–64%). Time 24 h uncached and extrapolate to 7 and 30 days; report if 30 days exceeds about 10 s.

---

### Task 5: Chip and chart generalization

**Files:**
- Modify: `web/src/lib/chip.jsx` (the `Chip` component), `web/src/store.js` (`lineColor` area), `web/src/charts/charts.jsx` (`Histogram`, `Hourly`)

**Interfaces:**
- Produces (T6, T7 consume):
  - `Chip({ line, onClick, color, textColor, title })`: when `color` is given the chip uses `color`/`textColor` (through `badgeText`) instead of the Metro lookup in the store; `title` overrides the default `Line ${line}`. Without those props it renders exactly as now.
  - `store.js`: `export const chartColor = (color, textColor) => (color.toUpperCase() === "#FFFFFF" ? textColor : color)`, and `lineColor` uses it.
  - `Histogram({ bins, color, median, p90, kind = "gaps" })` and `Hourly({ hourly, color, kind = "gaps" })`, with a `KINDS` config object in `charts.jsx`. `gaps` keeps today's values: 30 s bins, last bin 59, minimum 8 bars, "usual X" / "9 in 10 ≤ X min" labels, "gaps between trains" wording, the timetable series. `lateness`: 60 s bins, last bin 15 ("15 min or more late"), exactly 16 bars, labels "typical X" / "9 in 10 ≤ X min", aria "Histogram of N stop visits by lateness", empty text "No stops timed yet", tooltip range `a–b min late`; in `Hourly` no timetable series or label, tooltip "Typically X min late · 8 in 10 between A and B · N stops timed", aria "Lateness by hour of day".

- [ ] **Step 1: Capture the Metro baseline before editing.** Build and serve the current app (`npm --prefix web run build`, server on 8001), open the Reliability tab in the browser pane, and run this in the page for the all-lines view, then click the first row and run it again for the line detail. Record both 12-character hashes.

```js
(async () => { const el = document.querySelector("#gaps-detail");
  const s = el.innerHTML.replace(/[0-9.,:\-]+/g, "#");
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s));
  return [...new Uint8Array(d)].map(b => b.toString(16).padStart(2, "0")).join("").slice(0, 12); })()
```
- [ ] **Step 2: Implement the three changes.** Metro call sites stay as they are (no props), so the default path is unchanged; `Histogram`'s bar count, x-axis minutes (`nBins * binS / 60`), bin lookup and range tooltip use the config instead of the literals `30`, `59` and `0.5`.
- [ ] **Step 3: Rebuild (`npm --prefix web run build`; expect no errors) and repeat the Step 1 capture.** Expected: both hashes equal the baseline. If one differs, diff the two digit-stripped strings: a difference only in the number of bars or points is data moving; any other difference is a regression to fix.

---

### Task 6: Mode switch, shell and Buses view

**Files:**
- Modify: `web/src/store.js`, `web/src/panel/GapsTab.jsx`, `web/src/panel/reliability.css`
- Create: `web/src/panel/gaps/shared.jsx`, `web/src/panel/gaps/ModeSwitch.jsx`, `web/src/panel/gaps/MetroGaps.jsx`, `web/src/panel/gaps/BusGaps.jsx`

**Interfaces:**
- Consumes: `/api/reliability/buses` (T3); `Chip`, `chartColor`, `Histogram`, `Hourly` with `kind` (T5).
- Produces (T7 consumes):
  - Store: `gapMode: "metro" | "cercanias" | "buses"` (default `"metro"`), `setGapMode(mode)` (also sets `gapLine: null`), and `openGapLine(line)` now also sets `gapMode: "metro"` (the Station tab chips and the train diagram call it).
  - `shared.jsx` exports `Dash`, `min`, `cvText`, `vsCell`, `windowWords`, `MIN_LINE_N`, `overall(lines, name)` (the lead sentence, with `name(line)` giving "Line 6" / "Bus 27"), `DataWindowNote({ since, now, hours })` and `NoData({ children })`. `Dash/min/cvText/vsCell/windowWords/overall` are moved out of `GapsTab.jsx` unchanged in behaviour.
  - `ModeSwitch({ mode, onChange })`: three radio options Metro / Cercanías / Buses in the existing `.seg` markup (see `RouteTab.jsx` `#rt-mode`), full width.
  - `MetroGaps({ active, hours })`, `BusGaps({ active, hours })`: each keeps its own data state and polls (`usePoll`, 60 s) only while `active`; `GapsTab` renders all modes mounted and hides the inactive ones. Metro keeps ids `#gaps-detail`, `#gap-back`; Bus uses `#gaps-detail-buses`, `#gap-back-buses`. The `#gap-hours` Window select stays in `GapsTab`, shared.

- [ ] **Step 1: Move and split.** Put the current `GapsTab.jsx` Metro code into `gaps/MetroGaps.jsx` (taking `hours` as a prop and dropping its own Window control) and the shared helpers into `gaps/shared.jsx`; make `GapsTab.jsx` the shell: `ModeSwitch` then the Window select, then the three bodies. Add the store changes. Rebuild; the Metro view must look and behave as before (repeat the T5 Step 1 hash capture in the Metro mode; expect equal hashes).
- [ ] **Step 2: Implement `BusGaps.jsx`** against `/api/reliability/buses?hours=H[&line=L]`.
  - All-lines view: the partial-coverage sentence and `DataWindowNote`, the lead sentence ("Most regular: Bus 27. Least regular: Bus 14 (its gaps vary 2.1× as much)." with the same ≥ 50-gap rule and the "too few" tail), then a table Line | Usually | 9 in 10 gaps | Irregularity | vs timetable; the Line cell holds the chip (`color`/`text_color`/`title="Bus 27"` from the row) and, beneath it in `.meta` text, `at N stops`. Row click calls `setGapLine(line)`.
  - Line view: `← All lines` (`#gap-back-buses`), `<Chip/> Bus 27` with the line's `long_name` as `.meta`, the same partial and data-window notes, the facts list (`vs timetable` from `data.summary.ratio_median`, no second request), `Histogram` and `Hourly` (kind `gaps`, colour `chartColor(color, text_color)`, "No published timetable" legend when no hour has `scheduled_s`), and "Least regular stops": Stop → direction | Timed | Usually | Irregularity, rows not clickable.
  - Empty data: `NoData` "No buses timed in this window yet." with a line saying EMT logging must be running.
  - `DataWindowNote` shows only when `since` is later than `now - hours*3600` by more than 10 minutes: "Logging started <today HH:MM or date + HH:MM>, so this is <N hours | N days> of data."
  - CSS in `reliability.css`: mode-switch spacing above the Window control, the `at N stops` text, note paragraphs. Tokens only, no new colours.
- [ ] **Step 3: Rebuild and verify in the browser pane (server on 8001, restarted).**
  1. Metro: unchanged (hashes from T5 Step 1 still equal).
  2. Buses: the table lists lines, line `27` shows a `vs timetable` figure, `001` and `1` are separate rows, a lettered line shows a dash; the partial note shows "20 stops"; click a row → detail renders; `← All lines` returns; hovering charts shows tooltips.
  3. Keyboard: Tab to the switch, arrow keys change mode.
  4. Race (Review Focus 5): run `(async () => { const r = [...document.querySelectorAll("#rt-mode, .seg")].find(e => e.textContent.includes("Buses")); const click = (t) => [...r.querySelectorAll("label")].find(l => l.textContent === t).click(); click("Buses"); click("Metro"); click("Buses"); await new Promise(r => setTimeout(r, 2500)); return [!!document.querySelector("#gaps-detail-buses table"), document.querySelector("#gaps-detail").closest("[hidden]") !== null]; })()` and expect `[true, true]` (buses table showing, Metro body hidden).
  5. Windows: select "Last 30 days"; the note states the real data span; no error.
  5b. Empty state (Review Focus 2): stub the endpoint, then re-enter the mode so it loads again: `const f = window.fetch; window.fetch = (u, o) => String(u).includes("/api/reliability/buses") ? Promise.resolve(new Response(JSON.stringify({hours: 24, now: Date.now() / 1000, records: 0, stops_polled: 0, since: null, lines: []}))) : f(u, o);` then click Metro, then Buses; expect the text "No buses timed" in `#gaps-detail-buses`. Reload the page afterwards to drop the stub.
  6. Mobile: `resize_window` preset `mobile`; the page has no horizontal scroll (`document.documentElement.scrollWidth <= innerWidth`) and the table stays readable; reset with preset `desktop`.
  7. `read_console_messages` with `onlyErrors`: none.

---

### Task 7: Cercanías view and final check

**Files:**
- Create: `web/src/panel/gaps/CercaniasGaps.jsx`
- Modify: `web/src/panel/GapsTab.jsx` (mount the third body), `web/src/panel/reliability.css` (only if needed)

**Interfaces:**
- Consumes: `/api/reliability/cercanias` (T4); T5 and T6 pieces above.

- [ ] **Step 1: Implement `CercaniasGaps.jsx`** (ids `#gaps-detail-cercanias`, `#gap-back-cercanias`), the same structure as `BusGaps`:
  - All-lines: `DataWindowNote`, a lead sentence "Most punctual: C1. Least punctual: C8b (64% of its stops 5+ min late)." (ranked among lines with ≥ 50 visits by `late5`; same "too few" tail), then a table Line | Typically late | 9 in 10 within | Within 1 min | 5+ min late, cells `4.0 min`, `≤ 16.0 min`, `9%`, `46%`; chip `title="C5"` with the row's colours; row click → `setGapLine`.
  - Line view: `← All lines`, `<Chip/> C5`, facts (Typically late, 9 in 10 within, 8 in 10 between, Within 1 min, 5+ min late, stops timed), `Histogram` and `Hourly` with `kind="lateness"`, no stations section. Empty data: `NoData` "No Cercanías stops timed in this window yet."
  - Plain wording, no explanation beyond one meta line under the table: "Lateness at each stop against the published timetable."
- [ ] **Step 2: Rebuild and verify in the browser pane**, as T6 Step 3 items 2–7 (including the 5b empty-state stub, against `/api/reliability/cercanias` and expecting "No Cercanías stops timed") for this mode: lines table with C1 near the top and far lower than C8b, line detail with a lateness histogram (16 bars, last labelled "15 min or more late"), hourly chart with no timetable line, `Last 30 days` note, keyboard, mobile width, no console errors.
- [ ] **Step 3: Whole-feature check.** `uv run pytest -q` (expect all pass, new test files included); `npm --prefix web run build` (expect no errors); Metro hashes still equal the T5 baseline; switch Metro → Cercanías → Buses → Metro and confirm each mode remembers its own view and Metro's line detail still opens from the Station tab chips (they call `openGapLine`, which must flip the mode back to Metro).
- [ ] **Step 4: Leave the server running.** Restart the server on port 8001 with the final build (kill the process on 8001, `preview_start` `web-8001`), so the user can keep testing. Report: gaps kept and dropped by rule for buses (T2 Step 5), the extrapolated 7- and 30-day timings (T3, T4), anything the spec left to the builder that was decided, and that nothing was committed.
