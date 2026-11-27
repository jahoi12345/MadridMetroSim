import json
import subprocess
import sys

from madridsim.logger import store
from madridsim.logger.pull import REMOTE, merge_emt


def _emt_poll(conn, polled_at, stop, buses, raw="raw/emt/2026-10-22.jsonl.gz"):
    pid = store.record_poll(conn, "emt", polled_at, True, 200, len(buses), 80, raw_path=raw)
    conn.executemany("INSERT INTO emt_arrivals (poll_id, polled_at, stop_id, line, bus_id) VALUES (?,?,?,?,?)",
                     [(pid, polled_at, stop, "27", b) for b in buses])
    return pid


def test_server_batch_is_appended_with_renumbered_ids(tmp_path):
    server = store.connect(tmp_path / "server.sqlite")
    store.record_poll(server, "metro", 50.0, True)  # other sources' polls shift the server's ids
    for t, stop, buses in ((100.0, "72", ["a", "b"]), (160.0, "73", ["c"]), (220.0, "72", ["d"])):
        _emt_poll(server, t, stop, buses)
    server.commit()

    here = store.connect(tmp_path / "here.sqlite")
    _emt_poll(here, 100.0, "72", ["a", "b"], raw="raw/emt/own.jsonl.gz")  # already pulled
    store.record_poll(here, "metro", 120.0, True)
    here.commit()

    # The server side of the pull, run as the server would (standard library only).
    out = subprocess.run([sys.executable, "-", str(tmp_path / "server.sqlite"), "40", "100"], input=REMOTE,
                         capture_output=True, text=True, check=True).stdout
    assert merge_emt(here, json.loads(out)) == 2
    assert merge_emt(here, json.loads(out)) == 0  # pulling again adds nothing

    rows = here.execute("SELECT p.polled_at, p.raw_path, a.bus_id FROM emt_arrivals a JOIN polls p ON p.id = a.poll_id"
                        " ORDER BY p.polled_at, a.bus_id").fetchall()
    assert [(t, b) for t, _, b in rows] == [(100.0, "a"), (100.0, "b"), (160.0, "c"), (220.0, "d")]
    assert {raw for t, raw, _ in rows if t > 100} == {"raw/server/emt/2026-10-22.jsonl.gz"}
