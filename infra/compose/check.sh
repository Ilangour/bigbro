#!/bin/sh
# BigBro health check: prints each problem and exits 1 if there is one. Run it every 15 min (cron);
# with ALERT_CMD set, the problems are also passed to it, e.g. ALERT_CMD='notify-send BigBro'.
cd "$(dirname "$0")" || exit 2
DATA=${DATA_DIR:-../../data}
problems=""
add() { problems="$problems$1
"; }

for service in webdav transcriber db rag; do
  [ -n "$(docker compose ps -q --status running "$service")" ] || add "Service $service is not running."
done

# Stuck transcriber: recordings wait and no transcript was written for 1 h (a part takes ~10-25 min).
waiting=$(find "$DATA/inbox" -maxdepth 1 -type f -size +0 ! -name '.*' | wc -l)
if [ "$waiting" -gt 0 ] && [ -z "$(find "$DATA/transcripts" -type f -mmin -60 | head -1)" ]; then
  add "$waiting recording(s) waiting and no transcript for 1 h: is the transcriber stuck?"
fi

# Failed recordings since the previous check (the marker avoids repeating the alert every run).
failed=$(find "$DATA/failed" -type f -newer "$DATA/.last-check" 2>/dev/null | wc -l)
[ -f "$DATA/.last-check" ] || failed=$(find "$DATA/failed" -type f | wc -l)
[ "$failed" -gt 0 ] && add "$failed new recording(s) in data/failed: see the transcriber logs."
touch "$DATA/.last-check"

# Backup: backup.sh touches data/.last-backup after a checked backup.
[ -n "$(find "$DATA/.last-backup" -mmin -1560 2>/dev/null)" ] || add "No successful backup for more than 26 h."

used=$(df --output=pcent "$DATA" | tail -1 | tr -dc 0-9)
[ "$used" -lt 90 ] || add "Disk ${used}% full."

[ -z "$problems" ] && exit 0
printf "%s" "$problems"
[ -n "$ALERT_CMD" ] && $ALERT_CMD "$problems"
exit 1
