"""Copy the EMT bus data the server logs (scripts/server/) into this machine's database.

The server logs EMT around the clock; this Mac logs Metro and Cercanías itself. `pull_emt` asks the
server over SSH for EMT polls newer than the newest one here, with their arrivals, and appends them.
Arrivals point at their poll by id, so poll ids are renumbered; polls already here (same time) are
skipped; raw paths point at the server's raw files, copied to data/raw/server/ (this Mac may have its
own raw/emt files for the same day). scripts/server/install_pull_service.sh runs it every minute, so
the bus map and the Data health tab here stay live.
"""

import json
import logging
import subprocess

from madridsim import config
from madridsim.logger import store

log = logging.getLogger("madridsim.pull")

BATCH = 2000  # polls per request (the first pull backfills everything since the last EMT poll here)
OVERLAP_S = 120  # re-ask for this much before the newest poll here, in case one was committed late
SSH = ("ssh", "-q", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15")

# Runs on the server under its system Python (3.8 on Ubuntu 20.04), so standard library only.
# argv: db path, since (polled_at), batch size.
REMOTE = r"""
import json, sqlite3, sys
db, since, limit = sys.argv[1], float(sys.argv[2]), int(sys.argv[3])
c = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
polls = c.execute("SELECT id, polled_at, ok, http_status, n_rows, latency_ms, error, raw_path FROM polls"
                  " WHERE source='emt' AND polled_at > ? ORDER BY polled_at LIMIT ?", (since, limit)).fetchall()
arrivals = []
if polls:
    ids = set(p[0] for p in polls)
    arrivals = [a for a in c.execute(
        "SELECT poll_id, polled_at, stop_id, line, destination, bus_id, estimate_s, distance_m, lat, lon"
        " FROM emt_arrivals WHERE polled_at >= ? AND polled_at <= ?", (polls[0][1], polls[-1][1])) if a[0] in ids]
json.dump({"polls": polls, "arrivals": arrivals}, sys.stdout)
"""


def server_raw_path(raw_path: str | None) -> str | None:
    """raw/emt/<day>.jsonl.gz on the server -> raw/server/emt/<day>.jsonl.gz here."""
    return f"raw/server/{raw_path[len('raw/'):]}" if raw_path and raw_path.startswith("raw/") else raw_path


def merge_emt(conn, batch: dict) -> int:
    """Append one batch from the server (see REMOTE); returns how many polls were new here."""
    if not batch["polls"]:
        return 0
    have = {r[0] for r in conn.execute("SELECT polled_at FROM polls WHERE source='emt' AND polled_at >= ?",
                                       (batch["polls"][0][1],))}
    local_id = {}
    for rid, polled_at, ok, status, n_rows, latency, error, raw_path in batch["polls"]:
        if polled_at not in have:
            local_id[rid] = store.record_poll(conn, "emt", polled_at, ok, status, n_rows, latency, error,
                                              server_raw_path(raw_path))
    conn.executemany(
        "INSERT INTO emt_arrivals (poll_id, polled_at, stop_id, line, destination, bus_id, estimate_s, distance_m,"
        " lat, lon) VALUES (?,?,?,?,?,?,?,?,?,?)",
        [(local_id[a[0]], *a[1:]) for a in batch["arrivals"] if a[0] in local_id])
    conn.commit()
    return len(local_id)


def pull_emt(conn, host: str, remote_dir: str = "MadridMetroSim") -> int:
    """Pull every EMT poll the server has that this database doesn't; returns how many were added."""
    total, raw_files = 0, set()
    while True:
        newest = conn.execute("SELECT MAX(polled_at) FROM polls WHERE source='emt'").fetchone()[0] or 0
        out = subprocess.run([*SSH, host, "python3", "-", f"{remote_dir}/data/logger.sqlite", str(newest - OVERLAP_S),
                              str(BATCH)], input=REMOTE, capture_output=True, text=True, timeout=300, check=True).stdout
        batch = json.loads(out)
        added = merge_emt(conn, batch)
        total += added
        raw_files |= {p[7] for p in batch["polls"] if p[7]}
        if len(batch["polls"]) < BATCH or not added:
            break
    for raw in sorted(raw_files):
        dest = config.DATA_DIR / server_raw_path(raw)
        dest.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(["rsync", "-az", "-e", " ".join(SSH), f"{host}:{remote_dir}/data/{raw}", str(dest)],
                           capture_output=True, text=True, timeout=300)
        if r.returncode:
            log.warning("raw copy of %s failed: %s", raw, r.stderr.strip()[:300])
    return total
