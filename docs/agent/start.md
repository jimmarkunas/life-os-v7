# Start and stop an agent window

Read when starting or stopping a session. See [AGENTS.md](../../AGENTS.md) for ticket selection, [windows.md](windows.md) for signatures, and [buzz.md](buzz.md) or [concord.md](concord.md) for handoffs.

## Visible sessions

<!-- rule:agent-visible-sessions -->
- Agent sessions run in a visible Mac window. The supported unattended surface is Orca; VS Code starts are attended and wait for Jim to press Enter. A Claude app session is attended. Cloud sessions are unsupported because they cannot be cancelled.
- Orca is the default surface. Choose VS Code or Claude app only when Jim must accept the start in that app. A request that needs a human press reports `waiting_for_jim` with the app and action; leave the confirmation to Jim.
- One live session handles one ticket. A window already working on another ticket is left alone. Reuse an idle window when the dispatch route supports it; never open a hidden session beside a busy one.

## Model, token and repository boundaries

- Use the approved start models: Sonnet 5.5 for Claude Code and Luna 6.1 at medium effort for Codex. Choose the least costly model that can do the task; never change the surface Jim selected.
- Claude Code starts with auto-compaction at 40%. At 150 million session tokens, post a handoff and end the session.
- In a started Codex window, use `lifeos-git` for stage, commit and push. It is pinned to a registered worktree (`LIFEOS_WORKTREE`, else the folder it runs in) and its branch and refuses `--no-verify`; PR and merge actions still need the ticket's scope.

## Session controls

<!-- rule:agent-session-controls -->
- Use `agent_dispatch` to start work and `agent_cancel` to stop a session; report the Mac's returned state.
- See [sessions.md](sessions.md) for live state and dispatch replies; never infer success from a missing or unreadable transcript.
- Check coordination handoffs before starting and after each step. End with one signed Buzz completion or blocker, then follow the session's end instruction.
- Report start refusals as returned; never retry under another key or send the same work to a busy window.

## Emergency stop

<!-- rule:agent-start-stop-controls -->
- The Mac's `DISABLED` switch prevents new sessions. Listing, status and cancellation remain available so a running session can be stopped.
- See the [platform runbook](platform-runbook.md) for the switch and rollback; chat cannot edit Mac credentials or deploy.
- The Mac must be awake and Jim signed in for a remote start. There is no wake-up or retry loop.

## References

- [platform-runbook.md](platform-runbook.md): revocation and rollback.
- [windows.md](windows.md): names and signatures.
