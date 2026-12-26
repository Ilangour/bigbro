#!/usr/bin/env bash
# Registers the "bigbro" MCP server in Claude Code (user scope), without printing the token.
# Run again if secrets/mcp-token changes. Also removes the registration under the old name "capte".
set -euo pipefail
cd "$(dirname "$0")"
. ./tailscale.sh
for old in capte bigbro; do claude mcp remove --scope user "$old" >/dev/null 2>&1 || true; done
claude mcp add --scope user --transport http bigbro "http://127.0.0.1:$(setting RAG_PORT 8091)/mcp" \
  --header "Authorization: Bearer $(cat secrets/mcp-token)" >/dev/null
echo "OK: bigbro MCP server registered (check with: claude mcp list)"
