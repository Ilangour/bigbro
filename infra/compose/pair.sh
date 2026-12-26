#!/usr/bin/env bash
# Makes the QR code that connects a phone to this machine, and opens it on the screen.
#   ./pair.sh            the owner of this machine
#   ./pair.sh alice      someone added with add-user.sh
# The code holds the address and the password: [REDACTED] it only to the phone concerned.
set -euo pipefail
cd "$(dirname "$0")"
. ./tailscale.sh
owner=${1:-}
[ -z "$owner" ] || [[ "$owner" =~ ^[a-z0-9][a-z0-9_-]{0,31}$ ]] || { echo "Usage: $0 [name]"; exit 2; }
if [ -n "$owner" ]; then login=secrets/users/$owner.txt make="./add-user.sh $owner"; else login=secrets/webdav-password.txt make=./setup.sh; fi
[ -r "$login" ] || { echo "No login yet: run $make first"; exit 1; }
host=$(ts_host) || { echo "Tailscale is not connected on this machine"; exit 1; }
value() { sed -n "$1s/^[^:]*: //p" "$login" | tr -d '\r\n'; }  # line 1: user, line 2: password
encode() { local s=$1 i c; for ((i = 0; i < ${#s}; i++)); do c=${s:i:1}; case $c in [a-zA-Z0-9.~_-]) printf %s "$c" ;; *) printf '%%%02X' "'$c" ;; esac; done; }
json="{\"url\":\"http://$host:$(setting WEBDAV_PORT 8090)/${owner:+$owner/}\",\"user\":\"$(value 1)\",\"password\":\"$(value 2)\"}"
out=secrets/pairing${owner:+-$owner}.png
# qrencode is in the webdav image, so this works offline. An image built before that does not have it.
if docker compose exec -T webdav sh -c 'command -v qrencode' > /dev/null 2>&1 < /dev/null; then
  qr() { docker compose exec -T webdav qrencode "$@"; }
else
  echo "Downloading the tool that makes the QR code: this needs the Internet."
  qr() { docker run --rm -i alpine:3.22 sh -c 'apk add -q --no-cache libqrencode-tools >&2 && qrencode "$@"' sh "$@"; }
fi
# Written next to it, then moved: a run that is cut leaves nothing behind.
trap 'rm -f "$out.tmp"' EXIT
trap 'exit 130' INT TERM HUP
umask 077
# The link goes through stdin, never on a command line that other programs could read.
printf 'bigbro://pair?c=%s' "$(encode "$json")" | qr -t PNG -s 8 -o - > "$out.tmp" && [ -s "$out.tmp" ] ||
  { echo "Could not make the QR code: check the Internet connection, then run this again"; exit 1; }
mv "$out.tmp" "$out"
echo "QR code of ${owner:-the owner of this machine}, for their phone only. If it does not open by itself, open this image: $PWD/$out"
# In the background: some image viewers only give control back when they are closed.
{ xdg-open "$out" || open "$out" || explorer.exe "$(wslpath -w "$out")"; } > /dev/null 2>&1 < /dev/null &
