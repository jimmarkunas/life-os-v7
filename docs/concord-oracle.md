# Concord on Oracle: one shared store for Mac and Oracle agents (LIFE-872)

Concord (`@concord-ai/concord-mcp` 0.20.0, MIT, telemetry off) has no server mode, so the shared store is one SQLite file on Oracle and every agent launches `concord-mcp` there: Mac clients over `ssh`, Oracle agents locally. Everything runs as the OS account `concord` (no sudo, no vault access, no secrets). No Cloud, no port, nothing public. Jim approved the host steps on LIFE-872 comment 13868 (Nov 23, 2026).

## What is on the host

| Item | Where |
| --- | --- |
| Account | `concord` (nologin shell, home mode 750) |
| Node.js 22 (apt, NodeSource `node_22.x`, key `6F71 F525 2828 41EE DAF8 51B4 2F59 B5F9 9B1B E0B4`) | `/etc/apt/sources.list.d/nodesource-life872.list`, `/usr/share/keyrings/nodesource.gpg` |
| Package, pinned | `/home/concord/.npm-global/bin/concord-mcp` (0.20.0; newer releases exist and are not adopted) |
| Repo root and store | `/home/concord/life-os-v7` (`.concord/concord.db`, SQLite WAL, `busy_timeout` 5000; `.concord/` is in `.git/info/exclude`) |

The checkout is pulled, never edited by hand: `sh tools/concord_oracle_pull.sh` (Oracle has no GitHub credential, so `origin/main` travels as a git bundle over the existing ssh).

## Clients

* **Mac windows (Claude app, Orca, VS Code Claude Code and Codex):** the `concord-oracle` entry in `.mcp.json` runs `ssh opc@lifeos-edge-01 sudo -u concord env ... concord-mcp`. It is the only Concord server. The Mac-local `concord` server, its per-harness config files and its hooks were removed (LIFE-1246, Dec 7 2026): a claim made on a Mac-local store is invisible to every other agent and cannot be recovered, so no window claims, registers or hands off anywhere but here.
* **Oracle Claude Code, Hermes, OpenClaw:** run the same `concord-mcp` binary as `concord` with the same environment (`HOME=/home/concord`, `CONCORD_REPO_ROOT=/home/concord/life-os-v7`, `CONCORD_TELEMETRY_DISABLED=1`).

## Rules the proof showed

1. **Name yourself.** A process started over ssh cannot see the agent's session, so `transfer_work` fails with "Concord cannot tell which session you are" unless the call carries `agent_id` (the id the session start hook prints) or the launch sets `CONCORD_AGENT_ID`. Pass `agent_id` on every call to `concord-oracle`. When `CONCORD_AGENT_ID` is set it wins over the argument.
2. **Declare claim paths repo-relative** (`docs/x.md`). Concord only normalizes the text; a Mac absolute path never matches an Oracle one.
3. **Offline is reported, not hidden.** A live prompt to an agent that is not reachable returns `status: failed, error_code: target_unreachable`; to a registered agent with no live session it returns `sent` with `delivery: queued_pull`, `delivered_at: null` and an expiry. A handoff offer stays `deliveryStatus: pending` until the receiver accepts.
4. **Drops are visible.** ssh uses `ServerAliveInterval 15` and `ServerAliveCountMax 2`; when the link dies the server exits and the client shows the tools as failed. Nothing falls back to local-only by itself, and a claim held by a dropped agent stays until it is finished or released.
5. **Claim with `owner: 'Jim'`.** Concord lets a supervisor free a dead session's claim only when the agent's owner equals the task's owner, both set; a claim made without an owner can never be freed except by its own holder. The orchestrator registers as Jim and sweeps the rest (`docs/platform/agent-start.md`).
6. **"Promptable" is per store, and the Mac has no store.** Concord calls an agent promptable only while that agent's own session has a live endpoint in the same store on the same host, and concord-mcp 0.20.0 has no server mode, so a Mac session can never be promptable here: a prompt to it is stored as `sent` with `delivery: queued_pull`. Waking an idle window is done by Chat instead, through Orca's send or the window's own message socket (`docs/platform/agent-start.md`, "Talking to a running agent"). A window names itself with `agent_id` from `sh tools/agent_name.sh --concord-id`; it needs no local registration.
7. **Recovering an archived claim (`agent_recover`, gateway op).** The documented owner-matched supervisor recovery, for one claim and one named receiver: ticket, `to_agent` (a window name or the session's derived `codex:<8 hex>` or `claude-code:<8 hex>` id) and the `expected_version` just read. It reassigns (the tool's `force: true`, the supervisor flag) only when Concord says right now that the version is exactly that, the task's human owner is Jim, its holder is `archived` (never live, idle or away), nothing is pending on it and the receiver is registered in this store; otherwise it answers one fixed state (`version_changed`, `not_archived`, `ownerless`, `pending_handoff`, `receiver_not_registered`, `already_held`, `already_assigned`, `no_claim`, `not_permitted`) and changes nothing. The receiver then accepts it itself. The shared store is this one: a Mac-local Concord claim is not touched from here.
8. Jira stays the authoritative claim for work items. Concord adds file-level overlap and handoff evidence.

## Rollback

Remove the `concord-oracle` entry from `.mcp.json` (and any per-agent copy). To go back to the Mac-local server, restore the removed entry and the `concord inbox` hooks from the LIFE-1246 backups named on that ticket. On Oracle: `sudo userdel -r concord`, `sudo apt-get remove -y nodejs`, remove `/etc/apt/sources.list.d/nodesource-life872.list` and `/usr/share/keyrings/nodesource.gpg`. Nothing else on the host was touched.

## Concord id enforced (LIFE-1287, Jim, Dec 8 2026 8:14 PM CT, Jira comment 17101)

A claim made under a window name (`vsc-cc1`) is invisible to every id-based rule (carry-over, sweep guard, takeover), so Concord now refuses it.

* **Mac wrapper** `tools/lifeos_concord_stdio.py` (installed to `~/.lifeos/bin/` by `tools/install_agent_start.sh`; `.mcp.json` and the started-Codex config run it): runs the same ssh command and sets `agent_id` of every `start_work`, `update_work`, `transfer_work` and `finish_work` to the window's own Concord id, derived from the Mac's process table (`agent_sessions.py concord-self <pid>`; a Codex thread falls back to its own `CODEX_THREAD_ID`). A window passes nothing; a different `agent_id` is refused before it is sent. An unregistered window has its writes refused with the reason (`sh tools/agent_name.sh --register`) and still reads.
* **Oracle guard** `lifeos/edge/concord/oracle/concord_guard.py`, installed as `/home/concord/.npm-global/bin/concord-mcp` with the real binary at `concord-mcp.real`: answers those four tools with an error naming the fix unless `agent_id` is `claude-code:<8 hex>`, `codex:<8 hex>`, `orchestrator-<name>` or `human:jim`. A server-side caller that sets `CONCORD_AGENT_ID` is held to the same list at start. Install: `sudo -u concord sh -c 'mv concord-mcp concord-mcp.real; cp concord_guard.py concord-mcp; chmod 755 concord-mcp'`. **Rollback:** `sudo -u concord mv -f /home/concord/.npm-global/bin/concord-mcp.real /home/concord/.npm-global/bin/concord-mcp`.
* A connection that was already open keeps its old command until it reconnects; every new connection goes through the guard.
