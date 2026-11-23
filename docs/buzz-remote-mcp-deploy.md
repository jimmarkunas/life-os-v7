# Buzz remote MCP on lifeos-edge-01 (LIFE-216 / BUZZ-16)

One loopback service, one public HTTPS URL, two clients (Claude Chat and ChatGPT Chat), the same four tools:

```
Claude Chat ─┐                                                     ┌─ life-os community (Block-hosted)
             ├─ HTTPS /mcp + OAuth token ─ TLS proxy ─ 127.0.0.1:8787 ─ lifeos.buzz.mcp ─ NIP-98 ─┤
ChatGPT Chat ┘                                                     └─ bytalos community (Block-hosted)
```

Status (read on Oracle, Nov 21, 2026, LIFE-874 comment 13601): **the service is running and public.** `lifeos-buzz-mcp` listens on loopback 8787, and the separate userspace Tailscale node `lifeos-buzz` (daemon `tailscaled-buzz`) funnels its port 443 to it at `lifeos-buzz.tailnet.example.invalid`. Not yet checked: that the URL answers from outside and that a real Claude/ChatGPT connection passes the auth layer. Fixture tests are not client acceptance.

## What the code does
- `/mcp` Streamable HTTP, JSON replies, stateless (no `Mcp-Session-Id`), protocol `2025-06-18` with `2025-03-26`/`2024-11-05` negotiated, `MCP-Protocol-Version`, `Accept` and `Origin` checks, notifications and client replies answered `202`, GET/DELETE `405`.
- `/.well-known/oauth-protected-resource` (and `/mcp` suffix form) names the authorization server; every `401` carries `WWW-Authenticate: Bearer resource_metadata=...`; wrong scope is `403 insufficient_scope`.
- Authorization is two checks, both fail closed: the OAuth client must be allowlisted (`BUZZ_OAUTH_CLIENTS`, a list of client ids) AND the token `sub` must be allowlisted (`BUZZ_OAUTH_USERS`, `<sub>:<claude|chatgpt>:<community>+<community>`) with a product label and the communities that user may reach. An unlisted user gets `403 user_not_authorized` (the denied `sub` is logged so the owner can allowlist it); a community outside the user's list is denied before any relay request.
- `lifeos/buzz/auth.py` validates RS256 JWTs: signature against the issuer's JWKS, `iss`, `aud` = this resource, `exp`/`nbf`, the signed `client_id`/`azp` against `BUZZ_OAUTH_CLIENTS`, and the signed `sub` against `BUZZ_OAUTH_USERS`. The product label (claude or chatgpt) comes ONLY from that verified `sub`; caller-sent actor strings, headers and arguments are ignored. Scopes may carry the audience prefix Oracle IAM adds (`<audience>buzz:read`) and no other prefix.
- Scopes: `buzz:read` for the three read tools, `buzz:write` for `buzz_post_message`. Writes additionally need the exact `(community, channel)` in `BUZZ_WRITE_CHANNELS`, which ships empty.
- Idempotency survives restarts through the relay: every posted event carries `k` (hash of community|channel|actor|key) and `i` (hash including text) tags. A retry reads `#k` first: same text returns `already_delivered`, different text returns `idempotency_conflict`. The in-memory cache only reuses an already-signed event.
- **Four identities, no fallback.** The signing key is chosen by (the token's verified client label, the requested community): `buzz-claude-lifeos`, `buzz-claude-bytalos`, `buzz-chatgpt-lifeos`, `buzz-chatgpt-bytalos`, each its own keypair (`BUZZ_KEY_<CLAUDE|CHATGPT>_<LIFE_OS|BYTALOS>`). A missing key is `key_not_configured` for that pairing only; a client with no key at all is `client_identity_not_configured`; the caller cannot name a client or actor; the old shared `BUZZ_KEY_<COMMUNITY>` and any key reused across two slots are refused at startup. This needs two distinct IdP USERS, one per product (for example `owner+claude@example.com` and `owner+chatgpt@example.com`): each product's connector must be authorized by its own user, so the verified `sub` tells the products apart. One registered OAuth client can serve both. Authorizing a connector with the wrong user makes it sign as the other product's identity.
- Audit: one JSON line per tool call on stderr (journald) with client label, the signing identity's pubkey prefix, token `sub`, the token's `iat` and `exp`, `tid` (first 8 hex of a hash of the token signature, so a renewed token shows as a NEW tid without exposing the token), tool, community, outcome code. An expired token is logged as `invalid_token` with reason `expired` and the verified `sub` (evidence of whether a client renews silently); other bad tokens log `invalid_token` with no subject; a refused user logs `user_not_authorized` with its `sub`. Never tokens, keys or message text.

## Not supplied by this repo (gates)
1. **Authorization server.** ChatGPT requires AS metadata advertising `S256` PKCE and sends `resource=` that must land in `aud`; it registers by CIMD (`https://chatgpt.com/oauth/client.json`), DCR or a predefined client. Claude offers its published identity, automatic registration (DCR) or your own client. No identity provider is installed on the host and none is approved. Jim must pick one that issues RS256 JWTs, supports the `resource` indicator, PKCE S256 and DCR or CIMD, and costs $0. This service validates tokens only.
2. **Public HTTPS.** The host is tailnet-only (public iptables allows only SSH). Claude requires the server to be reachable from Anthropic's IP ranges, so tailnet-only will not work. The route in use is Tailscale Funnel on port **443 of the separate node `lifeos-buzz`** (daemon `tailscaled-buzz`), to `http://127.0.0.1:8787`. Claude's web connectors require 443, and a Funnel is all-or-nothing per port, so it must never go on `lifeos-edge-01`, whose 443 (OpenClaw, loopback 18789) and 8443 (Bot Studio, loopback 8788) stay tailnet-only. A further public endpoint gets its own Tailscale node the same way.
3. **Four member keys.** Four non-owner Buzz identities, each enrolled in its own community and encrypted with `systemd-creds` into the four `.cred` files named in the unit. See "Onboarding the four identities".
4. **Two IdP users, one OAuth client.** Oracle IAM has no dynamic registration and rejects both products' client-ID-document routes today, so one registered client (the resource application itself, configured as a client) serves both. Its sign-in for these users did not demand a second factor (tested for the Claude user with a direct authorization request); the console sign-in does, and that policy was not changed.

## Deploy (all protected; run by `opc`, only after the gates)
```
sudo useradd --system --home /nonexistent --shell /usr/sbin/nologin buzz-mcp
sudo install -d -o root -g root /opt/lifeos-buzz-mcp/releases/<sha> /etc/lifeos-buzz-mcp
# LIFE-865 (protected, NOT done): mcp.py now calls lifeos/platform/mcp_access.py; use the exact procedure in "Governed release (LIFE-865)" below, after Jim's approval. Until the release carries the platform files every tool call is refused (governance_unavailable).
# copy lifeos/__init__.py and lifeos/buzz/*.py (nothing else; LIFE-631: the old-name shims lifeos/buzz_*.py are gone, the unit says `-m lifeos.buzz.mcp`; tests/buzz/test_remote_mcp.py::Startup runs the unit's ExecStart from exactly this layout) into releases/<sha>/lifeos/ ; ln -sfn releases/<sha> /opt/lifeos-buzz-mcp/current
# /etc/lifeos-buzz-mcp/config.env (non-secret): BUZZ_MCP_PUBLIC_URL, BUZZ_OAUTH_ISSUER, BUZZ_OAUTH_JWKS_URL, BUZZ_OAUTH_CLIENTS, BUZZ_OAUTH_AS_URL (only if the IdP publishes its metadata away from the issuer, as Oracle IAM does), BUZZ_OAUTH_USERS (<sub>:<claude|chatgpt>:life-os+bytalos,...; the owner-approved users), BUZZ_URL_LIFE_OS, BUZZ_URL_BYTALOS, BUZZ_WRITE_CHANNELS=
# the four key files are encrypted straight from stdin (no plaintext file on the VM): see "Onboarding the four identities", step 4
sudo cp lifeos/edge/buzz/oracle/lifeos-buzz-mcp.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now lifeos-buzz-mcp
curl -s -o /dev/null -w '%{http_code}\n' -X POST http://127.0.0.1:8787/mcp -d '{}'      # expect 401
```
Capacity: unit caps memory at 256 MB and CPU at 50% of one core; the host has about 20 GB available. Does not restart OpenClaw or LIFE OS Close.

## Rollback
`tailscale --socket=<tailscaled-buzz socket> funnel --https=443 off` (closes public exposure first; the socket path is in `systemctl cat tailscaled-buzz`), `sudo systemctl disable --now lifeos-buzz-mcp`, remove the unit, `/etc/lifeos-buzz-mcp`, `/opt/lifeos-buzz-mcp` and the `buzz-mcp` user; remove the four member identities in Buzz and the OAuth client at the identity provider. To roll back only a release, repoint `current` to the previous `releases/<sha>` and restart the unit.

## Enabling writes (separate approval, in order)
1. Real read acceptance from both chats passes.
2. Verify against the real relay that the `#k`/`#i` tag filters are indexed and a just-posted event is immediately visible to a `#k` query. If the relay cannot do this, leave writes off: cross-restart conflict rejection is then unproven. No new datastore is allowed.
3. Confirm the ChatGPT account's custom-MCP write entitlement (the docs do not state which plans allow it).
4. Put one synthetic test `community:channel` in `BUZZ_WRITE_CHANNELS`, post once, read back event id, content, channel and `actor` from the other client.

## Onboarding the four identities (Jim authorizes each step; nothing here is done by the code)
Names: `buzz-chatgpt-lifeos`, `buzz-chatgpt-bytalos`, `buzz-claude-lifeos`, `buzz-claude-bytalos`. No owner key is ever used or copied.
1. **Generate (your Mac, trusted).** Save the helper below as `keygen.py` and run `cd <life-os-v7 checkout> && PYTHONPATH=. python3 -s keygen.py ~/buzz-keys` (do not use `-I`). It writes four secret files (mode 0600, directory 0700) and prints ONLY the four public `npub` values. Never paste a `.key` file or its contents into chat, Jira or GitHub.
2. **Back up.** Put the four secrets in your existing Bitwarden vault (one secure note each, named as above). No new Bitwarden project or machine account.
3. **Invite by npub (Buzz app, community owner).** In the LIFE OS community invite `buzz-claude-lifeos` and `buzz-chatgpt-lifeos`; in Bytalos invite `buzz-claude-bytalos` and `buzz-chatgpt-bytalos`, each by pasting its npub with role **Member** (never Owner or Admin). Block's app source shows this pubkey-invite flow (mobile "Search npub", role defaults to Member); exact menu labels on your build are UNVERIFIED. Then add each identity only to the approved channels (BUZZ-09); Ted and Carlos are not members of the synthetic Bytalos test. Cross-check each npub against step 1's printed value before approving.
4. **Install on the VM (protected; after the gates above).** For each name, pipe the key file over ssh into `systemd-creds` so no plaintext lands on the VM, e.g. `ssh opc@lifeos-edge-01 'sudo systemd-creds encrypt --name=buzz_key_claude_life_os - /etc/lifeos-buzz-mcp/buzz_key_claude_life_os.cred' < ~/buzz-keys/buzz-claude-lifeos.key`. Mapping: claude-lifeos to `buzz_key_claude_life_os`, claude-bytalos to `buzz_key_claude_bytalos`, chatgpt-lifeos to `buzz_key_chatgpt_life_os`, chatgpt-bytalos to `buzz_key_chatgpt_bytalos`. Then delete `~/buzz-keys`.
5. **Verify (read first).** Through the MCP, each of the four pairings lists channels in its own community and gets `community_not_authorized` for a community outside the user's list or `key_not_configured` if its key is absent. Writes stay off until the "Enabling writes" gates pass.

Key helper (stdlib only; prints public values only; tested with throwaway keys and the published NIP-19 vector):
```python
import os, sys
from pathlib import Path
from lifeos.buzz import nip98

def pm(values):
    chk = 1
    for v in values:
        top, chk = chk >> 25, ((chk & 0x1FFFFFF) << 5) ^ v
        for i in range(5):
            chk ^= nip98.GEN[i] if (top >> i) & 1 else 0
    return chk

def npub(pub_hex):
    bits = "".join(f"{b:08b}" for b in bytes.fromhex(pub_hex))
    bits += "0" * (-len(bits) % 5)
    data = [int(bits[i:i + 5], 2) for i in range(0, len(bits), 5)]
    mod = pm([ord(c) >> 5 for c in "npub"] + [0] + [ord(c) & 31 for c in "npub"] + data + [0] * 6) ^ 1
    return "npub1" + "".join(nip98.B32[x] for x in data + [(mod >> 5 * (5 - i)) & 31 for i in range(6)])

out = Path(sys.argv[1]).expanduser()
out.mkdir(mode=0o700, parents=True, exist_ok=False)
for name in ("buzz-chatgpt-lifeos", "buzz-chatgpt-bytalos", "buzz-claude-lifeos", "buzz-claude-bytalos"):
    while True:
        raw = os.urandom(32)
        if 1 <= int.from_bytes(raw, "big") < nip98.N:
            break
    fd = os.open(out / (name + ".key"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(raw.hex() + "\n")
    print(name, npub(nip98.pubkey(raw)))   # only the PUBLIC npub is printed; the secret stays in the 0600 file
```

Oracle IAM (Default identity domain) notes: `iss` is `https://identity.oraclecloud.com/` (a trailing slash is treated as equivalent); metadata and signing keys live at the domain URL (`BUZZ_OAUTH_AS_URL`, `BUZZ_OAUTH_JWKS_URL`, the latter needs "Configure client access" on); no dynamic registration, and neither Claude's nor ChatGPT's client-ID-document route is accepted by Oracle today, so one registered client (confidential, authorization code, the products' callback URLs) serves both and the two products are told apart by their IdP user. Scope names are `<audience>buzz:read` and `<audience>buzz:write`; the access token `sub` format must be confirmed from the first real login (the server logs a denied `sub`).

## Addressed messages (LIFE-249, off by default)
A message can carry one signed recipient `p` tag (Buzz's native mention form: kind 9, `p` = the recipient's hex pubkey), chosen by NAME, never by key: `buzz_post_message` takes an optional `recipient` from `ChatGPT-Chat | Claude-Chat | Claude-Code | Codex`. The name must be in `BUZZ_RECIPIENTS=<alias>:<community>:<hex pubkey>,...` for that community (owner-approved, existing identities only), the calling product must be in `BUZZ_MENTION_SENDERS=claude,chatgpt`, and that key must already be in the destination channel's current member list (Buzz's mention contract; nothing is invited or added, so a Public channel whose list omits the agent refuses until an owner adds it). Anything else is refused before an event exists. The recipient is part of the dedup digest, so a retry cannot retarget. Unaddressed posts are unchanged.
`buzz_get_addressed` reads events whose `p` tag names the caller's own identity from ordinary relay history; it is stateless (no inbox, nothing marked read or acknowledged) and pages newest-first: pass the returned `next_before` as `before` to reach older messages (the boundary second may repeat; dedupe by event id). A `p` tag makes a message findable; it does NOT wake ChatGPT Chat or Claude Chat, and a native agent answers only if its own authorized harness (for example `buzz-acp` with `require_mention`) is running and accepts the sender. Not deployed: the server's `config.env` is unchanged until separately approved.

## Permanent interface, contract 1.0 (LIFE-254 / LIFE-249)
Three tools are the permanent public contract: `buzz_capabilities` (read-only), `buzz_read` (read-only) and `buzz_publish` (write-classified, `buzz:write`). Their names, descriptions, input schemas and hints are **frozen**: `tests/buzz/test_contract.py` pins a fingerprint (`buzz_mcp.fingerprint()`), so any change fails CI. ChatGPT refreshes its tool list only when told to (Settings, Connectors, Refresh), and a stateless server cannot push a change, so the contract never changes and capability grows inside it. The five original tools stay indefinitely, byte for byte (their own fingerprint is pinned); removing them would force another reapproval.
- `buzz_read` / `buzz_publish` take `operation`, optional `community`, and an `arguments` object. Operations are an explicit server-side registry (`buzz_mcp.READ`, `buzz_mcp.PUBLISH`): validated parameters, one `{ok, contract, operation, data, next_cursor}` envelope, stable error codes (`buzz_capabilities` lists them as unsupported, unauthorized, disabled, degraded and caller errors). There is no method dispatch, shell, URL, caller-chosen key or membership change. Read operations: `list_communities`, `list_channels`, `channel_info`, `get_messages`, `get_event`, `search_messages`, `get_thread`, `get_addressed`, `list_agents`, `get_evidence`. Publish operations: `message`, `reply`, `handoff_request`, `handoff_ack`, `progress`, `blocker`, `completion`, `evidence`; `council_contribution` is registered but disabled until separately authorized. Events carry `t` (type) and `c` (case) tags, and replies use NIP-10 `e` tags as Buzz writes them.
- **Adding an operation** means one registry entry and tests, never a new top-level tool. An operation that changes the security class, authorization scope or consent behaviour, or that grants access, needs explicit product and security approval first.
- **Paging** is lossless: newest first by (time, id), with an opaque signed `next_cursor` bound to its query, identity and a six-hour expiry (`invalid_cursor`, `expired_cursor`). It survives a restart. More than 1,000 matching events in ONE second (the hosted relay's `max_limit`) is reported as `page_boundary_unsupported`, never skipped. Search is one relevance-ordered page and is not lossless. A relay may legally return a short page under post-filtering; ordinary tag-filtered reads were not observed to.
- Addressed publishing needs the recipient alias in `BUZZ_RECIPIENTS`, the sender in `BUZZ_MENTION_SENDERS` and the recipient in the channel's member list; aliases are resolved at runtime, not enumerated in the schema.
- **Rollback:** the release directories are immutable. Repoint `/opt/lifeos-buzz-mcp/current` to the previous `releases/<sha>` and restart only `lifeos-buzz-mcp`; config, unit and credentials are untouched, and the previous release still serves the five legacy tools.
- **Live acceptance is separate from CI:** after an approved deploy, authenticated `tools/list` must show eight tools with the pinned fingerprints, then ChatGPT is refreshed once and must discover and call `buzz_capabilities`, `buzz_read` and `buzz_publish`; Claude Chat repeats it. Server tests never prove client discovery.

Known limits: one process only (the write lock is in-process); the relay's read-after-write consistency is unverified; a new IdP client registration changes the `client_id`, so `BUZZ_OAUTH_CLIENTS` must be updated to match.

## Governed release (LIFE-865): the exact protected procedure (prepared, NOT run)

Same service, unit, user, port and Funnel endpoint: only the release directory changes. Needs Jim's explicit approval of the release SHA and the final grant list (`docs/platform/mcp-grants-proposed.md`). `$FULL` is the merged commit, `$SHA` its first 12 characters.

```
# 1. On the Mac: build the package from the merged commit and record hashes
git -C ~/Developer/LIFEOS/life-os-v7 archive $FULL lifeos/__init__.py lifeos/buzz/__init__.py lifeos/buzz/auth.py lifeos/buzz/mcp.py lifeos/buzz/nip98.py lifeos/buzz/relay.py \
  lifeos/platform/__init__.py lifeos/platform/mcp_access.py lifeos/platform/authorization_gate.py lifeos/platform/access_policy.py lifeos/platform/capability_catalog.py \
  lifeos/platform/mcp_access.json lifeos/platform/capability_catalog.json | gzip > /tmp/governed-$SHA.tgz && shasum -a 256 /tmp/governed-$SHA.tgz
scp /tmp/governed-$SHA.tgz opc@lifeos-edge-01:/tmp/
# 2. On Oracle (ssh opc@lifeos-edge-01), root install into a NEW directory; the running release is untouched
REL=/opt/lifeos-buzz-mcp/releases/$SHA
sudo install -d -o root -g root -m 0755 $REL && sudo tar -xzf /tmp/governed-$SHA.tgz -C $REL --no-same-owner
sudo chown -R root:root $REL && sudo find $REL -type d -exec chmod 755 {} + && sudo find $REL -type f -exec chmod 644 {} +
( cd $REL && sudo find . -type f | sort | xargs sudo sha256sum ) > /tmp/governed-$SHA.sha256     # compare with the Mac's git hashes before going on
# 3. Dry load as the service user, no restart: imports, data, and one allowed plus one refused gate decision on the real data
sudo -u buzz-mcp env PYTHONPATH=$REL python3 -s -B -c "import lifeos.buzz.mcp; from lifeos.platform import mcp_access as m, authorization_gate as g; a=m.load(); print('clients',len(a.clients),'grants',len(a.grants))"
# 4. Switch and restart (the only interruption)
sudo ln -sfn releases/$SHA /opt/lifeos-buzz-mcp/current && sudo systemctl restart lifeos-buzz-mcp
# 5. Verify
systemctl is-active lifeos-buzz-mcp; curl -s -o /dev/null -w '%{http_code}\n' -X POST http://127.0.0.1:8787/mcp -d '{}'     # active, 401
```

Expected interruption: the stateless Python service restarts in a few seconds (`Restart=on-failure`, `RestartSec=5` applies only to a crash); a request in flight during the restart fails once and the chat clients retry on their next call.

**Rollback (verified the same way):** `sudo ln -sfn releases/a02c890fcbd4 /opt/lifeos-buzz-mcp/current && sudo systemctl restart lifeos-buzz-mcp`, then `systemctl is-active`, the 401 check, and one `buzz_capabilities` call from a chat client. Rolling back removes the gate (the pre-LIFE-865 behavior returns). The new release directory stays for inspection; remove it only with Jim's yes.



## Local client credentials (LIFE-873)

Mac Claude Code and Oracle Claude Code (and OpenClaw; Hermes pending) authenticate to this same service with a scoped bearer credential `lm1.<id>.<secret>` instead of OAuth. The secret is 256 random bits made on the Mac and kept in the Mac Keychain (service `lifeos-mcp-<id>`, account `lifeos-mcp`); `mcp_access.json` `credentials` holds only the SHA-256 of the secret, the expiry (2027-02-22), `revoked`, the existing Buzz identity the client reads as (`claude`, or null for capabilities only) and its communities. A bad, unknown, revoked or expired credential is one 401. The credential row names the client; no header, argument or environment variable is read. Read scope only, Personal only; the gate still decides every call (`no_grant` for anything outside the client's grants), and `tools/list` shows only the tools the client holds a grant for. Mac reaches the service through `ssh -L` to loopback 8787 on `opc@lifeos-edge-01`; Oracle Claude Code runs as `ubuntu` over loopback with a credential supplied per session from the Mac. Revoke: set `revoked` true and install a release.

## Canonical source lookup (LIFE-888)

Two read operations of `buzz_read`, each its own gate tool with its own purpose and grant (the four LIFE-873 clients only; the chat clients are refused `catalog_unknown_capability`): `source_read` (purpose `source-read`; `source=github` with `path` and optional `ref`, or `source=notion` with `page_id`; optional `max_age_seconds`) and `agent_lookup` (purpose `agent-lookup`; exact `agent_id` or unambiguous `alias`). A result carries the source, its exact revision (GitHub: commit SHA of the ref, last-change SHA, blob SHA; Notion: last-edited time, and the API gives no page version), the read time in CT and `fresh`; past the age limit the call is `stale_source`. Fixed reasons: `unknown_source`, `stale_source`, `source_unavailable`, `output_has_secret`, `bad_request`, and the directory's own. Code: `lifeos/platform/source_lookup.py` (reuses `agent_directory.py`).
**Wired today:** GitHub (the public repository, no credential). **Not wired:** Notion pages and the agent directory answer `source_unavailable` / `directory_unavailable`, because the service holds no Notion credential and the directory read needs Jim's separate grant (docs/platform/agent-directory-discovery.md, section C). The release carries two more files: `lifeos/platform/source_lookup.py` and `lifeos/platform/agent_directory.py`.

## Gmail and Drive reads for two named accounts (LIFE-875)

Four more operations of `buzz_read`, each its own gate tool with purpose `governed-google-read`: `gmail_search`, `gmail_read`, `drive_search`, `drive_read`. Every call must name `account` (`personal` or `bytalos`); an omitted or unknown account is refused (`account_required`, `unknown_account`) before the gate and before Google. The account is the gate tenant (personal or bytalos), so a grant is per account. Read-only by construction: `lifeos/platform/google_read.py` makes GET requests plus the one token exchange, asks only for `gmail.readonly` and `drive.readonly`, and has no send, modify, delete, label, upload or share route. Results carry the account and the message or file id; text is cut at 4,000 characters; a secret-looking value anywhere in the result (a `token=` tracking link, a pasted password) is replaced by `[redacted]` and counted in `redacted`, so a real mailbox reads. Each token is checked once per call against Google's own answer for who owns it (`gmail` profile, `drive` about): the address must hash to the named account's (hashes in `OWNER_SHA256`, no address in the repository), else `wrong_account` before any data is read. Fixed reasons: `wrong_account`, `consent_revoked`, `scope_missing`, `not_configured`, `not_found`, `google_unavailable`, `bad_id`, `output_has_secret`.
**Granted today (Jim, LIFE-875 comment 13747):** the Hermes `librarian` credential only (principals `hermes-librarian` for personal and `hermes-librarian-bytalos` for bytalos), expiring 2027-02-22. **Credentials:** the service reads six names from its own environment or systemd credentials, never from the repository: `GOOGLE_READ_CLIENT_ID`, `GOOGLE_READ_CLIENT_SECRET` and one refresh token per account and service (`GOOGLE_READ_<PERSONAL|BYTALOS>_<GMAIL|DRIVE>_REFRESH`). Until they are set a call answers `not_configured`. The release carries `lifeos/platform/google_read.py` as well.

## Placing the Google and Notion credentials (LIFE-875, LIFE-888)

`bin/place-credentials` (source: `deploy/buzz-mcp/place-credentials`, installed with each release as `/opt/lifeos-buzz-mcp/current/bin/place-credentials`) is the one way a value gets into the service. Run it as `sudo /opt/lifeos-buzz-mcp/current/bin/place-credentials <name>...` with names from its closed list: `openclaw/gmail/clientId`, `openclaw/gmail/clientSecret`, `openclaw/drive/refreshToken`, `openclaw/drive-bytalos/refreshToken`, `GMAIL_OAUTH_REFRESH_TOKEN`, `FOLLOWUP_GMAIL_BYTALOS_READONLY_REFRESH`, `NOTION_API_TOKEN`. It runs `bws` as `ubuntu` with that user's own env file (no agent session ever loads the vault token), finds each secret by name and passes the value in memory to `systemd-creds encrypt` for `/etc/lifeos-buzz-mcp/<credential>.cred` (0600). It prints only `<name> ok` or `<name> missing` and never a value; an unknown name, a secret Bitwarden does not return, or an empty value is `missing` and changes nothing. It then writes one drop-in (`credentials-google-notion.conf`) that loads every credential file present and runs `systemctl daemon-reload`; restarting `lifeos-buzz-mcp` is a separate recorded step. Rollback: delete the drop-in and the `.cred` files, `daemon-reload`, restart.
**Notion lookups (LIFE-888):** with `NOTION_API_TOKEN` (the VS Code integration, reads only: one page, its blocks, and queries of the Agent Directory data source) and the directory's data-source id in `LIFEOS_NOTION_AGENT_DIRECTORY_SOURCE`, `source_read` of a Notion page and `agent_lookup` go live; a page the integration is not connected to answers `unknown_source` (HTTP 404). The release carries `lifeos/platform/notion_client.py`, `notion_ids.py` and `limits.py` too.

## Web connector compatibility and call limit (LIFE-874)

Claude web and ChatGPT use this service through the existing public route `https://lifeos-buzz.tailnet.example.invalid` (separate `lifeos-buzz` Tailscale node, Funnel to loopback 8787; `lifeos-edge-01` has no Funnel) with the existing OAuth users: the verified OAuth client names the identity (`claude` -> `claude-chat`, `chatgpt` -> `chatgpt-chat`), never anything the caller sends. Unauthenticated: 401 with an OAuth challenge. A user not on the allowlist: 403 `user_not_authorized`. An ungranted tool: refused by the gate with its fixed reason. **Call limit:** `lifeos/platform/call_limit.py`: at most 60 calls per 60 seconds per verified user or credential (`sub`), in memory; over it is HTTP 429 `rate_limited` with `Retry-After: 60`, before any tool or gate runs. The request log line (`rate_limited` included) carries client, caller id, tool and outcome only, never a value.

## Storing pilot keys in Bitwarden without an agent seeing them (LIFE-870)

`bin/store-credential` (source `deploy/buzz-mcp/store-credential`) is the counterpart of `place-credentials`: `sudo /opt/lifeos-buzz-mcp/current/bin/store-credential check` first proves WRITE access to project LIFE OS EDGE/OPENCLAW with a synthetic probe secret that it deletes again (`write_ok`, `no_write`, `no_project`, `no_vault`). Then `sudo … store-credential <name>...` (closed list: `BUZZ_SELFHOST_OWNER_KEY`, `BUZZ_SELFHOST_RELAY_KEY`, `BUZZ_SELFHOST_AGENT_HERMES_DEVELOPER`, `BUZZ_SELFHOST_AGENT_CLAUDE`, `BUZZ_SELFHOST_AGENT_CHATGPT`) generates each key on Oracle (32 random bytes, a valid secp256k1 secret), writes it with `bws secret create` as `lifeos/edge/<name>` using `ubuntu`'s own token and env file, never overwrites an existing name, and prints only `<name> <secret id> ok pubkey=<public key>` (a public key is what relay membership needs), `<name> exists` or `<name> failed`. **Stated limit:** `bws secret create` takes the value as a command-line argument, so for the few milliseconds `bws` runs the value is readable in its arguments by any local account (the host's `/proc` has no hidepid). Only pilot keys are generated this way. The alternative is the Bitwarden SDK, which avoids that but needs a package installed on Oracle (Jim's call).


## send_to_jim through the governed service (LIFE-876)
One more operation of `buzz_read` (its own gate tool `send_to_jim`, purpose `agent-inbox`, action write, account `agent-inbox`, service `notion`): any granted client puts one item in Jim's Agent Inbox. Granted today (Personal only, expiring 2027-02-22): `mac-claude-code`, `oracle-claude-code`, `openclaw`, `hermes-librarian` (Jim, LIFE-876 comment 13748) and the chat clients `claude-chat` and `chatgpt-chat` (LIFE-874 is Done). **The sender is always the verified client** (the credential id, or the OAuth client): the schema has no `from` field, a call that sends one is `invalid_argument`, and the server fills it in. Arguments: `subject` (required), `urgency`, `workspace` (Personal or Bytalos; the item's workspace is the gate tenant, so a client is refused in a workspace it holds no grant for, and TGP is an unknown tenant), `due`, `link`, `details`, `key`. The key defaults to a hash of sender, subject, due and link, so a repeat **updates the same row** (Jim's Status is not reset) instead of adding one; another client's key is refused `key_other_sender`. Reuse: `lifeos.inbox.send_to_jim.deliver`, unchanged.
**Credential, stated plainly:** the service writes with `NOTION_READONLY_TOKEN`. Jim widened that integration ("LIFE OS Oracle Read") to Read, Insert and Update content and connected it to the Agent Inbox (comment 13823), so despite its name it now WRITES the Agent Inbox, and only the pages and databases it is connected to. The name was kept so nothing is placed twice; the hourly pipeline's write token is never used here. Until the token is placed the operation answers `inbox_not_configured`.

**Routing:** each operation module (source lookup, Google, memory, inbox) registers one `route(op, args, tenant)` that returns the gate's tenant, action, account and service; `lifeos/buzz/mcp.py` no longer special-cases each family (this also keeps the package under its size cap). The release carries `lifeos/platform/inbox_send.py`, `lifeos/inbox/{__init__,agent_inbox,model,send_to_jim}.py` and `lifeos/platform/notion_pages.py` too.

## Honcho alerts through send_to_jim (LIFE-876 H1, LIFE-867)
Jim approved (LIFE-876 comment 13853, Nov 23 2026) one more client, `honcho-alerts`, with one grant: `send_to_jim`, Personal, purpose `agent-inbox`, expiring 2027-02-22; no Notion token or Bitwarden item is added. Its credential `lm1.honcho-alerts.<secret>` was generated on Oracle by `sudo python3 -I - issue < deploy/buzz-mcp/honcho-alert` (installed as `/opt/lifeos-buzz-mcp/current/bin/honcho-alert`); only its SHA-256 left the host (it is the row in `mcp_access.json`). The credential lives only as the root-only encrypted file `/etc/lifeos-honcho/honcho_alerts_mcp.cred`; the two alert units both run as root and load it with `LoadCredentialEncrypted=honcho_alerts_mcp:/etc/lifeos-honcho/honcho_alerts_mcp.cred`. **The one command an alert calls:** `/opt/lifeos-buzz-mcp/current/bin/honcho-alert send "<subject>" ["<details>"] [--urgency Now|Today|This week|FYI]`; it prints `alert created|updated|duplicate` or `alert_failed <reason>` (exit 1) and never the credential, and the same subject updates the same Inbox row. **Rollback:** set `revoked` to true on the credential row (or delete the client, grant and row) and `rm /etc/lifeos-honcho/honcho_alerts_mcp.cred`. Wiring the backup-failed unit and the meter to this command is LIFE-867's (MC), not part of this change.

## Muse on the bearer route (LIFE-923, Jim comments 13906, 13908, 13909)
Muse (Jim's Meta-hosted assistant) signs in with a scoped bearer credential, not OAuth (its public client and unknown callback made OAuth unsafe to rely on). Credential id `muse`, client `muse-chat`, Buzz identity `muse` (its own member key `BUZZ_KEY_MUSE_LIFE_OS`, a life-os member), communities `life-os` only, expiring 2027-02-22. Four Personal grants: `buzz_capabilities`, `buzz_read`, `buzz_publish`, `send_to_jim`; no Gmail, Drive, memory or Bytalos. **It is the only credential row that may carry `write: true`** (the service then adds the `buzz:write` scope); `mcp_access.load` refuses the whole file if any other row carries the flag, and a test pins that the other five stay read-only. A publish still needs the Personal grant, the exact channel in `BUZZ_WRITE_CHANNELS`, Muse's own Buzz key, the rate limit and a receipt. The credential `lm1.muse.<secret>` was generated on Oracle by `store-credential LIFEOS_MCP_MUSE` and lives only in Bitwarden as `lifeos/edge/LIFEOS_MCP_MUSE` (project LIFE OS EDGE/OPENCLAW); `mcp_access.json` holds only the SHA-256 of the secret. Jim copies it from Secrets Manager into Muse's secure form with the URL `https://lifeos-buzz.tailnet.example.invalid/mcp`. Rollback: set the row's `revoked` true and install a release. No SSH key, account or port is added on Oracle for Muse.
