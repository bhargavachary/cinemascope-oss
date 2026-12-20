#!/usr/bin/env bash
# Install the scheduled CinemaScope refresh on the Mac mini (launchd).
# Runs ops/run-update.sh weekly on Sunday at 04:05 local time.
#   bash ops/install-macmini.sh            # install / update
#   bash ops/install-macmini.sh --remove   # uninstall
# Optional once-by-hand: create ~/.config/cinemascope/env (mode 600) with TMDB_API_KEY / OMDB_API_KEY.
# Required once-by-hand: `npx wrangler login` and Pages project `bhargavcinemascope`.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="fyi.bhargav.cinemascope"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$HOME/Library/Logs/cinemascope-update.log"

if [[ "${1:-}" == "--remove" ]]; then
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"; echo "Removed $LABEL"; exit 0
fi

mkdir -p "$(dirname "$PLIST")" "$(dirname "$LOG")"
cat > "$PLIST" <<P
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>$REPO/ops/run-update.sh</string></array>
  <key>StartCalendarInterval</key><dict>
    <key>Weekday</key><integer>0</integer>
    <key>Hour</key><integer>4</integer>
    <key>Minute</key><integer>5</integer>
  </dict>
  <key>StandardOutPath</key><string>$LOG</string>
  <key>StandardErrorPath</key><string>$LOG</string>
</dict></plist>
P
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "Installed $LABEL -> $PLIST (log: $LOG)"
echo "Test now with: launchctl kickstart -k gui/$(id -u)/$LABEL && tail -f $LOG"
