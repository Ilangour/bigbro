#!/usr/bin/env bash
# Installs or repairs BigBro on this machine. Can be run again at any time: it keeps what is done.
# Each problem is printed as "TODO: ..." with the exact thing to do, then run it again.
set -euo pipefail
cd "$(dirname "$0")"
. ./tailscale.sh
log=$(mktemp) job=""
trap '[ -z "$job" ] || kill "$job" 2>/dev/null || true; rm -f "$log"' EXIT
trap 'exit 130' INT TERM HUP
todo() { echo "TODO: $*"; exit 1; }
say() { printf '  %d:%02d  %s\n' $((SECONDS / 60)) $((SECONDS % 60)) "$*"; }  # time since the start
# Runs a command that may take long: its output goes to $log, and every 10 s its last line is shown.
working() {
  local n=0 line status=0
  "$@" > "$log" 2>&1 & job=$!
  while kill -0 "$job" 2>/dev/null; do
    sleep 1
    n=$((n + 1)); [ $((n % 10)) -eq 0 ] || continue
    # Without the marks of docker build: "#12 45.2 Collecting torch".
    line=$(tr '\r' '\n' < "$log" | sed -E 's/^#[0-9]+ ([0-9]+\.[0-9]+ )?//; s/^ +//; s/^sha256:[0-9a-f]+ /Downloading: /; s/^[0-9a-f]{12}:? //; s/\[[=> ]+\] +//; /^(DONE|CACHED|Download complete|\.\.\.|$)/d' | tail -n 1)
    say "${line:0:110}"
  done
  wait "$job" || status=$?
  job=""
  return $status
}
# Stops with what went wrong in $log: in one sentence when the cause is known, else its last lines.
explain() {
  local end; end=$(tail -n 20 "$log")
  if grep -Eiq 'no space left on device' <<< "$end"; then todo "the disk is full: free some space (25 GB needed), then run this again"; fi
  if grep -Eiq 'address already in use|port is already allocated|ports are not available' <<< "$end"; then
    todo "port $port or $rag_port is used by another program. Write another one in $PWD/.env (WEBDAV_PORT=8095 or RAG_PORT=8096), then run this again"
  fi
  if grep -Eiq 'network is unreachable|no such host|name resolution|name or service not known|could not resolve|dial tcp|i/o timeout|handshake timeout|no route to host|timed out|max retries exceeded|temporary error|internet connection|IncompleteSnapshot' <<< "$end"; then
    todo "No Internet connection: run this again, it continues where it stopped. If the Internet works on this computer, restart Docker first."
  fi
  echo "$end"
  todo "see the error above, then run this again"
}
port=$(setting WEBDAV_PORT 8090) rag_port=$(setting RAG_PORT 8091)
data=$(setting DATA_DIR ../../data)
inbox=$(setting INBOX_DIR "$data/inbox")

echo "1/5 Requirements"
missing=""
miss() { echo "TODO: $*"; missing=1; }  # all of them in one run
for c in openssl curl; do command -v "$c" >/dev/null || miss "install $c"; done
docker_works="" before=""
if ! command -v docker >/dev/null; then
  miss "install Docker: https://docs.docker.com/get-docker (Docker Desktop on Windows and Mac)"
else
  docker compose version >/dev/null 2>&1 || miss "install Docker Compose v2: https://docs.docker.com/compose/install"
  if error=$(docker info 2>&1 >/dev/null); then docker_works=1
  elif [[ $error == *"permission denied"* ]]; then miss "this user may not use Docker yet. Run this, then log out and back in: sudo usermod -aG docker \$USER"
  else miss "start Docker (Docker Desktop: open it. Linux: sudo systemctl start docker)"; fi
fi
# free_port <where BigBro already listens> <port> <variable>: only Docker knows whether BigBro has it.
free_port() {
  [ "${1##*:}" = "$2" ] || ! (exec 3<> "/dev/tcp/127.0.0.1/$2") 2>/dev/null ||
    miss "port $2 is used by another program. Choose another one: echo $3=$(($2 + 5)) >> '$PWD/.env'"
}
if [ -n "$docker_works" ]; then
  mem=$(docker info --format '{{.MemTotal}}')
  # Measured peaks: 4 GB for the transcriber, 2 GB for everything else.
  [ "$mem" -ge 7500000000 ] || miss "give Docker 8 GB of memory (it has $((mem / 1000000000)) GB). Docker Desktop: Settings > Resources, or .wslconfig on Windows"
  before=$(docker compose port webdav 8080 2>/dev/null) || true
  free_port "$before" "$port" WEBDAV_PORT
  free_port "$(docker compose port rag 8091 2>/dev/null || true)" "$rag_port" RAG_PORT
fi
free=$(df -Pk . | awk 'NR==2 {print $4}')
if [ "$free" -lt 25000000 ]; then
  if [ -z "$docker_works" ]; then [ -e secrets/htpasswd ]; else docker image inspect compose-transcriber >/dev/null 2>&1; fi ||
    miss "free some disk space: 25 GB needed, $((free / 1000000)) GB free"
fi
if [ -z "$TS" ]; then miss "install Tailscale: https://tailscale.com/download"
else host=$(ts_host) || miss "connect Tailscale: open it and sign in (Linux: sudo tailscale up)"; fi
[ -z "$missing" ] || { echo "Then run this again."; exit 1; }

