# Sourced by setup.sh, pair.sh and mcp-register.sh: the settings, and Tailscale on Linux, macOS and Windows (from WSL).
# setting <name> <default>: read where docker compose reads it, from the environment, then from .env.
setting() {
  local value=${!1:-}
  [ -n "$value" ] || [ ! -r .env ] || value=$(sed -n "s/^ *$1 *= *//p" .env | tail -n 1 | sed "s/ #.*//; s/[[:space:]]*\$//; s/^[\"']//; s/[\"']\$//")
  printf %s "${value:-$2}"
}
for TS in tailscale /Applications/Tailscale.app/Contents/MacOS/Tailscale tailscale.exe ''; do
  [ -z "$TS" ] || ! command -v "$TS" >/dev/null || break
done
# The day Tailscale signs this computer out (2027-06-24), unless "Disable key expiry" was chosen: then nothing.
key_expiry() {
  [ -z "$TS" ] || "$TS" status --json --peers=false 2>/dev/null | sed -n 's/.*"KeyExpiry": *"\([0-9-]*\)T.*/\1/p' | head -n 1
}
# Full name of this machine (machine.tailnet.ts.net): the app only allows plain HTTP to *.ts.net,
# where Tailscale already encrypts everything. Fails if Tailscale is missing or not connected.
ts_host() {
  local name state
  [ -n "$TS" ] && state=$("$TS" status --json --peers=false 2>/dev/null) || return 1
  [[ "$state" == *'"BackendState": "Running"'* ]] || return 1
  name=$(sed -n 's/.*"DNSName": "\([^"]*\)\.".*/\1/p' <<< "$state" | head -1)
  [ -n "$name" ] && printf %s "$name"
}
