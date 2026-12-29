# Always

Read when: any run. Index: [agent-reference.md](../agent-reference.md). The pinned stops, dispatch trust and approval relay stay in [AGENTS.md](../../AGENTS.md).

- Edge Gateway (the shared MCP service on Oracle; its technical names keep `buzz`): never change the names, descriptions or schemas of `buzz_capabilities`, `buzz_read`, `buzz_publish` without Jim (docs/buzz-remote-mcp-deploy.md).
- Oracle: `ssh opc@lifeos-edge-01`; read via `sudo -u ubuntu`; root only for approved steps; nothing else changes.
- Agent coordination: `start_work` / `finish_work` report overlap only; read handoffs before work and after each step and CI; sign Buzz updates; route human-only actions to the Agent Inbox. [Details](concord.md). <!-- rule:coordination -->
- Name: the first line of your session names you, such as "You are VSC-CC1"; `sh tools/agent_name.sh` prints it too. Sign every shared write with it. UNKNOWN: say so and never guess one. [Details](windows.md). <!-- rule:name -->
- Done: merge after green CI, deploy, prove, then close. [Details](uat.md). <!-- rule:done -->
- Chats: CHAT-CL1 is the Claude chat, CHAT-GPT1 the ChatGPT chat.
- Test lanes: one agent window per Chrome tab group, one chat at a time in the foreground tab.
- Surface: Orca takes ordinary tickets, unlimited agents; VS Code only marquee work (now LIFE-1310), one Claude and one Codex window (VSC-CC1, VSC-CX1).
- Approvals settle in scoping: before a ticket is written as ready or released, its author reads the grants, root steps, credentials and tool access it needs, lists each that needs Jim's yes under `Jim must do first` and asks him once; a ticket with a mid-build approval left is not released; a paperwork gap (missing section, label, heading) is fixed by the author, never raised as a question.

## Where things live

- **Buzz = community `buzz-production` only.** Call `buzz_capabilities` first; use `buzz_read` / `buzz_publish`, never `buzz_post_message`. One project channel; details: [Buzz](buzz.md).
- **Production Contract:** V8 `docs/production-contract.md` is authoritative; V7 files are compatibility pointers. If V8 cannot be read, report unavailable and make no change.
- **Jira:** the Atlassian MCP connector only (Claude `mcp__claude_ai_Atlassian_MCP__*`, Codex `codex_apps/atlassian`); Rovo connectors are retired; details: [agent-reference.md](../agent-reference.md). <!-- rule:jira-connector -->
- **System rule:** One fact, one home. A fix may delete code or point at the home. It may not add a store, id, marker file, table or claim without Jim's yes.
