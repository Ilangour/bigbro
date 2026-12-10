#!/usr/bin/env bash
# Generates the missing secrets (never replaces an existing secret).
# WebDAV login: random password in clear text in secrets/webdav-password.txt
# (to copy into the iPhone app), and its hashed version (bcrypt) in secrets/htpasswd.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p secrets && chmod 700 secrets
if [ ! -e secrets/htpasswd ]; then
  user=bigbro
  pw=$(openssl rand -base64 18 | tr -d '/+=')
  printf 'user: %s\npassword: %s\n' "$user" "$pw" > secrets/webdav-password.txt
  docker run --rm httpd:2.4-alpine htpasswd -nbB "$user" "$pw" > secrets/htpasswd
  echo "OK: WebDAV login created in secrets/webdav-password.txt"
fi
# rag service: Postgres password and Bearer token of the MCP server (never printed).
for f in db-password mcp-token; do
  [ -e "secrets/$f" ] || { openssl rand -hex 32 > "secrets/$f"; echo "OK: secrets/$f created"; }
done
chmod 600 secrets/*
# Read inside the Postgres container by the postgres user (uid 999); stays protected on
# the host by the secrets/ directory being 700.
chmod 644 secrets/db-password
