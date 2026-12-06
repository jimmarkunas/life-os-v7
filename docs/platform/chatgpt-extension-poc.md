# ChatGPT extension POC B: a signed Buzz event as a turn in the same conversation (LIFE-1235)

Status: **PARTIAL.** The extension, the gate, a synthetic signed-event fixture and the supervised live-test preparation are built and tested; the real ChatGPT host has **not** been tried, so nothing here claims an automatic wake. Code: `lifeos/edge/chatgpt_ext/` (gate, local MCP server, view, fixture); tests: `tests/edge/chatgpt_ext/`. Nothing is deployed, registered or imported by the gateway; LIFE-1176's `buzz_events.py` and the three Buzz tool schemas are untouched.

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

## Live UAT preparation (supervised, synthetic, private, no public endpoint)

**Route chosen: OpenAI Secure MCP Tunnel** ([guide](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels), `openai/tunnel-client` v0.0.22). The MCP server stays on `127.0.0.1`; `tunnel-client` makes only outbound HTTPS to `api.openai.com`; there is no inbound port, no Funnel node, no DNS name and no new paid service. Limits: 600 requests a minute, 120 s per request, private testing only (no public submission). The existing Tailscale Funnel routes (`lifeos-buzz`, `lifeos-duet`) are NOT used: they point at the production Buzz service.

**Review of what is exposed (done before any exposure).**
- *Transport and surface:* the tunnel is pointed at one loopback port that serves `POST /mcp` only. The event door and revoke door are on a second loopback port that is never given to the tunnel; a test proves `/events`, `/revoke` and `/` answer 404 on the MCP port. `GET /mcp` is 405.
- *Auth:* `--bearer` makes every `/mcp` request need a random synthetic bearer (constant-time compare, 401 otherwise). The tunnel forwards `Authorization` and app-configured custom headers. The bearer, the synthetic signing secret and the watch pins live in `~/.lifeos/chatgpt-poc/` (folder 0700, files 0600), outside the repository and never printed or passed through the chat; all are deleted when the server stops.
- *Tools:* three, all synthetic; `buzz_watch_open` takes no arguments (a thread entrypoint opens with `{}`), at most 4 watches, each at most 1 hour and 3 turns. No Buzz, Jira, gateway, memory or real-data access exists in the server. Incoming event text is never relayed.
- *Session isolation:* a watch is addressed only by its random 128-bit pin; another chat's pin is refused (`no_watch`/`wrong_watch`) and sees none of its events.
- *MCP compatibility:* protocol version echoed only for 2025-11-25, 2025-06-18, 2025-03-26 (else the newest); notifications get 202; the view is `text/html;profile=mcp-app` with an empty `connectDomains`; tool `_meta` carries `ui.resourceUri` and a `thread` entrypoint. The view records whether the host advertises `openai/message` and shows the host's own refusal verbatim.
- *Expiry and cleanup:* `--ttl` (default 1 hour, at most 4 hours) stops both servers and deletes the state files. No service, scheduler or autostart is installed.

**Only Jim can do (each is an account action or grant; none is done by an agent):**
1. In [Platform tunnel settings](https://platform.openai.com/settings/organization/tunnels) create one tunnel (needs Tunnels Read + Manage), and associate it with the ChatGPT workspace that will run the test.
2. Create a Runtime API key with Tunnels Read + Use for `tunnel-client` (a new credential: enter it locally in the terminal that runs the client, never in chat or a file in the repo).
3. In ChatGPT Plugins: plus, Add custom MCP server, Connection: Tunnel, pick that tunnel; authentication: a custom header `Authorization: Bearer <contents of ~/.lifeos/chatgpt-poc/bearer>` if the form offers one (else the tunnel's access control alone applies); accept the risk warning and consent, Create as a plugin.

**Start (agent, once step 1 and 2 exist):**
```
python3 -m lifeos.edge.chatgpt_ext.server --bearer --ttl 7200
export CONTROL_PLANE_API_KEY=...   # typed by Jim, not stored
tunnel-client init --sample sample_mcp_remote_no_auth --profile buzzpoc --tunnel-id tunnel_... --mcp-server-url http://127.0.0.1:8765/mcp
tunnel-client doctor --profile buzzpoc --explain
tunnel-client run --profile buzzpoc
```
The client binary is the official release (SHA-256 `85541db39120f94203903ee81dffc941d26b1d26b3106c4c0721f1e1d44f2d6a` for `tunnel-client-v0.0.22-darwin-arm64.zip`, matches the release's `SHA256SUMS.txt`); keep it running during the test.

**Fixture procedure (agent, in a second terminal, one chat):** in the chat, open "Buzz watch" (thread entrypoint). Then per turn, wait for the previous reply to finish:
```
python3 -m lifeos.edge.chatgpt_ext.fixture send evt_1      # turn 1: expect accepted
python3 -m lifeos.edge.chatgpt_ext.fixture send evt_2      # turn 2
python3 -m lifeos.edge.chatgpt_ext.fixture send evt_3      # turn 3
python3 -m lifeos.edge.chatgpt_ext.fixture send evt_4      # expect turn_cap
python3 -m lifeos.edge.chatgpt_ext.fixture send evt_1      # expect duplicate
python3 -m lifeos.edge.chatgpt_ext.fixture send evt_5 --wrong-watch   # expect wrong_watch
python3 -m lifeos.edge.chatgpt_ext.fixture revoke evt_6; python3 -m lifeos.edge.chatgpt_ext.fixture send evt_6   # expect revoked
```
Record for each turn: target thread (the one holding the tab), whether the message appeared with no click, any consent prompt, whether the view stayed mounted, and the polling gap (the view polls every 4 s, so a wake can lag by up to 4 s and only while the tab is mounted). A click, a consent prompt or an unmounted view is PARTIAL, never PASS.

## Not proved, and the exact boundary

Not yet run on the real host: whether it sends `ui/message` with no click, whether it asks for consent, whether the view survives three turns and background. The three Jim-only steps above are the remaining gate; so is allowing the agent to run the downloaded `tunnel-client` (the permission layer refused to execute it in the build session).

## Human UAT

Jim does steps 1 to 3, then says go; the agent starts the server and client and runs the fixture procedure while Jim watches the same chat and records the consent prompt, if any.

## Cost, rollback

No recurring cost, no service, scheduler or credential; one small folder (about 400 lines with tests). Remove: stop the server and client (`Ctrl-C`; state files are deleted), delete the ChatGPT plugin, delete the tunnel and the runtime key in Platform settings, then delete `lifeos/edge/chatgpt_ext/`, `tests/edge/chatgpt_ext/` and this file.
