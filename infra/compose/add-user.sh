#!/usr/bin/env bash
# Adds a BigBro user: their own upload folder, WebDAV login and search (MCP) token.
#   ./add-user.sh <name>        name: lowercase letters, digits, - and _ (e.g. alice)
# Secrets are written to files, never printed:
#   secrets/users/<name>.txt       WebDAV login (user/password), for: ./pair.sh <name>
#   secrets/mcp-tokens/<name>      their search (MCP) token: it only ever opens their own transcripts
# Effective at once: Apache reads htpasswd on each request, the RAG reads the tokens folder.
set -euo pipefail
cd "$(dirname "$0")"
. ./tailscale.sh  # setting()
name=${1:-}
[[ "$name" =~ ^[a-z0-9][a-z0-9_-]{0,31}$ ]] || { echo "Usage: $0 <name> (a-z, 0-9, - and _, 32 max)"; exit 2; }
[ "$name" != bigbro ] && [ "$name" != api ] || { echo "$name is a reserved name"; exit 2; }
DATA=$(setting DATA_DIR ../../data)
mkdir -p secrets/users secrets/mcp-tokens "$DATA/inbox/$name"
chmod 700 secrets secrets/users secrets/mcp-tokens
touch secrets/htpasswd
if grep -q "^$name:" secrets/htpasswd; then
  echo "$name already has a login (secrets/users/$name.txt)"
else
  pw=$(openssl rand -base64 18 | tr -d '/+=')
  (umask 077; printf 'user: %s\npassword: %s\n' "$name" "$pw" > "secrets/users/$name.txt")
  docker run --rm httpd:2.4-alpine htpasswd -nbB "$name" "$pw" | grep . >> secrets/htpasswd
  echo "OK: WebDAV login in secrets/users/$name.txt"
fi
[ -e "secrets/mcp-tokens/$name" ] || { (umask 077; openssl rand -hex 32 > "secrets/mcp-tokens/$name"); echo "OK: search token in secrets/mcp-tokens/$name"; }
echo "Pair their phone: ./pair.sh $name"
