# Assistant access matrix (LIFE-1135, W1-5)

**Update, Nov 29 2026 (LIFE-1139, Jim in chat):** the Todoist rows for Muse and Duet and the governed Calendar create rows are DROPPED, because their native connectors already work. The grants now applied by the LIFE-1139 grant PR are Gmail, Drive and Calendar, read and write (Gmail drafts only, Drive create and edit, Calendar create and update), for `claude-chat`, `mac-claude-code`, `oracle-claude-code` and `openclaw`, each on both tenants (the owner-click table at the end). Expiry 2027-11-28.

**Scope:** a document only. Nothing here is applied: no grant file, policy file, catalog row or code changed. Every widening is a PROPOSAL until Jim says yes to its own row in the owner-click table. Evidence date: Nov 29 2026, read from `origin/main`.

Sources read: `lifeos/platform/mcp_access.json` (grants, `policy`, `clients`, `credentials`), `lifeos/platform/capability_catalog.json`, `lifeos/platform/gate/access_policy.py`, `lifeos/platform/todoist_guard.py`, `deploy/buzz-mcp/release-manifest.txt`. Related, not duplicated: [capability-catalog.md](capability-catalog.md), [agent-inbox.md](agent-inbox.md), LIFE-1130 (Buzz identity per agent client), LIFE-1131, LIFE-1137, LIFE-1138.

**Tags.** VERIFIED: read from the repo files above. PROPOSAL: not in the repo; needs Jim's yes. UNVERIFIED: lives outside the repo or in production state this document could not read.

## How a grant works (VERIFIED)

- A grant row is: principal, tenant, account, tool, purpose, actions, credential_ref, expires, revoked. There is **no resource field**. A project, calendar or page cannot be scoped per principal inside a grant; scoping needs new code.
- A separate `policy` block holds one level (off, read, write) per service per client, keyed by a fingerprint of the client id. A widening needs a grant row **and** a policy row.
- `access_policy.py` caps the services: `calendar` at `read`, `jira` and `github` at `read`, `gmail` and `drive` at `read`, the rest at `write`. A Calendar create therefore needs a code change to the cap, not only a grant.
- Revoke is `revoked: true` on the row. Credentials are named, never held.

## Matrix, Personal tenant

Columns: memory (five tools: store, recall, correct, revoke, ask), Todoist read (tasks, projects, comments), Todoist create (`todoist_task_create`; the same clients also hold update, move, complete, reopen and comment-add), Calendar (the former governed create is DROPPED; `calendar_list` and `calendar_events` reads and the `calendar_event_create` and `calendar_event_update` writes are held by the four principals named below since the LIFE-1139 grant PR), Inbox `send_to_jim`, Google (Gmail and Drive search and read; since the LIFE-1139 grant PR also the six writes for four principals). Expiry in parentheses.

