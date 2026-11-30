# See, start and cancel coding agents on Jim's Mac

Jim's rule (Nov 29 2026): no agent may run that he cannot see in a window and stop. Nov 30 2026: an Orca agent opens as a terminal tab, Jim moves it to Orca's chat view himself (tab menu), and it stays listed, named, messaged and stopped from Chat: Orca then resumes it with no marker on its command line, so the helper finds it by the marker in its Claude transcript. Every start uses Sonnet 5.5 (Claude, medium effort, regular speed) or Luna 6.1 `gpt-6-luna` at medium effort (Codex). A Claude chat or a ChatGPT chat can **see**, **start** and **cancel** the four agents (oc, mc01, mc02, codex) on Jim's Mac, and every started agent runs where Jim can see it: an Orca tab, a VS Code Claude tab or a Claude app session. Never headless, never a hidden window, never a Terminal window. If the agent is offline, a released-ticket dispatch makes ONE ssh call to the Mac; any refusal or failed start keeps the old behavior: one Agent Inbox item, "Start <agent>: go". No timer, no poller, no retry.

## See, start, cancel (what Jim says in a chat)

| Say | What happens |
|---|---|
| "Dispatch LIFE-nnn to mc02" (optionally "in Orca", "in VS Code", "in the Claude app") | `agent_dispatch` with the optional `surface` (`orca`, `vscode`, `claude-app`). Default surface: `orca` for every agent (Jim, Nov 29 2026): it is the one hands-free surface. VS Code and the Claude app only fill the prompt and wait for Jim's Enter: both apps' links take a prompt (and a folder or session) and nothing that sends it (checked in the installed Claude Code extension 2.1.332 and the Claude app 7.37095.0 on Nov 29 2026), so they stay opt-in, and agents there coordinate through Buzz. |
| "What agents are running?" | `agent_sessions`: one line per live session (agent, ticket, surface, dispatch key, id, started), asked of the Mac each time. |
| "What is mc02 doing?" | `agent_session_status`: that session's line and its last 20 lines of output. |
| "Stop mc02" | `agent_cancel`: stops it on its own surface, asks the Mac again, and says `cancelled <agent> <surface> <id> gone` only when it is truly gone; otherwise `cancel_failed` with what is still alive; `none_live` if nothing runs. |

Both chat identities (Claude chat and ChatGPT chat) get all four operations; nobody else does. A start and a cancel also post one line on the ticket (a start line, `waiting_for_jim` for an attended start, or the cancel line with the id and "gone").

## The surfaces

