#!/usr/bin/env bash
# Run ON YOUR MAC. Copies the server's logged data to data/server/ (a consistent SQLite snapshot
# plus the raw archive, incrementally). Doubles as a backup.
#   scripts/server/pull_data.sh ubuntu@<public-ip>
# Then browse it locally with:
#   MADRIDSIM_DATA=data/server uv run madridsim serve --port 8080
set -euo pipefail

HOST="${1:?usage: scripts/server/pull_data.sh ubuntu@<public-ip>}"
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
DEST="$REPO/data/server"
SSH=(ssh -o ServerAliveInterval=30)
[[ -n "${SSH_KEY:-}" ]] && SSH+=(-i "$SSH_KEY")
mkdir -p "$DEST"

echo "== Snapshotting the database on the server (safe while the logger is writing)"
"${SSH[@]}" "$HOST" "cd MadridMetroSim && sqlite3 data/logger.sqlite '.backup data/snapshot.sqlite'"

echo "== Downloading"
rsync -az -e "${SSH[*]}" "$HOST:MadridMetroSim/data/snapshot.sqlite" "$DEST/logger.sqlite"
rsync -az -e "${SSH[*]}" "$HOST:MadridMetroSim/data/raw/" "$DEST/raw/"

# The local web UI needs the network files; reuse the ones already downloaded on this Mac.
for d in gtfs layers; do
  [[ -e "$DEST/$d" ]] || ln -s "../$d" "$DEST/$d"
done

echo "Done: $DEST"
echo "Browse it: MADRIDSIM_DATA=data/server uv run madridsim serve --port 8080"
