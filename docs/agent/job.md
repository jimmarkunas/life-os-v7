# The job

Read when: you start, build, land or close a ticket. Index: [agent-reference.md](../agent-reference.md).

Jim starts every run, or an orchestrator dispatch for a released ticket (LIFE-987); no scheduler, timer, loop or poller (watching your own CI is fine). Run end to end, then take the next `Agent Go` ticket until none is left: <!-- rule:runs -->

0. **Hooks:** `sh tools/install_hooks.sh` per clone.
1. **Pick** the ticket Jim named, else the top `Agent Go` leaf by Priority, then Rank; skip In Progress and any with an unfinished `Blocks` predecessor. Agent Go is Jim's approval for the ticket: never re-ask.
2. **Start:** one ticket at a time, in Agent Go: Agent Go is the approval (policy §12; `needs-dry-run` needs `dry-run-green`). First list its stops (policy §4-5) and confirm `Jim must do first` is present; any unchecked item not standing-approved: one approval table, `needs-jim`, next ticket. Else move it to In Progress (transition 14); no Concord claim. <!-- rule:claim -->
3. **Build** on `life/LIFE-nnn/<slug>`, one PR `[LIFE-nnn] <outcome>`. Never change scope without Jim.
4. **Ship:** the one path in policy §3 (`sh scripts/test-local` once, then `lifeos-ship`); no command over 3 minutes. Test once through the real interface before the PR; no identical parallel requests without a lock test. A gap in the ticket is noted on Jira and never stops the run.
5. **Land:** auto-merge on green; a merge is not Done.
6. **Agent UAT:** prove every Done when line.
7. **Close:** `python -m lifeos.jira.closeout KEY... --pr N --sha S --run R --proof KEY=text --live`, or stop at Human UAT (transition 19) when the ticket has `needs-uat` or names Jim as verifier. Next ticket (`NO_ELIGIBLE_WORK` if none); a dispatched window posts and runs `sh tools/end_session.sh`. Then upsert the ticket's row in Notion "Token Usage by Ticket" ([how](delivery.md#token-usage-row)).
