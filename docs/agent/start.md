# Start and stop an agent window

Read this when a ticket needs an agent session started or stopped. Ticket selection and release live in [AGENTS.md](../../AGENTS.md); window names and signatures live in [windows.md](windows.md); progress and handoffs live in [buzz.md](buzz.md) and [concord.md](concord.md).

## Visible sessions

<!-- rule:agent-visible-sessions -->
- Agent sessions run in a visible Mac window. The supported unattended surface is Orca; VS Code starts are attended and wait for Jim to press Enter. A Claude app session is attended. Cloud sessions are unsupported because they cannot be cancelled.
- Orca is the default surface. Choose VS Code or Claude app only when Jim must accept the start in that app. A request that needs a human press reports `waiting_for_jim` with the app and action; leave the confirmation to Jim.
- One live session handles one ticket. A window already working on another ticket is left alone. Reuse an idle window when the dispatch route supports it; never open a hidden session beside a busy one.

## Session controls

<!-- rule:agent-session-controls -->
- Use the LIFE OS `agent_dispatch` route to start work and `agent_cancel` to stop a dispatched session. The Mac checks its live windows before and after either action; report the returned state as-is.
- A window Jim opened himself is readable but is not stopped by chat. Jim closes it in its app.
- Use `agent_sessions` for the current window list, `agent_session_status` for one window's recent activity, and `agent_reply` for that window's answer to one dispatch. An unreadable or missing transcript is reported as such; do not infer a successful start from a tab opening.
- A dispatched session checks the coordination handoffs before starting and after each step. At the end, it posts one signed completion or blocker on Buzz, then follows the session's end instruction.
- A start refusal or failed launch is reported with the route's fixed reason. Do not retry under another key or route the same work into a busy window.

## Emergency stop

<!-- rule:agent-start-stop-controls -->
- The Mac's `DISABLED` switch prevents new sessions. Listing, status and cancellation remain available so a running session can be stopped.
- Use the deployment procedure in the platform runbook to change the switch or roll back Mac scripts. A chat window never edits Mac credentials or performs a deployment.
- The Mac must be awake and Jim signed in for a remote start. There is no wake-up or retry loop.

## References

- [windows.md](windows.md): names, signatures, and window boundaries.
- [buzz.md](buzz.md): progress, blockers, completions, and handoffs.
- [concord.md](concord.md): warn-only overlap and task evidence.
