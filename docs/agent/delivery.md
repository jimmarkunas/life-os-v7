# Delivery

Read when: opening, proving or closing a PR. Index: [agent-reference.md](../agent-reference.md).

## Delivery

Use one PR per ticket unless a split is needed; a split never pauses for Jim. Prove the delivered outcome once after the last merge, not after each PR. Stop only for a human-only step listed on the ticket in advance or a hard blocker posted on the ticket. The short summary is in [AGENTS.md](../AGENTS.md#delivery).

## Token usage row

When a ticket closes, run `python3 tools/token_usage.py LIFE-nnn` on the Mac that did the work. It prints the Notion properties for that ticket (Claude tokens, API-list-price cost, % of the provisional $944 weekly cap; Codex tokens, sessions, Codex's own weekly %). Upsert them into the Notion database "Token Usage by Ticket" (on the Business & Operations page; find it by name with Notion search) with the Notion connector: query the row whose `Ticket` is the key, update it, or create it when missing. Numbers cover only this Mac; Chat and Oracle are not counted. No output means no usage was found: skip the row.
