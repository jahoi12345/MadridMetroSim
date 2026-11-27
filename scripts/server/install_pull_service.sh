#!/usr/bin/env bash
# Run ON YOUR MAC. Installs a launchd agent that copies the EMT bus data the server logs into this Mac's
# database every minute (`madridsim pull-emt`), so the bus map and Data health tab here stay live while
# this Mac's own logger polls only Metro and Cercanías. Needs SSH key access to the server (no prompt).
#   scripts/server/install_pull_service.sh ubuntu@<public-ip>
# Uninstall: launchctl bootout gui/$(id -u)/com.madridsim.pull-emt && rm ~/Library/LaunchAgents/com.madridsim.pull-emt.plist
set -euo pipefail

HOST="${1:?usage: scripts/server/install_pull_service.sh ubuntu@<public-ip>}"
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
UV="$(command -v uv)"
PLIST="$HOME/Library/LaunchAgents/com.madridsim.pull-emt.plist"
mkdir -p "$REPO/data" "$HOME/Library/LaunchAgents"

ssh -q -o BatchMode=yes -o ConnectTimeout=15 "$HOST" true || { echo "!! Can't SSH to $HOST without a prompt"; exit 1; }

cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.madridsim.pull-emt</string>
  <key>WorkingDirectory</key><string>$REPO</string>
  <key>ProgramArguments</key>
  <array>
    <string>$UV</string><string>run</string><string>madridsim</string><string>pull-emt</string><string>$HOST</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>StartInterval</key><integer>60</integer>
  <key>StandardOutPath</key><string>$REPO/data/pull.out.log</string>
  <key>StandardErrorPath</key><string>$REPO/data/pull.err.log</string>
</dict>
</plist>
EOF

launchctl bootout "gui/$(id -u)/com.madridsim.pull-emt" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "Installed $PLIST (every 60 s). Log: $REPO/data/pull.err.log"
