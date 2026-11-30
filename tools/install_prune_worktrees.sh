#!/bin/sh
# Installs the daily junk-worktree cleanup on Jim's Mac (Jim, Nov 30 2026): copies prune-worktrees into ~/.lifeos/bin and loads the
# launchd job ai.lifeos.prune-worktrees (3:17 AM CT daily). Previous copies are kept as .rollback. Run from a checkout of main.
#   sh tools/install_prune_worktrees.sh             install and load, then print a dry run of what the job would remove now
#   sh tools/install_prune_worktrees.sh --apply-now install and load, then clean now instead of waiting for 3:17 AM
#   sh tools/install_prune_worktrees.sh --uninstall unload the job and remove the plist (the script copy stays)
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/lifeos/edge/agent_start/mac"
BIN="${LIFEOS_AGENT_START_BIN:-$HOME/.lifeos/bin}"
AGENTS="${LIFEOS_LAUNCH_AGENTS:-$HOME/Library/LaunchAgents}"
LABEL=ai.lifeos.prune-worktrees
PLIST="$AGENTS/$LABEL.plist"
LAUNCHCTL="${LIFEOS_LAUNCHCTL:-/bin/launchctl}"
DOMAIN="gui/$(id -u)"

if [ "${1:-}" = --uninstall ]; then
  "$LAUNCHCTL" bootout "$DOMAIN/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"
  echo "uninstalled $LABEL"; exit 0
fi
now=no
case "${1:-}" in '') ;; --apply-now) now=yes ;; *) echo "install_prune_worktrees: only --apply-now or --uninstall"; exit 2 ;; esac
[ -d "$BIN" ] || { echo "install_prune_worktrees: refused no_bin ($BIN)"; exit 2; }
mkdir -p "$AGENTS" "$HOME/.lifeos/agent-start"
[ -f "$BIN/prune-worktrees" ] && cp -p "$BIN/prune-worktrees" "$BIN/prune-worktrees.rollback"
cp "$SRC/prune-worktrees" "$BIN/.prune-worktrees.new" && chmod 700 "$BIN/.prune-worktrees.new" && mv -f "$BIN/.prune-worktrees.new" "$BIN/prune-worktrees"
[ "$now" = yes ] && "$BIN/prune-worktrees" --apply
exit 0
[ -f "$PLIST" ] && cp -p "$PLIST" "$PLIST.rollback"
sed "s|__HOME__|$HOME|g" "$SRC/$LABEL.plist" > "$PLIST.new" && mv -f "$PLIST.new" "$PLIST"
"$LAUNCHCTL" bootout "$DOMAIN/$LABEL" 2>/dev/null || true
"$LAUNCHCTL" bootstrap "$DOMAIN" "$PLIST"
echo "installed $LABEL (daily 3:17 AM CT)"
"$BIN/prune-worktrees"
[ "$now" = yes ] && "$BIN/prune-worktrees" --apply
exit 0
