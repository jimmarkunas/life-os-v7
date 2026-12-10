# Session state and replies

Read when monitoring a live window or checking whether one dispatch reached its agent. The [start and stop rules](start.md) describe the session lifecycle.

## Live state

<!-- rule:agent-live-state -->
- `agent_sessions` lists the Mac's current sessions and their visibility. Each row identifies the window, surface, ticket, dispatch key, and whether its screen or transcript can be read.
- `agent_session_status` reads one window's recent activity from its own screen or transcript. It does not expose tool results or the prompt sent to the model.
- A session may be `working`, `idle`, `finished`, `stopped`, `gone`, or `unreadable`. Use the source's state; an empty or unavailable transcript is not proof that a session is idle.
- A live row identifies the window, surface, ticket, dispatch key and start time, then says whether its screen or transcript can be read.
- Recent activity includes text and tool names only; tool results and submitted prompts are not exposed. `last_line_at` is reported in CT.
- `finished` means the session ended normally; `stopped` means it ended on a blocker. `gone` means no live session remains. Missing evidence is `unreadable`, never a guessed success.

## Dispatch and reply evidence

<!-- rule:agent-dispatch-evidence -->
- `agent_dispatch` reports whether work was delivered to a live session, a new window was started, or the route refused the request. A new Orca tab only proves that the tab opened; the window's own start receipt proves that it began work.
- `agent_reply` reads the answer to one dispatch from that window's transcript or its signed Buzz report. Match it by the dispatch key and ticket; do not use a later unrelated turn as evidence.
- If a delivery is held until a window becomes idle, keep it pending until the route reports delivery or refusal. Do not poll or send a second dispatch under a new key.
- Reply states distinguish an answer (`replied`), work still running (`working`), no answer (`no_reply_yet`), and a refusal with its reason. Match an answer by dispatch key and ticket.

## Boundaries

<!-- rule:agent-session-boundaries -->
- A session started by Jim remains under Jim's control. Chat cannot stop it, accept its permission prompts, or treat its name as authorization.
- Window names, status, and task claims are labels and coordination evidence only. Jira remains the canonical ticket status; the session list is the canonical live-window view.
