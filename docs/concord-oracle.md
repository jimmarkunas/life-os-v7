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

* **Mac windows (Claude app, Orca, VS Code Claude Code and Codex):** the `concord-oracle` entry in `.mcp.json` runs `ssh opc@lifeos-edge-01 sudo -u concord env ... concord-mcp`. It is the only Concord server. The Mac-local `concord` server, its per-harness config files and its hooks were removed (LIFE-1246, Dec 7 2026): a Mac-local store is invisible to every other agent, so file-overlap warnings come only from here.
* **Oracle Claude Code, Hermes, OpenClaw:** run the same `concord-mcp` binary as `concord` with the same environment (`HOME=/home/concord`, `CONCORD_REPO_ROOT=/home/concord/life-os-v7`, `CONCORD_TELEMETRY_DISABLED=1`).

## Rules the proof showed

1. **Agent id is optional.** Pass `agent_id` when your client told you one; nothing in LIFE OS refuses a call for a missing or window-name id (LIFE-1294, Jim, Dec 9 2026). When `CONCORD_AGENT_ID` is set it wins over the argument.
2. **Declare file paths repo-relative** (`docs/x.md`). Concord only normalizes the text; a Mac absolute path never matches an Oracle one.
3. **Offline is reported, not hidden.** A live prompt to an agent that is not reachable returns `status: failed, error_code: target_unreachable`; to a registered agent with no live session it returns `sent` with `delivery: queued_pull`, `delivered_at: null` and an expiry. A handoff offer stays `deliveryStatus: pending` until the receiver accepts.
4. **Drops are visible.** ssh uses `ServerAliveInterval 15` and `ServerAliveCountMax 2`; when the link dies the server exits and the client shows the tools as failed. Nothing falls back to local-only by itself.
6. **"Promptable" is per store, and the Mac has no store.** Concord calls an agent promptable only while that agent's own session has a live endpoint in the same store on the same host, and concord-mcp 0.20.0 has no server mode, so a Mac session can never be promptable here: a prompt to it is stored as `sent` with `delivery: queued_pull`. Waking an idle window is done by Chat instead, through Orca's send or the window's own message socket (`docs/platform/agent-start.md`, "Talking to a running agent"). A window names itself with `agent_id` from `sh tools/agent_name.sh --concord-id`; it needs no local registration.
5. Jira is the only record of who is doing what. Concord only warns about file overlap and keeps handoff evidence; nothing is claimed, owned, taken over, swept or recovered (LIFE-1294).

## Rollback

Remove the `concord-oracle` entry from `.mcp.json` (and any per-agent copy). To go back to the Mac-local server, restore the removed entry and the `concord inbox` hooks from the LIFE-1246 backups named on that ticket. On Oracle: `sudo userdel -r concord`, `sudo apt-get remove -y nodejs`, remove `/etc/apt/sources.list.d/nodesource-life872.list` and `/usr/share/keyrings/nodesource.gpg`. Nothing else on the host was touched.

## No id enforcement (LIFE-1294, Jim, Dec 9 2026)

The Mac wrapper `tools/lifeos_concord_stdio.py` fills a writer call's missing `agent_id` with the window's own registry name (`window-<pid>` when it has none) and never refuses; an `agent_id` the caller passes is kept. The Oracle guard `lifeos/edge/concord/oracle/concord_guard.py` does not force or refuse one. A window that is not registered still works. The `.mcp.json` entry runs the same ssh command as before.
