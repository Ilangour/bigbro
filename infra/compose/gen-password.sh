#!/usr/bin/env bash
# Génère l'identifiant WebDAV : mot de passe aléatoire en clair dans secrets/webdav-password.txt
# (à recopier dans l'app iPhone), et sa version chiffrée (bcrypt) dans secrets/htpasswd.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p secrets && chmod 700 secrets
[ -e secrets/htpasswd ] && { echo "secrets/htpasswd existe déjà, rien à faire."; exit 0; }
user=ilan
pw=$(openssl rand -base64 18 | tr -d '/+=')
printf 'utilisateur: %s\nmot de passe: %s\n' "$user" "$pw" > secrets/webdav-password.txt
docker run --rm httpd:2.4-alpine htpasswd -nbB "$user" "$pw" > secrets/htpasswd
chmod 600 secrets/*
echo "OK : identifiant créé dans secrets/webdav-password.txt"
