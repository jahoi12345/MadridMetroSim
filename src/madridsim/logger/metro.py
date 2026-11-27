"""Metro de Madrid platform displays (teleindicadores): next/following train in minutes for every platform."""

import time
import xml.etree.ElementTree as ET
from datetime import datetime

import httpx

from madridsim import config
from madridsim.analysis.headways import MAX_HEADWAY_S, MAX_POLL_GAP_S, arrival_at, nearest_min
from madridsim.logger import store

MAX_BYTES = 5_000_000

# Displays show minutes relative to their issue time (FECHAHORAEMISIONPREVISION), and keep showing
# the last value after the last train: a "0" can sit unchanged for ~10 minutes until the board drops
# out of the feed. So predictions are treated as absolute times, and one whose predicted arrival is
# more than this far in the past is expired (no current prediction), not "arriving".
EXPIRED_GRACE_S = 120


def predicted_at(issued_at: float | None, minutes: int | None) -> float | None:
    return issued_at + minutes * 60 if issued_at is not None and minutes is not None else None


def is_expired(issued_at: float | None, next_min: int | None, at: float) -> bool:
    p = predicted_at(issued_at, next_min)
    return p is not None and at - p > EXPIRED_GRACE_S


def board_status(issued_at: float | None, next_min: int | None, following_min: int | None, now: float) -> dict:
    """Live view of a board at `now`: status is 'none', 'expired', 'arriving' or 'countdown'."""
    if next_min is None:
        return {"status": "none", "next_now": None, "following_now": None}
    if is_expired(issued_at, next_min, now):
        return {"status": "expired", "next_now": None, "following_now": None}
    if issued_at is None:
        nxt, fol = next_min, following_min
    else:
        nxt = max(0, round((predicted_at(issued_at, next_min) - now) / 60))
        f = predicted_at(issued_at, following_min)
        fol = max(0, round((f - now) / 60)) if f is not None else None
    return {"status": "arriving" if nxt == 0 else "countdown", "next_now": nxt, "following_now": fol}


def _minutes(text: str | None) -> int | None:
    text = (text or "").strip()
    return int(text) if text.isdigit() and int(text) <= 60 else None


def _instant(text: str | None) -> float | None:
    try:
        return datetime.fromisoformat((text or "").strip()).timestamp()
    except ValueError:
        return None


def parse_boards(payload: bytes) -> list[dict]:
    if len(payload) > MAX_BYTES:
        raise ValueError("teleindicadores response too large")
    root = ET.fromstring(payload)
    if root.tag != "VtelindicadoresCollection":
        raise ValueError(f"unexpected root element {root.tag!r}")
    boards = []
    for row in root:
        line = (row.findtext("linea") or "").strip()
        name = (row.findtext("nombreest") or "").strip()
        code = (row.findtext("idnumerica") or "").strip()
        if not line.isdigit() or not name or not code:
            continue
        boards.append(
            {
                "line": line,
                "station_code": code,
                "station_name": name,
                "platform": (row.findtext("anden") or "").strip(),
                "destination": (row.findtext("sentido") or "").strip(),
                "next_min": _minutes(row.findtext("proximo")),
                "following_min": _minutes(row.findtext("siguiente")),
                "issued_at": _instant(row.findtext("FECHAHORAEMISIONPREVISION")),
            }
        )
    return boards


class MetroLogger:
    source = "metro"

    def __init__(self, conn):
        self.conn = conn
        # Last stored (next, following, expired) per board, seeded from metro_latest so restarts don't duplicate.
        self.last = {
            (r["line"], r["station_code"], r["platform"]):
                (r["next_min"], r["following_min"], is_expired(r["issued_at"], r["next_min"], r["polled_at"]))
            for r in conn.execute("SELECT * FROM metro_latest")
        }
        # Online arrival detection (see analysis/headways.py); the chain of gaps is reset on any
        # logging gap, so after a restart the first poll only establishes a baseline.
        self.prev_poll_at: float | None = None
        self.clock = time.time
        self.last_arrival: dict[tuple, float] = {}

    @property
    def interval(self) -> int:
        return config.METRO_INTERVAL

    async def poll(self, client: httpx.AsyncClient) -> None:
        polled_at = self.clock()
        started = time.monotonic()
        status = None
        try:
            resp = await client.get(config.METRO_TELEINDICADORES_URL, timeout=20)
            status = resp.status_code
            resp.raise_for_status()
            raw_path = store.archive_raw(self.source, polled_at, resp.content, "xml")
            boards = parse_boards(resp.content)
        except Exception as exc:  # noqa: BLE001 - every failure is recorded, the loop keeps going
            store.record_poll(self.conn, self.source, polled_at, False, status, error=repr(exc)[:500])
            self.conn.commit()
            raise
        latency = int((time.monotonic() - started) * 1000)
        poll_id = store.record_poll(self.conn, self.source, polled_at, True, status, len(boards), latency, raw_path=raw_path)
        gap_ok = self.prev_poll_at is not None and polled_at - self.prev_poll_at <= MAX_POLL_GAP_S
        if not gap_ok:
            self.last_arrival.clear()
        changed, arrivals = [], []
        for b in boards:
            key = (b["line"], b["station_code"], b["platform"])
            b["expired"] = is_expired(b["issued_at"], b["next_min"], polled_at)
            values = (b["next_min"], b["following_min"], b["expired"])
            prev = self.last.get(key)
            arrived_at = (arrival_at(nearest_min(prev[0], prev[1]), b["next_min"], b["following_min"], b["issued_at"], polled_at)
                          if gap_ok and prev else None)
            if arrived_at is not None:
                last = self.last_arrival.get(key)
                headway = arrived_at - last if last and 0 < arrived_at - last <= MAX_HEADWAY_S else None
                arrivals.append((b["line"], b["station_code"], b["station_name"], b["platform"], b["destination"],
                                 arrived_at, headway))
                self.last_arrival[key] = arrived_at
            if prev != values:
                self.last[key] = values
                changed.append(b)
        self.prev_poll_at = polled_at
        self.conn.executemany("INSERT INTO metro_arrivals VALUES (?,?,?,?,?,?,?)", arrivals)
        self.conn.executemany(
            "INSERT INTO metro_boards (poll_id, polled_at, issued_at, line, station_code, station_name, platform,"
            " destination, next_min, following_min, expired) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            [
                (poll_id, polled_at, b["issued_at"], b["line"], b["station_code"], b["station_name"],
                 b["platform"], b["destination"], b["next_min"], b["following_min"], int(b["expired"]))
                for b in changed
            ],
        )
        self.conn.executemany(
            "INSERT OR REPLACE INTO metro_latest VALUES (?,?,?,?,?,?,?,?,?)",
            [
                (b["line"], b["station_code"], b["platform"], b["station_name"], b["destination"],
                 b["next_min"], b["following_min"], b["issued_at"], polled_at)
                for b in boards
            ],
        )
        self.conn.commit()
