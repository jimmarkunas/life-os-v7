#!/bin/bash
# The graph index refresh on Oracle, run as root via `opc`. Own files only: /opt/lifeos-graph-refresh, /etc/lifeos-graph-refresh and its four units; never the gateway, its credentials or any other unit.
#   install TGZ   unpack a release (lifeos, the sync and cleanup tools, vendor, bin) to releases/<name>, switch `current`, install the units; the timer is NOT enabled
#   set-env       pipe `NAME=value` lines in (JIRA_BASE_URL and LIFEOS_NOTION_PRODUCT_REQUIREMENTS_SOURCE must be there once); merged into what is stored (a name not given stays), 0640 root:ubuntu, never echoed; optional personal sources (LIFEOS_NOTION_*, LIFEOS_GATEWAY_KEY) are left out and counted when unset
#   run-now       one real refresh now (both loads, then the bounded cleanup), then its status; run-rebuild: the manual isolated twin load (build-v1 and gi3-rebuild-v1)
#   arm-cleanup   from the next run the cleanup applies (backup first); until then every run is a dry run. disarm-cleanup turns it back to a dry run; disarm-cleanup undoes it; enable | disable | verify | status
set -euo pipefail
OPT=/opt/lifeos-graph-refresh; ETC=/etc/lifeos-graph-refresh; UNITS=/etc/systemd/system
say() { printf '%s\n' "$*"; }
die() { say "STOP: $*"; exit 1; }
[ "$(id -u)" = 0 ] || die "run as root via opc"
case "${1:-}" in
  install)
    tgz="${2:?usage: install-graph-refresh.sh install TGZ NAME}"; name="${3:?usage: install-graph-refresh.sh install TGZ NAME}"
    case "$name" in *[!A-Za-z0-9._-]*|'') die "bad release name" ;; esac
    [ ! -e "$OPT/releases/$name" ] || die "release $name already exists"
    install -d -m 755 "$OPT/releases/$name"
    tar -xzf "$tgz" -C "$OPT/releases/$name" --no-same-owner
    chmod -R go+rX,go-w "$OPT/releases/$name"   # the tarball root was a private temp dir (0700); the service user must read the release
    for f in tools/graph_index_sync.py tools/graph_people_job.py tools/graph_index_clean.py tools/graph_index_clean_scheduled.py bin/graph-refresh-alert lifeos/platform/graph/graph_index.py; do [ -f "$OPT/releases/$name/$f" ] || die "the release lacks $f"; done
    chmod 755 "$OPT/releases/$name/bin/graph-refresh-alert"
    for u in lifeos-graph-refresh.service lifeos-graph-refresh-failed.service lifeos-graph-refresh-rebuild.service lifeos-graph-refresh.timer lifeos-people-jobs.service lifeos-people-jobs.timer; do
      install -m 644 "$OPT/releases/$name/deploy/$u" "$UNITS/$u"
    done
    ln -sfn "releases/$name" "$OPT/current"
    systemctl daemon-reload
    say "installed release $name; the timer is not enabled" ;;
  set-env)
    [ -t 0 ] && die "pipe NAME=value lines into this"
    install -d -m 755 "$ETC"; new="$(mktemp)"; tmp="$(mktemp)"; cat > "$new"
    # merge, never replace: a name already stored and not given again stays (LIFEOS_NOTION_VISION_MASTER_PAGE_ID in particular); a given name wins
    { [ -f "$ETC/env" ] && awk -F= 'NR==FNR { if ($0 ~ /^[A-Za-z_][A-Za-z0-9_]*=/) given[$1] = 1; next } $0 ~ /^[A-Za-z_][A-Za-z0-9_]*=/ && !($1 in given)' "$new" "$ETC/env"; cat "$new"; } > "$tmp" || true
    rm -f "$new"
    grep -Eq '^JIRA_BASE_URL=https://' "$tmp" || { rm -f "$tmp"; die "JIRA_BASE_URL is missing; nothing stored"; }
    grep -Eq '^LIFEOS_NOTION_PRODUCT_REQUIREMENTS_SOURCE=[A-Za-z0-9-]+$' "$tmp" || { rm -f "$tmp"; die "the requirements source id is missing; nothing stored"; }
    install -m 640 -o root -g ubuntu "$tmp" "$ETC/env"; rm -f "$tmp"; say "stored $(grep -c '=' "$ETC/env") names, merged with what was there (values not shown)" ;;
  run-now|run-rebuild)  # run-rebuild: the manual isolated twin load, no cleanup
    u=lifeos-graph-refresh; [ "$1" = run-rebuild ] && u=$u-rebuild
    systemctl start $u.service || true
    systemctl show $u.service -p Result,ExecMainStatus --no-pager; journalctl -u $u.service -n 14 --no-pager -o cat | cut -c1-400 ;;
  arm-cleanup) install -d -m 755 /var/lib/lifeos-graph-refresh; : > /var/lib/lifeos-graph-refresh/cleanup-armed; say "cleanup armed: the next run applies, backup first" ;;
  disarm-cleanup) rm -f /var/lib/lifeos-graph-refresh/cleanup-armed; say "cleanup is a dry run again" ;;
  enable-people) systemctl enable --now lifeos-people-jobs.timer; systemctl list-timers lifeos-people-jobs.timer --no-pager ;;
  disable-people) systemctl disable --now lifeos-people-jobs.timer ;;
  enable) systemctl enable --now lifeos-graph-refresh.timer; systemctl list-timers lifeos-graph-refresh.timer --no-pager ;;
  disable) systemctl disable --now lifeos-graph-refresh.timer ;;
  status|verify) systemctl list-timers lifeos-graph-refresh.timer --no-pager; systemctl show lifeos-graph-refresh.service -p Result,ExecMainStatus,ActiveEnterTimestamp --no-pager; cat /var/lib/lifeos-graph-refresh/failures 2>/dev/null || true ;;
  *) die "usage: install|set-env|run-now|run-rebuild|arm-cleanup|disarm-cleanup|enable|disable|enable-people|disable-people|status" ;;
esac
