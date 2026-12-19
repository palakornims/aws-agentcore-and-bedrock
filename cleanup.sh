#!/bin/bash
# Stop everything this POC starts on your Mac, then check that it is gone.
#   ./cleanup.sh             stop the local servers, the agent, Playwright MCP and the emulator
#   ./cleanup.sh --reports   also delete test output: reports/, .playwright-mcp/ and the
#                            screenshots and snapshots the agent saved in this folder
#   ./cleanup.sh --docker    also remove the emulator's Docker image, network and run files
#   ./cleanup.sh --all       all of the above
# Only processes started from this folder are stopped. It never calls real AWS: following
# the README creates nothing there (qa_agent.py only calls the Bedrock model).
set -uo pipefail
cd "$(dirname "$0")"
ROOT=$(pwd -P)
REPORTS=0 DOCKER=0
for arg in "$@"; do
  case "$arg" in
    --reports) REPORTS=1 ;;
    --docker) DOCKER=1 ;;
    --all) REPORTS=1 DOCKER=1 ;;
    *) sed -n '2,9p' "$0"; exit 2 ;;
  esac
done

cwd_of() {   # the working folder of a process
  if [ -e "/proc/$1/cwd" ]; then readlink "/proc/$1/cwd"
  else lsof -a -p "$1" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p'; fi
}
children() {  # a process and all its descendants (Playwright starts Chrome as a child)
  echo "$1"
  for c in $(pgrep -P "$1" 2>/dev/null); do children "$c"; done
}

echo "== Stopping POC processes"
PIDS=""
for pattern in "web\.py" "demo-app/app\.py" "qa_agent\.py" "poc\.py" "test_stack\.py" "@playwright/mcp" "playwright-mcp" "mcp\.sh"; do
  for pid in $(pgrep -f "$pattern" 2>/dev/null); do
    [ "$pid" = "$$" ] && continue
    [ "$(cwd_of "$pid")" = "$ROOT" ] || continue
    echo "  $pid  $(ps -o command= -p "$pid" | cut -c1-90)"
    PIDS="$PIDS $(children "$pid")"
  done
done
PIDS=$(echo $PIDS | tr ' ' '\n' | sort -un | tr '\n' ' ')
if [ -n "${PIDS// /}" ]; then
  kill -TERM $PIDS 2>/dev/null
  kill -CONT $PIDS 2>/dev/null   # a process paused with Ctrl+Z only handles TERM once resumed
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    alive=""; for p in $PIDS; do kill -0 "$p" 2>/dev/null && alive="$alive $p"; done
    [ -z "$alive" ] && break; sleep 0.5
  done
  [ -n "$alive" ] && { echo "  forcing:$alive"; kill -KILL $alive 2>/dev/null; }
else
  echo "  none running"
fi

echo "== Stopping the emulator"
if docker ps --format '{{.Names}}' 2>/dev/null | grep -qx aws-emulator; then
  ./emulator.sh stop >/dev/null && echo "  stopped; its stack and all its resources are gone (state is in memory only)"
else
  echo "  not running"
fi

if [ $DOCKER = 1 ]; then
  echo "== Removing the emulator's Docker image, network and run files"
  docker rmi aws-emulator >/dev/null 2>&1 && echo "  image removed" || echo "  no image"
  docker network rm aws-emulator >/dev/null 2>&1 && echo "  network removed" || echo "  no network"
  rm -rf "$HOME/.aws/emulator/9297" "$HOME/.aws/emulator/9297.env" && echo "  ~/.aws/emulator/9297 removed"
fi

if [ $REPORTS = 1 ]; then
  echo "== Deleting test output"
  rm -rf reports .playwright-mcp
  find . -maxdepth 1 -type f \( -iname '*.png' -o -iname '*.jpg' -o -iname '*.jpeg' -o -iname '*.webp' \
    -o -iname '*.gif' -o -name '*.yml' \) -print -delete | sed 's/^/  deleted /'
  echo "  reports/ and .playwright-mcp/ deleted"
fi

echo "== Check"
ok=1
for port in 8000 8100 8931 9297; do
  if lsof -nP -iTCP:$port -sTCP:LISTEN >/dev/null 2>&1; then
    echo "  port $port is still in use: $(lsof -nP -iTCP:$port -sTCP:LISTEN | awk 'NR==2{print $1" pid "$2}')"; ok=0
  fi
done
docker ps --format '{{.Names}}' 2>/dev/null | grep -qx aws-emulator && { echo "  emulator container still running"; ok=0; }
[ $ok = 1 ] && echo "  all clean: ports 8000, 8100, 8931 and 9297 are free, no emulator container"
