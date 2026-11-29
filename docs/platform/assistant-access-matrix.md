# Assistant access matrix (LIFE-1135, W1-5)

**Scope:** a document only. Nothing here is applied: no grant file, policy file, catalog row or code changed. Every widening is a PROPOSAL until Jim says yes to its own row in the owner-click table. Evidence date: Nov 29 2026, read from `origin/main`.

Sources read: `lifeos/platform/mcp_access.json` (grants, `policy`, `clients`, `credentials`), `lifeos/platform/capability_catalog.json`, `lifeos/platform/access_policy.py`, `lifeos/platform/todoist_guard.py`, `deploy/buzz-mcp/release-manifest.txt`. Related, not duplicated: [capability-catalog.md](capability-catalog.md), [agent-inbox.md](agent-inbox.md), LIFE-1130 (Buzz identity per agent client), LIFE-1131, LIFE-1137, LIFE-1138.

**Tags.** VERIFIED: read from the repo files above. PROPOSAL: not in the repo; needs Jim's yes. UNVERIFIED: lives outside the repo or in production state this document could not read.

## How a grant works (VERIFIED)

- A grant row is: principal, tenant, account, tool, purpose, actions, credential_ref, expires, revoked. There is **no resource field**. A project, calendar or page cannot be scoped per principal inside a grant; scoping needs new code.
- A separate `policy` block holds one level (off, read, write) per service per client, keyed by a fingerprint of the client id. A widening needs a grant row **and** a policy row.
- `access_policy.py` caps the services: `calendar` at `read`, `jira` and `github` at `read`, `gmail` and `drive` at `read`, the rest at `write`. A Calendar create therefore needs a code change to the cap, not only a grant.
- Revoke is `revoked: true` on the row. Credentials are named, never held.

## Matrix, Personal tenant

Columns: memory (five tools: store, recall, correct, revoke, ask), Todoist read (tasks, projects, comments), Todoist create (`todoist_task_create`; the same clients also hold update, move, complete, reopen and comment-add), Calendar create, Inbox `send_to_jim`, Google read (Gmail and Drive search and read). Expiry in parentheses.

| Principal | Memory | Todoist read | Todoist create | Calendar create | Inbox send_to_jim | Google read |
|---|---|---|---|---|---|---|
| hermes-librarian | grant, all 5 (2099-12-31) VERIFIED | grant (2027-02-22) VERIFIED | grant, all 6 write verbs (2027-02-22) VERIFIED | none VERIFIED | grant (2027-02-22) VERIFIED | grant, Gmail and Drive, Personal and Bytalos rows (2027-02-22) VERIFIED |
| hermes (bare) | none: catalog rows only, no client or grant row VERIFIED | none VERIFIED | none VERIFIED | none VERIFIED | none VERIFIED | none VERIFIED (catalog says `gmail` read, status synthetic) |
| Hermes main, claude-hermes, writer | no named principal; which credential each profile uses is UNVERIFIED | none UNVERIFIED | none UNVERIFIED | none UNVERIFIED | none UNVERIFIED | none UNVERIFIED |
| muse-chat | grant, all 5 (2099-12-31) VERIFIED | none VERIFIED | none VERIFIED | none; PROPOSAL create only, expiry 2027-11-28, credential route UNKNOWN (pending LIFE-1137) | grant (2027-02-22) VERIFIED | none VERIFIED |
| duet-chat | grant, all 5 (2099-12-31) VERIFIED | none VERIFIED | none VERIFIED | none; PROPOSAL create only, expiry 2027-11-28, credential route UNKNOWN (pending LIFE-1137) | grant (2027-02-22) VERIFIED | none VERIFIED |
| openclaw | grant, all 5 (2099-12-31) VERIFIED | grant (2027-02-22) VERIFIED | grant, all 6 (2027-02-22) VERIFIED | none VERIFIED | grant (2027-02-22) VERIFIED | none VERIFIED |
| chatgpt-chat | grant, all 5 (2099-12-31) VERIFIED | grant (2027-02-22) VERIFIED | grant, all 6 (2027-02-22) VERIFIED | none VERIFIED | grant (2027-02-22) VERIFIED | none VERIFIED |
| claude-chat | grant, all 5 (2099-12-31) VERIFIED | grant (2027-02-22) VERIFIED | grant, all 6 (2027-02-22) VERIFIED | none VERIFIED | grant (2027-02-22) VERIFIED | none VERIFIED |
| mac-claude-code | grant, all 5 (2099-12-31) VERIFIED | grant (2027-02-22) VERIFIED | grant, all 6 (2027-02-22) VERIFIED | none VERIFIED | grant (2027-02-22) VERIFIED | none VERIFIED |
| oracle-claude-code | grant, all 5 (2099-12-31) VERIFIED | grant (2027-02-22) VERIFIED | grant, all 6 (2027-02-22) VERIFIED | none VERIFIED | grant (2027-02-22) VERIFIED | none VERIFIED |
| claude-code-mac (stdio) | none VERIFIED | grant (2027-02-22) VERIFIED | grant, all 6 (2027-02-22) VERIFIED | none VERIFIED | none VERIFIED | none VERIFIED |
| codex | recall only (2027-02-25) VERIFIED | grant (2027-02-25) VERIFIED | grant, all 6 (2027-02-25) VERIFIED | none VERIFIED | none VERIFIED | none VERIFIED |
| jira-capture | store, correct, revoke only (2027-02-22) VERIFIED | none VERIFIED | none VERIFIED | none VERIFIED | none VERIFIED | none VERIFIED |
| honcho-alerts | none VERIFIED | none VERIFIED | none VERIFIED | none VERIFIED | grant (2027-02-22) VERIFIED | none VERIFIED |

