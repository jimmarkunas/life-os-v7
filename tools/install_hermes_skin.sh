#!/bin/sh
# Installs the LIFE OS skin (hermes/skins/lifeos.yaml) for the Hermes desktop app on this Mac (Jim, Nov 30 2026: "Build the LIFE OS Hermes skin").
#   sh tools/install_hermes_skin.sh             copy it to ~/.hermes/skins/lifeos.yaml (the previous copy kept as lifeos.yaml.rollback)
#   sh tools/install_hermes_skin.sh --rollback  put the previous copy back
# Then pick "lifeos" in Hermes Settings > Appearance. Changes nothing else in Hermes (no config, plugin, role or backend file).
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/hermes/skins/lifeos.yaml"
DIR="${LIFEOS_HERMES_SKINS:-$HOME/.hermes/skins}"
DST="$DIR/lifeos.yaml"
if [ "${1:-}" = --rollback ]; then
  [ -f "$DST.rollback" ] || { echo "install_hermes_skin: refused no_rollback"; exit 2; }
  cp -p "$DST.rollback" "$DST"; echo "rolled_back lifeos"; exit 0
fi
[ $# -eq 0 ] || { echo "install_hermes_skin: only --rollback is an option"; exit 2; }
[ "$(wc -c < "$SRC")" -le 32768 ] || { echo "install_hermes_skin: refused too_large"; exit 3; }
mkdir -p "$DIR"
[ -f "$DST" ] && cp -p "$DST" "$DST.rollback"
cp "$SRC" "$DST.new" && mv -f "$DST.new" "$DST"
echo "installed lifeos skin $(shasum -a 256 "$DST" 2>/dev/null | cut -c1-12 || sha256sum "$DST" | cut -c1-12) at $DST; pick lifeos in Settings > Appearance"
