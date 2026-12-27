#!/usr/bin/env bash
# Tests setup.sh, pair.sh and install-dashboard.sh with fake docker, tailscale, curl and df, in a temporary folder.
# Never touches real data, a real address or the real Docker: only the commands linked below can be found.
T=$(mktemp -d) || exit 2
listener=""
trap '[ -z "$listener" ] || kill "$listener" 2>/dev/null; rm -rf "$T"' EXIT
here=$(cd "$(dirname "$0")" && pwd)
C=$T/repo/infra/compose
mkdir -p "$C" "$T/repo/infra/dashboard" "$T/bin" "$T/state"
cp "$here"/setup.sh "$here"/pair.sh "$here"/tailscale.sh "$here"/gen-password.sh "$C/" || exit 2
cp "$here"/../dashboard/* "$T/repo/infra/dashboard/"
# Every command the scripts may use. All of them come with macOS too, with the options used.
for c in env bash sh sed grep tr head tail cut cat awk find mktemp mv cp rm mkdir touch chmod id dirname seq openssl; do
  ln -s "$(command -v $c)" "$T/bin/$c"
done
fake() { cat > "$T/bin/$1"; chmod +x "$T/bin/$1"; }
fake docker <<'F'
#!/bin/sh
s=$HOME/state
all="$*"
count() { n=$(($(cat "$s/$1" 2>/dev/null || echo 0) + 1)); echo $n > "$s/$1"; }
# Like the real one: the reader may leave before the end.
show() { while IFS= read -r l; do echo "$l" || exit 255; [ -n "$paused" ] || { paused=1; /bin/sleep 0.1; }; done < "$1"; }
case "$all" in
  "compose version") ;;
  info*MemTotal*) echo 16000000000 ;;
  info*NCPU*) echo 4 ;;
  info) if [ -f "$s/info-error" ]; then cat "$s/info-error" >&2; exit 1; fi ;;
  "image inspect"*) exit 1 ;;
  "compose port webdav"*) cat "$s/webdav-port" 2>/dev/null || exit 1 ;;
  "compose port"*) exit 1 ;;
  "compose up"*) /bin/sleep 0.3; cat "$s/build-log" 2>/dev/null; [ ! -f "$s/build-fails" ] ;;
  "compose ps"*) for last; do :; done; echo "$last" ;;
  "compose exec -T webdav sh"*) [ ! -f "$s/old-image" ] ;;
  "compose exec -T webdav qrencode"*) echo exec >> "$s/qr"; cat > "$s/link"; [ ! -f "$s/slow-qr" ] || { echo half; /bin/sleep 2; }; echo PNG ;;
  "compose exec -T transcriber du"*) count du; echo "$((n * 1000000))	/models" ;;
  "run --rm -i alpine"*) echo run >> "$s/qr"; cat > "$s/link"; [ ! -f "$s/offline" ] || exit 1; echo PNG ;;
  "run --rm httpd"*) [ ! -f "$s/offline" ] || { echo "dial tcp: lookup registry-1.docker.io: no such host" >&2; exit 125; }; echo 'bigbro:hash' ;;
  inspect*Status*) echo running ;;
  inspect*StartedAt*) echo 2026-01-05T09:00:00Z ;;
  inspect*RestartCount*) if [ -f "$s/crashes" ]; then count restarts; echo $n; else echo 0; fi ;;
  "logs --since"*rag) echo "model loaded in fp32" ;;
  "logs --since"*) count logs; if [ $n -gt "$(cat "$s/ready-after" 2>/dev/null || echo 0)" ]; then show "$s/log"; else echo Loading; fi ;;
  "compose logs"*) cat "$s/old-log" 2>/dev/null; show "$s/log" ;;
  *) echo "fake docker: $all" >&2; exit 2 ;;
esac
F
fake tailscale <<'F'
#!/bin/sh
[ ! -f "$HOME/state/signed-out" ] || exit 1
[ "$1" = status ] && printf '%s\n' '{' '  "BackendState": "Running",' '  "Self": {' "$(cat "$HOME/state/expiry" 2>/dev/null)" '    "DNSName": "test.example.ts.net."' '  }' '}'
exit 0
F
fake curl <<'F'
#!/bin/sh
cat > /dev/null
for url; do :; done
echo "$url" >> "$HOME/state/urls"
printf 404
F
fake df <<'F'
#!/bin/sh
echo "Filesystem 1024-blocks Used Available Capacity Mounted on"
echo "/dev/disk 100 50 $(cat "$HOME/state/free" 2>/dev/null || echo 90000000) 50% /"
F
fake sleep <<'F'
#!/bin/sh
exec /bin/sleep 0.02
F
fake systemctl <<'F'
#!/bin/sh
echo "$*" >> "$HOME/state/systemctl"
F
fake uname <<'F'
#!/bin/sh
echo Linux
F

bad=0
run() { env -i HOME="$T" TMPDIR="$T" PATH="$T/bin" "$@" > "$T/out" 2>&1; code=$?; }
is() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: '$2', expected '$3'"; tail -n 30 "$T/out"; bad=1; fi; }
has() { if grep -qF -- "$2" "$T/out"; then echo "ok   $1"; else echo "FAIL $1: no '$2' in"; tail -n 30 "$T/out"; bad=1; fi; }
times() { grep -c -- "$1" "$T/out"; }
# A new machine, with ports that nothing uses, and the models already there.
fresh() {
  rm -rf "$T/state" "$T/repo/data" "$C/secrets"; mkdir "$T/state"
  printf 'WEBDAV_PORT=18090\nRAG_PORT=18091' > "$C/.env"
  echo "INFO Watching /data/inbox every 30 s" > "$T/state/log"
}
lines() { awk -v n="$1" 'BEGIN { for (i = 1; i < n; i++) print "2026-01-05 09:00:00 INFO part " i ": 900 s of audio, transcription 400.0 s" }'; }

for n in 5 100 60000; do
  fresh; lines "$n" >> "$T/state/log"; run "$C/setup.sh"
  is "log of $n lines: ready" "$(tail -n 1 "$T/out")" "READY: scan the QR code with the BigBro app."
  is "log of $n lines: no wait" "$(times 'Models:')" 0
done

is "Tailscale without an end: nothing said" "$(times 'sign this computer out')" 0

fresh; echo '    "KeyExpiry": "2027-06-24T10:00:00Z",' > "$T/state/expiry"; run "$C/setup.sh"
has "the day Tailscale signs out" "Tailscale will sign this computer out on 2027-06-24:"
has "what to do" 'https://login.tailscale.com/admin/machines, this computer, its "..." menu, "Disable key expiry".'
is "and READY is still the last line" "$(tail -n 1 "$T/out")" "READY: scan the QR code with the BigBro app."

fresh; echo "INFO Watching /data/inbox every 30 s" > "$T/state/old-log"; echo 3 > "$T/state/ready-after"; run "$C/setup.sh"
is "'Watching' from before a restart is not ready" "$(times 'Models:')" 3
has "the wait tells what is there" "Models: 1024 MB here, about 3900 MB in all"
is "the code comes before the models" "$(grep -n 'QR code of\|^5/5' "$T/out" | sed 's/^[0-9]*://' | cut -c 1-3 | tr '\n' ' ')" "QR  5/5 "

fresh; { echo "ERROR NO DIARIZATION: could not load"; lines 60000; } >> "$T/state/log"; run "$C/setup.sh"
has "NO DIARIZATION seen in a long log" "WARNING: voices will not be told apart"

fresh; run "$C/setup.sh"
is "a setting is added on its own line" "$(grep -c '^RAG_PORT=18091$' "$C/.env")" 1
grep -q ':18090/' "$T/state/urls" && ! grep -v ':18090/' "$T/state/urls" | grep -q .; is "WEBDAV_PORT of .env: checks" $? 0
is "WEBDAV_PORT of .env: QR code" "$(grep -c '%3A18090%2F' "$T/state/link")" 1
printf ' DATA_DIR = "/a b/c" \r\n' >> "$C/.env"
is "a folder with a space, quotes, a Windows end of line" "$(cd "$C" && . ./tailscale.sh && setting DATA_DIR x)" "/a b/c"
sed -i.old '$d' "$C/.env"; rm "$C/.env.old"
cp "$C/secrets/webdav-password.txt" "$T/before"; cp "$C/.env" "$T/settings"
echo '[]' > "$T/repo/data/inbox/audios.json"; run "$C/setup.sh"
has "a file written by this computer is no phone" "QR code of"
echo x > "$T/repo/data/inbox/2026-01-05_09-00-00 1.m4a"; rm "$T/state/qr"; echo 127.0.0.1:18090 > "$T/state/webdav-port"; run "$C/setup.sh"
has "a second run, already paired" "A phone is already paired"
is "it ends with READY" "$(tail -n 1 "$T/out" | cut -c 1-6)" "READY:"
is "it opens no code" "$(ls "$T/state" | grep -c '^qr$')" 0
cmp -s "$T/before" "$C/secrets/webdav-password.txt" && cmp -s "$T/settings" "$C/.env"; is "same password, same settings" $? 0
echo 127.0.0.1:8090 > "$T/state/webdav-port"; run "$C/setup.sh"
has "the port has changed: a new code" "QR code of"

fresh; echo "Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?" > "$T/state/info-error"; run "$C/setup.sh"
is "Docker stopped: exit code" $code 1
has "Docker stopped" "TODO: start Docker"
echo "permission denied while trying to connect to the Docker daemon socket" > "$T/state/info-error"; run "$C/setup.sh"
has "Docker refused" 'log out and back in: sudo usermod -aG docker $USER'
is "Docker refused is not Docker stopped" "$(times 'start Docker')" 0

fresh; mv "$T/bin/docker" "$T/bin/openssl" "$T"; touch "$T/state/signed-out"; echo 5000000 > "$T/state/free"; run "$C/setup.sh"
mv "$T/docker" "$T/openssl" "$T/bin/"
is "all that is missing, in one run" "$(grep '^TODO' "$T/out" | cut -c 7-21 | tr '\n' '|')" "install openssl|install Docker:|free some disk |connect Tailsca|"

python3 -c 'import socket, time
s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen(5); print(s.getsockname()[1], flush=True); time.sleep(60)' > "$T/port" & listener=$!
until [ -s "$T/port" ]; do /bin/sleep 0.1; done
used=$(cat "$T/port")
fresh; printf 'WEBDAV_PORT=%s\nRAG_PORT=18091\n' "$used" > "$C/.env"; run "$C/setup.sh"
has "port taken: which one, and what to write" "port $used is used by another program. Choose another one: echo WEBDAV_PORT=$((used + 5)) >> '$C/.env'"
is "port taken: nothing started" "$(times '^3/5')" 0
echo "127.0.0.1:$used" > "$T/state/webdav-port"; run "$C/setup.sh"
is "port taken by BigBro itself" "$(tail -n 1 "$T/out" | cut -c 1-6)" "READY:"

fresh; touch "$T/state/build-fails"
echo '#9 failed to do request: Head "https://registry-1.docker.io/v2/": dial tcp: lookup registry-1.docker.io: no such host' > "$T/state/build-log"; run "$C/setup.sh"
has "network lost during the build" "TODO: No Internet connection: run this again, it continues where it stopped."
echo '#9 ERROR: something else' > "$T/state/build-log"; run "$C/setup.sh"
has "another error: its last lines" "ERROR: something else"
is "another error is not the network" "$(times 'No Internet')" 0

fresh; touch "$T/state/offline"; run "$C/setup.sh"
has "network lost during the passwords" "TODO: No Internet connection"
rm "$T/state/offline"; run "$C/setup.sh"
is "then it works" "$(tail -n 1 "$T/out" | cut -c 1-6)" "READY:"
is "with a login" "$(cat "$C/secrets/htpasswd")" "bigbro:hash"

fresh; echo 99 > "$T/state/ready-after"; touch "$T/state/crashes"; echo "Please check your internet connection and try again." > "$T/state/log"; run "$C/setup.sh"
has "network lost during the models" "TODO: No Internet connection"

fresh; run "$C/setup.sh"; png=$C/secrets/pairing.png
is "QR code: only this user can read it" "$(ls -l "$png" | cut -c 1-10)" "-rw-------"
is "QR code: made without a download" "$(cat "$T/state/qr")" exec
touch "$T/state/old-image"; run "$C/pair.sh"
is "webdav image without qrencode: the earlier way" "$(tail -n 1 "$T/state/qr") $(cat "$png")" "run PNG"
has "and it says so" "needs the Internet"
rm "$png"; touch "$T/state/offline"; run "$C/pair.sh"
is "webdav image without qrencode, no network: exit code" $code 1
is "and nothing left behind" "$(ls "$C/secrets" | grep -c pairing)" 0
rm "$T/state/old-image"; touch "$T/state/slow-qr"
env -i HOME="$T" PATH="$T/bin" "$C/pair.sh" > "$T/out" 2>&1 & pid=$!
for _ in $(seq 100); do [ ! -s "$png.tmp" ] || break; /bin/sleep 0.05; done
kill "$pid"; wait "$pid"
is "stopped in the middle: nothing left behind" "$(ls "$C/secrets" | grep -c pairing)" 0

for answer in 0 1; do
  fresh; printf '#!/bin/sh\necho "$*" >> "$HOME/state/loginctl"\nexit %s\n' "$answer" | fake loginctl; run "$T/repo/infra/dashboard/install-dashboard.sh" me
  is "dashboard, linger answers $answer: exit code" $code 0
  is "dashboard, linger answers $answer: started" "$(grep -c 'enable --now bigbro-dashboard@me.timer\|enable bigbro-answer-me.path' "$T/state/systemctl")" 2
  is "dashboard, linger answers $answer: command printed" "$(times 'sudo loginctl enable-linger')" "$answer"
done
exit $bad
