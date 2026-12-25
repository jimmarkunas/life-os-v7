# LIFE OS Development Policy

**Owner:** Jim. This file is the policy; `docs/policy/` holds the task detail it points to. Change it by PR with Jim's yes. Edit a rule in place: replace it, never append a dated amendment. It stays under 15 KB so an agent reads it once.

## 1. Authority

1. Jim's current instruction.
2. The Production Contract, for schedules and runtime.
3. This policy, for how development works.
4. Notion LIFE OS Platform canon, for architecture.
5. Jira `LIFE` for product priority, delivery status, blockers and order. The `LOS` project is retired (Jim, Nov 21, 2026): history only. It stays, read-only.
6. The owning Notion product requirement.
7. The code, for what exists.

Old chats, roadmap prose (`docs/MASTER_ROADMAP.md`) and the archive are background only. `AGENTS.md` and `CLAUDE.md` route to this file and never override it. On a conflict, use the owning authority and stop before changing anything.

| Thing | Owner |
|---|---|
| Ticket status, approval, acceptance | Jira LIFE |
| Code, tests, CI, this policy | GitHub V7 |
| Product requirements and decisions | Notion spec page linked from the owning LIFE Epic |
| Runtime schedule and secrets | Production Contract; Bitwarden |

Link to the owner; never copy a fact into a second place.

## 2. Mission

`user outcome → bounded change → targeted proof → land`. The process stays smaller than the product. If work turns exploratory, historical or process-heavy, stop and simplify.

**Sustainable by design (Jim, Dec 2 2026).** Every change must remain correct, maintainable and operationally sustainable throughout its lifecycle—not merely at delivery. Prefer subtraction over addition, dynamic state over static assumptions, and existing capabilities over new infrastructure. A solution requiring recurring avoidable manual maintenance is incomplete. Binding at review and Done:

1. **Mutable sources stay usable** after legitimate edits: key on structural IDs or current revisions, never a permanent snapshot hash, count or offset. Immutable inputs and migrations keep their strict proofs.
2. **One canonical source;** derived outputs record provenance and freshness, and refresh on change.
3. **Reuse first;** a new component, dependency or service says why no existing one can.
4. **Retire what it replaces** (paths, tests, dependencies) in the same change.
5. **No avoidable manual synchronization** or recurring maintenance job.
6. **Bounded lifecycle:** recovery, restart and repeat runs are idempotent; consumers stay compatible.
7. **Report** applicable API, token, time, cost and resource impact.

None loosens a security, integrity or CI gate. Proof, or N/A for docs-only work: [detail](policy/proof-and-tests.md).

## 3. Delivery

