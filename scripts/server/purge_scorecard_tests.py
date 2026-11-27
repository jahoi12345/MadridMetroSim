"""Delete test plans from the scorecard database (data/scorecard.sqlite). Dry run unless --apply.

Run ON THE SERVER at deploy, from ~/MadridMetroSim (the API may keep running: it's one short transaction):
  .venv/bin/python scripts/server/purge_scorecard_tests.py --served-before "2026-10-27 07:00" --walk-only
  .venv/bin/python scripts/server/purge_scorecard_tests.py --served-before "2026-10-27 07:00" --walk-only --apply

  --served-before "YYYY-MM-DD HH:MM"  plans served before this Madrid time (the 2026-10-27 test trips: ids 1-11,
                                      served 04:53-06:55, the eight 2026-10-28 08:30 ones and the three walk-only)
  --ids 1-11,14                       these plan ids
  --walk-only                         every plan that was unscorable because it was walk only (nothing to check)
  --path                              the scorecard file (default data/scorecard.sqlite, or MADRIDSIM_SCORECARD)
Plans matching any selector go; served_itineraries rows go with them. Tracked trips and backfill jobs are kept.
Only standard-library Python, so the server's system python3 works too.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

try:
    from zoneinfo import ZoneInfo
except ImportError:  # python < 3.9: the server's local time is Madrid's (CET/CEST)
    ZoneInfo = None


def parse_ids(spec: str) -> set[int]:
    out = set()
    for part in filter(None, (p.strip() for p in spec.split(","))):
        a, _, b = part.partition("-")
        out.update(range(int(a), int(b or a) + 1))
    return out


def madrid_ts(s: str) -> float:
    d = datetime.strptime(s, "%Y-%m-%d %H:%M")
    return (d.replace(tzinfo=ZoneInfo("Europe/Madrid")) if ZoneInfo else d).timestamp()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--path", default=os.environ.get("MADRIDSIM_SCORECARD") or "data/scorecard.sqlite")
    ap.add_argument("--served-before")
    ap.add_argument("--ids")
    ap.add_argument("--walk-only", action="store_true")
    ap.add_argument("--apply", action="store_true", help="delete (default: only list what would go)")
    a = ap.parse_args(argv)
    if not (a.served_before or a.ids or a.walk_only):
        ap.error("give at least one of --served-before, --ids, --walk-only")
    path = Path(a.path)
    if not path.exists():
        print(f"{path}: no such file")
        return 1
    where, args = [], []
    if a.served_before:
        where.append("served_at < ?")
        args.append(madrid_ts(a.served_before))
    if a.ids:
        ids = sorted(parse_ids(a.ids))
        where.append(f"id IN ({','.join('?' * len(ids))})")
        args += ids
    if a.walk_only:
        where.append("(status = 'unscorable' AND reason = 'walk_only')")
    conn = sqlite3.connect(path, timeout=30)
    rows = conn.execute(f"SELECT id, served_at, kind, depart, status, reason FROM served_plans WHERE {' OR '.join(where)} ORDER BY id",
                        args).fetchall()
    fmt = lambda ts: datetime.fromtimestamp(ts, ZoneInfo("Europe/Madrid") if ZoneInfo else None).strftime("%m-%d %H:%M")
    for pid, served_at, kind, depart, status, reason in rows:
        print(f"  plan {pid:>5}  served {fmt(served_at)}  {kind:<8} departs {fmt(depart)}  {status}{' ' + reason if reason else ''}")
    total = conn.execute("SELECT COUNT(*) FROM served_plans").fetchone()[0]
    print(f"{len(rows)} of {total} plans {'deleted' if a.apply else 'would be deleted (dry run: add --apply)'}")
    if a.apply and rows:
        ids = [r[0] for r in rows]
        with conn:
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                marks = ",".join("?" * len(chunk))
                conn.execute(f"DELETE FROM served_itineraries WHERE plan_id IN ({marks})", chunk)
                conn.execute(f"DELETE FROM served_plans WHERE id IN ({marks})", chunk)
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
