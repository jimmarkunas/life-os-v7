# Delivery rules for every epic

Read when: planning or closing an epic. Index: [agent-reference.md](../agent-reference.md).

## Delivery rules for every epic (Jim, November 11, 2026; source: LOS-119)

1. **Fewer, bigger tickets.** Target at most 6 build tickets per epic. One ticket = one outcome with one done-when that is measured, not a checklist of sub-steps. No ticket whose only purpose is a comment, a table or a watch.
2. **One approval pass at the start.** Before release, every decision and protected step Jim will be asked for is in the ticket's **Jim must do first** section, and Jim clears it once. Standing guardrails: agents merge their own green PRs, close their own tickets, revert on failure. Credential deletion and rotation stay outside any blanket yes.
3. **Measurement never waits on the hourly schedule.** Any before/after measurement is a manual workflow dispatch with a stated run count and deadline (default: 3 back-to-back runs). A scheduled run is only used when the thing being measured is the schedule itself.
4. **Watches live outside the epic.** A time-gated check is its own scheduled item with a date. It never keeps an epic open.
5. **An epic closes only when its done-when is measured.** If follow-up work remains, it is named up front as a second epic, not discovered after closing.
6. **Dependency pre-flight per ticket.** Before release, one line: what outside our control can fail this ticket (mirrors, third-party sites, sign-ins, rate limits), and the fallback (cache, retry, skip).
7. **Estimate in gates, not effort.** Every epic plan states the critical path: build time, gated waits (runs, approvals, time-gated checks), and external risks, with a wall-clock total.
8. **One end-to-end prompt, one final receipt.** Work is handed to Claude Code as one prompt with a goal and ordered steps. Receipts are per epic and end with context, next steps and exact how-to-verify steps. Ticket numbers always come with plain words on what the ticket is for.
9. **Claude does not relay.** Claude reads tickets, repo and tools itself, never asks Jim to hunt for names, ids, settings or dates or to close VS Code or Codex, and never opens sign-in pages on its own.