No principal has any Calendar grant or catalog row (VERIFIED). The Bytalos tenant rows (`*-bytalos` principals) carry Buzz and, for the Librarian, Gmail and Drive reads only; none holds memory, Todoist, Calendar or Inbox.

Not in the repo (UNVERIFIED): Muse, Duet and OpenClaw instruction text; the real Notion page permissions behind any Librarian write; whether policy or the gate decides Buzz writes for the two Claude Code clients.

## LIFE-1094 Todoist guard state

`todoist_guard.py` is OFF unless `TODOIST_GUARD` is exactly `on` in the service config (`lifeos/buzz/config.txt`; deploy note in `docs/buzz-remote-mcp-deploy.md`). It covers eight clients (claude-chat, chatgpt-chat, claude-code-mac, mac-claude-code, oracle-claude-code, openclaw, hermes-librarian, codex): routine verbs only, a Jim approval for a project move or outside-sourced write, alerts on odd use. **Live state: UNVERIFIED**, because the production config file is outside the repo. It does not scope by project, and Muse and Duet are not in its client list.

## Mismatches (repo wins over the Phase A comment where they differ)

| # | Mismatch | State |
|---|---|---|
| M1 | Muse and Duet hold memory grants while the LIFE-923 text excludes memory. The grants follow the later LIFE-949 decision, so the LIFE-923 wording is stale. The grant has no consent control; the filter and the Personal-only tenant are the governance. | VERIFIED |
| M2 | Eight principals hold memory grants expiring 2099-12-31 (chatgpt-chat, claude-chat, muse-chat, duet-chat, hermes-librarian, mac-claude-code, oracle-claude-code, openclaw), against D5's 365 days. The Phase A comment said nine; the repo has eight, matching the LIFE-949 note. | VERIFIED |
| M3 | No per-principal project scope for Todoist; reads accept any project. LIFE-1138's cross-project refusal needs new code. | VERIFIED |
| M4 | Per-event consent for a Muse or Duet create needs new code in the create path. | VERIFIED |
| M5 | `access_policy.py` caps Calendar at read, so any Calendar create needs a cap change plus a grant plus a policy row. | VERIFIED |
| M6 | Hermes roles share the one `lifeos-buzz` connector; D1's separate identities have no client or credential rows. | VERIFIED (credential per profile UNVERIFIED) |
| M7 | Catalog rows exist for bare `hermes` (agent directory, Gmail) with no grant row or client. | VERIFIED |
| M8 | Muse and Duet have no `todoist` level in the policy block, so Todoist for them needs a policy row as well as grant rows. | VERIFIED |
| M9 | The Phase A comment said the Librarian holds "4 other verbs" beyond create; the repo shows all six Todoist write verbs, the same as the other seven guarded clients. | VERIFIED |
| M10 | Eight clients hold all six Todoist write verbs until 2027-02-22 (codex to 2027-02-25). | VERIFIED |

