#!/usr/bin/env bash
# Install the logger as a macOS launchd agent: starts at login, restarts if it crashes.
# Uninstall: launchctl bootout gui/$(id -u)/com.madridsim.logger && rm ~/Library/LaunchAgents/com.madridsim.logger.plist
# Poll only some sources (e.g. when the server logs EMT): SOURCES=metro,renfe scripts/install_logger_service.sh
set -euo pipefail

SOURCES="${SOURCES:-metro,renfe,emt}"
REPO="$(cd "$(dirname "$0")/.." && pwd)"
UV="$(command -v uv)"
PLIST="$HOME/Library/LaunchAgents/com.madridsim.logger.plist"
mkdir -p "$REPO/data" "$HOME/Library/LaunchAgents"

cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.madridsim.logger</string>
  <key>WorkingDirectory</key><string>$REPO</string>
  <key>ProgramArguments</key>
  <array>
    <string>$UV</string><string>run</string><string>madridsim</string><string>log</string>
    <string>--sources</string><string>$SOURCES</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>StandardOutPath</key><string>$REPO/data/logger.out.log</string>
  <key>StandardErrorPath</key><string>$REPO/data/logger.err.log</string>
</dict>
</plist>
EOF

launchctl bootout "gui/$(id -u)/com.madridsim.logger" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "Installed $PLIST. Logs: $REPO/data/logger.err.log"
