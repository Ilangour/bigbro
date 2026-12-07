#!/usr/bin/env bash
# Enregistre le serveur MCP « capte » dans Claude Code (portée utilisateur), sans afficher le jeton.
# À relancer si secrets/mcp-token change.
set -euo pipefail
cd "$(dirname "$0")"
claude mcp remove --scope user capte >/dev/null 2>&1 || true
claude mcp add --scope user --transport http capte "http://127.0.0.1:${RAG_PORT:-8091}/mcp" \
  --header "Authorization: Bearer $(cat secrets/mcp-token)" >/dev/null
echo "OK : serveur MCP capte enregistré (vérifier avec : claude mcp list)"