The Phase A comment dated the proposed rows' expiry 2027-11-29; this document uses 2027-11-28 (365 days from Nov 29 2026, the day the proposal is made).

## One grant-file writer, and merge order

`mcp_access.json` and `capability_catalog.json` are both in the release manifest (`deploy/buzz-mcp/release-manifest.txt`). Only one open change at a time may edit either file; this document and the Phase A comment name the two builds that will:

1. **LIFE-1131** merges first (both later builds also touch `lifeos/buzz/mcp.py`).
2. **LIFE-1138 Phase B** (Todoist per-principal project scope, cross-project refusal).
3. **The Calendar build** (LIFE-1137 evidence, then its build; includes the Calendar cap change).
4. **Any re-dating** of existing rows (memory 2099 rows, the 2027-02-22 Todoist rows) last, as its own change, so a re-date never races a widening.

Each later change rebases on the one before it. Jim's yes on a row in the table below does not apply it; the writer for that step does, in this order.

## Owner-click table (nothing applied; a separate yes per row)

Expiry for every row: 2027-11-28 (365 days, renewable, revocable). Todoist project(s): **to be named by Jim**. The Calendar identifier stays in the protected authority, never in this document.

| # | Principal | Resource | Operation | Tool | Expiry | Note |
|---|---|---|---|---|---|---|
| 1 | muse-chat | Todoist, project to be named by Jim | read | `todoist_tasks` | 2027-11-28 | needs new per-principal scope (M3) and a policy row (M8) |
| 2 | muse-chat | Todoist, project to be named by Jim | read | `todoist_projects` | 2027-11-28 | same |
| 3 | muse-chat | Todoist, project to be named by Jim | read | `todoist_comments` | 2027-11-28 | same |
| 4 | muse-chat | Todoist, project to be named by Jim | create | `todoist_task_create` | 2027-11-28 | same; per-event consent code (M4) |
| 5 | duet-chat | Todoist, project to be named by Jim | read | `todoist_tasks` | 2027-11-28 | needs new per-principal scope (M3) and a policy row (M8) |
| 6 | duet-chat | Todoist, project to be named by Jim | read | `todoist_projects` | 2027-11-28 | same |
| 7 | duet-chat | Todoist, project to be named by Jim | read | `todoist_comments` | 2027-11-28 | same |
| 8 | duet-chat | Todoist, project to be named by Jim | create | `todoist_task_create` | 2027-11-28 | same; per-event consent code (M4) |
| 9 | muse-chat | designated Personal calendar (kept in the protected authority) | create only | Calendar create tool (name set by the Calendar build) | 2027-11-28 | credential route pending LIFE-1137; needs the cap change (M5) |
| 10 | duet-chat | designated Personal calendar (kept in the protected authority) | create only | Calendar create tool (name set by the Calendar build) | 2027-11-28 | credential route pending LIFE-1137; needs the cap change (M5) |
| 11 | each of the eight 2099 memory holders (optional narrowing, one yes per principal) | Personal memory | existing 5 operations, shortened | the five `memory_*` tools | 2027-11-28 | optional; narrows the existing rows (M2); runs last in the merge order |

No Hermes-role rows are proposed until D1 decides whether Hermes roles get separate credentials (M6).

## Librarian destinations (D3)

The role file limits the Librarian to the Hermes Wiki. The real Notion page permission is outside the repo (UNVERIFIED), and the repo holds no list of approved against protected or new pages.

| Destination | Class (approved / protected / new page, proposal-only) | Source |
|---|---|---|
| to be supplied by Jim | to be supplied by Jim | to be supplied by Jim |

The Librarian's current Google read destinations are Gmail and Drive reads on the Personal and Bytalos tenants (VERIFIED grants); read destinations are not write destinations, and no write destination is proposed here.
