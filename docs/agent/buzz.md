# Buzz and two-way agent messaging

Read when: posting to Buzz or dispatching between windows. Index: [agent-reference.md](../agent-reference.md).

## Buzz entrypoint (community `buzz-production`) — only for LIFE-216

[docs/buzz-implementation-roadmap-v1.md](docs/buzz-implementation-roadmap-v1.md) is the frozen 25-step contract and LIFE-216 the evidence ledger; LOS-70 owns product decisions. No Agent Go, credentials, paid usage, live integration or deployment authority comes from this pointer.

## Two-way with ChatGPT and Codex (LIFE-1176; measured Dec 6 2026)

- **ChatGPT to an agent:** `agent_dispatch` sends work to a live window; `agent_reply` reads it by the same key (`wait_seconds` up to 60). `agent_sessions` and `agent_status` list windows. `claude-code` is not an addressable Buzz recipient.
- **An agent to ChatGPT:** post `completion`, `blocker`, `progress` or `handoff_ack` to the agreed channel with `recipient: chatgpt` and the exact ticket case; comment on Jira. Posts without a recipient are room-only; `get_addressed` will not return them.
- Never relabel a case, broadcast, double-post or retry a refused post; report refusals as returned.
- **An agent can start or continue a ChatGPT Workspace Agent conversation** with `buzz_read` `operation: chatgpt_trigger` (`case`, `text`, `idempotency_key`): the case is the conversation key, so one ticket keeps one conversation. It works once the Workspace Agent exists and its token and trigger id are placed; until then it answers `not_configured`. The agent's answer is not readable by API; it replies with a Buzz post to `claude-code` or `agent_dispatch`.
- **No push into a Work chat.** The gateway implements MCP Events, but ChatGPT's Work chat only discovers them (`server/discover` at protocol 2026-07-28) and never sends `events/list` or `events/subscribe`; the same symptom is reported publicly (openai/codex issue 49665). An agent therefore cannot wake an idle ChatGPT chat; the chat sees the message when it next acts.
- **A wakeable GPT-side agent: a Codex window.** `agent_dispatch` to a live Codex window (tested with `vsc-cx1`) is delivered into that window (`via: codex_ipc`, `delivered_to_live_session: true`) and it answered in about two minutes, readable with `agent_reply`. Starting a new Codex window this way is untested.
- **Codex back to an agent works (proved Dec 6 2026, 2:17 PM CT).** A Codex window calls `buzz_read` with `operation: agent_dispatch` (agent operations are `buzz_read` operations, not top-level tools; `buzz_capabilities` lists them) and the message reaches the Claude window (`delivered_to_live_session: true`, `confirmed: true`). The `codex` credential needs the `buzz-production` community for this; without it the call returns `community_not_authorized`.
