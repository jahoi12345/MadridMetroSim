"""EMT bus service alerts: GTFS-Realtime ServiceAlerts, anonymous (no MobilityLabs login, no request budget).

Endpoint (not in EMT's API docs, so polled gently: every EMT_ALERTS_INTERVAL s, default 3 min):
  https://openapi.emtmadrid.es/v1/bus/servicealerts/proto
About 30 kB and ~65 alerts. One notice (works, a demonstration...) is repeated once per affected line: the
alert id is "<notice uuid>-<line>", e.g. "B7CDFEF9-...-N19", with one informed_entity whose route_id is the GTFS
route_id ("519", zero-padded "024"; stop_id present but empty so far). Each alert has one active_period with
start and end, a real cause/effect (CONSTRUCTION/STOP_MOVED, CONSTRUCTION/DETOUR, DEMONSTRATION/DETOUR,
OTHER_CAUSE/...), Spanish header/description text and a url (PDF map).

Route ids are GTFS route_ids, not line names: route 001 is line 1, route 519 is line N19, and the line called
"001" is route 361 (see gtfs/emt_schedule.py). `line` is resolved through data/gtfs/emt/routes.txt; when the
GTFS is missing or lacks the route, the alert id's suffix is used (it equalled route_short_name for all 65
alerts checked on 2026-10-27).

Stored deduplicated (see logger/seen.py): emt_alerts, one row per alert id, and emt_alert_entities, its
routes/stops. The raw feed is archived only when the set of alerts or their content changes.
"""

from __future__ import annotations

import csv
import json
import logging
import time
from functools import lru_cache

import httpx
from google.transit import gtfs_realtime_pb2

from madridsim import config
from madridsim.logger import store
from madridsim.logger.seen import content_hash, snapshot_poll, upsert_seen

log = logging.getLogger("madridsim.logger")

SOURCE = "emt_alerts"
MAX_BYTES = 2_000_000
_Alert = gtfs_realtime_pb2.Alert


