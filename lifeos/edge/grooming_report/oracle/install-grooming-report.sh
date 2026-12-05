#!/bin/bash
# The weekly grooming report on Oracle, run as root via `opc`. Own files only: /opt/lifeos-grooming-report, /var/lib/lifeos-grooming-report and its four units.
# It never touches the gateway, the graph refresh or any other unit.
#   install TGZ NAME   unpack a release to releases/<name>, switch `current`, install the units; the timer is NOT enabled
#   run-now            one real run now (Honcho reading, then the report), then the status
#   enable | disable | status
set -euo pipefail
OPT=/opt/lifeos-grooming-report; UNITS=/etc/systemd/system
say() { printf '%s\n' "$*"; }
die() { say "STOP: $*"; exit 1; }
[ "$(id -u)" = 0 ] || die "run as root via opc"
case "${1:-}" in
  install)
    tgz="${2:?usage: install-grooming-report.sh install TGZ NAME}"; name="${3:?usage: install-grooming-report.sh install TGZ NAME}"
    case "$name" in *[!A-Za-z0-9._-]*|'') die "bad release name" ;; esac
    [ ! -e "$OPT/releases/$name" ] || die "release $name already exists"
    install -d -m 755 "$OPT/releases/$name"
    tar -xzf "$tgz" -C "$OPT/releases/$name" --no-same-owner
    chmod -R go+rX,go-w "$OPT/releases/$name"
    for f in bin/grooming-report-run lifeos/platform/grooming_report.py tools/graph_index_sync.py vendor; do [ -e "$OPT/releases/$name/$f" ] || die "the release lacks $f"; done
    chmod 755 "$OPT/releases/$name/bin/grooming-report-run"
    for u in lifeos-grooming-honcho.service lifeos-grooming-report.service lifeos-grooming-report-failed.service lifeos-grooming-report.timer; do
      install -m 644 "$OPT/releases/$name/deploy/$u" "$UNITS/$u"
    done
    ln -sfn "releases/$name" "$OPT/current"
    systemctl daemon-reload
    say "installed release $name; the timer is not enabled" ;;
  run-now)
    systemctl start lifeos-grooming-honcho.service || true
    systemctl start lifeos-grooming-report.service || true
    for u in lifeos-grooming-honcho lifeos-grooming-report; do
      systemctl show "$u.service" -p Result,ExecMainStatus --no-pager; journalctl -u "$u.service" -n 3 --no-pager -o cat | cut -c1-600
    done ;;
  enable) systemctl enable --now lifeos-grooming-report.timer; systemctl list-timers lifeos-grooming-report.timer --no-pager ;;
  disable) systemctl disable --now lifeos-grooming-report.timer ;;
  status) systemctl list-timers lifeos-grooming-report.timer --no-pager; systemctl show lifeos-grooming-report.service -p Result,ExecMainStatus,ActiveEnterTimestamp --no-pager ;;
  *) die "usage: install|run-now|enable|disable|status" ;;
esac
