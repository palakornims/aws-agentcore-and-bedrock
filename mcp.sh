#!/bin/bash
# Host the Playwright MCP server so an agent (a model) can drive a real browser through it.
# Usage: ./mcp.sh [--headed]      default is headless; --headed shows the browser window.
# Ctrl+C to stop. Needs Node (for npx) and Google Chrome.
set -euo pipefail
PORT=8931
MODE=--headless
[ "${1:-}" = "--headed" ] && MODE=
URL="http://127.0.0.1:$PORT/mcp"
# The browser may request only the apps under "Apps to test" in agent/test_targets.md.
ORIGINS=$(sed -n '/^## Apps to test/,/^## /p' "$(dirname "$0")/agent/test_targets.md" \
  | grep -oE 'https?://[^ )`/]+' | sort -u | paste -sd';' -)
[ -n "$ORIGINS" ] || { echo "No URLs under 'Apps to test' in agent/test_targets.md"; exit 1; }
cat <<MSG
Hosting Playwright MCP at $URL
Browser tools: navigate, click, type, snapshot, screenshot, network, console, and more.
Browser limited to: $ORIGINS

Point an MCP client at it with:
  {"mcpServers": {"playwright": {"url": "$URL"}}}

Ctrl+C to stop.
MSG
# --isolated gives each run a clean browser profile, so nothing is left behind.
exec npx -y @playwright/mcp@0.0.88 --browser chrome $MODE --isolated --allowed-origins "$ORIGINS" --port "$PORT"
