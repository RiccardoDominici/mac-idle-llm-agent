#!/bin/bash
# Installs the agent for the current user:
#   ~/.local/bin/idle-agent                      the command (a wrapper around this checkout)
#   ~/.config/mac-idle-llm-agent/config.json     copied from config.example.json, only if missing
#   /Applications/IdleAgent.app                  the app (menu bar, window, screen saver; built with swiftc);
#                                                ~/Applications when /Applications is not writable
#   <data_dir>/openhands/venv                    the harness: the OpenHands SDK in a Python environment of its own
#   ~/Library/LaunchAgents/io.github.mac-idle-llm-agent.{agent,app}.plist
# Re-runnable. `./install.sh --remove` unloads the LaunchAgents and removes the command, the app and
# the plists; the configuration, the queue and the journal are kept.
#
# Environment: PYTHON=/path/to/python3 to choose the interpreter (3.10 or newer);
#              IDLE_AGENT_SKIP_HARNESS=1 to leave the OpenHands SDK alone (neither installed nor updated);
#              IDLE_AGENT_SKIP_APP=1 to install the command and the agent only, without the app;
#              IDLE_AGENT_APP=/path/to/IdleAgent.app to install an already built app instead of building it;
#              IDLE_AGENT_APP_DIR=/some/folder to put the app there (default /Applications, else ~/Applications).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
NAME="mac-idle-llm-agent"
BIN="$HOME/.local/bin/idle-agent"
# the app goes with the other apps; a user who cannot write /Applications gets ~/Applications
if [ -n "${IDLE_AGENT_APP_DIR:-}" ]; then APP_DIR="$IDLE_AGENT_APP_DIR"
elif [ -w /Applications ]; then APP_DIR="/Applications"
else APP_DIR="$HOME/Applications"; fi
APP="$APP_DIR/IdleAgent.app"
# copies from earlier installs in the other place; none when the folder is chosen by hand (tests too)
OLD_APPS=()
if [ -z "${IDLE_AGENT_APP_DIR:-}" ]; then OLD_APPS=("$HOME/Applications/IdleAgent.app" "/Applications/IdleAgent.app"); fi
LA="$HOME/Library/LaunchAgents"
CONFIG="$HOME/.config/$NAME/config.json"
AGENT_LABEL="io.github.$NAME.agent"
APP_LABEL="io.github.$NAME.app"
DOMAIN="gui/$(id -u)"

unload() { launchctl bootout "$DOMAIN/$1" 2>/dev/null || true; }

# bootout returns before the old job has fully gone: a bootstrap right after it can fail with
# "5: Input/output error" and leave the LaunchAgent unloaded. Retry for up to 15 s.
load() {
  local tries=0
  until launchctl bootstrap "$DOMAIN" "$1" 2>/dev/null; do
    tries=$((tries + 1))
    if [ "$tries" -ge 15 ]; then
      launchctl bootstrap "$DOMAIN" "$1"   # last try, with its error shown
      return
    fi
    sleep 1
  done
}

if [ "${1:-}" = "--remove" ]; then
  for label in "$AGENT_LABEL" "$APP_LABEL"; do
    unload "$label"
    rm -f "$LA/$label.plist"
  done
  rm -f "$BIN"
  rm -rf "$APP" ${OLD_APPS[@]+"${OLD_APPS[@]}"}
  echo "Removed the LaunchAgents, the idle-agent command and the app."
  echo "Kept: $CONFIG and $HOME/.local/share/$NAME (queue, journal)."
  exit 0
fi

