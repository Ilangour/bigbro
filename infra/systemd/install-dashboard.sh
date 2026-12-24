#!/usr/bin/env bash
# Keeps a user's dashboard up to date as transcripts arrive (systemd user timer, no sudo).
#   infra/systemd/install-dashboard.sh <owner>
# Needs Claude Code signed in on this machine: the text of the transcripts is sent to Anthropic with that account.
set -euo pipefail
owner=${1:-}
[[ "$owner" =~ ^[a-z0-9][a-z0-9_-]{0,31}$ ]] || { echo "Usage: $0 <owner>"; exit 2; }
here=$(cd "$(dirname "$0")" && pwd)
units=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user
mkdir -p "$units"
sed "s|@REPO@|${here%/infra/systemd}|" "$here/bigbro-dashboard@.service" > "$units/bigbro-dashboard@.service"
cp "$here/bigbro-dashboard@.timer" "$units/"
systemctl --user daemon-reload
systemctl --user enable --now "bigbro-dashboard@$owner.timer"
echo "OK. Follow it with: journalctl --user -u bigbro-dashboard@$owner -f"
