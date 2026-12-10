# OpenClaw and Oracle edge

Read when: OpenClaw, Oracle, channel, assistant or meeting-capture work. Index: [agent-reference.md](../agent-reference.md).

## OpenClaw / Oracle edge

Before OpenClaw, Oracle, channel, local-model, assistant, meeting-capture or AI-ops work, read `docs/EDGE_GATEWAY_SCOPE.md` and the relevant `docs/MASTER_ROADMAP.md` row.
- OpenClaw is a bounded capability/control plane; V7 and domain owners keep business rules, persistence and scheduling. No second scheduler or duplicate datastore.
- Secret values never go in this repo, Notion, Jira or chat; use the central secrets service.
- Assistant sessions get no unrestricted host/file authority; destructive personal-file actions need an approved workflow. Domain code uses named capabilities through the approved adapter/MCP contract, not raw SSH.
- Interview capture stays botless: Granola acquires, normalized Meeting Evidence goes to Notion.

## Started agent runtime

<!-- rule:agent-edge-session-security -->
- SSH uses the runbook's restricted forced-command key: Oracle only, no shell or forwarding; the only options are `-o BatchMode=yes` and `-o ConnectTimeout=10`.
- Session credentials stay on the Mac in their private configuration directory. Startup checks ownership and permissions before use; credentials do not enter arguments, logs, repository files, Jira or agent conversations.
- Claude's session token and Jira service credentials are separate. A started session reaches Jira through the local narrow MCP service, limited to LIFE tickets and its declared read, search, comment and transition operations.
- A started Codex window uses a dedicated home with only required service configuration. Jim's interactive Codex settings are not copied into that window.
- The [platform runbook](platform-runbook.md) and installer define deployment and rollback. This file sets boundaries, not permission to copy credentials, change access or deploy.
