#!/bin/bash
# LIFE-1345 (P1-06, Jim, Dec 15 2026: "Central time everywhere"): OpenClaw answers in America/Chicago, not the Oracle host's UTC.
#   bash set_timezone.sh            DRY RUN (default): reads the current value and shows what would change. Writes nothing.
#   bash set_timezone.sh --apply    backs up openclaw.json, sets agents.defaults.userTimezone through OpenClaw's own command, restarts the gateway user unit, reads back.
# Run it as the OpenClaw user (ubuntu), e.g. ssh opc@lifeos-edge-01 'sudo -u ubuntu bash -s -- --apply' < set_timezone.sh
# It changes ONE setting and touches no credential, connector, token, grant or other service. It does NOT change the host clock (timedatectl), which Hermes shares.
# ROLLBACK (printed on apply): cp the backup over openclaw.json, or `openclaw config unset agents.defaults.userTimezone`, then restart openclaw-gateway.
set -eu
ZONE=America/Chicago; KEY=agents.defaults.userTimezone
APPLY=no; BIN=${OPENCLAW_BIN:-openclaw}; HOME_DIR=${HOME}; UNIT=${OPENCLAW_UNIT:-openclaw-gateway.service}; RESTART=${OPENCLAW_RESTART:-"systemctl --user restart"}
while [ $# -gt 0 ]; do
  case "$1" in
    --apply) APPLY=yes ;;
    --home) HOME_DIR=${2:?}; shift ;;
    --bin) BIN=${2:?}; shift ;;
    *) echo "unknown argument: $1"; exit 2 ;;
  esac
  shift
done
CONF="$HOME_DIR/.openclaw/openclaw.json"
[ -f "$CONF" ] || { echo "REFUSED: no $CONF"; exit 1; }
CURRENT=$("$BIN" config get "$KEY" 2>&1 | head -1 || true)
echo "current: $CURRENT"
case "$CURRENT" in "$ZONE") echo "ALREADY SET: nothing to change"; exit 0 ;; esac
if [ "$APPLY" != yes ]; then echo "DRY RUN: would set $KEY=$ZONE and restart $UNIT (add --apply)"; exit 0; fi
STAMP=$(TZ=$ZONE date +%Y%m%d-%H%M%S)
BACKUP="$CONF.pre-life1345-$STAMP"
cp -p "$CONF" "$BACKUP"
"$BIN" config set "$KEY" "$ZONE"
GOT=$("$BIN" config get "$KEY" 2>&1 | head -1)
[ "$GOT" = "$ZONE" ] || { echo "FAILED: read back '$GOT'; restoring"; cp -p "$BACKUP" "$CONF"; exit 1; }
$RESTART "$UNIT"
echo "SET $KEY=$ZONE; backup $BACKUP"
echo "ROLLBACK: cp -p $BACKUP $CONF && $RESTART $UNIT"
