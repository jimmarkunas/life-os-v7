#!/bin/bash
# LIFE-1144: install the lifeos-prefetch plugin (hermes/plugins/lifeos-prefetch/) into the MAIN Hermes profile on the Oracle host.
#   sudo bash deploy_prefetch.sh            DRY RUN (default): checks the files, shows what would be installed. Writes nothing.
#   sudo bash deploy_prefetch.sh --apply    backs up an existing copy into /root/hermes-prefetch-<time>/, installs (owner hermes, files 0600, folder 0700), reads back by hash.
#   sudo bash deploy_prefetch.sh --remove   (with --apply) takes the plugin out again, backing it up first. Rollback also needs `hermes plugins disable lifeos-prefetch` first.
# It does NOT enable the plugin, touch config.yaml, or restart anything: the enable and restart lines are printed at the end. Options for tests: --home DIR, --backup DIR, --owner USER.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
SRC="$HERE/plugins/lifeos-prefetch"
HOME_DIR=/var/lib/hermeseval/home/.hermes; APPLY=no; REMOVE=no; BACKUP=""; OWNER=hermes
while [ $# -gt 0 ]; do
  case "$1" in
    --apply) APPLY=yes ;;
    --remove) REMOVE=yes ;;
    --home) HOME_DIR=${2:?}; shift ;;
    --backup) BACKUP=${2:?}; shift ;;
    --owner) OWNER=${2:?}; shift ;;
    *) echo "unknown argument: $1"; exit 2 ;;
  esac
  shift
done
for f in plugin.yaml __init__.py; do [ -s "$SRC/$f" ] || { echo "REFUSED: repo file $f is missing or empty"; exit 1; }; done
if grep -E -i -q '(bearer [A-Za-z0-9_-]{20,}|api[_-]?key *[:=] *[A-Za-z0-9_-]{16,}|-----BEGIN)' "$SRC/__init__.py" "$SRC/plugin.yaml"; then echo "REFUSED: a file looks like it contains a secret"; exit 1; fi
python3 -c "import ast,sys; ast.parse(open(sys.argv[1]).read())" "$SRC/__init__.py" || { echo "REFUSED: __init__.py does not parse"; exit 1; }
[ -d "$HOME_DIR" ] || { echo "REFUSED: no $HOME_DIR"; exit 1; }
DEST="$HOME_DIR/plugins/lifeos-prefetch"
sum() { sha256sum "$1" | cut -c1-12; }
if [ "$REMOVE" = yes ]; then
  echo "Plan: remove $DEST"
  [ "$APPLY" = yes ] || { echo "DRY RUN: nothing written. Add --apply."; exit 0; }
  [ -d "$DEST" ] || { echo "nothing installed at $DEST"; exit 0; }
  BACKUP=${BACKUP:-/root/hermes-prefetch-$(TZ=America/Chicago date +%Y%m%d-%H%M%S)}; mkdir -p "$BACKUP"; cp -a "$DEST" "$BACKUP/"; rm -rf "$DEST"
  echo "removed; copy kept in $BACKUP. Restart: sudo systemctl restart hermes-eval-backend"; exit 0
fi
echo "Plan: install into $DEST"; for f in plugin.yaml __init__.py; do echo "  $f $(sum "$SRC/$f")"; done
[ "$APPLY" = yes ] || { echo "DRY RUN: nothing written. Add --apply."; exit 0; }
BACKUP=${BACKUP:-/root/hermes-prefetch-$(TZ=America/Chicago date +%Y%m%d-%H%M%S)}; mkdir -p "$BACKUP"
[ -d "$DEST" ] && cp -a "$DEST" "$BACKUP/" || true
mkdir -p "$DEST"; chmod 700 "$DEST"
for f in plugin.yaml __init__.py; do install -m 0600 "$SRC/$f" "$DEST/$f"; done
chown -R "$OWNER:$OWNER" "$DEST" 2>/dev/null || chown -R "$OWNER" "$DEST"
for f in plugin.yaml __init__.py; do [ "$(sum "$SRC/$f")" = "$(sum "$DEST/$f")" ] || { echo "READ-BACK FAILED for $f"; exit 1; }; echo "read back OK: $f $(sum "$DEST/$f")"; done
echo "Installed. Nothing was enabled or restarted. Next, each its own step:"
echo "  1) sudo -u $OWNER hermes plugins enable lifeos-prefetch"
echo "  2) sudo systemctl restart hermes-eval-backend"
echo "Rollback: sudo -u $OWNER hermes plugins disable lifeos-prefetch; sudo bash $HERE/deploy_prefetch.sh --remove --apply; restart as above."
