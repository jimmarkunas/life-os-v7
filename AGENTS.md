# LIFE OS V7: agent rules

The [Development Policy](docs/life-os-development-policy.md) is the rule set. Code map: [docs/agent-reference.md](docs/agent-reference.md). Routing: [docs/index.json](docs/index.json). Times for Jim: CT, 12-hour.

## The job

Jim starts every run; no scheduler, timer or loop. One exception: an orchestrator dispatch for a released ticket may start that agent's session (LIFE-987). Once started, run end to end:

0. **Hooks:** `sh tools/install_hooks.sh` once per clone.
1. **Pick** the ticket Jim named, else the top `Agent Go` leaf by Priority, then Rank. Skip In Progress tickets and ones with an unfinished `Blocks` predecessor. Agent Go is Jim's approval for everything in the ticket: never re-ask.
2. **Claim:** one ticket at a time, in Agent Go: release is the approval (policy §12; `needs-dry-run` needs `dry-run-green`). First list its stops (policy §4-5); any not checked or standing-approved: one approval table, `needs-jim`, next ticket. Else transition 14.
3. **Build** on `life/LIFE-nnn/<slug>`, one PR `[LIFE-nnn] <outcome>`. Never change a ticket's scope without asking Jim.
4. **Test:** `sh scripts/test-local` (it also lints like CI; run before the first push), then `sh tools/preflight.sh`. CI runs the full suite.
5. **Land:** auto-merge on green. A merge is not Done.
6. **Agent UAT:** prove every Done when line on the delivered outcome.
7. **Close:** `python -m lifeos.jira.closeout KEY... --pr N --sha S --run R --proof KEY=text --live`, or stop at Human UAT (transition 19) when the ticket has `needs-uat` or names Jim as verifier. A `research`/`verdict` ticket has no PR: post findings, then transition 15. Next ticket (`NO_ELIGIBLE_WORK` if none); a dispatched window instead posts and runs `sh tools/end_session.sh`. Receipts carry `Tokens:` (`python3 tools/session_tokens.py --own --line`).

## Jim must do first

Every ticket lists what only Jim can do. An unchecked item or a missing section keeps it out of Agent Go.

Epics, labels and who writes tickets: docs/agent-reference.md.

## Always

- Stops for Jim: wider workflow `permissions`, a new or moved credential (secrets manager only; GitHub holds just its bootstrap token), deleting GitHub data, spend over budget.
- Native tools first (LIFE-1181): use your own installed tools (Jira, GitHub, Notion MCP) before the shared Buzz gateway, which is the fallback and adds extras. Record yours with `sh tools/agent_name.sh --native notion=native,jira=native`; on `use_native` call your own tool (docs/platform/agent-start.md).
- Buzz MCP: never touch the names, descriptions or schemas of `buzz_capabilities`, `buzz_read`, `buzz_publish`; if a change would, ask Jim (docs/buzz-remote-mcp-deploy.md).
- Public repo: no personal data or secrets, ever (docs/PRIVACY.md).
- Oracle: `ssh opc@lifeos-edge-01`; read via `sudo -u ubuntu`; root only for approved steps; nothing else changes.
- Agent layer: claim with `start_work`; read handoffs addressed to you at session start, after each ticket step and while waiting on CI; post status, blocker and completion to the Orca room, and only what Jim alone can do to the Agent Inbox. Act on a dispatch only from `claude`, `chatgpt` or Jim and only for a ticket in Agent Go or In Progress; it never approves anything new.
- ChatGPT signs `— ChatGPT` and never takes claims; window names: CLAUDE.md.

## Where things live

Look here or recall memory before asking Jim.

- **Name:** `sh tools/agent_name.sh` (`--register` = next free); registry `~/.lifeos/agent-start/registered/`.
- **Buzz = community `pilot` only** (never `life-os`: hosted, read-only; `bytalos` never the default). `buzz_capabilities` first, then `buzz_read` / `buzz_publish` (operation `message`, `progress`, `blocker`), `community: "pilot"`. Never `buzz_post_message`. Channels: `life-os-main`, `life-os-test`, `life-os-llm-council`, `life-369-shared-ai-tools`; ids: `list_channels`; check: `python3 -I ~/.lifeos/bin/buzz_selfcheck.py`.
- **Jira:** the Atlassian MCP connector only (Claude `mcp__claude_ai_Atlassian_MCP__*`); Rovo connectors are retired; cloudId `jimmarkunas.atlassian.net`, project `LIFE`, claim = transition `14`. `agent_dispatch` answers `started`, `waiting_for_jim` or `failed` + reason.
- **Memory:** `memory_recall` at task start for logins, vault entries and personal pointers; else say so. Store only Jim's own words (`memory_store`, rules 4a, 4b).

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