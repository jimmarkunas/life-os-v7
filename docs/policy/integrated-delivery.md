# Integrated POC-to-production delivery (policy section 7)

Jim, Nov 27 2026 (LIFE-1102). It replaces the fragmented path for experimental work (research ticket, verdict ticket, then build tickets, each with its own approval). The default is:

**Scope once, approve once, execute integrated POCs, validate, promote the proven implementation, verify production, close.**

Amended in place: no new framework or service. Every protected-action stop in policy sections 4 and 5, the workflow gate, human UAT and wait-only UAT still apply. Research-only requests (no build wanted) stay valid and keep the `research` and `verdict` labels and the closeout rule in section 3.

## The package (one ticket, one PR by default)

An experimental outcome is one Task whose description carries these sections (`lifeos/jira/package.py` checks them; the ticket template has them):

1. **Outcome:** the complete outcome, not one experiment.
2. **Candidate POCs:** the candidates to try, each with what it would prove.
3. **Integration:** how a candidate is integrated and exercised end to end, in an isolated or synthetic environment.
4. **Deployment:** the promotion path to production, with the release SHA and environment parity check.
5. **Rollback:** how production returns to the prior state.
6. **Acceptance matrix:** frozen criteria (and a fresh holdout where relevant) for outcome, security, cost and rollback.
7. **Budget:** bounded time, calls and spend.
8. **Alternatives:** the approved alternatives to try if acceptance fails.
9. **Approval:** the protected acts the package may perform, each with its target and budget.

Separate tickets exist only for genuinely independent outcomes or safety boundaries, never one per experiment.

## Approve once

The executor dry run (`policy/dry-run-gate.md`) and the owner decisions are batched for the whole package. The Approval section names each protected act, its target and its budget; nothing is implied. No implicit grants, credential changes, real data, paid inference, deletes, schedules or wider deployment. Agent Go on a package approves the envelope, not an unconditional production GO. Existing UI and privacy rules remain.

## Execute, validate, promote

- One exclusive writer. Integrated experiments run in an isolated or synthetic environment against the frozen criteria.
- Choose the simplest candidate the evidence supports; discard failed paths. Reuse the tested implementation and configuration for the release, and verify the release SHA and environment parity.
- **Promotion needs all of:** the named protected approval, same-head green CI, and integrated proof of outcome, security, cost and rollback. `lifeos/jira/package.py promotion()` returns GO only then.
- **Failed acceptance:** try the next approved alternative inside the session while time and budget remain (RETRY).
- **NO-GO:** acceptance failed with the alternatives or the budget exhausted, or the deployment is unsafe. Keep the evidence, keep the prior production, close the package as research, open no speculative tickets.
- **BLOCKED:** a missing approval, CI or proof. Nothing is promoted and nothing is marked Done.
- Research closure is never reported as a delivered product. First live proof, human UAT and wait-only UAT remain as in section 3; accepted proof is reused, not re-approved.

## Release gate

`lifeos/jira/release.py` lets an Epic in Scoping release a child labelled `package` only when its package is complete; any other build child still waits, and `research` and `verdict` children release as before. A package missing a section is refused with `package_incomplete`.

## Adoption

New experimental work is written as a package. Existing tickets are not migrated. Legacy research and verdict tickets already open run as they were.

## Scope preservation: four gates (LIFE-1140, Jim, Nov 30 2026)

No approved requirement is silently reduced, substituted or counted delivered on research, design, documentation, synthetic proof, merged code or connectivity alone. Code: `lifeos/jira/scope_gate.py` (pure checks, no store, no new workflow). It applies to a ticket that carries a `Requirements covered` section; older tickets are not migrated.