| Principal | Memory | Todoist read | Todoist create | Calendar (read and event create/update) | Inbox send_to_jim | Google |
|---|---|---|---|---|---|---|
| hermes-librarian | grant, all 5 (2099-12-31) VERIFIED | grant (2027-02-22) VERIFIED | grant, all 6 write verbs (2027-02-22) VERIFIED | none VERIFIED | grant (2027-02-22) VERIFIED | grant, Gmail and Drive, Personal and Bytalos rows (2027-02-22) VERIFIED |
| hermes (bare) | none: catalog rows only, no client or grant row VERIFIED | none VERIFIED | none VERIFIED | none VERIFIED | none VERIFIED | none VERIFIED (catalog says `gmail` read, status synthetic) |
| Hermes main, claude-hermes, writer | no named principal; which credential each profile uses is UNVERIFIED | none UNVERIFIED | none UNVERIFIED | none UNVERIFIED | none UNVERIFIED | none UNVERIFIED |
| muse-chat | grant, all 5 (2099-12-31) VERIFIED | none VERIFIED | none VERIFIED | none; create DROPPED Nov 29 2026 | grant (2027-02-22) VERIFIED | none VERIFIED |
| duet-chat | grant, all 5 (2099-12-31) VERIFIED | none VERIFIED | none VERIFIED | none; create DROPPED Nov 29 2026 | grant (2027-02-22) VERIFIED | none VERIFIED |
| openclaw | grant, all 5 (2099-12-31) VERIFIED | grant (2027-02-22) VERIFIED | grant, all 6 (2027-02-22) VERIFIED | read and create/update events (2027-11-28) VERIFIED, applied by the LIFE-1139 grant PR | grant (2027-02-22) VERIFIED | grant, Gmail, Drive, Calendar read and the six writes, Personal and Bytalos rows (2027-11-28) VERIFIED (applied by the LIFE-1139 grant PR) |
| chatgpt-chat | grant, all 5 (2099-12-31) VERIFIED | grant (2027-02-22) VERIFIED | grant, all 6 (2027-02-22) VERIFIED | none VERIFIED | grant (2027-02-22) VERIFIED | none VERIFIED |
| claude-chat | grant, all 5 (2099-12-31) VERIFIED | grant (2027-02-22) VERIFIED | grant, all 6 (2027-02-22) VERIFIED | read and create/update events (2027-11-28) VERIFIED, applied by the LIFE-1139 grant PR | grant (2027-02-22) VERIFIED | grant, Gmail, Drive, Calendar read and the six writes, Personal and Bytalos rows (2027-11-28) VERIFIED (applied by the LIFE-1139 grant PR) |
| mac-claude-code | grant, all 5 (2099-12-31) VERIFIED | grant (2027-02-22) VERIFIED | grant, all 6 (2027-02-22) VERIFIED | read and create/update events (2027-11-28) VERIFIED, applied by the LIFE-1139 grant PR | grant (2027-02-22) VERIFIED | grant, Gmail, Drive, Calendar read and the six writes, Personal and Bytalos rows (2027-11-28) VERIFIED (applied by the LIFE-1139 grant PR) |
| oracle-claude-code | grant, all 5 (2099-12-31) VERIFIED | grant (2027-02-22) VERIFIED | grant, all 6 (2027-02-22) VERIFIED | read and create/update events (2027-11-28) VERIFIED, applied by the LIFE-1139 grant PR | grant (2027-02-22) VERIFIED | grant, Gmail, Drive, Calendar read and the six writes, Personal and Bytalos rows (2027-11-28) VERIFIED (applied by the LIFE-1139 grant PR) |
| claude-code-mac (stdio) | none VERIFIED | grant (2027-02-22) VERIFIED | grant, all 6 (2027-02-22) VERIFIED | none VERIFIED | none VERIFIED | none VERIFIED |
| codex | recall only (2027-02-25) VERIFIED | grant (2027-02-25) VERIFIED | grant, all 6 (2027-02-25) VERIFIED | none VERIFIED | none VERIFIED | none VERIFIED |
| jira-capture | revoke only (2027-02-22; store and correct removed Nov 30 2026) VERIFIED | none VERIFIED | none VERIFIED | none VERIFIED | none VERIFIED | none VERIFIED |
| honcho-alerts | none VERIFIED | none VERIFIED | none VERIFIED | none VERIFIED | grant (2027-02-22) VERIFIED | none VERIFIED |

Calendar and Google writes (LIFE-1139, applied by the grant PR; Jim approved in chat, Nov 29 2026): exactly `claude-chat`, `mac-claude-code`, `oracle-claude-code` and `openclaw` hold the six reads (`gmail_search`, `gmail_read`, `drive_search`, `drive_read`, `calendar_list`, `calendar_events`) and the six writes (`gmail_draft_create`, `gmail_label_modify`, `drive_file_create`, `drive_file_update`, `calendar_event_create`, `calendar_event_update`), each on personal and as `<client>-bytalos` on bytalos, expiring 2027-11-28. No other principal holds any Calendar or Google write grant (VERIFIED by tests; the Librarian keeps its Gmail and Drive reads only), so every other client is refused `no_grant` before any Google call. The Bytalos tenant rows (`*-bytalos` principals) carry Buzz, the Librarian's Gmail and Drive reads, and the Google rows of those four clients; none holds memory, Todoist or Inbox.