python_ok() { "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; }

find_python() {
  if [ -n "${PYTHON:-}" ]; then
    python_ok "$PYTHON" || { echo "PYTHON=$PYTHON is not Python 3.10 or newer" >&2; return 1; }
    command -v "$PYTHON"
    return 0
  fi
  local candidate path
  for candidate in python3 python3.14 python3.13 python3.12 python3.11 python3.10 \
                   /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
    path="$(command -v "$candidate" 2>/dev/null)" || continue
    if python_ok "$path"; then echo "$path"; return 0; fi
  done
  echo "Python 3.10 or newer is needed and was not found. Install it, or run: PYTHON=/path/to/python3 $0" >&2
  return 1
}

PY="$(find_python)"
echo "Python: $PY ($("$PY" --version 2>&1))"

mkdir -p "$(dirname "$BIN")" "$HOME/.local/share/$NAME/journal" "$(dirname "$CONFIG")" "$LA"
cat > "$BIN" <<SH
#!/bin/bash
exec env PYTHONPATH="$HERE" "$PY" -m idle_agent.cli "\$@"
SH
chmod +x "$BIN"
echo "Command: $BIN"

if [ -e "$CONFIG" ]; then
  echo "Configuration: $CONFIG (kept as it is)"
else
  cp "$HERE/config.example.json" "$CONFIG"
  echo "Configuration: $CONFIG (copied from config.example.json: set model.server_cmd in it)"
fi

# The app must look where the agent writes: the data directory of the configuration, whatever it says.
DATA_DIR="$(PYTHONPATH="$HERE" IDLE_AGENT_CONFIG="$CONFIG" "$PY" -c \
  'from idle_agent.config import Config; print(Config.load().data_dir)')" \
  || { echo "The configuration $CONFIG is not valid: fix it (idle-agent doctor says what is wrong) and run $0 again." >&2; exit 1; }
mkdir -p "$DATA_DIR/journal"
echo "Data directory: $DATA_DIR"

# The harness: the OpenHands SDK needs Python 3.12 and many packages, the agent needs neither, so the SDK
# gets its own environment. The copy of the requirements written at the end says that it is complete.
install_harness() {
  local wanted="$HERE/idle_agent/runner/requirements.txt" dir="$DATA_DIR/openhands" candidate python=""
  local venv="$dir/venv"
  if [ -x "$venv/bin/python" ] && cmp -s "$wanted" "$venv/installed-requirements.txt"; then
    echo "OpenHands SDK: $venv (up to date)"
    return 0
  fi
  echo "OpenHands SDK: installing in $venv (about 530 MB, a few minutes)..."
  mkdir -p "$dir"
  rm -rf "$venv"
  if command -v uv >/dev/null 2>&1; then
    uv venv --quiet --python 3.12 "$venv" || return 1
    uv pip install --quiet --python "$venv/bin/python" --compile-bytecode -r "$wanted" || return 1
  else
    for candidate in python3.12 python3.13 python3 /opt/homebrew/bin/python3.12 /opt/homebrew/bin/python3.13; do
      if command -v "$candidate" >/dev/null 2>&1 \
         && "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
        python="$candidate"; break
      fi
    done
    if [ -z "$python" ]; then
      echo "The OpenHands SDK needs uv (brew install uv) or Python 3.12 or newer: install one and run $0 again." >&2
      return 1
    fi
    "$python" -m venv "$venv" || return 1
    "$venv/bin/python" -m pip install --quiet --disable-pip-version-check -r "$wanted" || return 1
  fi
  cp "$wanted" "$venv/installed-requirements.txt"
  echo "OpenHands SDK: $venv"
}
if [ "${IDLE_AGENT_SKIP_HARNESS:-}" = "1" ]; then
  echo "OpenHands SDK: skipped (IDLE_AGENT_SKIP_HARNESS=1)"
else
  install_harness || { echo "The OpenHands SDK was not installed: nothing was loaded." >&2; exit 1; }
fi

# PATH of the LaunchAgent: launchd does not read the shell profile
AGENT_PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

LABELS=("$AGENT_LABEL")
if [ "${IDLE_AGENT_SKIP_APP:-}" = "1" ]; then
  echo "App: skipped (IDLE_AGENT_SKIP_APP=1)"
else
  BUILT="${IDLE_AGENT_APP:-}"
  if [ -z "$BUILT" ]; then
    "$HERE/screensaver/build.sh"
    BUILT="$HERE/screensaver/build.noindex/IdleAgent.app"
  fi
  [ -d "$BUILT" ] || { echo "No app at $BUILT" >&2; exit 1; }
  mkdir -p "$APP_DIR"
  for old in ${OLD_APPS[@]+"${OLD_APPS[@]}"}; do
    if [ "$old" != "$APP" ] && [ -d "$old" ]; then rm -rf "$old"; fi
  done
  rm -rf "$APP"
  cp -R "$BUILT" "$APP"
  echo "App: $APP"
  LABELS+=("$APP_LABEL")
fi

for label in "${LABELS[@]}"; do
  sed -e "s|__HOME__|$HOME|g" -e "s|__PATH__|$AGENT_PATH|g" -e "s|__DATA_DIR__|$DATA_DIR|g" -e "s|__APP__|$APP|g" "$HERE/launchd/$label.plist.tmpl" > "$LA/$label.plist"
  plutil -lint "$LA/$label.plist" >/dev/null
  unload "$label"
  load "$LA/$label.plist"
  echo "LaunchAgent: $label"
done
echo "Installed. Check it with: idle-agent doctor · Stop and remove: $0 --remove"
