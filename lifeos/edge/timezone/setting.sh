#!/bin/bash
# The ONE Central-time setting on the Oracle host: /etc/lifeos/timezone.env, one line `TZ=<IANA name>`. Every surface reads it, none keeps its own copy:
#   the Buzz gateway (lifeos-buzz-mcp), OpenClaw (user unit openclaw-gateway) and Hermes (hermes-eval-backend, hermes-eval-buzz) get it as EnvironmentFile= in a drop-in;
#   V7 modules read the same TZ variable, then this file (lifeos/platform/clock.py). The host clock (timedatectl, UTC) is not changed.
#   sudo bash setting.sh status                    read back what each surface reports (reads the live processes; changes nothing)
#   sudo bash setting.sh apply [--zone NAME] [--no-restart]   write the file, the drop-ins, take the per-surface copies out (OpenClaw agents.defaults.userTimezone, Hermes config timezone) and restart the units
# Backups: /root/lifeos-timezone-<time>/ . ROLLBACK is printed by apply.
set -eu
FILE=/etc/lifeos/timezone.env; DROP=30-timezone.conf
SYS_UNITS="lifeos-buzz-mcp hermes-eval-backend hermes-eval-buzz"
OC_HOME=/home/ubuntu; OC_UNIT=openclaw-gateway; OC_PATH=$OC_HOME/.openclaw/tools/node-v24.21.0/bin
HV=/var/lib/hermeseval; HCONF=$HV/home/.hermes/config.yaml
UID_OC=$(id -u ubuntu)
oc() { sudo -u ubuntu env XDG_RUNTIME_DIR=/run/user/$UID_OC HOME=$OC_HOME PATH=$OC_PATH:$PATH "$@"; }
pid_tz() { tr '\0' '\n' < /proc/$1/environ 2>/dev/null | grep '^TZ=' || echo "TZ unset"; }
tzval() { tr '\0' '\n' < /proc/$1/environ 2>/dev/null | sed -n 's/^TZ=//p'; }   # the unit's TZ value, empty when unset
status() {
  echo "setting file: $(cat $FILE 2>/dev/null || echo MISSING)"
  for u in $SYS_UNITS; do p=$(systemctl show -p MainPID --value $u); echo "$u: $(pid_tz $p)  (pid $p)"; done
  p=$(oc systemctl --user show -p MainPID --value $OC_UNIT); echo "$OC_UNIT: $(pid_tz $p)  (pid $p); config key agents.defaults.userTimezone: $(oc openclaw config get agents.defaults.userTimezone 2>&1 | head -1 | cut -c1-60)"
  echo "hermes config timezone line: $(grep -E '^timezone:' $HCONF || echo 'none (no copy)')"
  echo "-- what each surface reports (its own code, under the unit's environment):"
  t=$(tzval $(systemctl show -p MainPID --value lifeos-buzz-mcp))
  echo "V7 clock (live gateway release, gateway unit env ${t:-TZ unset}): $(sudo -u buzz-mcp env ${t:+TZ=$t} PYTHONPATH=/opt/lifeos-buzz-mcp/current python3 -s -B -c 'from lifeos.platform import clock; print(clock.NAME, clock.now_ct().strftime("%Z %z"))' 2>&1 | tail -1)"
  t=$(tzval $(oc systemctl --user show -p MainPID --value $OC_UNIT))
  echo "OpenClaw Temporal Context (unit env ${t:-TZ unset}): $(sudo -u ubuntu env ${t:+TZ=$t} PATH=$OC_PATH:$PATH node --input-type=module -e "const m=await import('$OC_HOME/.openclaw/tools/node-v24.21.0/lib/node_modules/openclaw/dist/date-time-B92eHI7U.mjs'); console.log(m.t({configuredTimezone: process.argv[1]}).split('\n').slice(1,3).join(' | '))" "$(oc openclaw config get agents.defaults.userTimezone 2>/dev/null | grep -E '^[A-Za-z_]+/[A-Za-z_]+$' || true)" 2>&1 | tail -1)"
  for u in hermes-eval-backend hermes-eval-buzz; do   # every process of the unit: the Hermes gateway bridges its config timezone into HERMES_TIMEZONE of a child
    cg=/sys/fs/cgroup$(systemctl show -p ControlGroup --value $u)
    echo "Hermes $u processes: $(for p in $(cat $cg/cgroup.procs 2>/dev/null); do tr '\0' '\n' < /proc/$p/environ 2>/dev/null | grep -E '^(TZ|HERMES_TIMEZONE)=' ; done | sort | uniq -c | tr -s ' ' | tr '\n' ';')"
  done
  t=$(tzval $(systemctl show -p MainPID --value hermes-eval-backend))
  echo "Hermes local clock (unit env ${t:-TZ unset}, no HERMES_TIMEZONE, no config line): $(sudo -u hermes env ${t:+TZ=$t} python3 -c 'from datetime import datetime; print(datetime.now().astimezone().strftime("%Z %z"))')"
}
apply() {
  ZONE=America/Chicago; RESTART=yes
  while [ $# -gt 0 ]; do case "$1" in --zone) ZONE=${2:?}; shift ;; --no-restart) RESTART=no ;; *) echo "unknown argument: $1"; exit 2 ;; esac; shift; done
  python3 -c "import sys,zoneinfo; zoneinfo.ZoneInfo(sys.argv[1])" "$ZONE" || { echo "REFUSED: $ZONE is not a time zone"; exit 1; }
  B=/root/lifeos-timezone-$(TZ=America/Chicago date +%Y%m%d-%H%M%S); mkdir -p $B; cp -p $FILE $B/ 2>/dev/null || true
  install -d -m 0755 /etc/lifeos; printf 'TZ=%s\n' "$ZONE" > $FILE; chmod 0644 $FILE
  for u in $SYS_UNITS; do d=/etc/systemd/system/$u.service.d; install -d $d; rm -f $d/timezone.conf; printf '[Service]\nEnvironmentFile=%s\n' "$FILE" > $d/$DROP; done
  ud=$OC_HOME/.config/systemd/user/$OC_UNIT.service.d; sudo -u ubuntu mkdir -p $ud; printf '[Service]\nEnvironmentFile=%s\n' "$FILE" | sudo -u ubuntu tee $ud/$DROP >/dev/null
  cp -p $OC_HOME/.openclaw/openclaw.json $B/openclaw.json; oc openclaw config unset agents.defaults.userTimezone >/dev/null 2>&1 || true
  if grep -qE '^timezone:' $HCONF; then cp -p $HCONF $B/hermes-config.yaml; sed -i 's/^timezone:/# timezone: (LIFE-1345: read from \/etc\/lifeos\/timezone.env) /' $HCONF; fi
  systemctl daemon-reload; oc systemctl --user daemon-reload
  if [ $RESTART = yes ]; then for u in $SYS_UNITS; do systemctl restart $u; done; oc systemctl --user restart $OC_UNIT; sleep 12; fi
  echo "SET $ZONE in $FILE; backups $B"
  echo "ROLLBACK: restore $B/openclaw.json and $B/hermes-config.yaml, delete $FILE and the $DROP drop-ins (system units and $OC_UNIT user unit), daemon-reload, restart the four units"
}
case "${1:-}" in status) status ;; apply) shift; apply "$@" ;; *) echo "usage: setting.sh status | apply [--zone NAME] [--no-restart]"; exit 2 ;; esac
