"""SQLite storage for logged observations, plus a gzip archive of raw responses.

Raw responses are the source of truth (parsers can be re-run later); the tables are a
convenient parsed view. Metro board rows are stored only when a board's values change,
which cuts volume ~5x; the polls table records every poll so gaps can be detected.
"""

import gzip
import sqlite3
import time
from pathlib import Path

from madridsim import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS polls (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    polled_at REAL NOT NULL,
    ok INTEGER NOT NULL,
    http_status INTEGER,
    n_rows INTEGER,
    latency_ms INTEGER,
    error TEXT,
    raw_path TEXT
);
CREATE INDEX IF NOT EXISTS polls_source_time ON polls(source, polled_at);

CREATE TABLE IF NOT EXISTS metro_boards (
    poll_id INTEGER NOT NULL,
    polled_at REAL NOT NULL,
    issued_at REAL,
    line TEXT NOT NULL,
    station_code TEXT NOT NULL,
    station_name TEXT NOT NULL,
    platform TEXT NOT NULL,
    destination TEXT,
    next_min INTEGER,
    following_min INTEGER,
    expired INTEGER  -- prediction older than its own arrival time + grace (see logger/metro.py)
);
CREATE INDEX IF NOT EXISTS metro_boards_key ON metro_boards(line, station_code, platform, polled_at);
CREATE INDEX IF NOT EXISTS metro_boards_time ON metro_boards(polled_at);

CREATE TABLE IF NOT EXISTS metro_latest (
    line TEXT NOT NULL,
    station_code TEXT NOT NULL,
    platform TEXT NOT NULL,
    station_name TEXT NOT NULL,
    destination TEXT,
    next_min INTEGER,
    following_min INTEGER,
    issued_at REAL,
    polled_at REAL NOT NULL,
    PRIMARY KEY (line, station_code, platform)
);

-- Departures inferred from board countdowns (see analysis/headways.py); headway_s is the gap
-- since the previous departure from the same platform, NULL when unknown (logging gap/restart).
-- Train arrivals: a fresh display switching from a countdown to 0, timed by that 0's issue time
-- (see analysis/headways.py). headway_s is the gap since the previous arrival at the same platform,
-- NULL when unknown (logging gap/restart). This replaced metro_departures as the source of gaps.
CREATE TABLE IF NOT EXISTS metro_arrivals (
    line TEXT NOT NULL,
    station_code TEXT NOT NULL,
    station_name TEXT NOT NULL,
    platform TEXT NOT NULL,
    destination TEXT,
    arrived_at REAL NOT NULL,
    headway_s REAL
);
CREATE INDEX IF NOT EXISTS metro_arrivals_time ON metro_arrivals(arrived_at);
CREATE INDEX IF NOT EXISTS metro_arrivals_line ON metro_arrivals(line, arrived_at);

-- Historical: departures inferred from countdowns jumping up. Superseded by metro_arrivals (most
-- departures are invisible because displays hold "0" after a train arrives); kept, no longer written.
CREATE TABLE IF NOT EXISTS metro_departures (
    line TEXT NOT NULL,
    station_code TEXT NOT NULL,
    station_name TEXT NOT NULL,
    platform TEXT NOT NULL,
    destination TEXT,
    departed_at REAL NOT NULL,
    headway_s REAL
);
CREATE INDEX IF NOT EXISTS metro_departures_time ON metro_departures(departed_at);
CREATE INDEX IF NOT EXISTS metro_departures_line ON metro_departures(line, departed_at);

CREATE TABLE IF NOT EXISTS renfe_trip_updates (
    poll_id INTEGER NOT NULL,
    feed_ts INTEGER,
    trip_id TEXT,
    route_id TEXT,
    start_date TEXT,
    stop_id TEXT,
    stop_sequence INTEGER,
    arrival_time INTEGER,
    arrival_delay INTEGER,
    departure_time INTEGER,
    departure_delay INTEGER,
    -- GTFS-RT schedule_relationship when not SCHEDULED: the trip's (CANCELED, ADDED, ...: a cancelled trip has a
    -- row of its own with no stop) and the stop's (SKIPPED, NO_DATA). NULL = scheduled, as before these existed.
    trip_relationship TEXT,
    stop_relationship TEXT
);
CREATE INDEX IF NOT EXISTS renfe_tu_trip ON renfe_trip_updates(trip_id, feed_ts);