- **Jim starts every agent run.** No scheduler, timer, poller or `/loop` may start or wake an agent outside a live session; inside one, it may watch its own CI and runs. A Jira status change starts nothing. The one exception (LIFE-987, Jim, Nov 25 2026): an orchestrator `agent_dispatch` from `claude`, `chatgpt` or Jim, for a ticket in Agent Go or In Progress, may start that agent's own session, in a window Jim can see; kill switch `~/.lifeos/agent-start/DISABLED`.
- **Once started, an agent runs end to end:** finish the ticket, then pull the next until `NO_ELIGIBLE_WORK` or a ticket truly needs Jim.
- **Pick:** the ticket Jim named, else the top leaf of `project = LIFE AND status = "Agent Go" AND issuetype != Epic ORDER BY priority DESC, Rank ASC`. Skip a ticket In Progress or with an unfinished `Blocks` predecessor. Agents never reorder or reprioritize. Sessions may pull in parallel; one writer per branch and mutation surface.
- **Claim:** move the ticket to In Progress (transition ID 14). The status is the claim; no comment.
- **Build:** one branch `life/LIFE-nnn/<slug>`, one PR titled `[LIFE-nnn] <outcome>`. Tickets touching the same files may share one PR. Smallest change that delivers the outcome; remove the path it replaces.
- **Ship (the one path):** run `sh scripts/test-local` once, then `lifeos-ship`: it merges `origin/main` into the branch normally (never rebase, never force-push), adds the `Agent:` trailer to every new commit including the merge, runs `sh tools/preflight.sh` (CI's fast checks first), pushes, opens or updates the PR and arms auto-merge on same-head green CI. A mechanical failure (trailer, receipt line, formatting, lint auto-fix) gets one fix commit and one retry; only a test failing on the merged code, a secret or a broken build stops the merge, with the exact error posted. A high-risk change needs one review by an agent that did not write it, with no open problem, before auto-merge is armed (Jim, Dec 25 2026). High-risk is: secret handling; grants, permissions or sign-in; workspace separation or privacy rules; deleting or migrating stored data; the graph or memory schema and what may be loaded; production deploy, rollback or workflow permissions; money, or anything sent to other people. No reviewer is required for any other change unless branch protection or the ticket says so; never invent an approval.
- **Paperwork never stops a run:** the release gate (`lifeos.jira.release`) refuses a ticket missing any of Outcome, Done when, Jim must do first, Not in scope, Buzz route or Who verifies, naming the section, so its author fixes it before release. Once a ticket is released, a gap found mid-run (a section, label or Buzz route) is noted in one Jira comment and the agent keeps shipping; a missing Buzz route skips only the Buzz post. Only the stops in §4-5 stop a run.
- **Agents share the repo:** every commit and PR carries an `Agent:` trailer and is signed with the full agent id, tickets list their paths, one Production Contract editor at a time, reply-notify ([detail](policy/agent-coordination.md)); local tests only via `scripts/test-local` ([detail](policy/local-tests.md)).
- **Close when shipped:** a build ticket is Done once it is merged on same-head green CI, live, and first-proved. A merged PR on green is not Done by itself. A check that only waits (natural runs, a soak, a scheduled time, Jim's UAT) becomes its own Task under LIFE-615: `UAT for LIFE-nnn: <check> (not before <time> CT)`, label `uat` plus `ready` or `needs-jim`, Agent Go, with the build ticket, verifier, Not before (CT), steps, Done when and "If it fails: file a Bug under LIFE-615". The build ticket names it; a successor starts once its predecessor is Done.
- **Close:** `python -m lifeos.jira.closeout KEY... --pr N --sha S --run R --proof KEY=text --live` posts the record (PR, SHA, CI, proof per line) and moves it to Done. No raw Done for a build ticket or Epic; if it cannot run, say why. Research, verdict, uat: [detail](policy/integrated-delivery.md).
- **Human UAT:** only with label `needs-uat` or when Jim is the real user of the outcome. Stop at Human UAT (transition 19) with exact click-through steps; Jim's check moves it to Done.
- **Schedules:** adding, moving or changing the cadence of any scheduled workload is a Production Contract change: it is in the ticket's Jim must do first, per workload, before release.
- **Leading work:** whoever dispatches or leads a ticket owns its sustainability (§2) and execution. Before dispatch: verify config, access, dependencies and worklist; name the exact deliverable, start state, one exclusive owner, acceptance and stop. Resolve routine blockers yourself, reuse tooling and evidence, keep one canonical directive, freeze scope at release, count only verified outcomes, track every gate to green, keep ordinary acts apart from protected ones (§5). Escalate only a business decision, exceeded authorization, material security, financial or irreversible risk, or an unresolved technical blocker.
- **Scope:** never change or drop a ticket's stated scope, or swap a stated fix for a workaround, without asking Jim. Optional improvements become a proposal, not extra work.

## 4. Jim must do first (the release rule)

A LIFE ticket lists **Jim must do first** checkbox items for owner-only: secrets/Bitwarden, permissions/sign-in, spend/paid models, Mac/Oracle host steps, product decisions, Notion wireframe approval, and UAT setup. `None` means no prerequisites.

- **Chat approval:** Jim's explicit ChatGPT instruction naming a LIFE ticket and its scope counts ([detail](policy/scoping-discipline.md)).
- **Agent Go is the approval** of the written scope; agents do not re-ask.
- **Release:** A ticket with an unchecked item in its Jim must do first section, or without an `Access needed` section, does not move to Agent Go. A missing Jim must do first, Outcome, Done when, Not in scope, Buzz route or Who verifies section no longer blocks it (LIFE-1334). `lifeos.jira.promote`, auto-release, and `python -m lifeos.sources.devtools.readiness` enforce this.
- **Wait-only work** (date or event) is a UAT check under LIFE-615 (§3), never a build ticket; `release.gate` refuses it.
- **Check before claiming:** before transition 14, list every §5 item and host step the ticket will hit. If one is neither checked nor a standing approval (§5), do not claim: post one approval table, label `needs-jim`, take the next ticket. Found mid-run: take the ticket's pre-made default (§12) and keep building; with none, file the `dry-run-miss` Bug (§12) and take the next ticket.

## 5. What always stops for Jim

These three need Jim's yes. Put them in **Jim must do first** whenever they are known:

1. Creating or introducing a new credential, exposing a credential value, deleting or rotating a credential. A Bitwarden credential already loaded by this workflow may be reused or re-placed under another environment name without a stop when it keeps the same Bitwarden ID; its value is never printed. A new Bitwarden ID or GitHub secret still needs Jim's yes. Secrets live in a secrets manager (Bitwarden today; Doppler only if Jim picks it), never in the repo, Jira or chat. GitHub's secret store may hold only one bootstrap token per secrets manager (today `LIFEOS_BWS_RUNTIME_TOKEN`); adding one is still Jim's decision (Jim, Nov 21, 2026).
2. Deleting a GitHub value or production data.
3. Spend or a paid model beyond the ticket's budget.

**Standing approvals (Jim, Nov 22, 2026):** no stop for a job reusing a secret or Bitwarden name its workflow already loads; deploying or restarting a LIFE OS service on Oracle with a recorded rollback; a root read of config showing names only; a read-only grant expiring within 90 days. Everything else in this list still stops.

**Gateway release (Jim, Dec 15 2026, LIFE-1354: "I don't need to approve gates, we have a fucking approved plan"):** a release of the Buzz gateway needs no per-release approval from Jim. A merged commit on a ticket in Agent Go (LIFE), or In Progress with Jim's approval quoted on the ticket (LOS8, which has no Agent Go), deploys without asking when (1) CI on that commit is green, (2) the grant list is unchanged, or the grant change is listed on the ticket before release, (3) the deploy is read back (service active, expected HTTP code, release directory), and (4) the rollback command is posted on the ticket. Jim confirmed it for routine releases on Dec 25 2026. This is the one place the rule is written; every other doc points here.

Everything else is pre-approved (Jim, Dec 17 2026, LIFE-1334: workflow `permissions` edits no longer stop, and there is no approval handoff to an isolated box), including workflow edits and test or registry edits that follow from an approved change, as long as no check is loosened.

Also never, without Jim:
- send or delete mail or calendar events;
- run a metered Notion query (needs a yes per query). Reads go in this order: an exact fetch, a saved view, the repository's own Notion API path (`lifeos` readers), and only then MCP rows or SQL queries, which count as metered ([rules](notion-query-conservation-policy.md));
- open a sign-in or account-picker page;
- delete or rotate a credential (never covered by a blanket yes).

## 6. Privacy (public repository)

Never put any of these in code, tests, commits, PRs, issues, logs or errors:
- personal email addresses, full personal names, phone numbers, or street or postal addresses;
- employer or salary details;
- resume or mailbox content;
- secrets;
- Notion page or database IDs.

Use example.com and invented names. Output is counts and fixed codes. The full rule is [docs/PRIVACY.md](PRIVACY.md); the privacy test enforces it. Private embedded UI never goes to public URLs, public JSON, logs or artifacts.

## 7. Writing tickets

The field list is [`docs/jira/issue-schema.v1.json`](jira/issue-schema.v1.json). A ticket can be pasted into Claude Code and built with no questions: statement, before-state and exact targets, one `Given … when … then …` Done-when line per behavior, **Jim must do first** (§4), not in scope, who verifies. Every ticket sits under an epic (Bugs under LIFE-615); a scope change is an edit to the description. Full section, hierarchy, epic lifecycle and experiments: [`policy/writing-tickets.md`](policy/writing-tickets.md).

## 8. Locked architecture

One platform, one live implementation per behavior; no second scheduler, orchestrator or datastore without Jim; GitHub Actions are the only scheduled executor. Full section: [`policy/architecture.md`](policy/architecture.md). A request that breaks these rules stops with `ARCHITECTURAL DRIFT DETECTED — NO MUTATION`.

## 9. Proof and tests

Prove with fixtures, clock tests or replay during build; live-run proof is prohibited except when an approved ticket explicitly requires acceptance of a drift check on the existing V7 tick. That check may read canon and generated copies and emit a deduplicated Agent Inbox flag, but must not write canon or change the schedule. A reversible edit to one derived copy may set up the approved proof; restore it after the tick and verify the flag clears. Fail closed. A natural run still never gates a build ticket's Done. Full section: [`policy/proof-and-tests.md`](policy/proof-and-tests.md).

## 10. Exceptions in force

- **V7 modernization consolidation exception (Jim, Nov 18 and 21, 2026):** applied (Epics LIFE-846, 847, 848). Further reparenting or Epic cancellation needs Jim's yes on the exact list.
- **Freezes and STOP gates lifted (Jim, Nov 21, 2026, 12:17 AM CT).**

## 11. Read only when needed

- `docs/DECISIONS.md`: only when a ticket cites a D-number. Use `python -m lifeos.sources.devtools.decisions show D<n>` and never read the whole file.
- `docs/agent-reference.md`: code map, commands, epic delivery rules.

## 12. Dry run gate (scoping, before Agent Go; Jim, Nov 25 2026, LIFE-986)

Agent Go is the approval to claim; only `needs-dry-run` tickets need a dry run and `dry-run-green` (Jim, Nov 30); see [`policy/dry-run-gate.md`](policy/dry-run-gate.md).
