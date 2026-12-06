# ChatGPT extension POC B: a signed Buzz event as a turn in the same conversation (LIFE-1235)

Status: **PARTIAL.** The extension, the gate and a synthetic signed-event fixture are built and tested; the real ChatGPT host has **not** been tried, so nothing here claims an automatic wake. Code: `lifeos/edge/chatgpt_ext/` (gate, local MCP server, view, fixture); tests: `tests/edge/chatgpt_ext/`. Nothing is deployed, registered or imported by the gateway; LIFE-1176's `buzz_events.py` and the three Buzz tool schemas are untouched.

## What the official spec says (read Dec 6 2026: openai/mcp-extensions `docs/spec.md`, MCP Apps `apps.mdx`)

- `ui/message` sends to the host's chat. ChatGPT's extension defaults to `{target: "active", send: true}`; `send: false` only drafts. The spec names no gesture rule, but the MCP Apps text says the host **MAY request user consent**: whether an unattended send is allowed is the host's call, so only a real host run can say.
- A **Thread entrypoint** is a content tab inside one thread, one instance per thread. That is the surface that keeps the view mounted beside the conversation. The documents give **no mount lifetime** and no conversation id to the app, so "the same conversation" is the host's `target: "active"` for that instance; the pin we control is an opaque per-watch token.
- The view's network is the host's CSP: this view declares none and makes no network call; it only polls its own server through the host (`tools/call`).

## How it works

1. The user asks the chat to open a watch; `buzz_watch_open` takes the chat's own `whsec_` secret (the same shape LIFE-1176 uses), makes a watch with a random pin token, at most 3 turns and at most 1 hour, and the view mounts.
2. A signed event (Standard Webhooks headers, body with `eventId`, `name`, `data.watch` = the pin, no message text) arrives at the server's event door (`POST /events`, loopback only; the fixture is the sender).
3. The gate accepts it only if: signature valid, timestamp within 5 minutes, name `buzz.completion` or `buzz.blocker`, the pin matches, the id was not seen or revoked, the watch is not stopped or expired, and fewer than 3 turns are used or queued. Anything else gets one fixed word (`bad_signature`, `stale`, `wrong_watch`, `duplicate`, `revoked`, `turn_cap`, `stopped`, `expired`, `bad_body`) and queues nothing.
4. The view polls `buzz_watch_poll`; a wake is a **fixed template** with the event id, name and a one-token case, never event text, telling the chat to read the canonical event through its own Buzz grants and treat it as data. The turn is counted when it is handed out, so a lost reply cannot allow a fourth.
5. The view sends `ui/message` with `target: "active", send: true`. If the host refuses, the exact error is shown and nothing is retried or worked around. **Stop** and expiry end it at once.

## Proved here (synthetic, no real host): `python3 -m unittest tests.edge.chatgpt_ext.test_poc`

Accept, bad signature, wrong watch, stale, bad timestamp, bad body, oversize, duplicate, revoked (also while queued), turn cap 3 with a refused fourth, stop, expiry, lifetime cap, injected case text neutralised, loopback bind, view CSP empty, unknown method/tool refused, and the real view script run under node against a fake host: exactly three `ui/message` sends to the active conversation, never a fourth, a host refusal shown verbatim, and no network call in the view.

## Not proved, and the exact boundary

A real ChatGPT run needs (a) a public https address for this server, (b) registering it as an app in ChatGPT, (c) Jim's sign-in and consent. Each is a new exposure or grant, outside this ticket's authority, so none was done. Until a human runs it, these are **unknown**: whether the host sends `ui/message` with no click, whether it asks for consent, and whether the view stays mounted across turns and polls while the tab is in the background. A refusal or a needed click makes this PARTIAL (click-to-send), never PASS.

## Human UAT (if Jim chooses to run it)

Gated first: an https tunnel or host for `python3 -m lifeos.edge.chatgpt_ext.server`, and the app registration. Then, in one Work chat on the desktop: open the watch, run `fixture.post` three times with fresh ids (a fourth, a duplicate, a wrong watch and a revoked id must each be refused), and record per turn: did the message appear with no click, was a consent prompt shown, did the view survive.

## Cost, rollback

No recurring cost, no service, scheduler or credential; one small folder (about 400 lines with tests). Remove: delete `lifeos/edge/chatgpt_ext/`, `tests/edge/chatgpt_ext/` and this file; unregister the app in ChatGPT if one was registered.
