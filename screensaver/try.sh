#!/bin/bash
# Try the app without the agent: writes a sample status.json in a temporary folder, launches the app
# pointed there with IDLE_AGENT_DATA_DIR, and quits it after 15 s. Never touches ~/.local/share.
#
# To see the screen saver: keep mouse and keyboard still for a few seconds after launch, then move the
# mouse to see the farewell message. DURATION=40 ./try.sh gives you more time.
set -euo pipefail
cd "$(dirname "$0")"

BIN="build.noindex/IdleAgent.app/Contents/MacOS/IdleAgent"
[ -x "$BIN" ] || ./build.sh

DATA="$(mktemp -d "${TMPDIR:-/tmp}/idle-agent-try.XXXXXX")"
NOW="$(date -u +%Y-%m-%dT%H:%M:%S+00:00)"
TASK_START="$(date -u -v-23M +%Y-%m-%dT%H:%M:%S+00:00)"
cat > "$DATA/status.json" <<JSON
{
 "phase": "working",
 "task": {"id": "try-1", "title": "Tidy yesterday's notes", "type": "memory", "started": "$TASK_START"},
 "session": {"started": "$TASK_START", "done": 2, "failed": 1},
 "memory": {"free_pct": 41, "swap_mb": 96},
 "tokens_per_s": 18.4,
 "message": "Sample status written by try.sh",
 "manual": false,
 "queue_url": "",
 "updated": "$NOW"
}
JSON

IDLE_AGENT_DATA_DIR="$DATA" IDLE_AGENT_INACTIVITY_S="${INACTIVITY:-5}" "$BIN" &
PID=$!
echo "Idle Agent started (pid $PID), data in $DATA"
sleep "${DURATION:-15}"

if kill -0 "$PID" 2>/dev/null; then
    echo "Process still alive after ${DURATION:-15} s: good. Quitting it."
    kill "$PID"
    wait "$PID" 2>/dev/null || true
    RESULT=0
else
    echo "ERROR: the process exited on its own." >&2
    RESULT=1
fi
echo "Files in the data folder: $(ls "$DATA" | tr '\n' ' ')"
rm -rf "$DATA"
exit $RESULT
