#!/usr/bin/env bash
# BigBro health check: prints each problem and exits 1 if there is one. Run it every 15 min (cron).
# Phone alerts with ntfy: put a private topic URL in secrets/ntfy-url, e.g.
#   echo "https://ntfy.sh/bigbro-$(openssl rand -hex 12)" > secrets/ntfy-url
# and subscribe to it in the ntfy app. The alert says only what is wrong, never what was recorded,
# and is sent only when a new kind of problem appears (kinds already told: data/.last-alert).
cd "$(dirname "$0")" || exit 2
. ./tailscale.sh  # setting()
DATA=$(setting DATA_DIR ../../data)
problems="" kinds=""
# add <kind> <message>: the message may hold numbers that change, the kind tells whether it is new.
add() { kinds="$kinds$1 "; problems="$problems$2
"; }

for service in webdav transcriber db rag; do
  [ -n "$(docker compose ps -q --status running "$service")" ] || add "service-$service" "Service $service is not running."
done

# Stuck transcriber: a recording arrived more than 1 h ago and no transcript was written for 1 h (a part
# takes ~10-25 min). After a quiet night the last transcript is old: a part that just arrived is no problem.
# Nor is one left from last night, when the computer was switched on less than 1 h ago (a Mac does not say).
up=$(cut -d . -f 1 /proc/uptime 2>/dev/null)
waiting() { find "$DATA/inbox" -maxdepth 2 -type f -size +0 ! -name '.*' ! -name '*.json' ! -name '*.txt' "$@"; }
if [ "${up:-3600}" -ge 3600 ] && [ -n "$(waiting -mmin +60 | head -1)" ] && [ -z "$(find "$DATA/transcripts" -type f -mmin -60 | head -1)" ]; then
  add stuck "$(waiting | wc -l) recording(s) waiting and no transcript for 1 h: is the transcriber stuck?"
fi

# Uploads the receiver could not write. Only counted: these lines hold the names of the recordings.
refused=$(docker compose logs --since 20m webdav 2>/dev/null | grep -Ec '^[^]]*\] 5[0-9][0-9] PUT ')
[ "$refused" -eq 0 ] || add refused "$refused upload(s) refused in the last 20 min: see docker compose logs webdav."

# Failed recordings, as long as they are there (each has an .error.txt next to it).
failed=$(find "$DATA/failed" -type f ! -name '.*' ! -name '*.txt' 2>/dev/null | wc -l)
[ "$failed" -gt 0 ] && add failed "$failed recording(s) in data/failed: see the transcriber logs."

# Dashboards: a transcript ready for more than 2 h was not taken. Not when the AI account is missing or
# refused: the app tells its owner. Never says whose dashboard it is.
late=0
for seen in "$DATA"/dashboard/*/processed.json; do
  [ -f "$seen" ] || continue
  home=${seen%/*}
  grep -Eq '"ai": *"(missing|refused)"' "$home/dashboard.json" 2>/dev/null && continue
  # A transcript written again (a voice got its name) is newer, but already in the list.
  find "$DATA/transcripts/${home##*/}" -type f -name '*.json' -newer "$seen" -mmin +120 2>/dev/null | {
    while IFS= read -r file; do grep -qF "\"${file##*/}\"" "$seen" || exit 1; done
  } || late=$((late + 1))
done
[ "$late" -gt 0 ] && add dashboard "$late dashboard(s) not updated for more than 2 h: see the logs of dashboard.py."

# Backup (once backups are set up): backup.sh touches data/.last-backup after a checked backup.
if [ -f "$DATA/.last-backup" ] && [ -z "$(find "$DATA/.last-backup" -mmin -1560)" ]; then
  add backup "No successful backup for more than 26 h."
fi

# About 70 days of recording (144 MB a day).
free=$(df -Pk "$DATA" | awk 'NR==2 {print $4}')
[ "$free" -ge 10000000 ] || add disk "Only $((free / 1000000)) GB free on the disk."

# Without Tailscale the phone finds nothing. No readable answer, or still starting: nothing said. Two kinds, to be told of both.
state=$([ -z "$TS" ] || "$TS" status --json --peers=false 2>/dev/null | sed -n 's/.*"BackendState": *"\([A-Za-z]*\)".*/\1/p' | head -n 1)
expiry=$(key_expiry)
limit=$(date -u -d '+14 days' +%F 2>/dev/null || date -u -v+14d +%F)
case $state in ''|Running|Starting|NoState) off="" ;; *) off=1 ;; esac
if [ -n "$off" ]; then
  add tailscale-off "Tailscale is not connected ($state): the phone cannot find this computer. Open it and sign in."
elif [ -n "$expiry" ] && [[ ! $expiry > $limit ]]; then
  add tailscale "Tailscale signs this computer out on $expiry: see https://login.tailscale.com/admin/machines, \"Disable key expiry\"."
fi

told=" $(cat "$DATA/.last-alert" 2>/dev/null) "
new=""
for kind in $kinds; do
  case "$told" in *" $kind "*) ;; *) new=1 ;; esac
done
printf "%s" "$problems"
if [ -n "$new" ] && [ -s secrets/ntfy-url ]; then
  # Not sent: not told, so it is tried again at the next check.
  curl -fsS -m 30 -H "Title: BigBro" -H "Priority: high" -H "Tags: warning" -d "$problems" "$(cat secrets/ntfy-url)" > /dev/null || exit 1
fi
echo "$kinds" > "$DATA/.last-alert"
[ -z "$problems" ]
