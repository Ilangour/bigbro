#!/bin/sh
# Tests check.sh with fake docker, curl, df, tailscale and uptime, in a temporary folder. Never touches real data or a real address.
T=$(mktemp -d) || exit 2
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/compose/secrets" "$T/bin"
cd "$(dirname "$0")" && cp check.sh add-user.sh tailscale.sh "$T/compose/" || exit 2
echo http://example.invalid/x > "$T/compose/secrets/ntfy-url"
cat > "$T/bin/docker" <<'F'
#!/bin/sh
case "$*" in "compose logs --since 20m webdav") cat "$HOME/log" 2>/dev/null; exit ;; esac
for last; do :; done
[ "$last" = "$(cat "$HOME/down" 2>/dev/null)" ] || echo running
F
cat > "$T/bin/curl" <<'F'
#!/bin/sh
[ -f "$HOME/offline" ] && exit 6
echo sent >> "$HOME/curls"
F
cat > "$T/bin/df" <<'F'
#!/bin/sh
echo "Filesystem 1024-blocks Used Available Capacity Mounted on"; echo "/dev/disk 1000000000 50 $(cat "$HOME/free") 95% /"
F
cat > "$T/bin/tailscale" <<'F'
#!/bin/sh
cat "$HOME/tailscale" 2>/dev/null
F
sed "s|/proc/uptime|$T/uptime|" check.sh > "$T/compose/check.sh"
chmod +x "$T"/bin/*

D=$T/data bad=0
fresh() { rm -rf "$D" "$T/curls" "$T/offline" "$T/down" "$T/log" "$T/tailscale"; echo 11000000 > "$T/free"; echo '90000.12 1.00' > "$T/uptime"; mkdir -p "$D/inbox/mia" "$D/transcripts/mia" "$D/failed/mia" "$D/dashboard/mia"; }
check() { HOME=$T PATH=$T/bin:/usr/bin:/bin DATA_DIR=${1-$D} bash "$T/compose/check.sh" > "$T/out" 2>&1; code=$?; }
alerts() { if [ -f "$T/curls" ]; then wc -l < "$T/curls"; else echo 0; fi; }
is() { if [ "$2" -eq "$3" ]; then echo "ok   $1"; else echo "FAIL $1: $2, expected $3"; cat "$T/out"; bad=1; fi; }
part() { echo x > "$D/inbox/mia/2026-12-25_09-00-00 $1.m4a"; touch -d "$2" "$D/inbox/mia/2026-12-25_09-00-00 $1.m4a"; }

fresh; check
is "nothing wrong: exit code" $code 0
is "nothing wrong: no output" "$(wc -c < "$T/out")" 0

fresh; part 1 '2 hours ago'; for i in 1 2 3 4; do check; done
is "a problem: exit code" $code 1
is "one unchanged problem, 4 checks: alerts" "$(alerts)" 1
part 2 '2 hours ago'; check
is "same problem, another count" "$(alerts)" 1
echo x > "$D/failed/mia/a.m4a"; echo e > "$D/failed/mia/a.m4a.error.txt"; check; check
is "a new kind of problem" "$(alerts)" 2
is "a failed recording counts as 1" "$(grep -c '^1 recording(s) in data/failed' "$T/out")" 1
rm "$D"/inbox/mia/*; check
is "one of the two solved" "$(alerts)" 2
part 3 '2 hours ago'; check
is "it came back" "$(alerts)" 3
rm "$D"/inbox/mia/* "$D"/failed/mia/*; check
is "all solved" $code 0
echo x > "$D/failed/mia/b.m4a"; check
is "a new failure later" "$(alerts)" 4

fresh; echo rag > "$T/down"; check; echo db > "$T/down"; check
is "another service down" "$(alerts)" 2

fresh; part 1 '2 hours ago'; touch "$T/offline"; check; check
is "phone alert not sent: exit code" $code 1
rm "$T/offline"; check; check
is "sent once it works again" "$(alerts)" 1

fresh; echo '{}' > "$D/transcripts/mia/old.json"; touch -d '9 hours ago' "$D/transcripts/mia/old.json"; part 1 now; check
is "a part just arrived after a quiet night" $code 0
part 1 '2 hours ago'; echo '{}' > "$D/transcripts/mia/new.json"; check
is "a queue that moves" $code 0

fresh; part 1 '10 hours ago'; echo '300.55 1.00' > "$T/uptime"; check
is "a part of last night, just switched on" $code 0
echo '3700.55 1.00' > "$T/uptime"; check
is "still there after an hour" "$code$(alerts)" 11
rm "$T/uptime"; check
is "a computer that does not say when it started" $code 1

fresh; cat > "$T/log" <<'F'
webdav-1  | [26/Dec/2026:09:00:00 +0100] 201 PUT /mia/2026-12-25_09-00-00 1.m4a 0 900us
webdav-1  | [26/Dec/2026:09:00:01 +0100] 404 PUT /mia/2026-12-25_09-00-00 2.m4a 196 90us
webdav-1  | [26/Dec/2026:09:00:02 +0100] 502 GET /api/days 0 90us
webdav-1  | [26/Dec/2026:09:00:03 +0100] 201 PUT /mia/[a] 500 PUT b.m4a 0 90us
F
check
is "uploads accepted, or refused for good reason" $code 0
echo 'webdav-1  | [26/Dec/2026:09:00:04 +0100] 500 PUT /mia/2026-12-25_09-00-00 3.m4a 528 90us' >> "$T/log"; check; check
is "an upload the receiver could not write: alerts" "$(alerts)" 1
is "how many" "$(grep -c '^1 upload(s) refused' "$T/out")" 1
is "which one stays private" "$(grep -c 'mia\|2026' "$T/out")" 0

fresh; echo 9000000 > "$T/free"; check
is "9 GB free" "$code$(grep -c '^Only 9 GB free' "$T/out")" 11

in_days() { date -u -d "+$1 days" +%F; }
tailscale() { printf '{\n  "BackendState": "%s",\n  "Self": {\n    %s\n    "DNSName": "pc.example.ts.net."\n  }\n}\n' "$1" "$2" > "$T/tailscale"; }
fresh; tailscale Running "\"KeyExpiry\": \"$(in_days 15)T10:00:00Z\","; check
is "Tailscale signs out in 15 days" $code 0
tailscale Starting ''; check
is "Tailscale still starting" $code 0
tailscale Running ''; check
is "Tailscale never signs out" $code 0
tailscale Running "\"KeyExpiry\": \"$(in_days 13)T10:00:00Z\","; check; check
is "Tailscale signs out in 13 days: alerts" "$(alerts)" 1
is "which day" "$(grep -c "out on $(in_days 13):" "$T/out")" 1
tailscale NeedsLogin "\"KeyExpiry\": \"$(in_days -1)T10:00:00Z\","; check; check
is "then it has: another alert, one line" "$(alerts)$(wc -l < "$T/out")" 21
echo 'failed to connect to local tailscaled' > "$T/tailscale"; check
is "Tailscale without a readable answer" $code 0

fresh; echo '["seen 1.json"]' > "$D/dashboard/mia/processed.json"; touch -d '5 hours ago' "$D/dashboard/mia/processed.json"
echo '{"ai": "ok"}' > "$D/dashboard/mia/dashboard.json"
echo '{}' > "$D/transcripts/mia/seen 1.json"; touch -d '3 hours ago' "$D/transcripts/mia/seen 1.json"; check
is "a transcript written again" $code 0
echo '{}' > "$D/transcripts/mia/late 1.json"; check
is "a transcript that just arrived" $code 0
touch -d '3 hours ago' "$D/transcripts/mia/late 1.json"; check
is "a dashboard falling behind" "$(grep -c '^1 dashboard(s)' "$T/out")" 1
is "whose it is stays private" "$(grep -c 'mia\|late 1' "$T/out")" 0
echo '{"ai": "refused"}' > "$D/dashboard/mia/dashboard.json"; check
is "AI refused: the app tells" $code 0

fresh; rm "$T/compose/secrets/ntfy-url"; part 1 '2 hours ago'; check
is "no phone alerts set up: still printed" $code 1
is "and nothing sent" "$(alerts)" 0

# The same data as docker compose: DATA_DIR of .env, unless the environment has one
fresh; mkdir -p "$T/empty/inbox" "$T/empty/transcripts"; echo x > "$D/failed/mia/a.m4a"
printf '%s\n' 'OTHER=private' "DATA_DIR=\"$D\"  # the big disk" > "$T/compose/.env"; check ''
is "DATA_DIR of the settings file" "$(grep -c '^1 recording(s) in data/failed' "$T/out")" 1
is "the settings are not printed" "$(grep -c private "$T/out")" 0
check "$T/empty"
is "the environment wins" $code 0
HOME=$T PATH=$T/bin:/usr/bin:/bin DATA_DIR='' bash "$T/compose/add-user.sh" lea > "$T/out" 2>&1
is "a new user, in that folder" "$(find "$D/inbox/lea" -maxdepth 0 | wc -l)" 1
exit $bad