Not in the repo (UNVERIFIED): Muse, Duet and OpenClaw instruction text; the real Notion page permissions behind any Librarian write; whether policy or the gate decides Buzz writes for the two Claude Code clients.

## LIFE-1094 Todoist guard state

`todoist_guard.py` is OFF unless `TODOIST_GUARD` is exactly `on` in the service config (`lifeos/buzz/config.txt`; deploy note in `docs/buzz-remote-mcp-deploy.md`). It covers eight clients (claude-chat, chatgpt-chat, claude-code-mac, mac-claude-code, oracle-claude-code, openclaw, hermes-librarian, codex): routine verbs only, a Jim approval for a project move or outside-sourced write, alerts on odd use. **Live state: UNVERIFIED**, because the production config file is outside the repo. It does not scope by project, and Muse and Duet are not in its client list.

## Mismatches (repo wins over the Phase A comment where they differ)

| # | Mismatch | State |
|---|---|---|
| M1 | Muse and Duet hold memory grants while the LIFE-923 text excludes memory. The grants follow the later LIFE-949 decision, so the LIFE-923 wording is stale. The grant has no consent control; the filter and the Personal-only tenant are the governance. | VERIFIED |
| M2 | Eight principals hold memory grants expiring 2099-12-31 (chatgpt-chat, claude-chat, muse-chat, duet-chat, hermes-librarian, mac-claude-code, oracle-claude-code, openclaw), against D5's 365 days. The Phase A comment said nine; the repo has eight, matching the LIFE-949 note. | VERIFIED |
| M3 | No per-principal project scope for Todoist; reads accept any project. LIFE-1138's cross-project refusal needs new code. | VERIFIED; no longer needed for Muse and Duet (dropped Nov 29 2026) |
| M4 | Per-event consent for a Muse or Duet create needs new code in the create path. | VERIFIED |
| M5 | `access_policy.py` caps Calendar at read, so any Calendar create needs a cap change plus a grant plus a policy row. | VERIFIED |
| M6 | Hermes `main`, `writer` and `claude-hermes` now have their own principals (`hermes-main`, `hermes-writer`, `hermes-claude-hermes`; Jim, LIFE-1330 comment 18646). Each holds read grants for `buzz_capabilities`, `buzz_read` and `source_read` only, and its `source_read` grant carries `pages`: the sha256 of its own "Hermes role: SOUL.md (<role>)" page id, so any other page, a GitHub file or a logical view is refused `page_not_granted`. The librarian keeps its wide read. | VERIFIED in the repo; live proof on LIFE-1330 |
| M7 | Catalog rows exist for bare `hermes` (agent directory, Gmail) with no grant row or client. | VERIFIED |
| M8 | Muse and Duet have no `todoist` level in the policy block, so Todoist for them needs a policy row as well as grant rows. | VERIFIED |
| M9 | The Phase A comment said the Librarian holds "4 other verbs" beyond create; the repo shows all six Todoist write verbs, the same as the other seven guarded clients. | VERIFIED |
| M10 | Eight clients hold all six Todoist write verbs until 2027-02-22 (codex to 2027-02-25). | VERIFIED |

The Phase A comment dated the proposed rows' expiry 2027-11-29; this document uses 2027-11-28 (365 days from Nov 29 2026, the day the proposal is made).

## One grant-file writer, and merge order

`mcp_access.json` and `capability_catalog.json` are both in the release manifest (`deploy/buzz-mcp/release-manifest.txt`). Only one open change at a time may edit either file; this document and the Phase A comment name the two builds that will:

