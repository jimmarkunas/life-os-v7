# Governed Calendar create: feasibility and exact design (LIFE-1137)

> **Superseded (Jim, Nov 29 2026).** The governed Calendar create path is DROPPED: Muse, Duet, Claude and ChatGPT already have working native calendar connectors, so nothing here is built. The gap that remains is reading both Google accounts from one place; that is LIFE-1139 (read-only Calendar added to `lifeos/platform/google_read.py`, with Gmail and Drive for the Personal and Bytalos accounts). See [assistant-access-matrix.md](assistant-access-matrix.md). This file stays as the record of the design and its evidence.

Status: design only, Nov 29 2026. No credential, grant, Google call or event was created. Owner decisions in force: O10 A, D4 B (direct Calendar API, GitHub is not the executor), D5 C (365-day grants), REQ-83 P4. This file names the designated Personal calendar and the calendar service account **by label only**; their identifiers live in the protected authority (Bitwarden project LIFE OS EDGE/OPENCLAW, and the grant file by identifier) and never in this repo, Jira or any log.

Evidence tags: **VERIFIED** (read in the repo on Nov 29 2026, file and line given), **PROPOSAL** (this design), **UNVERIFIED** (not provable without Jim, a credential, or a live write).

## 1. Before-state

| Fact | Tag | Where |
| --- | --- | --- |
| Calendar write exists only in GitHub Actions: `GoogleCalendar` with scope `calendar.events`, keyless (OIDC to Google STS to service-account impersonation). It can insert, update, delete and list. | VERIFIED | `lifeos/platform/gcal.py:22` (scope), `:132-185` (keyless), `:262-273` (insert, update, delete) |
| The key path (service-account JSON signed with openssl) is "retired, kept one release" and is still reachable when no OIDC token exists. | VERIFIED | `gcal.py:116`, `:188-211` |
| `GoogleCalendar.request` retries a POST once (`attempts = 4` for GET, PUT and DELETE, else 2), so reusing it blindly would be a blind second create after a timeout. | VERIFIED | `gcal.py:218`; `lifeos/platform/rest.py:25-48` retries on network errors and transient codes |
| Users of the write path: the manual `calendar` workflow and the Outlook-to-Google sync, which already derives a stable event id and treats HTTP 409 as "exists". | VERIFIED | `.github/workflows/calendar.yml`, `lifeos/calendar_bridge/sync.py:32-34`, `:160-166` |
| Whether the sync's target is the designated Personal calendar, and the service account's role on that calendar. | UNVERIFIED | needs Jim or a read of the calendar's sharing |
| No agent holds any calendar grant; no calendar tool or catalog row exists; `mcp.py`, `mcp_access.json`, `capability_catalog.json` and `google_read.py` contain no calendar operation. | VERIFIED | grep of the five files, empty |
| Policy caps calendar at `read`; `decide` refuses any non-read call on a service whose cap is not `write` (`service_read_only_in_v1`). | VERIFIED | `lifeos/platform/gate/access_policy.py:22`, `:98` |
| The MCP service on Oracle holds read-only Gmail and Drive OAuth credentials as encrypted `systemd` credentials; no calendar credential, no GitHub OIDC token source. | VERIFIED (file names, per the LIFE-1137 evidence comment) | `deploy/buzz-mcp/place-credentials` (closed placement list) |

## 2. Credential route options

Can the existing Google authorization be reused from Oracle? **No (VERIFIED).** The existing authorization is a GitHub OIDC token exchanged at a workload identity provider that trusts GitHub only; Oracle has no GitHub token source and the repo has no Oracle-trusting provider. A new credential of some kind is required.

| # | Route | Reach | Where it lives | For | Against | Tag |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | A key for the **existing calendar service account**, stored in the LIFE OS EDGE/OPENCLAW Bitwarden project, placed on Oracle by `place-credentials` as an encrypted `systemd` credential | Only calendars shared with that account, at the role it holds there (role UNVERIFIED) | Bitwarden item, then `/etc/lifeos-buzz-mcp/<name>.cred` (0600, encrypted) | Smallest change; reuses a principal Jim already shares one calendar with; the signing code exists (`gcal.py:55-70`, `:188-211`) | Reverses the keyless posture LIFE-1023 moved to; a long-lived key exists; the organization may forbid key creation (UNVERIFIED) | PROPOSAL; key creation allowed: UNVERIFIED |
| 2 | A **second workload identity** (provider trusting something Oracle can mint) impersonating a calendar service account | Same as 1 | No secret at rest; trust configuration in Google IAM | Keeps keyless | Needs infrastructure Oracle does not have today (an OIDC issuer Oracle can mint from); more moving parts | PROPOSAL; Oracle-compatible issuer: UNVERIFIED |
| 3 | A **user refresh token** for `calendar.events` | The whole of Jim's Google calendars, not one | Bitwarden, placed as in 1 | No sharing step | Widest by far; ties a person's login to a service; least attractive | PROPOSAL |
| 4 | GitHub as the executor (workflow dispatch writes the event) | n/a | n/a | Reuses today's path | Rejected by owner decision D4 | VERIFIED (decision) |

