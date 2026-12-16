# Ticket template (LIFE-986; policy §7 and §12)

Claude chat and the agents write every new ticket in this shape. One ticket is one PR and stays under 4,000 characters; link the Notion spec instead of copying it.

## Why

One or two sentences: the outcome and who asked (Jim's words and CT time if he gave them).

## Exact targets

Files, pages, fields, numbers. What changes, in the repo's own words.

## Paths

One line: the repo paths this ticket will touch, comma separated (policy section 3; `docs/policy/agent-coordination.md`). An agent about to start a ticket whose paths overlap one that is In Progress waits, or is sequenced by Claude.
## Human steps
List every person action in execution order, before, during, or after the build. Name the owner, timing, exact action and evidence; write `None` if there are none. Later sections may point here but must not introduce another human step.
## Jim must do first
- [ ] Each Jim-owned step from the list above that must happen before work; `None` if none.
Jim does these in one batch, then says `release LIFE-nnn`.

## Dry run
The read-only checklist of everything the build will touch. The executing agent runs it on the build machine and identity, then posts one `Dry run` comment (check, result, human step) and adds `dry-run-green`.

- Secret names exist in the runner's project; writes and deletes are allowed for that identity or listed as a human step.
- Required tools are loaded; stopped actions are pre-approved or listed as a human step.
- The target is reachable in scope on current data; each wait is a `UAT for LIFE-nnn` under LIFE-615.

## Access needed
Each grant, write right or tick permission the work needs, with Jim's approval comment id (`comment 19044`); or `none`. The release gate refuses a ticket without it.

## Decisions pre-made

"If X, do Y" for every fork; Jim approves them when he releases the ticket.

## Experimental package (POC only; policy §7, `docs/policy/integrated-delivery.md`)
One Task and PR, label `package`; fill **Outcome**, **Candidate POCs**, **Integration**, **Deployment**, **Rollback**, **Acceptance matrix** (outcome, security, cost, rollback), **Budget** (time, calls, spend), **Alternatives**, and **Approval** (`act: target ...; budget ...` per protected act). Agent Go approves the envelope, not production GO.

## Done when
One `Given ... when ... then ...` per behavior; a tick needs cited proof. Include the lifecycle risks that apply (mutable-source edit, stale or missing data, repeat, recovery, consumers; policy §2), or `N/A` with a reason.

Testing (every build ticket): run `CI=1 sh tools/test.sh --all` before push when possible; otherwise open the PR after first push and use CI. A deletion or test split receipt shows every touched test file still runs.

## Live proof
Filled at close, on the ticket or in the closing comment: `Release:` the running release id, `Time:` when it ran, `Event:` a live event or read-back id. Done is refused without it, and a fixture, dry run or test suite alone is not live proof.

## Story Points (Jim, Dec 13 2026)
The author sets the Story Points field (`customfield_10038`) when writing the ticket; Jim only overrides. Bands: 1 = under 2 hours; 2 = half a day; 3 = a day; 5 = two days or more. An agent that passes its time box stops and posts a blocker instead of continuing.

## Not in scope
## Rollback
## Executing agent

a window name (for example `ORCA-CC1`, see CLAUDE.md), or first to claim.

## Verifier

Who verifies, by reading or clicking, never by running commands.
Component and Fix Version are filled automatically (policy §7).
