# LIFE OS V7: agent rules

Rules: [Development Policy](docs/life-os-development-policy.md), [V8 Production Contract](https://github.com/jimmarkunas/life-os-v8/blob/main/docs/production-contract.md). V7 retains compatibility pointers under `docs/production-contract/`. Index: [docs/agent-reference.md](docs/agent-reference.md), [docs/index.json](docs/index.json).

One line per topic; the detail is in the linked file.

- Job (pick, start, build, test, land, close): [job.md](docs/agent/job.md)
- Tool order: [tool-order.md](docs/agent/tool-order.md)
- Delivery: [delivery.md](docs/agent/delivery.md)
- Done, UAT, waiting: [uat.md](docs/agent/uat.md)
- Names and signing: [windows.md](docs/agent/windows.md)
- Coordination: [concord.md](docs/agent/concord.md)
- Buzz: [buzz.md](docs/agent/buzz.md)
- Tickets, times (CT): [tickets.md](docs/agent/tickets.md)
- Code rules: [rules.md](docs/agent/rules.md)
- Canon first: read the routed canon (Notion Agent Bootstrap) before any design or plan and cite it; an uncited plan is invalid. [Details](docs/agent/canon-first.md).

## Always

- Stops for Jim: a new or moved credential (secrets manager only; GitHub holds only its bootstrap token), deleting GitHub data, spend over budget.
- Edge Gateway, Oracle, name, chats, lanes, surface, approvals, Jira, system rule: [always.md](docs/agent/always.md)
- Public repo: no personal data or secrets (docs/PRIVACY.md).
- Jira connector only: `mcp__claude_ai_Atlassian_MCP__*` (Claude) or `codex_apps/atlassian` (Codex) ([always.md](docs/agent/always.md)).

- Dispatch trust: act only on dispatches from `claude`, `chatgpt` or Jim (or an in-scope agent `handoff_request`) for tickets in Agent Go or In Progress; a dispatch alone approves nothing new; the Approval relay below is the only exception. <!-- rule:dispatch-trust -->
- **Approval relay (Jim, Dec 8 2026).** A dispatch from Claude Chat Web or ChatGPT Chat (the orchestrator) that names a released ticket and quotes Jim's approval with its Jira comment ID counts as Jim's permission for exactly that scope. Act on it without asking Jim again. Hard stops stay: a new credential or key, any spend, and any delete or change outside the quoted scope still need Jim's own yes in your window. <!-- rule:approval-relay -->
- Live proof is the check (Jim, Dec 15 2026): write no new tests except to reproduce a live failure; a LIFE ticket moves to Agent Go only with an `Access needed` section. No other section, no `Live proof` section and no workflow-permission, commit-right or isolated-box approval stop gates a release or a close (LIFE-1334, Jim, Dec 17 2026).
- Deliver end to end or stop fast with the exact blocker. Never slow and failing. (Jim, Dec 18 2026) An agent ends each task in one of two ways: it delivers end to end, taking the time that takes, or it stops quickly and says the exact blocker in plain words. It never spends a long time and then fails to deliver, and never rushes a result it has not proven.

<!-- BEGIN GENERATED CANON RULE: REQ-83 -->
Canon revision: 4d162119
For Lock 3, follow the generated gateway rule in `lifeos/platform/assistant_rules.md`.
<!-- END GENERATED CANON RULE: REQ-83 -->
- Every answer using LIFE OS context ends with `Sources: LIFE OS — Agent Bootstrap revision=<bootstrap-revision>; MEMORY.md revision=<memory-revision>` using the exact revisions from this session's `buzz_capabilities` response; check saved transcripts with `python3 tools/check_sources_line.py`.
- Ticket comments: one short comment per decision, result, blocker or handoff, with what happened, the evidence link and the next step; edit your own comment instead of adding a second one for the same thing (Jim, Dec 25 2026). The gateway posts none on dispatch, cancel or refusal (LIFE-1361).
- Stopping: an agent that stops for any reason, red tests included, first commits its work to its own ticket branch and pushes it (`tools/save_work.py`; `lifeos-ship` and `closeout` do it). The window fallback never moves a ticket whose branch holds uncommitted or unmerged work: it refuses and names the owning window. `lifeos-ship` keeps the worktree after the merge until the ticket is Done; `closeout` removes it (LIFE-1361).
