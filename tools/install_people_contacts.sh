#!/bin/sh
# Installs the Contacts people job on the Mac: builds the Contacts reader (tools/apple_contacts_people.swift) into
# ~/.lifeos/bin/people-contacts with its own Contacts usage text, copies people-contacts-push beside it and loads the launchd job
# ai.lifeos.people-contacts (6:20 AM CT daily). macOS asks once to let "people-contacts" read Contacts; the answer is remembered.
# Previous copies are kept as .rollback. Run from a checkout of main.
#   sh tools/install_people_contacts.sh             install and load, then run the job once now
#   sh tools/install_people_contacts.sh --uninstall unload the job and remove the plist (the binaries stay)
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/lifeos/edge/agent_start/mac"
BIN="${LIFEOS_AGENT_START_BIN:-$HOME/.lifeos/bin}"
AGENTS="${LIFEOS_LAUNCH_AGENTS:-$HOME/Library/LaunchAgents}"
LABEL=ai.lifeos.people-contacts
PLIST="$AGENTS/$LABEL.plist"
LAUNCHCTL="${LIFEOS_LAUNCHCTL:-/bin/launchctl}"
DOMAIN="gui/$(id -u)"

if [ "${1:-}" = --uninstall ]; then
  "$LAUNCHCTL" bootout "$DOMAIN/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"
  echo "uninstalled $LABEL"; exit 0
fi
[ -z "${1:-}" ] || { echo "install_people_contacts: only --uninstall"; exit 2; }
[ -d "$BIN" ] || { echo "install_people_contacts: refused no_bin ($BIN)"; exit 2; }
mkdir -p "$AGENTS" "$HOME/.lifeos/agent-start"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
cat > "$tmp/Info.plist" <<'PL'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>ai.lifeos.people-contacts</string>
<key>CFBundleName</key><string>people-contacts</string>
<key>NSContactsUsageDescription</key><string>LIFE OS reads names, companies, emails and phone numbers (read only) to keep the people table current.</string>
</dict></plist>
PL
swiftc -O -o "$tmp/people-contacts" "$ROOT/tools/apple_contacts_people.swift" \
  -Xlinker -sectcreate -Xlinker __TEXT -Xlinker __info_plist -Xlinker "$tmp/Info.plist"
codesign -s - -f -i ai.lifeos.people-contacts "$tmp/people-contacts"
for f in people-contacts people-contacts-push; do [ -f "$BIN/$f" ] && cp -p "$BIN/$f" "$BIN/$f.rollback"; done
mv -f "$tmp/people-contacts" "$BIN/people-contacts" && chmod 700 "$BIN/people-contacts"
cp "$SRC/people-contacts-push" "$BIN/.people-contacts-push.new" && chmod 700 "$BIN/.people-contacts-push.new" && mv -f "$BIN/.people-contacts-push.new" "$BIN/people-contacts-push"
[ -f "$PLIST" ] && cp -p "$PLIST" "$PLIST.rollback"
sed "s|__HOME__|$HOME|g" "$SRC/$LABEL.plist" > "$PLIST.new" && mv -f "$PLIST.new" "$PLIST"
"$LAUNCHCTL" bootout "$DOMAIN/$LABEL" 2>/dev/null || true
"$LAUNCHCTL" bootstrap "$DOMAIN" "$PLIST"
"$LAUNCHCTL" kickstart "$DOMAIN/$LABEL"
echo "installed $LABEL (daily 6:20 AM CT); first run started, log: $HOME/.lifeos/agent-start/people-contacts.out"
