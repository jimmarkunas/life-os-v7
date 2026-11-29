# Starting an offline agent on Jim's Mac

When the orchestrator (the Buzz bridge) dispatches a released ticket to an agent that Concord reports offline, and `ORCHESTRATOR_CAN_START` is exactly `on`, the gateway makes ONE ssh call to Jim's Mac that starts that agent's headless session. Any other case, and any failed start, keeps the old behavior: one Agent Inbox item, "Start <agent>: go". No timer, no poller, no retry.

## The pieces

| Piece | Where | What it does |
|---|---|---|
| Gateway code | `lifeos/platform/orchestrator.py`, `lifeos/platform/agent_start.py` | Offline branch of `agent_dispatch`; one fixed `/usr/bin/ssh` argv, host key pinned, dispatch text on stdin. |
| Restricted key | gateway credentials `agent_start_key` (the private key) and `agent_start_hostkey` (the Mac's pinned host key), both systemd encrypted credentials; public half in the Mac's `~/.ssh/authorized_keys` | Can run only `start-agent`. |
| Forced command | repo `lifeos/edge/agent_start/mac/start-agent`, installed at `~/.lifeos/bin/start-agent` on the Mac (outside the checkout) | Takes `<oc|mc01|mc02|codex> <LIFE-nnn> <dispatch-key>`, refuses a second live session for the same agent, starts `claude -p` (or `codex exec`) in the V7 checkout with a narrow allowlist, returns at once. |
| Settings on the gateway host | `AGENT_START_HOST`, `AGENT_START_USER`, `AGENT_START_KNOWN_HOSTS` in `/etc/lifeos-buzz-mcp/config.env`; `ORCHESTRATOR_CAN_START=on` | Unset means not placed: inbox item only. |

## The authorized_keys line

One line, nothing broader:

`command="/Users/<login>/.lifeos/bin/start-agent",restrict,no-pty,no-port-forwarding,no-agent-forwarding,no-X11-forwarding,from="<Oracle tailnet IP>" ssh-ed25519 <public key> orchestrator-start@lifeos-edge-01`

Add it by appending that line to `~/.ssh/authorized_keys`. Remove it by deleting that one line; that alone stops every remote start.

## The sign-in token (Claude sessions)

A session started over ssh cannot read the login keychain, so Claude sessions sign in with a long-lived, inference-only token made by `claude setup-token` (Jim, "999B, make it ridiculously secure"). Jim stores it once with `sh ~/.lifeos/bin/store-agent-token` (helper: `lifeos/edge/agent_start/mac/store-agent-token`): the browser sign-in runs, the token is typed in with echo off, and it is written to `~/.lifeos/agent-start/secret/oauth-token`.

How it is held: folder mode 700 and file mode 600, both owned by Jim; the script refuses to start (`no_token`, `token_permissions`) if either is wrong or the file is a link; the file is locked against edits (`chflags uchg`); the token reaches the session only through its environment (never an argument, a log, the repository, Jira or an agent's chat), and only the forced-command key can trigger it. Revoke: delete the file and revoke the token in the Claude account settings. Codex uses its own sign-in.

## Jira in a started session

A session that signs in with the token has no account connectors, and Atlassian's own MCP server offers no Jira tools with an API token (checked Nov 29 2026: four graph tools only). So `start-agent` passes `--mcp-config ~/.lifeos/agent-start/secret/atlassian-mcp.json`, which runs a small local server (`lifeos/edge/agent_start/mac/atlassian_lite_mcp.py`, installed at `~/.lifeos/bin/atlassian_lite_mcp.py`) named `atlassian`, so its tools are `mcp__atlassian__*` as AGENTS.md expects (Jim, "999 J1, OC use the one on Oracle").

It offers six operations only: read a ticket, search, list comments, add or edit a comment, list transitions, move a ticket. Every call is limited to project LIFE (a key must be LIFE-n; a search is wrapped in `project = LIFE AND (...)`); no create, no delete, no field edits, no other project, no other Jira API. The credential is the existing OpenClaw Jira credential, copied from Oracle straight into `~/.lifeos/agent-start/secret/jira.json` (mode 600, folder 700, owner Jim) without being shown anywhere; the server refuses to run if that file is not private. `start-agent` refuses (`no_jira`, exit 5) if the MCP config is missing or loose. To rotate or revoke: replace or delete `jira.json`, and revoke the Atlassian token if needed.

## Codex sessions

Codex signs in with its own file (`~/.codex/auth.json`). A started Codex session does not use Jim's own Codex configuration (which loads computer use, analytics and other tools); `start-agent` points it at `CODEX_HOME=~/.lifeos/agent-start/codex-home`, whose `config.toml` (template: `lifeos/edge/agent_start/mac/codex-home-config.toml`) holds only two servers, Concord and the narrow Jira server above, with their tools pre-approved because nobody can answer a prompt, and `auth.json` is a link to Jim's. The script refuses (`no_codex_home`, exit 5) if that folder is not set up. Real starts proved Nov 29 2026 for OC (LIFE-1122), MC01 (LIFE-1123), MC02 (LIFE-1120) and Codex (LIFE-1124). Codex's Jira and Concord lines go through its own tools, so its start comment and Orca update may be merged or worded differently from Claude's.

## Kill switches, in order of reach

1. `ORCHESTRATOR_CAN_START` not `on` on the gateway: no ssh is attempted; the inbox item is made.
2. `touch ~/.lifeos/agent-start/DISABLED` on the Mac: the script refuses every start (`refused start_disabled`); delete the file to allow starts again.
3. Delete the key line on the Mac: the Mac refuses the key.
4. Roll back: revert the pull request, delete the key line.

## What a start looks like

The script refuses with a fixed word: `unknown_agent`, `bad_ticket`, `bad_key`, `bad_request`, `session_live` (exit 3), `start_disabled` (exit 4), `no_token`, `token_permissions`, `no_jira` or `no_codex_home` (exit 5), `session_exited` (exit 6: the session ended within 3 seconds). Only `session_live` is a refusal the gateway reports as such; every other non-start gets the inbox item. A started session's first actions, set by its prompt, are a Jira comment `Started by <name>: ...` on the ticket and a progress update in Concord (the Orca room). The start is also appended to `~/.lifeos/agent-start/start.log` and the session writes `~/.lifeos/agent-start/<agent>-<ticket>.log`.

The session's permissions are the narrow allowlist in the script: files in the repo, `git`, `gh`, `sh tools/*`, `python3`, Jira and Concord tools; `sudo`, `ssh`, `scp`, `curl`, `rm -rf`, `chmod` and `chown` are denied, and anything not listed is denied (no human answers a prompt).

The Mac must be awake and online. Nothing here wakes it.
