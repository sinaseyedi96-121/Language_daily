#!/bin/zsh
# One-time setup of the lesson generator on this Mac.
#  - clones the repo to ~/language-daily (outside Desktop/Documents, so the
#    background job isn't blocked by macOS folder privacy prompts)
#  - installs a LaunchAgent that runs the generator at 08:30, 13:30 and 20:30
#    (and at login). A missed run while the Mac sleeps runs on wake.
set -eu
REPO_URL="https://github.com/sinaseyedi96-121/Language_daily.git"
DIR="$HOME/language-daily"
LABEL="local.languagedaily.generate"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$HOME/Library/Logs/language-daily-generator.log"

if [ ! -d "$DIR/.git" ]; then
  git clone -q "$REPO_URL" "$DIR"
else
  git -C "$DIR" pull -q --rebase --autostash
fi
chmod +x "$DIR/mac/run_generator.sh"

cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array><string>$DIR/mac/run_generator.sh</string></array>
  <key>WorkingDirectory</key><string>$DIR</string>
  <key>RunAtLoad</key><true/>
  <key>StartCalendarInterval</key>
  <array>
    <dict><key>Hour</key><integer>8</integer><key>Minute</key><integer>30</integer></dict>
    <dict><key>Hour</key><integer>13</integer><key>Minute</key><integer>30</integer></dict>
    <dict><key>Hour</key><integer>20</integer><key>Minute</key><integer>30</integer></dict>
  </array>
  <key>StandardOutPath</key><string>$LOG</string>
  <key>StandardErrorPath</key><string>$LOG</string>
</dict>
</plist>
PLIST

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "Installed $LABEL -> $DIR (log: $LOG)"