CREATE TABLE IF NOT EXISTS renfe_vehicle_positions (
    poll_id INTEGER NOT NULL,
    feed_ts INTEGER,
    trip_id TEXT,
    vehicle_id TEXT,
    lat REAL,
    lon REAL,
    stop_id TEXT,
    current_status INTEGER,
    ts INTEGER
);
CREATE INDEX IF NOT EXISTS renfe_vp_trip ON renfe_vehicle_positions(trip_id, ts);

CREATE TABLE IF NOT EXISTS emt_arrivals (
    poll_id INTEGER NOT NULL,
    polled_at REAL NOT NULL,
    stop_id TEXT NOT NULL,
    line TEXT,
    destination TEXT,
    bus_id TEXT,
    estimate_s INTEGER,
    distance_m INTEGER,
    lat REAL,  -- the bus's GPS position when the prediction was made
    lon REAL
);
CREATE INDEX IF NOT EXISTS emt_arrivals_key ON emt_arrivals(stop_id, line, polled_at);

-- EMT service alerts, one row per alert id (logger/emt_alerts.py, dedup rules in logger/seen.py).
-- first_seen/last_seen: polled_at of the first/latest poll listing it; changed_at: last content change.
CREATE TABLE IF NOT EXISTS emt_alerts (
    alert_id TEXT PRIMARY KEY,   -- "<notice uuid>-<line>"
    notice_id TEXT,              -- shared by the per-line copies of one notice
    first_seen REAL NOT NULL,
    last_seen REAL NOT NULL,
    changed_at REAL NOT NULL,
    content_hash TEXT NOT NULL,
    active_start INTEGER,        -- envelope of active_periods, epoch s; NULL = unbounded
    active_end INTEGER,
    active_periods TEXT,         -- JSON [[start|null, end|null], ...]
    cause TEXT,                  -- GTFS-RT Alert.Cause name, e.g. CONSTRUCTION
    effect TEXT,                 -- GTFS-RT Alert.Effect name, e.g. STOP_MOVED, DETOUR
    header TEXT,
    description TEXT,
    url TEXT,
    entities_json TEXT           -- same as emt_alert_entities, for change detection
);
CREATE INDEX IF NOT EXISTS emt_alerts_seen ON emt_alerts(last_seen);
CREATE TABLE IF NOT EXISTS emt_alert_entities (
    alert_id TEXT NOT NULL,
    route_id TEXT,               -- EMT GTFS route_id, e.g. "024", "519"
    line TEXT,                   -- its route_short_name, e.g. "24", "N19"
    stop_id TEXT,
    trip_id TEXT
);
CREATE INDEX IF NOT EXISTS emt_alert_entities_alert ON emt_alert_entities(alert_id);
CREATE INDEX IF NOT EXISTS emt_alert_entities_line ON emt_alert_entities(line);

