#!/usr/bin/env bash
# Lets someone added with add-user.sh use their own Claude subscription for their dashboard on this
# machine. They must do it themselves, here: the sign-in happens on Anthropic's page, and nobody else
# should type it for them or receive their code.
#   infra/dashboard/claude-login.sh <name>
set -euo pipefail
cd "$(dirname "$0")/../compose"
name=${1:-}
[[ "$name" =~ ^[a-z0-9][a-z0-9_-]{0,31}$ ]] && [ -e "secrets/users/$name.txt" ] || { echo "Usage: $0 <name of someone added with add-user.sh>"; exit 2; }
umask 077
mkdir -p "secrets/claude-$name"
CLAUDE_CONFIG_DIR="$PWD/secrets/claude-$name" claude auth login
echo "OK: the dashboard of $name uses their Claude account. To undo: CLAUDE_CONFIG_DIR=$PWD/secrets/claude-$name claude auth logout, then delete that folder."
