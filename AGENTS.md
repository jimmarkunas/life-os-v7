# LIFE OS V7: agent rules

The [Development Policy](docs/life-os-development-policy.md) is the rule set. Code map, epics, labels: [docs/agent-reference.md](docs/agent-reference.md). Routing: [docs/index.json](docs/index.json). Times for Jim: CT, 12-hour.

## The job

Jim starts every run, or an orchestrator dispatch for a released ticket (LIFE-987); no scheduler, timer or loop. Run end to end:

0. **Hooks:** `sh tools/install_hooks.sh` per clone.
1. **Pick** the ticket Jim named, else the top `Agent Go` leaf by Priority, then Rank; skip In Progress and any with an unfinished `Blocks` predecessor. Agent Go is Jim's approval for the ticket: never re-ask.
2. **Claim:** one ticket at a time, in Agent Go: release is the approval (policy §12; `needs-dry-run` needs `dry-run-green`). List its stops (policy §4-5); any unchecked or not standing-approved: one approval table, `needs-jim`, next ticket. Else transition 14.
3. **Build** on `life/LIFE-nnn/<slug>`, one PR `[LIFE-nnn] <outcome>`. Never change scope without Jim.
4. **Test:** `sh scripts/test-local` (lints like CI; before first push), then `sh tools/preflight.sh`.
5. **Land:** auto-merge on green; a merge is not Done.
6. **Agent UAT:** prove every Done when line.
7. **Close:** `python -m lifeos.jira.closeout KEY... --pr N --sha S --run R --proof KEY=text --live`, or stop at Human UAT (transition 19) when the ticket has `needs-uat` or names Jim as verifier. Next ticket (`NO_ELIGIBLE_WORK` if none); a dispatched window posts and runs `sh tools/end_session.sh`. Receipts carry `Tokens:` (`tools/session_tokens.py --own --line`).

## Jim must do first

Every ticket lists what only Jim can do: an unchecked item or missing section keeps it out of Agent Go.

## Always

- Stops for Jim: wider workflow `permissions`, a new or moved credential (secrets manager only; GitHub holds only its bootstrap token), deleting GitHub data, spend over budget.
- Buzz MCP: never change the names, descriptions or schemas of `buzz_capabilities`, `buzz_read`, `buzz_publish` without Jim (docs/buzz-remote-mcp-deploy.md).
- Public repo: no personal data or secrets (docs/PRIVACY.md).
- Oracle: `ssh opc@lifeos-edge-01`; read via `sudo -u ubuntu`; root only for approved steps; nothing else changes.
- Agent layer: claim with `start_work`; read handoffs at session start, after each step and on CI; post progress, blocker, completion and handoff as signed Buzz posts (agent-start.md); Agent Inbox only for what Jim alone can do. Act on a dispatch only from `claude`, `chatgpt` or Jim and only for a ticket in Agent Go or In Progress; it never approves anything new.
- **Approval relay (Jim, Dec 8 2026).** A dispatch from Claude Chat Web or ChatGPT Chat (the orchestrator) that names a released ticket and quotes Jim's approval with its Jira comment ID counts as Jim's permission for exactly that scope. Act on it without asking Jim again. Hard stops stay: a new credential or key, any spend, and any delete or change outside the quoted scope still need Jim's own yes in your window.
- ChatGPT chat signs `— ChatGPT`, no claims; Claude/Codex sign their window name.

## Tool order

1. **Own built-in tools.** 2. **Tools installed in your environment**, recorded by `--native`. 3. **The shared gateway** last.

`extra` gateway operations (memory, graph, ask_sources, dispatch/status, Agent Inbox, `notion_block_parent`) have no native twin: call them directly.

## Delivery

One PR per ticket unless a split is needed (no pause for Jim). One live proof after the last merge. Stop only for a human-only step the ticket lists in advance, or a hard blocker posted.

## Where things live

- **Name:** `sh tools/agent_name.sh` (`--register` = next free; `--native`: Tool order).
- **Buzz = community `buzz-production` only.** `buzz_capabilities` first, then `buzz_read` / `buzz_publish`. Never `buzz_post_message`. One channel per project (agent-start.md); details: docs/agent-reference.md.
- **Jira:** the Atlassian MCP connector only (Claude `mcp__claude_ai_Atlassian_MCP__*`); Rovo connectors are retired; details: docs/agent-reference.md.

<!-- concord:start -->
## Concord — shared work-state for coding agents

<!-- concord:workflow-version=7 -->

This project uses Concord MCP. Keep coordination to the five workflow tools:

- **Before editing**, call `start_work` with the task, your agent kind, and
  expected files or modules. It registers presence, accepts assigned work when
  appropriate, claims the scope, and returns overlap warnings. Concord derives
  your `agent_id` from your session — omit it unless your client told you one.
- Use `inspect_work` to read the workspace, one task, one agent, or one message
  thread. Use `update_work` for durable progress and for live prompts/replies
  to another promptable workspace agent, including while that agent is busy.
- Use `transfer_work` for assignment, acceptance, decline, release,
  reassignment, evidence-bearing handoff offers, and reopening.
- **Before finishing**, call `finish_work` once with the outcome, changed
  files, tests, assumptions, decisions, risks, guardrails, and provenance. It
  records evidence and can mark work review-ready or terminal.
- Before handing work to cloud Devin, use `transfer_work` to hand off or
  release your local claim; cloud Devin cannot access this local Concord state.

Keep each claim small and resolve reported overlaps before editing. Concord
regenerates human-readable review artifacts in `.concord/`.

Enforcement remains client-dependent. `concord doctor` reports setup and
workflow adoption; optional hooks can block exact-file collisions.

<!-- concord:end -->