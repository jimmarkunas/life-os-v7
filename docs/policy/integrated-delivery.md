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
| 4 Closure | `closeout` (per ticket; for an Epic it also reads every child and the ids the Epic's own `Requirements covered` section names, nothing typed by hand) and `python -m lifeos.jira.scope_gate epic KEY --require ID...` (report only) | `no_live_proof`, `synthetic_proof_only`, `epic_open:` plus each gap: a child `not_done` or without a live receipt, a required id `requirement_unmapped` |

**Real-target evidence (LIFE-1164, a regression of LIFE-986 and LIFE-1102).** A responsive API is not feasibility and a keyword is not proof. A ticket from LIFE-1102 on is held to gates 1, 2 and 4 even without the `Requirements covered` section (research, verdict and `uat` tickets excepted). Release (`scope_reason`, `release.gate`) needs the dry run's measured reach of the real target: `Baseline: pages = 1360` with `Reached: pages = 1360` to 95 percent, or `Feasibility: not applicable - <reason>`. Closure (`closure_reason`) needs a measured number, not the word live; a ticket with a baseline fails operational acceptance when `Measured:` is below it (`operational_outcome_failed:pages_2_of_1360`) or missing (`outcome_unmeasured:`). A Human UAT ticket whose newest measured proof shows that failure is withheld from the acceptance list (`waiting_on_jim`).

An owner-approved drop or deferral is the only other disposition: it stays listed as outstanding with its cited words, and a cancellation keeps its evidence. A past delivery is labelled with what it covered (GI-1 to GI-3 delivered the narrow ticket graph, not the full requirement); no bulk status change.

**Epic closure (LIFE-1140, APP-CC1, Dec 5 2026, Jim: "Epic needs live proof"):** `closeout` on an Epic refuses with `epic_open: ...` until every child is Done on a live receipt and every requirement the Epic names is covered by a child (or owner-disposed). Research, verdict and `uat` Epics are exempt. Tests: `EpicCloseout` in `tests/jira/test_scope_gate.py` fail if the check is removed.

**Governed closure is mandatory (LIFE-1140, Option A, Jim, Dec 5 2026).** An agent closes a functional build ticket or an Epic only through `closeout` (or stops at Human UAT, transition 19, where the ticket requires it); it never moves one to Done by hand in the Jira screen, by the plain REST API or by a raw transition. When `closeout` cannot run (no credential, Jira unreachable, a refusal that cannot be met), the agent stops and reports the exact blocker; it does not fall back to a raw Done. Research, verdict and `uat` tickets keep the close rules in the next section. Every requirement-coverage, live-proof, UAT and scope-preservation check above stays binding.

**Limit, stated plainly:** Jira does not refuse a direct move to Done, and this code does not stop one; closing by hand is technically possible and is a rule breach, not a blocked action. No native Jira validator, permission change, post-transition automation, automatic reopening or app is used or approved for this (Jim chose Option A, not a Jira identity or permission restriction and not a Forge or Marketplace validator). The gate is the `closeout` command and the Epic report above, a rule agents follow, not a guarantee. A real positive Epic closure on live data is UNKNOWN until an eligible Epic closes through `closeout`; the allow path is fixture-proven only (`EpicCloseout`).

## Closing research and verdict tickets (moved from policy section 3 with no change in meaning)

**Close a `research` ticket:** no PR, so no closeout script. Post one findings comment that answers every Done when line (UNCLEAR or UNVERIFIED with the reason counts), then move it to Done with transition 15. A `verdict` ticket closes the same way after its authorized writes are read back.
