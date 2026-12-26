#!/usr/bin/env bash
# Generates the missing secrets (never replaces an existing secret).
# WebDAV login: random password in clear text in secrets/webdav-password.txt
# (to copy into the iPhone app), and its hashed version (bcrypt) in secrets/htpasswd.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p secrets/users secrets/mcp-tokens && chmod 700 secrets secrets/users secrets/mcp-tokens  # add-user.sh
if [ ! -s secrets/htpasswd ]; then  # empty: an earlier run was cut
  user=bigbro
  pw=$(openssl rand -base64 18 | tr -d '/+=')
  printf 'user: %s\npassword: %s\n' "$user" "$pw" > secrets/webdav-password.txt
  hash=$(docker run --rm httpd:2.4-alpine htpasswd -nbB "$user" "$pw")  # fails without the Internet, the first time
  printf '%s\n' "$hash" > secrets/htpasswd
  echo "OK: WebDAV login created in secrets/webdav-password.txt"
fi
# rag service: Postgres password and Bearer token of the MCP server (never printed).
for f in db-password mcp-token; do
  [ -e "secrets/$f" ] || { openssl rand -hex 32 > "secrets/$f"; echo "OK: secrets/$f created"; }
done
find secrets -maxdepth 1 -type f -exec chmod 600 {} +  # files only: users/ and mcp-tokens/ stay 700
# Read inside the Postgres container by the postgres user (uid 999); stays protected on
# the host by the secrets/ directory being 700.
chmod 644 secrets/db-password
