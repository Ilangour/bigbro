#!/usr/bin/env bash
# Tests what one login can do in the folder of another, on the real Apache with invented accounts, in a temporary
# folder and a container of its own. Another configuration can be tried: webdav/test_accounts.sh <httpd.conf>
here=$(cd "$(dirname "$0")" && pwd)
conf=${1:-$here/httpd.conf}
conf=$(cd "$(dirname "$conf")" && pwd)/$(basename "$conf")
[ -r "$conf" ] || { echo "Cannot read $conf"; exit 2; }
T=$(mktemp -d) || exit 2
name=bigbro-test-accounts-$$
trap 'docker rm -f $name >/dev/null 2>&1; rm -rf "$T"' EXIT
trap 'exit 130' INT TERM HUP
image=compose-webdav  # built by infra/compose, else here
docker image inspect $image >/dev/null 2>&1 || { image=bigbro-webdav-test; docker build -q -t $image "$here" >/dev/null || exit 2; }

mkdir -p "$T"/inbox/{zoe,leo} "$T/locks" "$T/logins"
for who in zoe leo bigbro; do
  password=$(openssl rand -hex 12)
  docker run --rm -i --entrypoint htpasswd $image -niB $who <<< "$password" | grep . >> "$T/htpasswd" || exit 2
  printf 'machine 127.0.0.1 login %s password %s\n' $who "$password" > "$T/logins/$who"
done
docker run -d --name $name --user "$(id -u):$(id -g)" -e DEFAULT_OWNER=me -p 127.0.0.1::8080 --add-host rag:127.0.0.1 \
  -v "$conf:/usr/local/apache2/conf/httpd.conf:ro" -v "$T/inbox:/data/inbox" -v "$T/locks:/locks" \
  -v "$T/htpasswd:/secrets/htpasswd:ro" $image >/dev/null || exit 2
B=http://$(docker port $name 8080 | head -n 1)
for _ in $(seq 50); do curl -s -m 2 -o /dev/null "$B/" && break; sleep 0.2; done

bad=0
is() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: $2, expected $3"; bad=1; fi; }
# as <login> <curl options>: the HTTP status
as() { local who=$1; shift; curl -s -m 20 --path-as-is --netrc-file "$T/logins/$who" -o "$T/answer" -w '%{http_code}' "$@"; }
to() { as "$1" -X "$2" -H "Destination: $B/$4" "$B/$3"; }
put() { as "$1" -T "$T/file" "$B/$2"; }
state() { (cd "$T/inbox" && find . | sort | while IFS= read -r f; do echo "$f"; [ -d "$f" ] || cat "$f"; done); }

echo hers > "$T/file"
echo his > "$T/inbox/leo/settings.json"
echo top > "$T/inbox/audios.json"

is "PUT in one's own folder" "$(put zoe zoe/a.json)" 201
is "PUT again" "$(put zoe zoe/a.json)" 204
is "PUT at the top, with its login" "$(put bigbro b.json)" 201
is "GET" "$(as zoe "$B/zoe/a.json") $(cat "$T/answer")" "200 hers"
is "PROPFIND" "$(as zoe -X PROPFIND -H 'Depth: 1' "$B/zoe/")" 207
is "DELETE" "$(as zoe -X DELETE "$B/zoe/a.json")" 204
is "no login" "$(curl -s -m 20 -o /dev/null -w '%{http_code}' "$B/zoe/")" 401

put zoe zoe/x > /dev/null
before=$(state)
for method in MOVE COPY; do
  is "$method to another folder, new file" "$(to zoe $method zoe/x leo/erase-1.json)" 403
  is "$method to another folder, over a file" "$(to zoe $method zoe/x leo/settings.json)" 403
  is "$method to the top" "$(to zoe $method zoe/x settings.json)" 403
  is "$method in one's own folder" "$(to zoe $method zoe/x zoe/y)" 403
  is "$method from another folder" "$(to zoe $method leo/settings.json zoe/y)" 403
  is "$method from the top to a folder" "$(to bigbro $method b.json zoe/y)" 403
  is "$method of a whole folder, by the login of the top" "$(to bigbro $method zoe/ taken/)" 403
done
for path in leo/settings.json zoe/../leo/settings.json /leo/settings.json audios.json; do
  is "GET $path" "$(as zoe "$B/$path")" 401
  is "PUT $path" "$(put zoe "$path")" 401
  for method in DELETE PROPPATCH LOCK; do is "$method $path" "$(as zoe -X $method "$B/$path")" 401; done
done
is "PROPFIND another folder" "$(as zoe -X PROPFIND -H 'Depth: 1' "$B/leo/")" 401
is "MKCOL in another folder" "$(as zoe -X MKCOL "$B/leo/d")" 401
is "the login of the top, GET in a folder" "$(as bigbro "$B/zoe/x")" 401
is "the login of the top, DELETE a folder" "$(as bigbro -X DELETE "$B/zoe/")" 401
is "nothing changed" "$(state)" "$before"

as zoe "$B/api/search?q=biopsie+de+maman" > /dev/null
docker logs $name > "$T/log" 2>&1
is "a search is in the log" "$(grep -c 'GET /api/search' "$T/log")" 1
is "its words are not" "$(grep -c biopsie "$T/log")" 0
exit $bad