| Gate | Where | What is refused (fixed reason) |
| --- | --- | --- |
| 1 Scoping | `release.gate`, so promote, readiness and start-of-work see it | `requirements_unmapped` (no requirement id named), `delivery_scope_unstated` (no `Delivers: complete` or `Delivers: slice` line) |
| 2 Release | the same gate | `narrowed_without_disposition`: a `slice` names what remains (`Remaining:` with a LIFE key) or cites an `Owner disposition:` |
| 3 Implementation and CI | `tests/jira/test_scope_gate.py` | the tests fail if a gate stops refusing a narrowed ticket |
| 4 Closure | `closeout` (per ticket) and `python -m lifeos.jira.scope_gate epic KEY --require ID...` (Epic or parent) | `no_live_proof`, `synthetic_proof_only`, a child `not_done`, a required id `requirement_unmapped` |

**Real-target evidence (LIFE-1164, a regression of LIFE-986 and LIFE-1102).** A responsive API is not feasibility and a keyword is not proof. A ticket from LIFE-1102 on is held to gates 1, 2 and 4 even without the `Requirements covered` section (research, verdict and `uat` tickets excepted). Release (`scope_reason`, `release.gate`) needs the dry run's measured reach of the real target: `Baseline: pages = 1360` with `Reached: pages = 1360` to 95 percent, or `Feasibility: not applicable - <reason>`. Closure (`closure_reason`) needs a measured number, not the word live; a ticket with a baseline fails operational acceptance when `Measured:` is below it (`operational_outcome_failed:pages_2_of_1360`) or missing (`outcome_unmeasured:`). A Human UAT ticket whose newest measured proof shows that failure is withheld from the acceptance list (`waiting_on_jim`).

An owner-approved drop or deferral is the only other disposition: it stays listed as outstanding with its cited words, and a cancellation keeps its evidence. A past delivery is labelled with what it covered (GI-1 to GI-3 delivered the narrow ticket graph, not the full requirement); no bulk status change.

**Done by the Jira screen, plain REST or automation (LIFE-1140, APP-CC3, Dec 5 2026, Jim: "Comment and reopen"):** Jira cannot refuse that move with our code (a workflow validator checks only built-in things; running `scope_gate` needs a Forge app, a new engine, which this ticket rules out). So it is **detected and undone, not prevented**: the hourly `jira-done-audit` stage (`lifeos/jira/done_audit.py`, step "Done audit" next to the stall check) finds every LIFE ticket whose status changed to Done in the last 3 hours, runs `closure_reason` on its newest comments (it passes when any of the last 10 is acceptable proof; research, verdict, `uat` and pre-policy tickets are exempt), and for one that fails posts one `[done-audit]` comment naming the gap and moves it back to the status it came from. One comment and one reopen per Done move (the marker holds the move's time); at most 5 reopened an hour, the rest wait. A ticket closed again with live proof, or with an `Owner disposition:` line, passes. Rollback: revert the pull request; the stage and its workflow step go with it.

**Epic with an open child (LIFE-1140, APP-CC1, Dec 5 2026, Jim: "Epic needs Done children"):** a Jira automation flow, not repo code, covers the Epic path by every route (screen, REST, connector). Jira admin, Global automation, flow "Epic cannot be Done with open children (LIFE-1140 gate 4)", scope LIFE OS Development only. When a work item moves to Done, is an Epic, and some child is not in the Done status category (Cancelled counts as done), the flow moves the Epic back to In Progress and comments why. A rule runs after the move, so the Epic shows Done for about 2 seconds first. Jira has no built-in pre-move check for this, which is why it is detect-and-undo like the ticket audit. Proved Dec 5 2026, 12:42 AM CT on a synthetic Epic (LIFE-1224) and child (LIFE-1225): open child sent the Epic back in 2 seconds; cancelled child let it stay Done. Rollback: disable or delete the flow in Jira admin.

## Closing research and verdict tickets (moved from policy section 3 with no change in meaning)

**Close a `research` ticket:** no PR, so no closeout script. Post one findings comment that answers every Done when line (UNCLEAR or UNVERIFIED with the reason counts), then move it to Done with transition 15. A `verdict` ticket closes the same way after its authorized writes are read back.