**Recommendation (PROPOSAL):** option 1 for the owner's yes, option 2 recorded as the keyless alternative to revisit if key creation is refused or Jim prefers no key at rest. Option 3 is not recommended. Bitwarden allows three projects (Free plan); the key goes in LIFE OS EDGE/OPENCLAW, not a fourth project (`docs/platform/bitwarden-layout.md`). Each of "create or approve a key", "share the Personal calendar with the account at a role that can create events" and "name the calendar in the protected authority" is a separate yes from Jim; none was done.

Not recommended inside option 1: widening the account's sharing role beyond what create needs. Google offers no create-only calendar role; the lowest role that can create events ("make changes to events") also permits update and delete of events on that calendar (general knowledge, UNVERIFIED here).

## 3. Provider scope versus gateway enforcement

**(a) Provider scope.** `calendar.events` permits list, get, insert, patch, update and delete on any calendar the principal can reach. No create-only scope exists, and the narrower scopes are not create-only either (UNVERIFIED, general knowledge). So the provider cannot prevent update or delete.

**(b) Gateway enforcement.** Create-only is enforced only by our code, in four stacked places (PROPOSAL):

1. **Closed operation table** in `lifeos/platform/calendar_governed.py`, shaped like `OPS` in `todoist_governed.py`: one write (`calendar_event_create`), reads (`calendar_free_busy`, `calendar_event_readback`), nothing else. An unknown operation is `unknown_operation` before any I/O. No update or delete operation exists to route to.
2. **Transport wrapper** modelled on `ReadOnlyCalendar` (`followup_fetchers.py:164-170`, which refuses any method but GET): a `CreateOnlyCalendar` whose `request` allows exactly `GET` on `/events` (bounded window list, bounded pages) and `GET /events/{id}` (read-back), and exactly one `POST /events`. Any other method or path raises a fixed code. The POST runs with a single attempt (no `rest.call` retry), because `GoogleCalendar.request` would retry a POST (section 1). The calendar id is injected by the wrapper from the credential store, never accepted from the caller.
3. **Gate grant:** a `calendar_event_create` grant per principal (Muse, Duet), tenant `personal`, account label `calendar-personal`, purpose `calendar-create`, action `write`, `credential_ref` a name, 365-day expiry (D5 C), revocable by one field. No grant, no effect (`authorization_gate.execute`).
4. **Policy change** at `access_policy.py:22`: `"calendar": "read"` becomes `"write"`. CAP is per service, not per client, so this alone does not widen anyone: `level_of` still returns the agent's own row, and the policy default for a service not listed is `off`. Only the Muse and Duet policy rows get `"calendar": "write"`; every other row stays absent (off) or read. The build ticket must add a test that no other client's row reaches write.

**What actually stops misuse if (a) is wider than (b):** only (1) to (4), which run inside the one MCP process. Anyone with code execution on Oracle as the service user, or anyone who holds the key itself (option 1), can call Google directly with full `calendar.events` power on the shared calendar, including update and delete. What bounds that is the file permissions on the encrypted credential, the sharing role on the one calendar, and nothing in the gateway. This is the honest residual risk and it is the owner's decision with the route. Option 2 narrows it (no key to steal) but not the in-process case.

## 4. Consent and the create path

### Immutable consent payload (PROPOSAL)

One JSON object, canonical serialization (sorted keys, UTF-8, no whitespace):

`principal`, `calendar_label` (the label `calendar-personal`, never the id), `title` (the fixed prefix plus the text; the wrapper adds the prefix and refuses a title that already lacks or doubles it), `start`, `end`, `timezone` (an IANA name), `all_day` (boolean), `attendees` (default none; any attendee also means Google may send invitations, so the default build refuses non-empty), `description`, `reminders` (explicit list, default none), `conferencing` (default none), `occurrence_id` (the caller's idempotency key for this booking), `expires_at` (the consent's own expiry, short, in Central time).

