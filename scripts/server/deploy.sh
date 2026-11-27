#!/usr/bin/env bash
# Run ON YOUR MAC. Copies this project to the server and (re)runs setup.sh there.
# Safe to re-run after code changes: the server's data/ folder is never touched.
#   scripts/server/deploy.sh ubuntu@<public-ip> [--no-web]
# Uses ~/.ssh config/keys; set SSH_KEY=/path/to/key to use a specific private key.
set -euo pipefail

HOST="${1:?usage: scripts/server/deploy.sh ubuntu@<public-ip> [--no-web]}"
shift
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
SSH=(ssh -o ServerAliveInterval=30)
[[ -n "${SSH_KEY:-}" ]] && SSH+=(-i "$SSH_KEY")

echo "== Building the web app"
# Built here, so the server needs no Node: web/dist is copied with the rest and served by Python.
# `npm ci` deletes web/node_modules (breaking a running dev server), so only when the lockfile changed.
if [[ ! -f "$REPO/web/node_modules/.package-lock.json" || "$REPO/web/package-lock.json" -nt "$REPO/web/node_modules/.package-lock.json" ]]; then
  npm --prefix "$REPO/web" ci --no-audit --no-fund
fi
npm --prefix "$REPO/web" run build

echo "== Copying project to $HOST:~/MadridMetroSim"
# .env is copied (it holds EMT credentials, if any); data/, local tooling and the iOS app shell are not.
rsync -az --delete \
  --exclude '.venv/' --exclude 'data/' --exclude '.git/' --exclude '.claude/' \
  --exclude '__pycache__/' --exclude '.pytest_cache/' --exclude 'web/node_modules/' \
  --exclude 'ios-app/' --exclude 'ios-native/' \
  -e "${SSH[*]}" "$REPO/" "$HOST:MadridMetroSim/"

echo "== Running setup on the server"
"${SSH[@]}" -t "$HOST" "bash MadridMetroSim/scripts/server/setup.sh $*"
