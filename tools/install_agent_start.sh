#!/bin/sh
# Installs the agent-start Mac scripts from THIS checkout into ~/.lifeos/bin, the one install path a dispatched agent may run
# (Jim, Nov 30 2026: "Allow agent-start install"). Only these three files, only from main, each previous copy kept as <file>.rollback.
#   sh tools/install_agent_start.sh            install, then print `installed <file> <sha>` per file and the live session list
#   sh tools/install_agent_start.sh --rollback put the .rollback copies back
# Refuses on anything but a clean checkout of origin/main, so only reviewed, merged code reaches the Mac.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/lifeos/edge/agent_start/mac"
BIN="${LIFEOS_AGENT_START_BIN:-$HOME/.lifeos/bin}"
FILES="start-agent agent_sessions.py token-guard-settings.json"

[ -d "$BIN" ] || { echo "install_agent_start: refused no_bin ($BIN is not set up; see docs/platform/agent-start.md)"; exit 2; }

if [ "${1:-}" = --rollback ]; then
  for f in $FILES; do  # the token guard settings file is new in LIFE-1170: with no earlier copy, rolling back removes it
    [ -f "$BIN/$f.rollback" ] || [ "$f" = token-guard-settings.json ] || { echo "install_agent_start: refused no_rollback $f"; exit 2; }
  done
  for f in $FILES; do
    if [ -f "$BIN/$f.rollback" ]; then cp -p "$BIN/$f.rollback" "$BIN/$f"; echo "rolled_back $f"
    else rm -f "$BIN/$f"; echo "removed $f"; fi
  done
  exit 0
fi
[ $# -eq 0 ] || { echo "install_agent_start: only --rollback is an option"; exit 2; }

if [ -z "${LIFEOS_INSTALL_SKIP_GIT_CHECK:-}" ]; then  # tests point at a fake checkout
  git -C "$ROOT" fetch -q origin main
  [ -z "$(git -C "$ROOT" status --porcelain -- "$SRC")" ] || { echo "install_agent_start: refused dirty (local changes in $SRC)"; exit 3; }
  for f in $FILES; do
    [ "$(git -C "$ROOT" rev-parse "HEAD:lifeos/edge/agent_start/mac/$f")" = "$(git -C "$ROOT" rev-parse "origin/main:lifeos/edge/agent_start/mac/$f")" ] \
      || { echo "install_agent_start: refused not_main ($f differs from origin/main; check out main first)"; exit 3; }
  done
fi

for f in $FILES; do
  [ -f "$BIN/$f" ] && cp -p "$BIN/$f" "$BIN/$f.rollback"
done
for f in $FILES; do
  tmp="$BIN/.$f.new"
  cp "$SRC/$f" "$tmp" && chmod 700 "$tmp" && mv -f "$tmp" "$BIN/$f"
  echo "installed $f $(shasum -a 256 "$BIN/$f" 2>/dev/null | cut -c1-12 || sha256sum "$BIN/$f" | cut -c1-12)"
done
SSH_ORIGINAL_COMMAND=list "$BIN/start-agent" 2>&1 || true  # start-agent reads its verb from the ssh forced command, not from argv
