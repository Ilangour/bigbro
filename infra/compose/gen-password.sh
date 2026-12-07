#!/usr/bin/env bash
# Génère les secrets manquants (ne remplace jamais un secret existant).
# Identifiant WebDAV : mot de passe aléatoire en clair dans secrets/webdav-password.txt
# (à recopier dans l'app iPhone), et sa version chiffrée (bcrypt) dans secrets/htpasswd.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p secrets && chmod 700 secrets
if [ ! -e secrets/htpasswd ]; then
  user=ilan
  pw=$(openssl rand -base64 18 | tr -d '/+=')
  printf 'utilisateur: %s\nmot de passe: %s\n' "$user" "$pw" > secrets/webdav-password.txt
  docker run --rm httpd:2.4-alpine htpasswd -nbB "$user" "$pw" > secrets/htpasswd
  echo "OK : identifiant WebDAV créé dans secrets/webdav-password.txt"
fi
# Service rag : mot de passe Postgres et jeton Bearer du serveur MCP (jamais affichés).
for f in db-password mcp-token; do
  [ -e "secrets/$f" ] || { openssl rand -hex 32 > "secrets/$f"; echo "OK : secrets/$f créé"; }
done
chmod 600 secrets/*
# Lu dans le conteneur Postgres par l'utilisateur postgres (uid 999) ; reste protégé sur
# l'hôte par le dossier secrets/ en 700.
chmod 644 secrets/db-password
