#!/usr/bin/env bash
# Install a launchd job that refreshes the Marketing Funnel dashboard daily.
# Runs once: bash automation/setup_feedback_cron.sh
#
# Schedule: every day at 09:30 local time (before the workday; GSC/GA4 lag ~2-3d
# so an early-morning pull is fine). If the Mac is asleep, launchd runs at next wake.
set -euo pipefail

REFRESH=$(realpath "$(dirname "$0")/refresh_feedback_dashboard.sh")
LAUNCH_AGENTS="$HOME/Library/LaunchAgents"
LOG_DIR="$HOME/.feedback_dashboard_logs"
PLIST="$LAUNCH_AGENTS/so.allium.marketing-funnel.plist"

mkdir -p "$LAUNCH_AGENTS" "$LOG_DIR"

cat > "$PLIST" << EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>so.allium.marketing-funnel</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>$REFRESH</string>
  </array>
  <key>StartCalendarInterval</key>
  <dict>
    <key>Hour</key>
    <integer>9</integer>
    <key>Minute</key>
    <integer>30</integer>
  </dict>
  <key>StandardOutPath</key>
  <string>$LOG_DIR/refresh.log</string>
  <key>StandardErrorPath</key>
  <string>$LOG_DIR/refresh.err</string>
  <key>RunAtLoad</key>
  <false/>
</dict>
</plist>
EOF

launchctl unload "$PLIST" 2>/dev/null || true
launchctl load "$PLIST"

echo "Installed: so.allium.marketing-funnel (daily 09:30 local)"
echo "Logs: $LOG_DIR/refresh.log"
echo "Run now to test: bash $REFRESH"