@lru_cache(maxsize=1)
def route_lines() -> dict:
    """EMT GTFS route_id -> route_short_name (the line name the EMT API and the rest of the app use)."""
    path = config.GTFS_DIR / "emt" / "routes.txt"
    if not path.exists():
        return {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        return {r["route_id"]: r["route_short_name"] for r in csv.DictReader(f)}


def _text(ts) -> str | None:
    """A TranslatedString in Spanish (or its first translation)."""
    tr = list(ts.translation)
    for t in tr:
        if t.language in ("es", "ES", ""):
            return t.text or None
    return (tr[0].text or None) if tr else None


def _enum(enum, value) -> str:
    try:
        return enum.Name(value)
    except ValueError:
        return str(value)


def parse_alerts(payload: bytes) -> tuple[int | None, dict]:
    """(feed header timestamp, {alert_id: alert}) where alert is the emt_alerts columns plus "entities":
    [(route_id, line, stop_id, trip_id)]; empty strings become None."""
    if len(payload) > MAX_BYTES:
        raise ValueError("servicealerts response too large")
    feed = gtfs_realtime_pb2.FeedMessage()
    feed.ParseFromString(payload)
    lines = route_lines()
    alerts = {}
    for ent in feed.entity:
        if not ent.HasField("alert") or not ent.id:
            continue
        a = ent.alert
        periods = [[p.start or None, p.end or None] for p in a.active_period]
        starts = [p[0] for p in periods]
        ends = [p[1] for p in periods]
        suffix = ent.id.rsplit("-", 1)[1] if "-" in ent.id else None
        entities = []
        for ie in a.informed_entity:
            route_id = ie.route_id or None
            line = lines.get(route_id) if route_id else None
            if line is None and route_id and suffix and len(a.informed_entity) == 1:
                line = suffix
            elif line is not None and suffix and len(a.informed_entity) == 1 and line != suffix:
                log.debug("EMT alert %s: route %s is line %s in the GTFS", ent.id, route_id, line)
            trip_id = ie.trip.trip_id if ie.HasField("trip") else ""
            entities.append((route_id, line, ie.stop_id or None, trip_id or None))
        alerts[ent.id] = {
            "notice_id": ent.id.rsplit("-", 1)[0] if suffix else ent.id,
            # envelope of the periods; NULL = unbounded on that side
            "active_start": None if not periods or None in starts else min(starts),
            "active_end": None if not periods or None in ends else max(ends),
            "active_periods": json.dumps(periods),
            "cause": _enum(_Alert.Cause, a.cause),
            "effect": _enum(_Alert.Effect, a.effect),
            "header": _text(a.header_text),
            "description": _text(a.description_text),
            "url": _text(a.url),
            "entities": sorted(entities, key=lambda e: tuple(x or "" for x in e)),
        }
    return feed.header.timestamp or None, alerts


def store_alerts(conn, alerts: dict, polled_at: float) -> set:
    """Upsert parsed alerts (dedup + last_seen) and rewrite the entities of new/changed ones. No commit."""
    records = {}
    for aid, a in alerts.items():
        fields = {k: v for k, v in a.items() if k != "entities"}
        fields["entities_json"] = json.dumps(a["entities"])  # part of the content, so an entity change counts
        records[aid] = fields
    touched = upsert_seen(conn, "emt_alerts", "alert_id", records, polled_at)
    for aid in touched:
        conn.execute("DELETE FROM emt_alert_entities WHERE alert_id=?", (aid,))
        conn.executemany("INSERT INTO emt_alert_entities (alert_id, route_id, line, stop_id, trip_id) VALUES (?,?,?,?,?)",
                         [(aid,) + tuple(e) for e in alerts[aid]["entities"]])
    return touched


class EmtAlertsLogger:
    source = SOURCE

    def __init__(self, conn):
        self.conn = conn
        self._last_digest = None

    @property
    def interval(self) -> int:
        return config.EMT_ALERTS_INTERVAL

    async def poll(self, client: httpx.AsyncClient) -> None:
        polled_at = time.time()
        status = None
        try:
            resp = await client.get(config.EMT_ALERTS_URL, timeout=20)
            status = resp.status_code
            resp.raise_for_status()
            _, alerts = parse_alerts(resp.content)
        except Exception as exc:  # noqa: BLE001
            store.record_poll(self.conn, self.source, polled_at, False, status, error=repr(exc)[:500])
            self.conn.commit()
            raise
        latency = int((time.time() - polled_at) * 1000)
        digest = content_hash(alerts)
        raw_path = None
        if digest != self._last_digest:
            raw_path = store.archive_raw(self.source, polled_at, resp.content, "pb")
            self._last_digest = digest
        store_alerts(self.conn, alerts, polled_at)
        store.record_poll(self.conn, self.source, polled_at, True, status, len(alerts), latency, raw_path=raw_path)
        self.conn.commit()


def active_emt_alerts(conn, ts: float | None = None, lines=None, max_age_s: float = 1800) -> list:
    """EMT alerts in effect at `ts` (epoch seconds, default now), optionally only for `lines` (EMT line names
    as in GTFS route_short_name: "1", "N19", "001" - never a route_id).

    "In effect" = listed in the feed snapshot that describes ts (the latest ok emt_alerts poll at or before
    ts, at most max_age_s older; for a future ts, the latest poll) AND one of its active periods covers ts.
    Returns [] when no such snapshot exists (logger not running / no data yet). The content is the alert's
    latest version even for a past ts.

    Each item is a dict:
      alert_id     "B7CDFEF9-...-N19"  (one per line; alerts of one notice share notice_id)
      notice_id    "B7CDFEF9-..."
      cause        "CONSTRUCTION" | "DEMONSTRATION" | "OTHER_CAUSE" | ... (GTFS-RT Alert.Cause names)
      effect       "STOP_MOVED" | "DETOUR" | "MODIFIED_SERVICE" | "OTHER_EFFECT" | ... (Alert.Effect names)
      header, description, url   Spanish text / PDF link, or None
      start, end   envelope of the active periods, epoch s; None = unbounded
      periods      [(start|None, end|None), ...]
      first_seen, last_seen      epoch s of the first / latest poll that listed it
      lines        sorted line names it affects, e.g. ["N19"]
      routes       [{"route_id": "519", "line": "N19", "stop_id": None, "trip_id": None}, ...]
      stop_ids     sorted stop ids named by its entities (EMT stop codes; empty so far in practice)
    sorted by (line, start).
    """
    ts = time.time() if ts is None else ts
    snap = snapshot_poll(conn, SOURCE, ts, max_age_s)
    if snap is None:
        return []
    rows = conn.execute(
        "SELECT alert_id, notice_id, cause, effect, header, description, url, active_start, active_end,"
        " active_periods, first_seen, last_seen FROM emt_alerts WHERE first_seen<=? AND last_seen>=?"
        " AND (active_start IS NULL OR active_start<=?) AND (active_end IS NULL OR active_end>?)",
        (snap, snap, ts, ts)).fetchall()
    want = {str(l) for l in lines} if lines is not None else None
    out = []
    for r in rows:
        periods = [tuple(p) for p in json.loads(r[9] or "[]")]
        if periods and not any((s is None or s <= ts) and (e is None or ts < e) for s, e in periods):
            continue
        ents = conn.execute("SELECT route_id, line, stop_id, trip_id FROM emt_alert_entities WHERE alert_id=?",
                            (r[0],)).fetchall()
        routes = [{"route_id": e[0], "line": e[1], "stop_id": e[2], "trip_id": e[3]} for e in ents]
        alert_lines = sorted({e["line"] for e in routes if e["line"]})
        if want is not None and not want.intersection(alert_lines):
            continue
        out.append({
            "alert_id": r[0], "notice_id": r[1], "cause": r[2], "effect": r[3],
            "header": r[4], "description": r[5], "url": r[6], "start": r[7], "end": r[8], "periods": periods,
            "first_seen": r[10], "last_seen": r[11], "lines": alert_lines, "routes": routes,
            "stop_ids": sorted({e["stop_id"] for e in routes if e["stop_id"]}),
        })
    out.sort(key=lambda a: (a["lines"][0] if a["lines"] else "", a["start"] or 0))
    return out