-- Road traffic measuring points near EMT bus routes (logger/traffic.py, from logger/traffic_points.csv).
CREATE TABLE IF NOT EXISTS traffic_points (
    id INTEGER PRIMARY KEY,      -- pm.xml idelem
    lat REAL, lon REAL,
    dist_m REAL,                 -- to the nearest EMT bus shape
    lines TEXT,                  -- ';'-joined EMT lines within the buffer
    tipo TEXT,                   -- URB / M30 (pmed_ubicacion tipo_elem)
    distrito INTEGER,
    descripcion TEXT
);
-- One row per point when its values change, and at least every TRAFFIC_KEEPALIVE_S; a point's value at t is
-- its latest row at or before t if traffic_snapshots has no gap in between. NULL = -1 / no value in the feed.
CREATE TABLE IF NOT EXISTS traffic_readings (
    point_id INTEGER NOT NULL,
    ts INTEGER NOT NULL,         -- feed fecha_hora, epoch s
    intensidad INTEGER,          -- vehicles/hour
    ocupacion INTEGER,           -- % of time occupied
    carga INTEGER,               -- load 0-100
    nivel INTEGER,               -- nivelServicio 0 (free) .. 3 (congested)
    velocidad INTEGER,           -- km/h (M-30 points only)
    error INTEGER,               -- 0 = N, 1 = S (the feed flags the reading as erroneous), NULL = blank
    PRIMARY KEY (point_id, ts)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS traffic_snapshots (
    ts INTEGER PRIMARY KEY,      -- feed fecha_hora, epoch s
    polled_at REAL NOT NULL,
    n_points INTEGER,            -- points in the feed
    n_kept INTEGER,              -- of them in traffic_points
    n_rows INTEGER               -- traffic_readings rows written
);

-- Madrid road incidents/works/closures (incid_aytomadrid.xml), deduplicated like emt_alerts.
CREATE TABLE IF NOT EXISTS traffic_incidents (
    id TEXT PRIMARY KEY,         -- id_incidencia
    first_seen REAL NOT NULL,
    last_seen REAL NOT NULL,
    changed_at REAL NOT NULL,
    content_hash TEXT NOT NULL,
    codigo TEXT,
    cod_tipo TEXT,               -- RMK, RWK, RWL, LCS ...
    nom_tipo TEXT,
    starts_at INTEGER,           -- fh_inicio / fh_final (Madrid local time in the feed), epoch s
    ends_at INTEGER,
    prevista INTEGER,            -- S/N flags as 1/0
    planificada INTEGER,
    estado INTEGER,
    tipoincid INTEGER,
    descripcion TEXT,
    lat REAL, lon REAL,
    es_obras INTEGER,
    es_accidente INTEGER,
    es_contaminacion INTEGER
);
CREATE INDEX IF NOT EXISTS traffic_incidents_seen ON traffic_incidents(last_seen);

-- Open-Meteo hourly weather (logger/weather.py). One row per point and hour; archive values replace
-- forecast ones, never the other way round.
CREATE TABLE IF NOT EXISTS weather_hourly (
    point TEXT NOT NULL,          -- 'centre' / 'north' / 'south' (logger/weather.POINTS)
    ts INTEGER NOT NULL,          -- start of the hour, unix seconds
    temperature_c REAL,
    precipitation_mm REAL,        -- previous hour's total (rain + showers + snow)
    rain_mm REAL,
    weather_code INTEGER,         -- WMO code
    wind_kmh REAL,                -- 10 m
    source TEXT NOT NULL,         -- 'forecast' or 'archive'
    updated_at REAL NOT NULL,
    PRIMARY KEY (point, ts)
);

-- Big events (logger/events.py): football in Madrid-area stadiums, Movistar Arena, IFEMA.
CREATE TABLE IF NOT EXISTS events (
    source TEXT NOT NULL,         -- 'laliga', 'ucl', 'arena', 'ifema'
    external_id TEXT NOT NULL,    -- match number, session URL path or event URL
    name TEXT NOT NULL,
    url TEXT,
    venue TEXT NOT NULL,          -- key of logger/events.VENUES ('other' if unknown)
    venue_name TEXT,              -- as the source wrote it
    lat REAL, lon REAL,
    start_ts REAL NOT NULL,       -- unix seconds; local midnight when time_known = 0
    start_local TEXT NOT NULL,    -- Madrid time 'YYYY-MM-DD HH:MM', or 'YYYY-MM-DD' when time_known = 0
    time_known INTEGER NOT NULL,
    end_ts REAL,
    end_local TEXT,
    end_estimated INTEGER NOT NULL,  -- 1: start + a fixed duration (football 2 h, arena 3 h, unknown time: the day)
    extra TEXT,                   -- JSON (teams, round, subtitle, ...)
    first_seen REAL NOT NULL,
    last_seen REAL NOT NULL,
    PRIMARY KEY (source, external_id)
);
CREATE INDEX IF NOT EXISTS events_start ON events(start_ts);

-- BiciMAD bike stations (logger/bicimad.py, GBFS). bike_stations: refreshed daily; bike_latest: every station's
-- counts at the last poll; bike_status: a row when a station's counts or state change.
CREATE TABLE IF NOT EXISTS bike_stations (
    station_id TEXT PRIMARY KEY,
    name TEXT, short_name TEXT,
    lat REAL, lon REAL,
    capacity INTEGER,
    address TEXT,
    updated_at REAL
);
CREATE TABLE IF NOT EXISTS bike_latest (
    station_id TEXT PRIMARY KEY,
    bikes INTEGER, docks INTEGER,           -- available to rent / free to return to
    bikes_disabled INTEGER, docks_disabled INTEGER,
    can_rent INTEGER, can_return INTEGER,   -- 0/1
    status TEXT,                            -- IN_SERVICE / NOT_IN_SERVICE
    last_reported REAL,                     -- the station's own report time (feed), epoch s
    polled_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS bike_status (
    poll_id INTEGER NOT NULL,
    polled_at REAL NOT NULL,
    station_id TEXT NOT NULL,
    bikes INTEGER, docks INTEGER, bikes_disabled INTEGER, docks_disabled INTEGER,
    can_rent INTEGER, can_return INTEGER, status TEXT, last_reported REAL
);
CREATE INDEX IF NOT EXISTS bike_status_key ON bike_status(station_id, polled_at);
CREATE INDEX IF NOT EXISTS bike_status_time ON bike_status(polled_at);
"""


def connect(path: Path | None = None, readonly: bool = False) -> sqlite3.Connection:
    path = path or config.DB_PATH
    if readonly:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.executescript(SCHEMA)
        _migrate(conn)
    conn.row_factory = sqlite3.Row
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """Additive schema changes for databases created by older versions."""
    emt_cols = {r[1] for r in conn.execute("PRAGMA table_info(emt_arrivals)")}
    for col in ("lat", "lon"):
        if col not in emt_cols:
            conn.execute(f"ALTER TABLE emt_arrivals ADD COLUMN {col} REAL")
    conn.execute("CREATE INDEX IF NOT EXISTS emt_arrivals_time ON emt_arrivals(polled_at)")
    cols = {r[1] for r in conn.execute("PRAGMA table_info(metro_boards)")}
    if "expired" not in cols:
        conn.execute("ALTER TABLE metro_boards ADD COLUMN expired INTEGER")
        # Backfill from each row's own timestamps (same rule as logger.metro.is_expired; a freeze that
        # began between two stored rows can't be recovered here, only from the raw archive).
        conn.execute(
            "UPDATE metro_boards SET expired = (issued_at IS NOT NULL AND next_min IS NOT NULL"
            " AND polled_at - (issued_at + next_min * 60) > 120) WHERE expired IS NULL"
        )
    tu_cols = {r[1] for r in conn.execute("PRAGMA table_info(renfe_trip_updates)")}
    for col in ("trip_relationship", "stop_relationship"):
        if col not in tu_cols:
            conn.execute(f"ALTER TABLE renfe_trip_updates ADD COLUMN {col} TEXT")
    # Few rows have one (cancelled trips, skipped stops), so a partial index finds them without a full scan.
    conn.execute("CREATE INDEX IF NOT EXISTS renfe_tu_relationship ON renfe_trip_updates(trip_relationship, feed_ts)"
                 " WHERE trip_relationship IS NOT NULL")
    conn.commit()


def archive_raw(source: str, polled_at: float, payload: bytes, ext: str) -> str:
    """Write one raw response to data/raw/<source>/<date>/<HHMMSS>.<ext>.gz (local time)."""
    t = time.localtime(polled_at)
    day_dir = config.RAW_DIR / source / time.strftime("%Y-%m-%d", t)
    day_dir.mkdir(parents=True, exist_ok=True)
    path = day_dir / f"{time.strftime('%H%M%S', t)}.{ext}.gz"
    with gzip.open(path, "wb", compresslevel=6) as f:
        f.write(payload)
    return str(path.relative_to(config.DATA_DIR))


def append_raw_line(source: str, polled_at: float, line: bytes) -> str:
    """Append one record to a daily multi-member gzip JSONL file (for many small responses)."""
    t = time.localtime(polled_at)
    src_dir = config.RAW_DIR / source
    src_dir.mkdir(parents=True, exist_ok=True)
    path = src_dir / f"{time.strftime('%Y-%m-%d', t)}.jsonl.gz"
    with gzip.open(path, "ab") as f:
        f.write(line.rstrip(b"\n") + b"\n")
    return str(path.relative_to(config.DATA_DIR))


def record_poll(conn, source, polled_at, ok, http_status=None, n_rows=0, latency_ms=None, error=None, raw_path=None) -> int:
    cur = conn.execute(
        "INSERT INTO polls (source, polled_at, ok, http_status, n_rows, latency_ms, error, raw_path) VALUES (?,?,?,?,?,?,?,?)",
        (source, polled_at, int(ok), http_status, n_rows, latency_ms, error, raw_path),
    )
    return cur.lastrowid
