#!/bin/sh
# The web Claude Code slot (WEB-CC1): claim or release a ticket for THIS session through the LIFE OS Buzz service, using the key in the environment.
#   sh tools/web_slot.sh claim LIFE-1232      Concord then shows this web session as the holder (its own claude-code:<8 hex> id)
#   sh tools/web_slot.sh release LIFE-1232    give the claim back
# It needs LIFEOS_BUZZ_WEB_KEY (the `lm1.claude-code-web.<secret>` key Jim pastes into the Claude Code web environment's variables; never printed here) and
# CLAUDE_CODE_SESSION_ID (set by Claude Code itself). One web session holds claims at a time: a second answers web_slot_held.
set -eu
verb="${1:-}"
ticket="${2:-}"
case "$verb" in claim | release) ;; *) echo "usage: sh tools/web_slot.sh claim|release LIFE-nnn" >&2; exit 64 ;; esac
case "$ticket" in LIFE-[0-9] | LIFE-[0-9][0-9] | LIFE-[0-9][0-9][0-9] | LIFE-[0-9][0-9][0-9][0-9] | LIFE-[0-9][0-9][0-9][0-9][0-9] | LIFE-[0-9][0-9][0-9][0-9][0-9][0-9]) ;; *) echo "not a LIFE ticket: $ticket" >&2; exit 64 ;; esac
[ -n "${LIFEOS_BUZZ_WEB_KEY:-}" ] || { echo "LIFEOS_BUZZ_WEB_KEY is not set in this environment: Jim pastes the web key there (Bitwarden: lifeos/edge/LIFEOS_MCP_CLAUDE_CODE_WEB)" >&2; exit 2; }
[ -n "${CLAUDE_CODE_SESSION_ID:-}" ] || { echo "no CLAUDE_CODE_SESSION_ID: this is not a Claude Code session" >&2; exit 2; }
url="${LIFEOS_BUZZ_URL:-https://lifeos-buzz.tailnet.example.invalid/mcp}"
body=$(python3 -I -c 'import json,sys; print(json.dumps({"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"buzz_read","arguments":{"operation":"agent_web_"+sys.argv[1],"arguments":{"ticket":sys.argv[2],"session":sys.argv[3]}}}}))' "$verb" "$ticket" "$CLAUDE_CODE_SESSION_ID")
# the key goes in a header file, never on the command line
hdr=$(mktemp)
trap 'rm -f "$hdr"' EXIT
chmod 600 "$hdr"
printf 'Authorization: Bearer %s\n' "$LIFEOS_BUZZ_WEB_KEY" >"$hdr"
curl -sS --max-time 40 -H @"$hdr" -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' -H 'MCP-Protocol-Version: 2025-06-18' -d "$body" "$url"
echo
