"""Deduplicated logging for feeds that list "things currently in effect" (EMT service alerts, road incidents).

Each thing is one row keyed by its feed id, with first_seen / last_seen (the polled_at of the first and the
latest poll that listed it) and changed_at (the poll where its content last changed; the row holds only the
latest content, the raw archive keeps earlier versions). last_seen is bumped on every successful poll, so a
thing that dropped out of the feed has last_seen < the source's latest ok poll.

To ask "what did the feed list at time t", take the latest ok poll P <= t of that source (`snapshot_poll`)
and select first_seen <= P <= last_seen. That is exact except for a thing that left the feed and came back
later: its gap is not recorded (rare; the raw archive has it).
"""

from __future__ import annotations

import hashlib
import json
import time


def content_hash(fields: dict) -> str:
    return hashlib.sha1(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def upsert_seen(conn, table: str, key_col: str, records: dict, polled_at: float) -> set:
    """records: key -> {column: value}. Inserts new keys, rewrites changed ones, bumps last_seen for all.
    Returns the keys that were new or changed (callers rewrite their child rows for those). No commit."""
    existing = dict(conn.execute(f"SELECT {key_col}, content_hash FROM {table}"))
    touched = set()
    for key, fields in records.items():
        h = content_hash(fields)
        cols = list(fields)
        if key not in existing:
            names = [key_col, "first_seen", "last_seen", "changed_at", "content_hash"] + cols
            conn.execute(f"INSERT INTO {table} ({','.join(names)}) VALUES ({','.join('?' * len(names))})",
                         [key, polled_at, polled_at, polled_at, h] + [fields[c] for c in cols])
            touched.add(key)
        elif existing[key] != h:
            sets = ",".join(f"{c}=?" for c in cols)
            conn.execute(f"UPDATE {table} SET {sets}, content_hash=?, changed_at=?, last_seen=? WHERE {key_col}=?",
                         [fields[c] for c in cols] + [h, polled_at, polled_at, key])
            touched.add(key)
    conn.executemany(f"UPDATE {table} SET last_seen=? WHERE {key_col}=?",
                     [(polled_at, k) for k in records if k not in touched])
    return touched


def snapshot_poll(conn, source: str, ts: float | None = None, max_age_s: float = 1800) -> float | None:
    """polled_at of the feed snapshot that describes `ts`: the latest ok poll of `source` at or before
    min(ts, now). None when there is none, or when ts is in the past and that poll is over max_age_s older
    than ts (the logger was down, so we don't know what the feed said). A future ts uses the latest poll."""
    now = time.time()
    ts = now if ts is None else ts
    row = conn.execute("SELECT MAX(polled_at) FROM polls WHERE source=? AND ok=1 AND polled_at<=?",
                       (source, min(ts, now))).fetchone()
    p = row[0] if row else None
    if p is None or (ts <= now and ts - p > max_age_s):
        return None
    return p
