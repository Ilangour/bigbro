#!/bin/sh
# BigBro health check: prints each problem and exits 1 if there is one. Run it every 15 min (cron).
# Phone alerts with ntfy: put a private topic URL in secrets/ntfy-url, e.g.
#   echo "https://ntfy.sh/bigbro-$(openssl rand -hex 12)" > secrets/ntfy-url
# and subscribe to it in the ntfy app. The alert says only what is wrong, never what was recorded,
# and is sent again only when the problems change.
cd "$(dirname "$0")" || exit 2
DATA=${DATA_DIR:-../../data}
problems=""
add() { problems="$problems$1
"; }

for service in webdav transcriber db rag; do
  [ -n "$(docker compose ps -q --status running "$service")" ] || add "Service $service is not running."
done

# Stuck transcriber: recordings wait and no transcript was written for 1 h (a part takes ~10-25 min).
waiting=$(find "$DATA/inbox" -maxdepth 2 -type f -size +0 ! -name '.*' ! -name '*.json' ! -name '*.txt' | wc -l)
if [ "$waiting" -gt 0 ] && [ -z "$(find "$DATA/transcripts" -type f -mmin -60 | head -1)" ]; then
  add "$waiting recording(s) waiting and no transcript for 1 h: is the transcriber stuck?"
fi

# Failed recordings since the previous check (the marker avoids repeating the alert every run).
failed=$(find "$DATA/failed" -type f -newer "$DATA/.last-check" 2>/dev/null | wc -l)
[ -f "$DATA/.last-check" ] || failed=$(find "$DATA/failed" -type f | wc -l)
[ "$failed" -gt 0 ] && add "$failed new recording(s) in data/failed: see the transcriber logs."
touch "$DATA/.last-check"

# Backup (once backups are set up): backup.sh touches data/.last-backup after a checked backup.
if [ -f "$DATA/.last-backup" ] && [ -z "$(find "$DATA/.last-backup" -mmin -1560)" ]; then
  add "No successful backup for more than 26 h."
fi

used=$(df --output=pcent "$DATA" | tail -1 | tr -dc 0-9)
[ "$used" -lt 90 ] || add "Disk ${used}% full."

previous=$(cat "$DATA/.last-alert" 2>/dev/null || true)
printf "%s" "$problems" > "$DATA/.last-alert"
[ -z "$problems" ] && exit 0
printf "%s" "$problems"
if [ -s secrets/ntfy-url ] && [ "$problems" != "$previous" ]; then
  curl -fsS -H "Title: BigBro" -H "Priority: high" -H "Tags: warning" -d "$problems" "$(cat secrets/ntfy-url)" > /dev/null
fi
exit 1
