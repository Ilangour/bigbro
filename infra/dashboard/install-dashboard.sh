#!/usr/bin/env bash
# Keeps a user's dashboard up to date as transcripts arrive, and answers the questions they ask in the app
# (systemd user units, or launchd agents on a Mac; no sudo needed to install). Run it again after an update: it replaces what it installed.
#   infra/dashboard/install-dashboard.sh <owner>
# Needs Claude Code signed in on this machine: the text of the transcripts is sent to Anthropic with that account.
set -euo pipefail
owner=${1:-}
[[ "$owner" =~ ^[a-z0-9][a-z0-9_-]{0,31}$ ]] || { echo "Usage: $0 <owner>"; exit 2; }
here=$(cd "$(dirname "$0")" && pwd)
repo=${here%/infra/dashboard}
# Where the app of this user writes, same rule as dashboard.py: the top of the inbox for the single-user login.
folder=$repo/data/inbox
[ ! -d "$folder/$owner" ] || folder=$folder/$owner
if [ "$(uname)" = Darwin ]; then
  mkdir -p "$HOME/Library/LaunchAgents" "$repo/data/dashboard"
  # agent <name> <script> <when it runs>. The PATH finds Claude Code, installed in the home folder or with Homebrew.
  agent() {
    local label=com.ilangour.bigbro.$1.$owner
    local plist=$HOME/Library/LaunchAgents/$label.plist
    cat > "$plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$label</string>
  <key>ProgramArguments</key><array><string>/usr/bin/python3</string><string>$repo/dashboard/$2</string><string>$owner</string></array>
  <key>EnvironmentVariables</key><dict><key>PATH</key><string>$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string></dict>
  $3
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$repo/data/dashboard/log.txt</string>
  <key>StandardErrorPath</key><string>$repo/data/dashboard/log.txt</string>
</dict></plist>
PLIST
    launchctl bootout "gui/$(id -u)" "$plist" 2>/dev/null || true
    launchctl bootstrap "gui/$(id -u)" "$plist"
  }
  agent dashboard dashboard.py "<key>StartInterval</key><integer>120</integer>"
  # By default launchd waits 10 s between two starts.
  agent answer answer.py "<key>WatchPaths</key><array><string>$folder/question.json</string></array><key>ThrottleInterval</key><integer>1</integer>"
  echo "OK. Follow it with: tail -f $repo/data/dashboard/log.txt"
  exit
fi
units=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user
mkdir -p "$units"
for unit in bigbro-dashboard@.service bigbro-answer@.service; do
  sed "s|@REPO@|$repo|" "$here/$unit" > "$units/$unit"
done
cp "$here/bigbro-dashboard@.timer" "$units/"
sed "s|@OWNER@|$owner|g; s|@FOLDER@|$folder|" "$here/bigbro-answer.path" > "$units/bigbro-answer-$owner.path"
systemctl --user daemon-reload
systemctl --user enable --now "bigbro-dashboard@$owner.timer"
systemctl --user enable "bigbro-answer-$owner.path"
systemctl --user restart "bigbro-answer-$owner.path"  # it may already watch another folder
# Without this, they stop when the session closes, and wait for a login after a restart.
loginctl --no-ask-password enable-linger 2>/dev/null ||
  echo "TODO: run this, else the dashboard stops when your session closes: sudo loginctl enable-linger $(id -un)"
echo "OK. Follow it with: journalctl --user -u bigbro-dashboard@$owner -u bigbro-answer@$owner -f"
