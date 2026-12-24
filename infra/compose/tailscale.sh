# Sourced by setup.sh and pair.sh: finds Tailscale on Linux, macOS and Windows (from WSL).
for TS in tailscale /Applications/Tailscale.app/Contents/MacOS/Tailscale tailscale.exe ''; do
  [ -z "$TS" ] || ! command -v "$TS" >/dev/null || break
done
# Full name of this machine (machine.tailnet.ts.net): the app only allows plain HTTP to *.ts.net,
# where Tailscale already encrypts everything. Fails if Tailscale is missing or not connected.
ts_host() {
  local name state
  [ -n "$TS" ] && state=$("$TS" status --json --peers=false 2>/dev/null) || return 1
  [[ "$state" == *'"BackendState": "Running"'* ]] || return 1
  name=$(sed -n 's/.*"DNSName": "\([^"]*\)\.".*/\1/p' <<< "$state" | head -1)
  [ -n "$name" ] && printf %s "$name"
}
