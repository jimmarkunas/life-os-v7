#!/bin/bash
# LIFE-1348 installer, run on Oracle as opc with sudo, from a checkout at merged main:
#   sudo bash install.sh install <sheet-id>   put the unit and its env in place, run it once and print its receipt
#   sudo bash install.sh rollback             remove the unit and its env (the tick's start of it then fails quietly: its line has "-")
# Adds no credential: the unit loads five encrypted files the gateway already holds. The sheet id is passed here, never kept in the repo.
# The Mac address lines are copied from the gateway's config. Never touches the gateway service, its credentials or any other unit.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
UNIT=lifeos-tool-inventory.service
ENVDIR=/etc/lifeos-tool-inventory
say() { printf '%s\n' "$*"; }
die() { say "STOP: $*"; exit 1; }
[ "$(id -u)" -eq 0 ] || die "run with sudo"

case "${1:-}" in
  install)
    sheet=${2:-}
    [[ "$sheet" =~ ^[A-Za-z0-9_-]{20,128}$ ]] || die "usage: install.sh install <sheet-id>"
    id buzz-mcp >/dev/null 2>&1 || die "the buzz-mcp user is missing"
    [ -d /opt/lifeos-buzz-mcp/current/lifeos/platform ] || die "no gateway release at /opt/lifeos-buzz-mcp/current"
    [ -f /opt/lifeos-buzz-mcp/current/lifeos/platform/tool_inventory.py ] || die "the gateway release has no tool_inventory.py: release main first"
    for c in google_read_client_id google_read_client_secret google_rw_personal_refresh agent_start_key agent_start_hostkey; do
      [ -f "/etc/lifeos-buzz-mcp/$c.cred" ] || die "missing credential file $c"
    done
    install -d -o root -g buzz-mcp -m 750 "$ENVDIR"
    {
      printf 'TOOL_INVENTORY_SHEET=%s\n' "$sheet"
      grep -E '^AGENT_START_(HOST|USER)=' /etc/lifeos-buzz-mcp/config.env
    } > "$ENVDIR/env.new"
    install -o root -g buzz-mcp -m 640 "$ENVDIR/env.new" "$ENVDIR/env" && rm -f "$ENVDIR/env.new"
    install -o root -g root -m 644 "$HERE/$UNIT" "/etc/systemd/system/$UNIT"
    systemctl daemon-reload
    systemctl start "$UNIT" || true
    journalctl -u "$UNIT" -n 3 --no-pager -o cat | grep -E '^\{' | tail -1
    systemctl show "$UNIT" -p Result --value
    ;;
  rollback)
    rm -f "/etc/systemd/system/$UNIT"
    rm -rf "$ENVDIR"
    systemctl daemon-reload
    say "removed $UNIT and $ENVDIR"
    ;;
  *) die "usage: install.sh install <sheet-id> | rollback" ;;
esac