cores=$(docker info --format '{{.NCPU}}')  # Docker refuses a limit above what the machine has
# Settings of this machine, read by docker compose from now on; a value already there is kept.
settings=.env
touch "$settings"
[ -z "$(tail -c 1 "$settings")" ] || echo >> "$settings"  # written by hand without an end of line
keep() { grep -q "^$1=" "$settings" || echo "$1=$2" >> "$settings"; }
keep TRANSCRIBER_CPUS $((cores < 6 ? cores : 6)); keep TRANSCRIBER_THREADS $((cores < 6 ? cores : 6))
keep RAG_CPUS $((cores < 4 ? cores : 4)); keep RAG_THREADS $((cores < 4 ? cores : 4))
keep UID "$(id -u)"; keep GID "$(id -g)"  # the services read and write the files of this user

echo "2/5 Passwords"
mkdir -p "$inbox" "$data/webdav-locks"
working ./gen-password.sh || explain
grep '^OK' "$log" || true

echo "3/5 Services (first time: about 5 GB to download in all, models included)"
# Else each build gives another image, even when nothing changed, and every run would restart all the services.
export BUILDX_NO_DEFAULT_ATTESTATIONS=1
working docker compose up -d --build || explain

echo "4/5 Access from the phone"
login() { sed -n 's/^user: //p' secrets/webdav-password.txt; printf :; sed -n 's/^password: //p' secrets/webdav-password.txt; }
# 404 = login accepted, and nothing to read at that address. The login goes through stdin.
answer() { printf 'user = "%s"\n' "$(login | tr -d '\r\n')" | curl -s -o /dev/null -m 10 -w '%{http_code}' -K - "$1/" || true; }
for _ in $(seq 30); do [ "$(answer "http://127.0.0.1:$port")" = 404 ] && break; sleep 1; done
[ "$(answer "http://127.0.0.1:$port")" = 404 ] || todo "look at the receiver: docker compose logs webdav (in $PWD)"
if [ "$(answer "http://$host:$port")" != 404 ]; then
  working "$TS" serve --bg --tcp "$port" "tcp://localhost:$port" || todo "run this command, then this script again: sudo tailscale serve --bg --tcp $port tcp://localhost:$port"
fi
# A phone is paired once a recording came, at the same address. The .json and .txt of the inbox do not count: this
# computer writes some of them.
received() {
  find "$inbox" -type f ! -name '.*' ! -name '*.json' ! -name '*.txt'
  find "$data/transcripts" "$data/done" "$data/failed" -type f ! -name '.*'
}
if [ -n "$(received 2>/dev/null | head -n 1)" ] && { [ -z "$before" ] || [ "${before##*:}" = "$port" ]; }; then
  end="record with the BigBro app."
  echo "A phone is already paired. To show the code again: $PWD/pair.sh"
else
  end="scan the QR code with the BigBro app."
  ./pair.sh || todo "make the QR code with $PWD/pair.sh, then run this again"
  echo "You can scan it now with the BigBro app (Tailscale on, same account on the phone)."
  echo "What you record waits safely on this computer, and becomes text once the models are there."
fi

echo "5/5 Speech models"
expected=3900  # MB: 1622 for the words, 2293 for the search, 33 for the voices
# The log of a service, only since it last started: after a restart, an old line proves nothing.
# Read whole, then searched: with pipefail, "docker logs | grep -q" fails on a long log although the line is there.
since_start() {
  local id; id=$(docker compose ps -aq "$1")
  docker logs --since "$(docker inspect -f '{{.State.StartedAt}}' "$id")" "$id" 2>&1
}
state() { docker inspect -f "{{.$1}}" "$(docker compose ps -aq transcriber)"; }
restarts=$(state RestartCount) size=0 still=0
while logs=$(since_start transcriber); [ "$(state State.Status)" != running ] || [[ $logs != *"Watching /data/inbox"* ]]; do
  if [ $(($(state RestartCount) - restarts)) -ge 3 ]; then
    docker compose logs --tail 20 transcriber > "$log" 2>&1
    explain
  fi
  was=$size
  size=$(docker compose exec -T transcriber du -sk /models 2>/dev/null < /dev/null | cut -f 1) || true
  size=${size:-$was}
  if [ "$size" -gt "$was" ]; then still=0; else still=$((still + 1)); fi
  [ "$still" -lt 90 ] || todo "nothing new for 15 minutes: check the Internet connection, then run this again (docker compose logs transcriber, in $PWD)"
  mb=$((size * 1024 / 1000000))
  if [ "$mb" -lt "$expected" ]; then text="$mb MB here, about $expected MB in all"; else text="all here, loading them"; fi
  [ "$still" -lt 3 ] || text="$text (nothing new for $((still * 10)) s)"
  say "Models: $text"
  sleep 10
done
[[ $logs != *"NO DIARIZATION"* ]] || echo "WARNING: voices will not be told apart, see: docker compose logs transcriber"
[[ $(since_start rag) == *"model loaded"* ]] || echo "The search is still getting ready, by itself: it works a little later."

expiry=$(key_expiry) || true
[ -z "$expiry" ] || cat <<END

Tailscale will sign this computer out on $expiry: the phone will no longer find it. If you prefer it to stay signed in:
https://login.tailscale.com/admin/machines, this computer, its "..." menu, "Disable key expiry".
END

repo=$(cd ../.. && pwd)
cat <<END

Keep this computer on and awake: it writes the text. When it is off, recordings wait on the phone.
Projects, tasks and people in the app: $repo/infra/dashboard/install-dashboard.sh $(setting DEFAULT_OWNER me)
  The text then goes to Claude (Claude Code signed in on this computer). The audio never does.
Update: git -C $repo pull, then this script again. Check its health: $PWD/check.sh

READY: $end
END
