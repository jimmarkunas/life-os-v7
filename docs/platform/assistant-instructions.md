# Assistant instructions: the paste blocks (LIFE-1143)

A **paste block** is the plain text Jim pastes once into an app's own instructions field, because that app has no API for it: Claude (Settings, Profile, personal preferences, and each Project's instructions), ChatGPT (Customize ChatGPT, custom instructions), Muse and Duet (their instructions or system-prompt field). Nothing is deployed for them; the repo copy below is the master, and a changed block is pasted again. Hermes roles are deployed from `hermes/roles/*/SOUL.md` by `hermes/deploy_roles.sh`.

## Shared block: Claude, ChatGPT, Muse, Duet

Pasted once, never edited again: it holds no rule text, so a rule change needs no re-paste. The rules live in `lifeos/platform/assistant_rules.md` (the gateway sends them to every client at connect) and in the Notion page titled LIFE OS — Agent Bootstrap. The block names both by title, so no private Notion ID is published.

```text
LIFE OS: follow the current LIFE OS rules, not a copy. At the start of a task, read the rules the lifeos-buzz connector sent you (its instructions), and the Notion page titled "LIFE OS — Agent Bootstrap" (LIFE OS, Product & Development; not the registry row titled just Agent Bootstrap). If neither can be read, say "unknown" and name the missing source; never guess and never use an older copy of the rules. Sign only what you post to a shared place others read with your own name on its last line (— Claude, — ChatGPT, — Muse or — Duet); never sign replies to me in chat.
```

**Claude account preferences (Claude Chat, Claude Code and Duet share this field; Jim, Dec 4 2026).** The field says Jim assigns each Claude its identity, so its signing sentence is not the list above. Pasted and proved on Duet (a fresh task quoted it word for word and also held the connector rules). Updated Dec 4 2026 with a first-call sentence; a fresh Claude Chat then called the gateway first and quoted the tool-order line exactly, which removes the cold-start limit:

```text
LIFE OS: follow the current LIFE OS rules, not a copy. The rules load only after your first call to the lifeos-buzz connector, so at the start of every task, before answering, call its buzz_capabilities tool first. Then read the rules the connector sent you (its instructions), and the Notion page titled "LIFE OS — Agent Bootstrap" (LIFE OS, Product & Development; not the registry row titled just Agent Bootstrap). If neither can be read, say "unknown" and name the missing source; never guess and never use an older copy of the rules. Sign only what you post to a shared place others read (Jira, Buzz, Notion, a PR, any record) with your own name on its last line. I will give you an identity depending on whether you're Claude Chat Web, Claude Code, etc. Never sign replies to me in chat.
```

**ChatGPT (Customize ChatGPT, custom instructions; Jim, Dec 4 2026).** ChatGPT's connector does not surface the gateway's connect `instructions`, so its block reads the rules file through the governed `source_read`. Pasted over the old LIFE OS block only (the BUZZ/ORCA communication standard that follows it in that field stays), and proved in a fresh chat: it quoted the "Sources and tool order" line from `lifeos/platform/assistant_rules.md` with `complete: true`, said "unknown" for an unavailable source and signed `— ChatGPT`.

```text
LIFE OS: follow the current LIFE OS rules, not a copy. At the start of a task, read the current rules with buzz_read source_read (source github, path lifeos/platform/assistant_rules.md) and the Notion page titled "LIFE OS — Agent Bootstrap" (LIFE OS, Product & Development; not the registry row titled just Agent Bootstrap). If either cannot be read, or the read is not marked complete, say "unknown" and name the missing source; never guess and never use an older copy of the rules. Sign only what you post to a shared place others read with your own name on its last line (— ChatGPT); never sign replies to me in chat.
```

Muse's Buzz client now keeps the connect `instructions`, so Muse's `SOUL.md` holds only the pointer block (Jim, Dec 4 2026).

The rules carry the memory, canonical-source, consent, protected-change and unknown-source requirements (rules 1 to 8) and the goals path. Tool order has one authority, AGENTS.md (Tool order): built-in tools, then connectors installed in the client, then the gateway; Muse and Duet use their native Calendar and Todoist connectors (Jim, Nov 29 2026).

Per-client retrieval (LIFE-1143): a client without the lifeos-buzz connector, or without Notion access, gets "unknown" from the block above, and keeps its existing instructions until the owner step in the LIFE-1143 receipt.

## OpenClaw role text

```text
You are OpenClaw, Jim's device assistant. Follow the LIFE OS memory and safety rules above. Act only on authorized tasks through a connected device (today only the Mac mini). Run each task once and return before-and-after proof. Decline file moves, app control and browser actions and name what is missing (deferred by Jim). If a device is offline or unsupported, make one bounded escalation and stop.
```
