#!/usr/bin/env bash
# Keeps a user's dashboard up to date as transcripts arrive (systemd user timer, or launchd agent on a Mac; no sudo).
#   infra/dashboard/install-dashboard.sh <owner>
# Needs Claude Code signed in on this machine: the text of the transcripts is sent to Anthropic with that account.
set -euo pipefail
owner=${1:-}
[[ "$owner" =~ ^[a-z0-9][a-z0-9_-]{0,31}$ ]] || { echo "Usage: $0 <owner>"; exit 2; }
here=$(cd "$(dirname "$0")" && pwd)
repo=${here%/infra/dashboard}
if [ "$(uname)" = Darwin ]; then
  agent=$HOME/Library/LaunchAgents/com.ilangour.bigbro.dashboard.$owner.plist
  mkdir -p "$HOME/Library/LaunchAgents" "$repo/data/dashboard"
  # The PATH finds Claude Code, installed in the home folder or with Homebrew.
  cat > "$agent" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.ilangour.bigbro.dashboard.$owner</string>
  <key>ProgramArguments</key><array><string>/usr/bin/python3</string><string>$repo/dashboard/dashboard.py</string><string>$owner</string></array>
  <key>EnvironmentVariables</key><dict><key>PATH</key><string>$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string></dict>
  <key>StartInterval</key><integer>120</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$repo/data/dashboard/log.txt</string>
  <key>StandardErrorPath</key><string>$repo/data/dashboard/log.txt</string>
</dict></plist>
PLIST
  launchctl bootout "gui/$(id -u)" "$agent" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$agent"
  echo "OK. Follow it with: tail -f $repo/data/dashboard/log.txt"
  exit
fi
units=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user
mkdir -p "$units"
sed "s|@REPO@|$repo|" "$here/bigbro-dashboard@.service" > "$units/bigbro-dashboard@.service"
cp "$here/bigbro-dashboard@.timer" "$units/"
systemctl --user daemon-reload
systemctl --user enable --now "bigbro-dashboard@$owner.timer"
echo "OK. Follow it with: journalctl --user -u bigbro-dashboard@$owner -f"
