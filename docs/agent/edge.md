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
- Remote starts use the restricted forced-command entry installed by the platform runbook. It accepts the agent-start operation only; it is not a general shell or port-forwarding key.
- Session credentials stay on the Mac in their private configuration directory. Startup checks ownership and permissions before use; credentials do not enter arguments, logs, repository files, Jira or agent conversations.
- Claude's session token and Jira service credentials are separate. A started session reaches Jira through the local narrow MCP service, limited to LIFE tickets and its declared read, search, comment and transition operations.
- A started Codex window uses a dedicated home with only required service configuration. Jim's interactive Codex settings are not copied into that window.
- The platform installer and rollback are the source for deployment steps. This topic describes boundaries; it does not authorize credential copies, access changes or deployments.
