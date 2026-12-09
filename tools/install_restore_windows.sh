#!/bin/sh
# Loads the launchd job ai.lifeos.restore-windows on Jim's Mac: every 30 s it keeps the named VS Code Claude windows across a VS Code restart
# (agent_sessions.py restore). Run tools/install_agent_start.sh first (it installs agent_sessions.py). A previous plist is kept as .rollback.
#   sh tools/install_restore_windows.sh             install and load
#   sh tools/install_restore_windows.sh --uninstall unload the job and remove the plist
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/lifeos/edge/agent_start/mac"
BIN="${LIFEOS_AGENT_START_BIN:-$HOME/.lifeos/bin}"
AGENTS="${LIFEOS_LAUNCH_AGENTS:-$HOME/Library/LaunchAgents}"
LABEL=ai.lifeos.restore-windows
PLIST="$AGENTS/$LABEL.plist"
LAUNCHCTL="${LIFEOS_LAUNCHCTL:-/bin/launchctl}"
DOMAIN="gui/$(id -u)"

if [ "${1:-}" = --uninstall ]; then
  "$LAUNCHCTL" bootout "$DOMAIN/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"
  echo "uninstalled $LABEL"; exit 0
fi
[ -z "${1:-}" ] || { echo "install_restore_windows: only --uninstall"; exit 2; }
[ -f "$BIN/agent_sessions.py" ] || { echo "install_restore_windows: refused no_agent_sessions ($BIN)"; exit 2; }
mkdir -p "$AGENTS" "$HOME/.lifeos/agent-start"
[ -f "$PLIST" ] && cp -p "$PLIST" "$PLIST.rollback"
sed "s|__HOME__|$HOME|g" "$SRC/$LABEL.plist" > "$PLIST.new" && mv -f "$PLIST.new" "$PLIST"
"$LAUNCHCTL" bootout "$DOMAIN/$LABEL" 2>/dev/null || true
"$LAUNCHCTL" bootstrap "$DOMAIN" "$PLIST"
echo "installed $LABEL (every 30 s)"
exit 0
