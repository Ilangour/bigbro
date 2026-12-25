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
json="{\"url\":\"http://$host:${WEBDAV_PORT:-8090}/${owner:+$owner/}\",\"user\":\"$(value 1)\",\"password\":\"$(value 2)\"}"
out=secrets/pairing${owner:+-$owner}.png
# The link goes through stdin, never on a command line that other programs could read.
(umask 077; printf 'bigbro://pair?c=%s' "$(encode "$json")" |
  docker run --rm -i alpine:3.22 sh -c 'apk add -q --no-cache libqrencode-tools >&2 && qrencode -t PNG -s 8 -o -' > "$out")
[ -s "$out" ] || { echo "Could not make the QR code"; exit 1; }
echo "QR code of ${owner:-the owner of this machine}, for their phone only: $PWD/$out"
{ xdg-open "$out" || open "$out" || explorer.exe "$(wslpath -w "$out")"; } >/dev/null 2>&1 || echo "Open this image to scan it."