1. **LIFE-1131** merges first (both later builds also touch `lifeos/buzz/mcp.py`).
2. **LIFE-1138 Phase B** (Todoist per-principal project scope, cross-project refusal).
3. **The read-only Calendar build** (LIFE-1139; the Calendar create build and its cap change are DROPPED). Its grant and catalog rows are applied by the LIFE-1139 grant PR, per the table below.
4. **Any re-dating** of existing rows (memory 2099 rows, the 2027-02-22 Todoist rows) last, as its own change, so a re-date never races a widening.

Each later change rebases on the one before it. Jim's yes on a row in the table below does not apply it; the writer for that step does, in this order. The Google rows in that table are applied.

## Owner-click table (nothing applied; a separate yes per row)

**Dropped Nov 29 2026 (Jim): former rows 1 to 10** (Todoist read and create for Muse and Duet; governed Calendar create for Muse and Duet). Their native connectors already work, so nothing is built and M3, M4, M5 and M8 no longer apply to them.

**Applied by the LIFE-1139 grant PR (Jim approved in chat, Nov 29 2026): Gmail, Drive and Calendar, read and write, on both tenants.** Expiry for every row: 2027-11-28 (365 days, renewable, revocable). Reads: purpose `governed-google-read`, action `read`, six tools per row (`gmail_search`, `gmail_read`, `drive_search`, `drive_read`, `calendar_list`, `calendar_events`). Writes: purpose `governed-google-write`, action `write`, six tools per row (listed under Google writes below), credential `google-rw-<account>`. Each row below is twelve grant rows plus twelve catalog rows (status `synthetic` until the first live proof); the three new catalog principals `mac-claude-code-bytalos`, `oracle-claude-code-bytalos` and `openclaw-bytalos` are added with them. A tenant is a principal name, not a second client: the bytalos principal of a client is `<client>-bytalos`, selected by the `account` argument of the call, with the same credential and no second client (`principal_id` in `lifeos/platform/gate/mcp_access.py`). No policy row is needed, because the gate checks the policy for the `buzz` service.

| # | Principal | Tenant and account | Tools | Credential ref | Expiry |
|---|---|---|---|---|---|
| 1 | claude-chat | personal | the six reads and the six writes | `google-read-personal-gmail`, `-drive`; Calendar reads use `google-rw-personal` | 2027-11-28 |
| 2 | claude-chat-bytalos | bytalos | the six reads and the six writes | `google-read-bytalos-gmail`, `-drive`; Calendar reads use `google-rw-bytalos` | 2027-11-28 |
| 3 | mac-claude-code | personal | the six reads and the six writes | as row 1 | 2027-11-28 |
| 4 | mac-claude-code-bytalos | bytalos | the six reads and the six writes | as row 2 | 2027-11-28 |
| 5 | oracle-claude-code | personal | the six reads and the six writes | as row 1 | 2027-11-28 |
| 6 | oracle-claude-code-bytalos | bytalos | the six reads and the six writes | as row 2 | 2027-11-28 |
| 7 | openclaw | personal | the six reads and the six writes | as row 1 | 2027-11-28 |
| 8 | openclaw-bytalos | bytalos | the six reads and the six writes | as row 2 | 2027-11-28 |
| 9 | each Hermes role | not applied: Jim has not named which roles | none | none | none |

ChatGPT, Muse and Duet keep their native connectors and get no row.

**Optional (unchanged, one yes per principal):** narrowing the eight 2099 memory holders to 2027-11-28 (M2); runs last in the merge order.

Two one-time Google consent clicks are also needed (Personal and Bytalos, the combined `google_rw` consent below, which also serves the Calendar reads); they are not grant rows.

## Google writes (LIFE-1139; Jim's decision Nov 29 2026; grants applied)

