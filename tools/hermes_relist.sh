#!/bin/sh
# After ANY gateway release, make Hermes re-list the gateway's tools, then prove it did.
#   sh tools/hermes_relist.sh            restarts the two Hermes services on Oracle and prints the proof
#   sh tools/hermes_relist.sh --check    prints the proof only, restarts nothing
# Why: the Hermes desktop app is served by hermes-eval-backend and the Hermes gateway by hermes-eval-buzz; each keeps the tool
# list it registered at start, so a gateway release leaves them stale (a new tool answers "not a known tool name"). Restarting
# both makes them re-register. Chat history is kept; the app reconnects in a few seconds. Needs ssh to opc@lifeos-edge-01.
set -eu
HOST=opc@lifeos-edge-01
LOG=/var/lib/hermeseval/home/.hermes/logs/agent.log
MODE=restart
[ "${1:-}" = "--check" ] && MODE=check
if [ "$MODE" = restart ]; then
  ssh -o BatchMode=yes "$HOST" 'sudo systemctl restart hermes-eval-backend hermes-eval-buzz'
  sleep 45
fi
ssh -o BatchMode=yes "$HOST" "
  echo \"gateway release:   \$(readlink /opt/lifeos-buzz-mcp/current)\"
  echo \"hermes backend:    \$(systemctl is-active hermes-eval-backend)\"
  echo \"hermes gateway:    \$(systemctl is-active hermes-eval-buzz)\"
  echo \"registrations:     \$(sudo grep -c 'MCP server .lifeos-buzz. (HTTP): registered' $LOG)\"
  line=\$(sudo grep 'MCP server .lifeos-buzz. (HTTP): registered' $LOG | tail -1)
  echo \"last registration: \$(echo \"\$line\" | cut -c1-19)\"
  echo \"tools registered:  \$(echo \"\$line\" | grep -o 'registered [0-9]* tool' | grep -o '[0-9]*')\"
  for t in day_snapshot calendar_events todoist_tasks memory_recall; do
    if echo \"\$line\" | tr ',' '\\n' | grep -q \"mcp__lifeos_buzz__\$t\"; then echo \"  has \$t\"; else echo \"  MISSING \$t\"; fi
  done
"
