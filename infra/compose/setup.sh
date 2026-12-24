#!/usr/bin/env bash
# Installs or repairs BigBro on this machine. Can be run again at any time: it keeps what is done.
# Each problem is printed as "TODO: ..." with the exact thing to do, then run it again.
set -euo pipefail
cd "$(dirname "$0")"
. ./tailscale.sh
todo() { echo "TODO: $*"; exit 1; }
port=${WEBDAV_PORT:-8090}

echo "1/5 Requirements"
for c in docker openssl curl; do command -v "$c" >/dev/null || todo "install $c"; done
docker info >/dev/null 2>&1 || todo "start Docker (Docker Desktop on Windows and Mac), and check that this user may use it"
docker compose version >/dev/null 2>&1 || todo "install Docker Compose v2"
mem=$(docker info --format '{{.MemTotal}}')
# Measured peaks: 4 GB for the transcriber, 2 GB for everything else.
[ "$mem" -ge 7500000000 ] || todo "give Docker 8 GB of memory (it has $((mem / 1000000000)) GB). Docker Desktop: Settings > Resources, or .wslconfig on Windows"
cores=$(docker info --format '{{.NCPU}}')  # Docker refuses a limit above what the machine has
# Settings of this machine, read by docker compose from now on; a value already there is kept.
settings=.env
touch "$settings"
keep() { grep -q "^$1=" "$settings" || echo "$1=$2" >> "$settings"; }
keep TRANSCRIBER_CPUS $((cores < 6 ? cores : 6)); keep TRANSCRIBER_THREADS $((cores < 6 ? cores : 6))
keep RAG_CPUS $((cores < 4 ? cores : 4)); keep RAG_THREADS $((cores < 4 ? cores : 4))
keep UID "$(id -u)"; keep GID "$(id -g)"  # the services read and write the files of this user
free=$(df -Pk . | awk 'NR==2 {print $4}')
[ "$free" -ge 25000000 ] || docker image inspect compose-transcriber >/dev/null 2>&1 || todo "free some disk space: 25 GB needed"
[ -n "$TS" ] || todo "install Tailscale: https://tailscale.com/download"
host=$(ts_host) || todo "connect Tailscale: open it and sign in (Linux: sudo tailscale up)"

echo "2/5 Passwords"
data=${DATA_DIR:-../../data}
mkdir -p "$data/inbox" "$data/webdav-locks"
./gen-password.sh

echo "3/5 Services (first time: about 10 GB to download, be patient)"
log=$(mktemp); docker compose up -d --build > "$log" 2>&1 || { tail -20 "$log"; todo "see the error above"; }; rm "$log"

echo "4/5 Access from the phone"
login() { sed -n 's/^user: //p' secrets/webdav-password.txt; printf :; sed -n 's/^password: //p' secrets/webdav-password.txt; }
# 404 = login accepted, and nothing to read at that address. The login goes through stdin.
answer() { printf 'user = "%s"\n' "$(login | tr -d '\r\n')" | curl -s -o /dev/null -m 10 -w '%{http_code}' -K - "$1/" || true; }
for _ in $(seq 30); do [ "$(answer "http://127.0.0.1:$port")" = 404 ] && break; sleep 1; done
[ "$(answer "http://127.0.0.1:$port")" = 404 ] || todo "look at the receiver: docker compose logs webdav (in $PWD)"
if [ "$(answer "http://$host:$port")" != 404 ]; then
  "$TS" serve --bg --tcp "$port" "tcp://localhost:$port" >/dev/null 2>&1 || todo "run this command, then this script again: sudo tailscale serve --bg --tcp $port tcp://localhost:$port"
fi

echo "5/5 Speech models"
for i in $(seq 180); do
  docker compose logs transcriber 2>&1 | grep -q "Watching /data/inbox" && break
  [ "$i" -lt 180 ] || todo "the models are still downloading: run this script again in a few minutes (docker compose logs transcriber)"
  sleep 10
done
docker compose logs transcriber 2>&1 | grep -q "NO DIARIZATION" && echo "WARNING: voices will not be told apart, see: docker compose logs transcriber"
./pair.sh
echo "READY: scan the QR code with the BigBro app."