Claude chat, the two Claude Code clients and OpenClaw get read and write on Gmail, Drive and Calendar for both accounts; the Hermes librarian was named in the decision but is not granted writes (Jim has not named its roles). Write means: Gmail create and label DRAFTS only (never send); Drive create and edit files (no delete, no sharing or permission change); Calendar create and update events (no delete, no attendees, no email). Six operations in `lifeos/platform/google_write.py`: `gmail_draft_create`, `gmail_label_modify`, `drive_file_create`, `drive_file_update`, `calendar_event_create`, `calendar_event_update`. Each is its own gate tool, purpose `governed-google-write`, action `write`, read back, small receipt. No send, delete, trash, share, permission or invite route exists in the code (`ROUTES` allowlist; tests assert each refuses before a request). One combined consent per account gives one refresh token with exactly `gmail.modify`, `drive` and `calendar.events`; credentials `google_rw_personal_refresh` and `google_rw_bytalos_refresh`.

**Policy: no change.** The write operations route to the gate as service `buzz`, action `write`, exactly as the reads route as service `buzz`, action `read` (`route` in `google_read.py` and `google_write.py`). `access_policy.CAP["buzz"]` is `write`, so no cap change is needed. `claude-chat`, `mac-claude-code`, `oracle-claude-code` and `openclaw` already hold `buzz: write` in the `policy` block (VERIFIED), so no policy row is added; the grant is the only control. `hermes-librarian` holds `buzz: read`, so a Librarian write needs the policy row `5a10b1e5...9fc031 buzz: write` in addition to its grants.

**Rows applied by the grant PR (protected-file label quoting Jim).** Every grant row: tenant = account, purpose `governed-google-write`, actions `["write"]`, `credential_ref` `google-rw-personal` (tenant personal) or `google-rw-bytalos` (tenant bytalos), expires `2027-11-28`, revoked false, one row per tool: `gmail_draft_create`, `gmail_label_modify`, `drive_file_create`, `drive_file_update`, `calendar_event_create`, `calendar_event_update`. Principals: `claude-chat` and `claude-chat-bytalos`, `mac-claude-code` and `mac-claude-code-bytalos`, `oracle-claude-code` and `oracle-claude-code-bytalos`, `openclaw` and `openclaw-bytalos` (the Librarian pair is not granted writes). Each has one catalog row per tool (provider `google`, action `write`, source `lifeos/platform/google_write.py`, status `synthetic`; it moves to `working` after the first live proof), and the PR adds the three `-bytalos` catalog principals (workspace `bytalos`) that did not exist. Calendar reads use the same `google-rw-*` credential.

**Known limit (UNVERIFIED, needs the first live call).** `calendar_list` calls `calendarList.list`, which Google documents as needing a calendar-list scope that `calendar.events` does not include, so `calendar_list` may be refused by Google with only the three scopes; `calendar_events` and every write use `calendar.events` and are expected to work.

## Librarian destinations (D3)

The real Notion page permission is outside the repo (UNVERIFIED until the LIFE-1146 receipt). This table is Jim's approved list.

| Destination | Class (approved / protected / new page, proposal-only) | Source |
|---|---|---|
| Ordinary reference pages under LIFE OS / Product & Development | Approved: the Librarian may maintain them (verify the source, one correction with provenance and read-back, change-log line) | Jim, Dec 14 2026, LIFE-1146 comment 18522 |
| Medical, Therapy, IDs, finance and personal pages | Protected: propose only, write nothing | same |
| Policy, contract and canon pages (Development Policy, V8 Production Contract) | Protected: propose only, write nothing | LIFE-1146 role text, Nov 29 2026 |
| Any page not listed as approved | Protected: propose only, write nothing | same, comment 18522 |
| New knowledge (a page that does not exist yet) | New page, proposal-only: a deduplicated proposal; created only on a `JIM APPROVED:` line with Jim's own words | LIFE-1146 role text (PR 1889) |

Write path (Jim, comment 18522): the Nous Notion connector, reconnected for the librarian. No new credential and no write-capable gateway integration. Live correction target: the first stale ordinary reference page in the LIFE-1162 scanner's Agent Inbox exceptions, else one stale ordinary page under Product & Development; page, before, after and source go in the LIFE-1146 receipt.

The Librarian's current Google read destinations are Gmail and Drive reads on the Personal and Bytalos tenants (VERIFIED grants); read destinations are not write destinations, and no write destination is proposed here.
