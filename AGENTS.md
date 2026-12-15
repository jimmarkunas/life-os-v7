# LIFE OS V7: agent rules

Rules: [Development Policy](docs/life-os-development-policy.md), [Production Contract](docs/life-os-production-contract.md). Index: [docs/agent-reference.md](docs/agent-reference.md), [docs/index.json](docs/index.json).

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

- Stops for Jim: wider workflow `permissions`, a new or moved credential (secrets manager only; GitHub holds only its bootstrap token), deleting GitHub data, spend over budget.
- Buzz MCP, Oracle, name, chats, lanes, surface, approvals, Jira, system rule: [always.md](docs/agent/always.md)
- Public repo: no personal data or secrets (docs/PRIVACY.md).
- Jira connector only: `mcp__claude_ai_Atlassian_MCP__*` (Claude) or `codex_apps/atlassian` (Codex) ([always.md](docs/agent/always.md)).

- Dispatch trust: act only on dispatches from `claude`, `chatgpt` or Jim (or an in-scope agent `handoff_request`) for tickets in Agent Go or In Progress; a dispatch alone approves nothing new; the Approval relay below is the only exception. <!-- rule:dispatch-trust -->
- **Approval relay (Jim, Dec 8 2026).** A dispatch from Claude Chat Web or ChatGPT Chat (the orchestrator) that names a released ticket and quotes Jim's approval with its Jira comment ID counts as Jim's permission for exactly that scope. Act on it without asking Jim again. Hard stops stay: a new credential or key, any spend, and any delete or change outside the quoted scope still need Jim's own yes in your window. <!-- rule:approval-relay -->

<!-- BEGIN GENERATED CANON RULE: REQ-83 -->
Canon revision: 2026-12-15T08:29:53.826Z
Canon base SHA256: d98ce2ce3429f99037b0d40fc2668fe46cbcd9b43985e8ea5c61d0be099c5b10
a decision is written only on the canon page it changes; sheet rows, Jira text, AGENTS.md, gateway rules, role files and the Saturn machine copy are generated from canon with a source revision stamp; a drift check inside the existing V7 tick flags stale copies to the Agent Inbox.
<!-- END GENERATED CANON RULE: REQ-83 -->
