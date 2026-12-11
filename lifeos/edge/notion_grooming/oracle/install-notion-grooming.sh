#!/bin/bash
# The daily Notion grooming scan on Oracle, run as root via `opc`. Own files only: /opt/lifeos-notion-grooming, /etc/lifeos-notion-grooming,
# /var/lib/lifeos-notion-grooming and its three units. It never touches the gateway or any other unit.
#   install TGZ NAME   unpack a release (lifeos, bin, deploy) to releases/<name>, switch `current`, install the units; the timer is NOT enabled
#   seed DIR           copy an existing scan state (state.json, manifest.json, grooming-state.json) and policy.json from DIR, so the first run is incremental
#   run-now            one real run now, then its status
#   enable | disable | status
set -euo pipefail
OPT=/opt/lifeos-notion-grooming; ETC=/etc/lifeos-notion-grooming; VAR=/var/lib/lifeos-notion-grooming; UNITS=/etc/systemd/system
say() { printf '%s\n' "$*"; }
die() { say "STOP: $*"; exit 1; }
[ "$(id -u)" = 0 ] || die "run as root via opc"
case "${1:-}" in
  install)
    tgz="${2:?usage: install-notion-grooming.sh install TGZ NAME}"; name="${3:?usage: install-notion-grooming.sh install TGZ NAME}"
    case "$name" in *[!A-Za-z0-9._-]*|'') die "bad release name" ;; esac
    [ ! -e "$OPT/releases/$name" ] || die "release $name already exists"
    install -d -m 755 "$OPT/releases/$name"
    tar -xzf "$tgz" -C "$OPT/releases/$name" --no-same-owner
    chmod -R go+rX,go-w "$OPT/releases/$name"
    for f in bin/notion-grooming-run lifeos/platform/notion/notion_grooming.py lifeos/platform/notion/notion_credential_audit.py; do [ -f "$OPT/releases/$name/$f" ] || die "the release lacks $f"; done
    chmod 755 "$OPT/releases/$name/bin/notion-grooming-run"
    for u in lifeos-notion-grooming.service lifeos-notion-grooming-failed.service lifeos-notion-grooming.timer; do
      install -m 644 "$OPT/releases/$name/deploy/$u" "$UNITS/$u"
    done
    ln -sfn "releases/$name" "$OPT/current"
    systemctl daemon-reload
    say "installed release $name; the timer is not enabled" ;;
  seed)
    src="${2:?usage: install-notion-grooming.sh seed DIR}"
    for f in state.json manifest.json policy.json; do [ -f "$src/$f" ] || die "$src lacks $f"; done
    install -d -m 700 -o ubuntu -g ubuntu "$VAR"
    for f in state.json manifest.json grooming-state.json; do [ -f "$src/$f" ] && install -m 600 -o ubuntu -g ubuntu "$src/$f" "$VAR/$f"; done
    install -d -m 755 "$ETC"; install -m 640 -o root -g ubuntu "$src/policy.json" "$ETC/policy.json"
    say "seeded the scan state and policy (contents not shown)" ;;
  run-now)
    systemctl start lifeos-notion-grooming.service || true
    systemctl show lifeos-notion-grooming.service -p Result,ExecMainStatus --no-pager; journalctl -u lifeos-notion-grooming.service -n 3 --no-pager -o cat | cut -c1-400 ;;
  enable) systemctl enable --now lifeos-notion-grooming.timer; systemctl list-timers lifeos-notion-grooming.timer --no-pager ;;
  disable) systemctl disable --now lifeos-notion-grooming.timer ;;
  status) systemctl list-timers lifeos-notion-grooming.timer --no-pager; systemctl show lifeos-notion-grooming.service -p Result,ExecMainStatus,ActiveEnterTimestamp --no-pager ;;
  *) die "usage: install|seed|run-now|enable|disable|status" ;;
esac
