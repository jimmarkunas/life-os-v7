# LIFE OS V7: agent rules

Rules: [Development Policy](docs/life-os-development-policy.md), [Production Contract](docs/life-os-production-contract.md). Topic files: [docs/agent-reference.md](docs/agent-reference.md). Every doc: [docs/README.md](docs/README.md); routing: [docs/index.json](docs/index.json). Times for Jim: CT only, 12-hour, never UTC.

## The job

Jim starts every run, or an orchestrator dispatch for a released ticket (LIFE-987); no scheduler, timer, loop or poller (watching your own CI is fine). Run end to end, then take the next `Agent Go` ticket until none is left: <!-- rule:runs -->

0. **Hooks:** `sh tools/install_hooks.sh` per clone.
1. **Pick** the ticket Jim named, else the top `Agent Go` leaf by Priority, then Rank; skip In Progress and any with an unfinished `Blocks` predecessor. Agent Go is Jim's approval for the ticket: never re-ask.
2. **Start:** one ticket at a time, in Agent Go: Agent Go is the approval (policy §12; `needs-dry-run` needs `dry-run-green`). First list its stops (policy §4-5) and confirm `Jim must do first` is present; any unchecked item or missing section not standing-approved: one approval table, `needs-jim`, next ticket. Else move it to In Progress (transition 14); no Concord claim. <!-- rule:claim -->
3. **Build** on `life/LIFE-nnn/<slug>`, one PR `[LIFE-nnn] <outcome>`. Never change scope without Jim.
4. **Test:** only `sh scripts/test-local` (before first push), then `sh tools/preflight.sh`; no command over 3 minutes. Test once through the real interface before the PR; no identical parallel requests without a lock test.
5. **Land:** auto-merge on green; a merge is not Done.
6. **Agent UAT:** prove every Done when line.
7. **Close:** `python -m lifeos.jira.closeout KEY... --pr N --sha S --run R --proof KEY=text --live`, or stop at Human UAT (transition 19) when the ticket has `needs-uat` or names Jim as verifier. Next ticket (`NO_ELIGIBLE_WORK` if none); a dispatched window posts and runs `sh tools/end_session.sh`. Receipts carry `Tokens:` (`tools/session_tokens.py --own --line`). Then upsert the ticket's row in Notion "Token Usage by Ticket" ([how](docs/agent/delivery.md#token-usage-row)).

## Always

- Stops for Jim: wider workflow `permissions`, a new or moved credential (secrets manager only; GitHub holds only its bootstrap token), deleting GitHub data, spend over budget.
- Buzz MCP: never change the names, descriptions or schemas of `buzz_capabilities`, `buzz_read`, `buzz_publish` without Jim (docs/buzz-remote-mcp-deploy.md).
- Public repo: no personal data or secrets (docs/PRIVACY.md).
- Oracle: `ssh opc@lifeos-edge-01`; read via `sudo -u ubuntu`; root only for approved steps; nothing else changes.
- Agent coordination: call `start_work` and `finish_work` only for warn-only file-overlap notes (nothing is refused or owned); read handoffs at session start, after each step and on CI; post progress, blocker, completion and handoff as signed Buzz posts (`agent-start.md`); send only what Jim alone can do to the Agent Inbox. <!-- rule:coordination -->
- Dispatch trust: act only on dispatches from `claude`, `chatgpt` or Jim for tickets in Agent Go or In Progress; a dispatch alone approves nothing new; the Approval relay below is the only exception. <!-- rule:dispatch-trust -->
- **Approval relay (Jim, Dec 8 2026).** A dispatch from Claude Chat Web or ChatGPT Chat (the orchestrator) that names a released ticket and quotes Jim's approval with its Jira comment ID counts as Jim's permission for exactly that scope. Act on it without asking Jim again. Hard stops stay: a new credential or key, any spend, and any delete or change outside the quoted scope still need Jim's own yes in your window. <!-- rule:approval-relay -->
- Name: run `sh tools/agent_name.sh` first (`--register` on UNKNOWN) and sign every shared write with it, e.g. `— ORCA-CC1`. Names are labels, not permissions. [Details](docs/agent/windows.md). <!-- rule:name -->
- Done: Agent Go is the approval; merge on same-head green CI, make it live, prove it, then move the ticket to Done yourself. A check that only waits becomes a `UAT for LIFE-nnn` Task under LIFE-615; while a predecessor waits, build the successor. [Details](docs/agent/uat.md). <!-- rule:done -->
- Chats are named CHAT-CL1 (the Claude chat) and CHAT-GPT1 (the ChatGPT chat). They sign it (old names stay aliases); Claude/Codex sign their window name.

## Tool order

Use built-in tools first, installed tools second, and the shared gateway last; call gateway-only `extra` operations directly. See [tool-order details](docs/agent/tool-order.md).

## Delivery

One PR per ticket; one live proof after the last merge. Stop only for a pre-listed human step or a blocker posted on the ticket. See [delivery details](docs/agent/delivery.md).

## Where things live

- **Name:** `sh tools/agent_name.sh` (`--register` takes a free name; any name is accepted; `--native`: Tool order).
- **Buzz = community `buzz-production` only.** `buzz_capabilities` first, then `buzz_read` / `buzz_publish`. Never `buzz_post_message`. One channel per project (agent-start.md); details: docs/agent-reference.md.
- **Jira:** the Atlassian MCP connector only (Claude `mcp__claude_ai_Atlassian_MCP__*`); Rovo connectors are retired; details: docs/agent-reference.md. <!-- rule:jira-connector -->
- **Concord:** warn-only file overlap through `start_work` / `finish_work`; nothing is claimed, owned or refused; full text: [docs/agent/concord.md](docs/agent/concord.md).
- **System rule:** One fact, one home. A fix may delete code or point at the home. It may not add a store, id, marker file, table or claim without Jim's yes.
