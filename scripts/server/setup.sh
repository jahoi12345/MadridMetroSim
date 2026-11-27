#!/usr/bin/env bash
# Run ON THE SERVER (Ubuntu 22.04/24.04, x86 or ARM). Idempotent: deploy.sh re-runs it on every update.
# Installs uv + dependencies, sets the Madrid timezone, and runs the logger and web UI as systemd services.
#   --no-web   skip the web UI (and the ~110 MB GTFS download it needs)
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
USER_NAME="$(id -un)"
WITH_WEB=1
[[ "${1:-}" == "--no-web" ]] && WITH_WEB=0

echo "== Timezone: Europe/Madrid (coverage and hour-of-day stats use local time)"
sudo timedatectl set-timezone Europe/Madrid

echo "== Packages"
sudo apt-get update -y -q >/dev/null
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q sqlite3 rsync curl >/dev/null

# Micro instances have 1 GB RAM; a small swap file avoids out-of-memory kills during installs.
mem_kb=$(awk '/MemTotal/ {print $2}' /proc/meminfo)
if (( mem_kb < 2000000 )) && ! swapon --show | grep -q /swapfile; then
  echo "== Adding 2 GB swap (low-memory instance)"
  sudo fallocate -l 2G /swapfile
  sudo chmod 600 /swapfile
  sudo mkswap /swapfile >/dev/null
  sudo swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi

echo "== uv"
if ! command -v uv >/dev/null && [[ ! -x "$HOME/.local/bin/uv" ]]; then
  curl -LsSf https://astral.sh/uv/install.sh | sh >/dev/null
fi
UV="$(command -v uv || echo "$HOME/.local/bin/uv")"

echo "== Python dependencies"
cd "$APP_DIR"
"$UV" sync --no-dev -q

echo "== Checking the Metro feed is reachable from this server"
code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 https://serviciosapp.metromadrid.es/servicios/rest/teleindicadores || true)
if [[ "$code" != "200" ]]; then
  echo "!! Metro feed returned HTTP $code from this server (it may block cloud IPs). The logger will keep retrying."
fi

if (( WITH_WEB )) && { [[ ! -f data/layers/metro_andenes.geojson ]] || [[ ! -f data/osm/madrid_walk.npz ]]; }; then
  echo "== Downloading GTFS, network layers and the walking network (first run: a few minutes)"
  "$UV" run --no-dev madridsim download >/dev/null
fi

echo "== systemd services"
sudo tee /etc/systemd/system/madridsim-logger.service >/dev/null <<EOF
[Unit]
Description=MadridMetroSim live data logger
After=network-online.target
Wants=network-online.target

[Service]
User=$USER_NAME
WorkingDirectory=$APP_DIR
ExecStart=$UV run --no-dev madridsim log
Restart=always
RestartSec=30
SuccessExitStatus=143
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF

sudo tee /etc/systemd/system/madridsim-web.service >/dev/null <<EOF
[Unit]
Description=MadridMetroSim web UI (localhost only; reach it through an SSH tunnel)
After=network-online.target

[Service]
User=$USER_NAME
WorkingDirectory=$APP_DIR
ExecStart=$UV run --no-dev madridsim serve --host 127.0.0.1 --port 8000
Restart=always
RestartSec=10
SuccessExitStatus=143

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable -q madridsim-logger
sudo systemctl restart madridsim-logger
if (( WITH_WEB )); then
  sudo systemctl enable -q madridsim-web
  sudo systemctl restart madridsim-web
else
  sudo systemctl disable -q --now madridsim-web 2>/dev/null || true
fi

echo "== Waiting for the first successful Metro poll"
for _ in $(seq 1 30); do
  n=$(sqlite3 data/logger.sqlite "SELECT COUNT(*) FROM polls WHERE source='metro' AND ok=1 AND polled_at > strftime('%s','now') - 120" 2>/dev/null || echo 0)
  if (( n > 0 )); then
    echo "OK: logger is polling."
    sqlite3 data/logger.sqlite "SELECT source, datetime(polled_at,'unixepoch','localtime'), ok, n_rows FROM polls ORDER BY polled_at DESC LIMIT 3"
    exit 0
  fi
  sleep 3
done
echo "!! No successful poll after 90 s. Check: journalctl -u madridsim-logger -n 50"
exit 1