| Surface | How it starts | Hands-free? | How it is found and cancelled |
|---|---|---|---|
| `orca` | `orca terminal create`, run directly from the ssh session (Orca's CLI reaches the running app over its own socket; `launchctl asuser` needs root to enter another session, so it is only the fallback, and the first error is logged in `start.log`); the tab runs the agent CLI with the allowlist below | Yes | the process table: the agent's command line carries the whole prompt, so the marker `lifeos-agent=<agent>:<ticket>:<key>` is in it (tab titles are not trusted: Claude renames its tab and Orca 1.4.282 stopped reporting the pane title); cancel closes the tab when it can be found by the marker in its name, then ends the agent process itself, then a rescan |
| `vscode` | `open "vscode://anthropic.claude-code/open?prompt=..."` opens a Claude Code tab with the task filled in | **Attended: Jim presses Enter once** | `claude agents --json` plus the marker in the session's own transcript; the process is stopped, then a rescan |
| `claude-app` | `open "claude://code/new?prompt=...&folder=..."` | **Attended: Jim confirms the folder dialog once** | same as `vscode` |
| `cloud` (Claude and Codex) | none | none | **UNSUPPORTED** (Nov 29 2026 dry run): the Claude CLI and `codex cloud` have no cancel for a cloud session; the start refuses `surface_unsupported` |

Rules: an attended start stops at `waiting_for_jim <agent> <surface> <app>: <what to click>`; the orchestrator never clicks a confirmation or permission dialog for Jim. No desktop session, an app that is not running, or a surface that is unsupported means a refusal and the Agent Inbox item, never a hidden start; the script never launches an app. Codex starts only on `orca` (its VS Code link is unproven); any other surface for codex refuses `surface_unsupported`. At most one live session per agent, decided from the real system (Orca's tab list, Claude's session list); no file or database of ours records liveness. A session an attended start opened is seen only after Jim presses Enter, so two dispatches before that can open two tabs.

## The pieces

| Piece | Where | What it does |
|---|---|---|
| Gateway code | `lifeos/platform/orchestrator.py`, `lifeos/platform/agent_start.py` | Offline branch of `agent_dispatch` plus `agent_sessions`, `agent_session_status`, `agent_cancel`; one fixed `/usr/bin/ssh` argv, host key pinned, dispatch text on stdin. |
| Restricted key | gateway credentials `agent_start_key` (the private key) and `agent_start_hostkey` (the Mac's pinned host key), both systemd encrypted credentials; public half in the Mac's `~/.ssh/authorized_keys` | Can run only `start-agent`. |
| Forced command | repo `lifeos/edge/agent_start/mac/start-agent` and its helper `agent_sessions.py`, installed in `~/.lifeos/bin/` on the Mac (outside the checkout) | Takes `start <agent> <LIFE-nnn> <dispatch-key> [surface]`, `list`, `status <agent>` or `cancel <agent>`; gives a task to the agent's live session for the same ticket (or a window Jim started himself), and starts a fresh visible window beside a session the orchestrator started for another ticket (Jim, Nov 30 2026); opens the agent where Jim can see it with a narrow allowlist. |
| Settings on the gateway host | `AGENT_START_HOST`, `AGENT_START_USER`, `AGENT_START_KNOWN_HOSTS` in `/etc/lifeos-buzz-mcp/config.env` | Unset means not placed: inbox item only. |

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

## Claims after a cancel

A cancelled session cannot free its own Concord claim, so `agent_cancel` asks the Concord gateway (`agent_release`, as the orchestrator) to release the claim on that session's ticket once the Mac has confirmed the agent is gone. The answer carries `claim`: `released`, `no_claim` (nothing held), `not_permitted` or `unavailable`. Concord decides who may release: only the owner, or an agent registered for the task's human owner. The orchestrator therefore registers itself with owner Jim (on every dispatch child task and on one standing task `orchestrator/standing` before a release), because Concord replaces an agent's record on every `start_work`. Concord's own release works only for the claim's holder, so the orchestrator force-reassigns the task to itself (allowed because its owner equals the task's owner), accepts it, then releases it. So the start prompt tells every started agent to claim with `owner: Jim`; a claim without a human owner (for example LIFE-1127's throwaway proof, claimed before this rule) stays `not_permitted` and needs its own session or a Concord admin. A refusal is reported, never forced, and never fails the cancel. The gateway operation lives in `lifeos/edge/concord/gateway.py` and takes effect only when that program is reinstalled on Oracle (`lifeos/edge/concord/oracle/install-gateway.sh install`); until then the answer is `claim: unavailable`.

## Who is who: names, registration and what Chat may stop

Every window is named by where it runs: `<PLACE>-<PROG><N>` (Jim, Nov 30 2026). PLACE is `ORCA` (a tab in Orca), `APP` (the Claude Mac app) or `VSC` (VS Code); PROG is `CC` (Claude Code) or `CX` (Codex); N is 1 to 99. Examples: `ORCA-CC1`, `APP-CC2`, `VSC-CX1`. Lowercase in markers, commands and Concord ids (`orca-cc1`); uppercase in signatures, trailers and Jira (`— ORCA-CC1`, `Agent: ORCA-CC1`). A name is never picked by hand: LIFE OS gives the lowest N free at that place and program among the live windows, and `agent_sessions.py` (asked of the real system each time, no file of ours) is the one source of who is live. A window's name comes from the most exact source first: `LIFEOS_AGENT` in its environment, then the Mac helper (`agent_sessions.py whoami`: the marker it was started with, or the name it registered). `sh tools/agent_name.sh` prints it, or UNKNOWN. A window Jim started himself asks for its name once with `sh tools/agent_name.sh --register` (no number): the helper takes the next free name for its place (APP from the Claude app, VSC from VS Code, ORCA from Orca) and program, and stores the name, the process start time and the surface in `~/.lifeos/agent-start/registered/<pid>`, forgetting it when that process ends (a name tag, not liveness: the process table stays the truth). Chat lists a registered window by its name (`key` = `registered`, ticket `-`); `agent_cancel` refuses it with `not_cancellable` and "close it in its app" (exit 8, `refused registered_window`), so Chat only ever stops a session Chat started. `agent_dispatch` takes either a program (`claude` or `codex`): it starts a new window and LIFE OS names it, or an existing name (`orca-cc1`): the task goes to that window only, with the optional `window` id still allowed, and a name that is not live is refused (`none_live_window`), never started. The old names (oc, mc01, mc02, codex) are refused everywhere a name is checked; old tickets and comments are not rewritten.

## Talking to a running agent (Jim, Nov 30 2026)

`agent_dispatch` routes by what is really running, in this order: (1) Concord, when the agent is online there; if Concord cannot take the task over (`child_start_failed`, `handoff_unavailable`, `handoff_offer_failed`, `agent_ambiguous`) the answer carries `concord_failed` and the Mac decides; (2) a live session on the Mac, which is given the task (`delivered_to_live_session`, with `via` and `confirmed`); (3) a new start. The Mac helper's `deliver` has two ways in. **Orca tab:** Orca's own `terminal send --enter --wait-submit`; an unclear failure replays the same request id once (never typing twice), a recreated tab is found again once. **App window (Claude app, VS Code, a window Jim started himself):** the window's own message socket, found in Claude Code's registry `~/.claude/sessions/<pid>.json` (`messagingSocketPath`, `sessionId`) with the auth key file beside it (`<pid>.<hash>.key`, same user only, never printed); the socket must be ours and a real socket, the text goes as `{"type":"auth"}` then `{"type":"user"}` lines, and the window receives it as a message from another session, not typed keys. A window may hold or refuse such a message, and the socket answers nothing, so either way the task carries a one-time tag `(task xxxxxxxxxx)` and the answer says `confirmed` only when the tag was then seen in the Orca tab or the window's transcript, else `unconfirmed`. The socket format is Claude Code's own and not promised stable: a window with no socket or key is `session_live` with where it is. Orca is launched when it was quit (`open -a Orca`, up to 25 seconds); a start still fails `orca_not_running` only when it will not open.

## Sweeping claims of sessions that are gone

Concord keeps a claim after its session ends. Every start and every confirmed cancel therefore also asks the Concord gateway (`agent_sweep`, applied) to free the claims Concord itself marks `archived` (the session ended long ago) on tasks whose human owner is Jim, using the same force-reassign, accept, release steps as a cancel; at most 5 per call, and the answer carries `swept` with the ids. Idle and live claims are never touched. A claim with no human owner (made before the owner rule, or by a session that did not pass `owner: 'Jim'`) can only be freed by its own holder and is only counted: every session must claim with `owner: 'Jim'` (`docs/concord-oracle.md`). Dry run: the gateway op `agent_sweep` without `apply` lists what it would free.

## Kill switch and rollback

1. `touch ~/.lifeos/agent-start/DISABLED` on the Mac is the ONE off-switch: the script refuses every start (`refused start_disabled`) and the gateway makes the inbox item; `list`, `status` and `cancel` keep working so a session can always be stopped. Delete the file to allow starts again. (The old gateway setting `ORCHESTRATOR_CAN_START` is gone.)
2. Delete the key line on the Mac: the Mac refuses the key.
3. Roll back the Mac scripts: restore `~/.lifeos/bin/start-agent.rollback` and `~/.lifeos/bin/agent_sessions.py.rollback` over `start-agent` and `agent_sessions.py` (each install keeps the previous copy), then `touch ~/.lifeos/agent-start/DISABLED`.
4. Roll back the Buzz gateway: point `/opt/lifeos-buzz-mcp/current` at the previous release directory and restart `lifeos-buzz-mcp` (procedure in `docs/buzz-remote-mcp-deploy.md`); the previous start path is not restored, so also leave `DISABLED` in place. The old `ORCHESTRATOR_CAN_START` setting no longer exists.
5. Roll back the repo: revert the pull requests (#1830, #1831, #1832, #1833 and the claim-release one).

## Proofs on record (Nov 29 2026, LIFE-999)

Real starts by `agent_dispatch` from the Claude chat on throwaway tickets, each listed, read and cancelled with a `gone` answer: the Orca proofs for mc01 and mc02 (LIFE-1127) and the attended VS Code and Claude app proofs (LIFE-999 comments 15005, 15012, 15016, 15020). Unsupported and refused with `surface_unsupported`: cloud (Claude and Codex, no cancel) and Codex outside Orca. Three bugs the live proofs found are fixed and tested: `launchctl asuser` is not usable from the forced ssh command (Orca and `open` are now reached directly), Claude overwrites the tab title that held the marker, and Orca 1.4.282 stopped reporting the pane title (liveness now comes from the process table).

## What a start looks like

The script refuses with a fixed word: `unknown_agent`, `bad_ticket`, `bad_key`, `bad_surface`, `bad_request`, `session_live` (exit 3), `start_disabled` (exit 4), `no_token`, `token_permissions`, `no_jira` or `no_codex_home` (exit 5), `session_exited` (exit 6: the tab's agent ended within 3 seconds), `orca_not_running`, `app_not_running`, `no_gui_session` or `surface_unsupported` (exit 7). `cancel_failed` is exit 9. Only `session_live` is a refusal the gateway reports as such; every other non-start gets the inbox item. A started session's first actions, set by its prompt, are a Jira comment `Started by <name>: ...` on the ticket and a progress update in Concord (the Orca room). The start is also appended to `~/.lifeos/agent-start/start.log` and the prompt it was given is kept in `~/.lifeos/agent-start/prompts/<agent>-<ticket>.txt`.

An Orca session's permissions are the narrow allowlist in the script (an attended VS Code or Claude app session uses that app's own permission prompts, which Jim answers): files in the repo, `git`, `gh`, `sh tools/*`, `python3`, Jira and Concord tools; `sudo`, `ssh`, `scp`, `curl`, `rm -rf`, `chmod` and `chown` are denied, and anything not listed is denied (no human answers a prompt).

The Mac must be awake with Jim logged in. Nothing here wakes it.