`consent_id` = `c` + the first 40 hex characters of SHA-256 over the canonical payload. The stable Google event id derives from it (`v7c` plus the same digest, lower-case hex, which fits Google's allowed id alphabet; the existing sync already relies on this, `sync.py:32-34`). **Any field change changes the hash**, so a consent for one payload cannot authorize another.

Where the consent is recorded: Jim approves the exact rendered payload in chat or the Agent Inbox; the approval is stored as a one-use record keyed by `consent_id` with `state` in `issued`, `used`. The store is the existing approval pattern (`authorization_gate.Approval`, one request each, stale after 15 minutes); the build ticket picks whether the one-use state lives in the existing approval store or a small file beside the grants, and tests both the same way.

### Create sequence (PROPOSAL)

1. Validate the payload (types, sizes, `end > start`, window not in the past, prefix, no attendees, no conferencing). `bad_payload` before anything else.
2. Compute `consent_id`; look up the consent record. Absent or expired: `consent_required` (no Google call). Present but its hash differs from the submitted payload's: `consent_mismatch`. State `used`: `consent_used` (section 5).
3. Gate: `calendar_event_create` grant for the principal, else the gate's fixed denial.
4. Take the per-consent lock (a lock keyed by `consent_id`, in-process like `CREATE_LOCK` in `todoist_governed.py`, plus the stable id as the cross-process guard).
5. Availability recheck at write time: a bounded `GET /events` for the event's window (single events, `timeMin`/`timeMax`, at most a few pages). Any overlapping non-cancelled event: `overlap_refused`, consent stays `issued`.
6. Mark the consent `used` **before** the POST (so a crash or timeout can never yield a second create from the same consent), then send the one POST with the stable id.
7. Read back `GET /events/{stable id}`; compare to the payload hash fields (title, start, end, timezone, no attendees). Match: result `created` with `verified: true`. Missing or different: `readback_failed`.

## 5. Refusals and reconcile steps

| Situation | Name | Behaviour | Provider call? |
| --- | --- | --- | --- |
| No consent record for this payload | `consent_required` | Refuse; nothing written | none |
| Payload differs from the approved one in any field | `consent_mismatch` | Refuse; consent unchanged | none |
| Window overlaps a live event | `overlap_refused` | Refuse; consent stays usable for a different payload only if re-approved | GET only |
| Consent already used (replayed confirmation) | `consent_used` | Return the earlier result by reading back the stable id; never POST | GET only |
| Two callers confirm the same consent at once | lock plus stable id | The first holds the lock and creates; the second waits, then sees `used` and gets the first result; at most one event | one POST total |
| POST times out or the network drops | `unresolved` until read-back | Never retry the POST. `GET` the stable id: exists and matches the payload, so `created`; absent, so report `unresolved` and allow one later read-back; only a later read-back that finds nothing after the request window may release the consent, and that release is a human step, not automatic | GET only |
| POST returns HTTP 409 (id exists) | read-back | Treat as "may already exist": read back; matches, `created` (idempotent); differs, `readback_failed` | GET only |
| Read-back missing or different | `readback_failed` | Surface; do not retry the POST | GET only |
| Grant missing, expired or revoked | the gate's fixed reason | Refuse before any I/O | none |
| Credential missing | `not_configured` | Refuse | none |

Fixed lower-case codes only; no body, token, calendar id or attendee text in an error, log or audit line.

## 6. Fixture-only test plan

All with a fake transport; no live event, no network, no credential. Tests: `tests/platform/test_calendar_governed.py` (modelled on `test_todoist_governed.py`), plus additions to `test_access_policy.py`, `test_mcp_access.py` and the catalog/release tests.

| Case | Expected |
| --- | --- |
| happy path | one POST, one read-back GET, `created` and `verified` |
| each of title, start, end, timezone, attendees, description, reminders, conferencing, all-day changed after consent | `consent_mismatch`, zero provider calls |
| overlapping live event in the window | `overlap_refused`, zero POSTs |
| replayed confirmation | `consent_used`, zero POSTs, earlier result returned from a GET |
| two threads, same consent id | exactly one POST recorded; both callers receive the same event |
| POST raises a timeout | exactly one POST recorded; read-back GET follows; found-and-matching gives `created`, not found gives `unresolved`; never a second POST |
| POST returns 409 | read-back path, no second POST |
| read-back returns a different event | `readback_failed` |
| no consent record, expired consent | `consent_required`, zero provider calls |
| transport wrapper: PATCH, PUT, DELETE, a POST to any other path, a GET to a path outside `/events` | each raises a fixed refusal; no update or delete route is reachable |
| `OPS` table | contains only the three names; any other is `unknown_operation` |
| grant absent, expired, revoked, wrong principal | gate denial before the effect |
| policy | Muse and Duet reach write for calendar; every other client's row stays below write |
| leak scan | log, audit and error strings contain no calendar id, service-account address, token or attendee text |
| attendees non-empty | refused (`bad_payload`) |

## 7. Build ticket text (drafted, not created)

**Title:** Governed Calendar create-only booking for Muse and Duet (build)

**Goal:** Muse and Duet can put one event on the designated Personal calendar only after Jim approves that exact event, through the Oracle MCP, create only, per the design in `docs/platform/calendar-governed-design.md`.

**Jim must do first:** approve the credential route (a new key is a new credential: separate yes); create and share per the route; name the calendar in the protected authority; place the secret in LIFE OS EDGE/OPENCLAW.

**Files (exact):**

1. `lifeos/platform/calendar_governed.py` (new): `OPS` (three entries), `CreateOnlyCalendar` wrapper, payload validation, `consent_id`, the lock, `wire(environ, state)`, `run(op, args, state)`, `route(op, args, tenant)` returning `(tenant, action, "calendar-personal", "calendar")`.
2. `lifeos/platform/gate/access_policy.py:22`: `"calendar": "read"` to `"write"`; test that default and unlisted clients stay off.
3. `lifeos/platform/mcp_access.json`: `tool_purpose` rows (`calendar_free_busy`, `calendar_event_readback` to `calendar-read`; `calendar_event_create` to `calendar-create`); one grant per principal for Muse and Duet (365-day expiry); the policy rows for those two clients only.
4. `lifeos/platform/capability_catalog.json`: one row per tool per principal, `provider` `google-calendar`, `host` `oracle-edge`, status `synthetic` until the live proof.
5. `lifeos/buzz/mcp.py`: add `calendar_governed` to the guarded import at `:94`, to the `(module, state)` tuple at `:95`, to the `_client` argument list at `:154`, and `calendar_governed.wire(credentials(os.environ), CALENDAR)` beside `:435`; the ImportError fallback at `:99` sets it to None.
6. `deploy/buzz-mcp/place-credentials`: new names in `credential_for` and in `CREDS` (the closed list), one for the credential and one for the calendar label's id, both from the LIFE OS EDGE/OPENCLAW project.
7. `deploy/buzz-mcp/release-manifest.txt` (and `tools/buzz_release.py` closure, test-checked): add `lifeos/platform/calendar_governed.py`, plus `gcal.py`, `rest.py` and `fixed_code.py` if the new module imports them. Today none of those three is in the manifest (VERIFIED: manifest lists `api_counts.py`, `google_read.py`, `todoist_*` only), so a module that imports `gcal` would fail with `governance_unavailable` on Oracle. The simpler choice is a self-contained stdlib transport in the new module, as `todoist_governed.py` does.
8. Tests as in section 6.

**Done when:** each row of section 5 maps to one passing fixture test; `sh scripts/test-local` passes; no private id in the diff (grep in the PR); release verified by hash on Oracle; the live proof is a separate UAT ticket (section 8).

## 8. What cannot be proven without a write

- That the service account's role on the designated calendar can create an event, and what else it can do there (the role is UNVERIFIED).
- That key creation is permitted by the Google organization, or that an Oracle-compatible workload identity can be built.
- That Google accepts our stable id format on the real calendar and returns 409 for a duplicate; the 409-after-delete behaviour of a previously deleted id (UNVERIFIED, general knowledge).
- Real timeout behaviour and the time Google takes to make a created event readable (the fixture models it; the live system may differ).
- That the Oracle service can reach Google's token and Calendar endpoints with the placed credential.
- That an invitation is never sent (the design refuses attendees, so this is tested by fixture and only observable live).

The first live event is therefore a deliberate, Jim-approved single event on the designated calendar, filed as a UAT ticket after the build merges; its removal by hand is the rollback, since the gateway has no delete.

## 9. Rollback

Nothing is applied by this document. After a build: revoke the two grants (one field each), remove the credential name from `place-credentials` and delete the encrypted file, and revoke or delete the service-account key in Google.
