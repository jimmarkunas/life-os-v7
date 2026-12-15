#!/bin/sh
# LIFE-1336 (Jim, Dec 15 2026, 5:52 PM CT: "Yes, allow them"): Hermes's Buzz gateway takes test questions from CHAT-CL1 and the
# LIFE OS agent windows (app-*, orca-*, vsc-*), not only the senders it allowed before.
#   sudo sh buzz_allowed_senders.sh           DRY RUN (default): counts the allowed senders now and after. Writes nothing.
#   sudo sh buzz_allowed_senders.sh --apply   backs up the run script, writes the list, restarts hermes-eval-buzz, reads it back.
# It only adds. The new entries are public keys of keys that already exist: CHAT-CL1's from the gateway's BUZZ_RECIPIENTS and each
# window key the gateway holds (buzz_key_window_*_production.cred). No key is created, copied or printed; output is counts only.
# Rollback: copy the printed backup over the run script, then `sudo systemctl restart hermes-eval-buzz`.
set -eu
RUN=/usr/local/lib/hermes-eval/run CFG=/etc/lifeos-buzz-mcp PY=/opt/lifeos-buzz-mcp/current
now=$(grep -o 'BUZZ_ALLOWED_USERS=[0-9a-f,]*' "$RUN" | cut -d= -f2)
[ -n "$now" ] || { echo "no BUZZ_ALLOWED_USERS in $RUN" >&2; exit 1; }
add=$(grep -o 'CHAT-CL1:buzz-production:[0-9a-f]\{64\}' "$CFG/config.env" | cut -d: -f3)
[ -n "$add" ] || { echo "no CHAT-CL1 key in the gateway's BUZZ_RECIPIENTS" >&2; exit 1; }
for f in "$CFG"/buzz_key_window_*_production.cred; do
  pk=$(systemd-creds decrypt --name="$(basename "$f" .cred)" "$f" - |
    PYTHONPATH=$PY python3 -s -B -c 'import sys; from lifeos.buzz import nip98; print(nip98.pubkey(nip98.secret_from(sys.stdin.read())))')
  echo "$pk" | grep -qx '[0-9a-f]\{64\}' || { echo "bad key: $(basename "$f")" >&2; exit 1; }
  add="$add $pk"
done
new=$(printf '%s\n' $(echo "$now" | tr , ' ') $add | awk 'NF && !seen[$0]++' | paste -sd, -)
echo "allowed senders: now $(echo "$now" | tr , '\n' | wc -l), after $(echo "$new" | tr , '\n' | wc -l)"
[ "${1:-}" = --apply ] || exit 0
[ "$new" != "$now" ] || { echo "unchanged"; exit 0; }
bak="$RUN.bak-life1336-$(date -u +%Y%m%dT%H%M%SZ)"
cp -p "$RUN" "$bak"
sed -i "s/BUZZ_ALLOWED_USERS=$now /BUZZ_ALLOWED_USERS=$new /" "$RUN"
grep -q "BUZZ_ALLOWED_USERS=$new " "$RUN" || { cp -p "$bak" "$RUN"; echo "write did not read back; restored" >&2; exit 1; }
systemctl restart hermes-eval-buzz.service
echo "backup $bak; hermes-eval-buzz $(systemctl is-active hermes-eval-buzz.service)"
