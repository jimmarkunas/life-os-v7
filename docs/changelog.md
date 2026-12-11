
## LIFE-1299 contract split source notes

### Archived source lines 3

Jim's rule (Nov 29 2026): no agent may run that he cannot see in a window and stop. Nov 30 2026: an Orca agent opens as a terminal tab, Jim moves it to Orca's chat view himself (tab menu), and it stays listed, named, messaged and stopped from Chat: Orca then resumes it with no marker on its command line, so the helper finds it by the marker in its Claude transcript. Every start uses Sonnet 5.5 (Claude, medium effort, regular speed) or Luna 6.1 `gpt-6-luna` at medium effort (Codex). A Claude chat or a ChatGPT chat can **see**, **start** and **cancel** the four agents (oc, mc01, mc02, codex) on Jim's Mac, and every started agent runs where Jim can see it: an Orca tab, a VS Code Claude tab or a Claude app session. Never headless, never a hidden window, never a Terminal window. If the agent is offline, a released-ticket dispatch makes ONE ssh call to the Mac; any refusal or failed start keeps the old behavior: one Agent Inbox item, "Start <agent>: go". No timer, no poller, no retry.
### Archived source lines 9

| "Dispatch LIFE-nnn to mc02" (optionally "in Orca", "in VS Code", "in the Claude app") | `agent_dispatch` with the optional `surface` (`orca`, `vscode`, `claude-app`). Default surface: `orca` for every agent (Jim, Nov 29 2026): it is the one hands-free surface. VS Code and the Claude app only fill the prompt and wait for Jim's Enter: both apps' links take a prompt (and a folder or session) and nothing that sends it (checked in the installed Claude Code extension 2.1.332 and the Claude app 7.37095.0 on Nov 29 2026), so they stay opt-in, and agents there coordinate through Buzz. |
### Archived source lines 10

| "What agents are running?" | `agent_sessions`: one line per live session (agent, ticket, surface, dispatch key, id, started), asked of the Mac each time; each row says `readable` (true when its Orca screen or its own transcript can be read). `agent_status` (LIFE-1180) adds every one of those live windows to Concord's `agents` list (name, surface, `online`, ticket or `-`, `window` id, `state`, `readable`, `last_event` with its time in CT: Concord's last record on the ticket, else the time of the window's last transcript line), from the same live list, with no second record of liveness; a name Concord already lists keeps Concord's row; when the Mac cannot be asked the answer carries `windows_error` instead of a silent empty list. |
### Archived source lines 11

| "What is mc02 doing?" / "What is VSC-CC1 doing?" | `agent_session_status`: that session's line and its last 20 lines of output. A window Jim started himself (`registered`: VS Code or the Claude app) and an Orca tab Jim moved to the chat view are read from the session's **own transcript**, read-only: `recent` (its last 20 lines: text blocks and one `tool: <name>` line per tool call, never tool results or the prompt sent to the model) and `last_line_at` (CT). The transcript is found from the window's process id: `~/.claude/projects/<project>/<sessionId>.jsonl`, with `sessionId` from Claude Code's own `~/.claude/sessions/<pid>.json` (the key file beside it is never opened), looked up in `~/.claude` and in each Orca Claude profile's `home`; Orca runs its windows with that `home` as `CLAUDE_CONFIG_DIR`, so the Mac script also asks `claude agents --json` once per profile, and a window moved to Orca's chat view is listed from its profile. A transcript that cannot be found answers `state: transcript_not_found` with the window id, never an empty success; a line that looks like a secret refuses the whole answer `output_has_secret`; a window that exited is `gone`. **`agent_cancel` stops self-started windows too** (Jim, Dec 9 2026): a Claude window's own `claude` process is ended; one Codex chat in VS Code has its running turn stopped, is released by VS Code and its name record is retired `cancelled`, so the restore job never reopens it (the saved chat and every other chat are left alone). Only a Codex process that is not one chat answers `not_cancellable`: it is never signalled. |
### Archived source lines 12

| "What did VSC-CC1 say to that task?" | `agent_reply` (`agent`, `dispatch_key` = the `idempotency_key` of the `agent_dispatch`, optional `window` id, optional `wait_seconds` 0 to 60; LIFE-1196): that window's answer to that one dispatch, read on the Mac (`start-agent reply <name> <key> [id]`) from the window's own transcript (Claude session jsonl, or a Codex rollout in Jim's Codex home or `~/.lifeos/agent-start/codex-home`), read-only. The turn starts at the last user message carrying `(dispatch key <key>)` (or the start marker of a window opened for it) and ends at the next prompt or dispatch; a compacted session's summary is neither. `state`: `replied` with `text` (the turn's last text: after its last tool call, else before the tool calls it ended on; or what it last posted to the Orca room with Concord `update_work` or `finish_work` when that came later; cut at 6,000 characters) and `at` (CT); `working` (never the text so far; also when the task is delivered but its turn has not begun, LIFE-1210; with `wait_seconds` it asks again every 5 seconds); `no_reply_yet` (ended without text, or its state cannot be read); a window started for the dispatch in the last 5 minutes whose transcript is not written yet is `working`, of several live windows with that name the one holding the dispatch answers, and one started from here under that name that held it and has exited (its own `end_session`) is read from its transcript of the last 3 days, with `window` `ended`, its last text being the reply (LIFE-1211); `refused` with `reason` `dispatch_not_found` (no user message in the last 8 MB carries the key), `window_gone`, `transcript_not_found` or `output_has_secret`. The same shape for Claude chat and ChatGPT. To answer the window, `agent_dispatch` again on the same ticket. |
### Archived source lines 14

| "Make the one on the left APP-CC2" | `agent_rename` (`agent`, `new_name`, `idempotency_key`, optional `window` id from `agent_sessions`; LIFE-1173): rewrites the window's one registry entry on the Mac (`~/.lifeos/agent-start/registered/<id>`), so `agent_sessions`, `agent_status`, `agent_session_status` and `sh tools/agent_name.sh` all show the new name; the window gets one line ("Registry renamed you from X to Y. Sign as Y from now on.") through its Orca tab or message socket and need not accept. Answers `renamed <agent> <new_name> <surface> <id>` with `notice` (`notified`, `unconfirmed`, `not_delivered` or `unchanged`) and `audit` (`posted`, one progress post on the pilot channel, never `life-os`: old, new, who asked). Refused with a fixed word: `not_a_label` (not a plain lowercase label), `unknown_agent`, `sessions_unreadable`, `rename_failed`. Any live window may take any label; nothing checks who held it before. A window whose screen cannot be read (`moved_unreadable`) renames the same: it is a registry change only. The same `idempotency_key` answers the first result with `repeat: true` and never renames or posts twice. |
### Archived source lines 16

Both chat identities (Claude chat and ChatGPT chat) and, since Jim chose "Read and dispatch" (Dec 2 2026), the coding agents' own credentials (`mac-claude-code`, `oracle-claude-code`, `codex`) get every operation: status, messages, sessions, session status, dispatch, cancel and rename; nobody else does. Concord sees each caller as `orchestrator-claude`, `orchestrator-chatgpt`, `orchestrator-claude-code` or `orchestrator-codex`, so every dispatch says who sent it. The limits stay the same for every caller: released tickets only, one window per ticket, the token guard, a window Jim started is never cancelled, and the kill switch. A start and a cancel also post one line on the ticket (a start line, `waiting_for_jim` for an attended start, or the cancel line with the id and "gone").
### Archived source lines 18

## Reporting: Buzz is canonical, Orca only shows it (LIFE-1247, Jim, Dec 7 2026)
### Archived source lines 22

- **Every dispatched turn ends with one signed Buzz post**, written with `buzz_publish`: `completion` (this turn ended, not that the ticket is Done) or `blocker`, `channel` the project channel the dispatch text names (this workstream: `life-os-test`, its id from `buzz_read` `list_channels`; claude-code, codex and chatgpt may address each other there). **One project, one Buzz channel (Jim, Dec 7 2026):** the lead and the agents agree one community and channel at kickoff, record it on the project or parent Jira record and put it in every dispatch and handoff; all coordination uses it, with the real ticket as `case`; no agent picks another channel, defaults to a main channel or falls back silently; a channel that cannot deliver is reported to the lead and Jira, never worked around or widened; a change is a coordinated cutover verified by every affected agent; Orca stays a view and Jira the delivery evidence, `recipient` the requester the dispatch text names (`chatgpt` when it names none; a refused recipient, `recipient_not_authorized` or `recipient_not_channel_member`, is answered by one more post without a recipient that says so), `case` = the ticket, `idempotency_key` = `<dispatch key>-turn-N` (the same key on a retry; a new N for a new turn), and a text carrying the sender's window name, the result, an evidence link (Jira comment, PR, run), what is left and the next step. Routine progress is a `progress` post with no recipient, so it wakes nobody.
### Archived source lines 23

- **Work handoffs (Jim, Dec 9 2026, LIFE-1296):** a `handoff_request` from one agent to another may carry real work. The wake passes it to a window only when the case ticket is Agent Go or In Progress (else the sender gets a `blocker` saying why), and the window does it only while that holds and the work is inside the ticket's written scope; otherwise it does none of it and says why. It approves nothing new. Every other message type is acknowledged only.
### Archived source lines 25

- **Who wakes:** a post wakes a ChatGPT watch only when that watch's case, allowed channel, expiry and wake cap match (`lifeos/platform/buzz/buzz_watch.py`, LIFE-1241). A post with no watch, a wrong case or an exhausted cap is still stored in Buzz and wakes nobody; that is correct, not a failure.
### Archived source lines 26

- **A started Orca Claude window can read and list what it may publish (LIFE-1256, Dec 7 2026):** its allowlist is now `buzz_publish`, `buzz_read` and `buzz_capabilities` on the existing `mac-claude-code` key and identity (no wildcard, no memory or other tool, no new credential or grant); before, `buzz_read` and `buzz_capabilities` were refused in a started window although its own start text sends it to `buzz_read list_channels` for the channel id. The start-time self-check line is read through the desktop session first; a Keychain the forced ssh session cannot unlock is written to the window as `NOT CHECKED here`, not as a missing key, so the window makes its own `buzz_capabilities` call and reports the Keychain only if that fails. Rollback: reinstall the previous `start-agent` (`start-agent.rollback`).
### Archived source lines 27

- **A started Orca Claude window is told its Concord id (LIFE-1256, Dec 7 2026):** the start gives the window its session id (`--session-id`, a fresh UUID) and writes `claude-code:<first 8 hex of its SHA-256>`, the value `sh tools/agent_name.sh --concord-id` prints, into its start text, because a probe window skipped the derive step and its first Concord call was refused "cannot tell which session you are". Concord on Oracle still needs `agent_id` on every call. Rollback: reinstall the previous `start-agent`.
### Archived source lines 28

- **A held message is kept on the Mac and delivered at idle, or ends failed (LIFE-1293, Jim, Dec 8 2026: "Keep going").** A dispatch to a window that is mid-turn used to wait in a thread inside the orchestrator service: a service restart, or a window that was briefly unlisted, ended it with no one told, and `agent_reply` then answered `dispatch_not_found`. Now the orchestrator hands the message to the Mac verb `hold <name> <ticket> <key> [surface] [window]` (text on stdin), which writes `holds/<key>.json` (the same key twice keeps the first). The 30-second `restore` job delivers each held message the moment its window is idle or finished, by running the same `start` route a dispatch uses, and records `delivered`; a refusal ends it `failed` with the refusal word, a window that stays busy or unlisted for 30 minutes ends it `failed held_timeout` or `failed not_live`; a busy-with-another-ticket answer keeps it held. `agent_reply` shows `held_until_idle` while it waits and `failed` with its reason after, instead of `dispatch_not_found`. The same route serves Claude app and VS Code windows; `hold` is refused while the kill switch is on (`touch ~/.lifeos/agent-start/DISABLED`); remove the file to turn it back on. If the Mac has no `hold` verb (an older script) the orchestrator falls back to its in-memory wait. Rollback: reinstall the previous `agent_sessions.py` and `start-agent` (`.rollback`).
### Archived source lines 30

- **Rollback:** put the old sentence back in `AGENTS.md`, `start-agent` and `tools/session_tokens.py` (git revert of the LIFE-1247 merge); the Room's Buzz feed is off by setting `buzzReader` to empty in the plugin settings. No data moves either way.
### Archived source lines 39

| `vscode` for Codex (LIFE-1190, Dec 4 2026) | the Codex extension has no link that fills in a prompt, so: one short read-only seed turn (`codex exec --json --sandbox read-only`, in Jim's own Codex home) makes a new thread whose first prompt carries the marker; `open "vscode://openai.chatgpt/local/<thread id>"` (the extension's own link, no allow click seen) opens it in VS Code's Codex panel; once a VS Code window owns it (Codex's own `thread-owner-discovery` on `~/.codex/ipc/ipc.sock`, up to 5 minutes), the start prompt goes to that window as `thread-follower-start-turn`, as delivery does. That runs on in the background (`~/.lifeos/agent-start/vscode-start.log`); the start answers `waiting_for_jim <vsc-cxN> vscode VS Code: bring VS Code to the front if the Codex thread has not opened in its panel` | **Attended: nothing to click while VS Code is on screen** (a window on another desktop opens the thread late) | one VS Code window runs one Codex process for all its threads, so each thread started here is its own window `vsc-cx<N>` with an 8-digit id made from its thread id (starting with 9, never a process id), recorded in `~/.lifeos/agent-start/vscode-codex/<thread>.json` and listed while a VS Code window has it open (or for 5 minutes after the start). `tools/agent_name.sh` inside it names the VS Code window's process, not the thread, so its prompt gives it its name and tells it not to run `end_session.sh`. Cancel refuses `registered_window`: Jim closes the Codex tab |
### Archived source lines 40

| `cloud` (Claude and Codex) | none | none | **UNSUPPORTED** (Nov 29 2026 dry run): the Claude CLI and `codex cloud` have no cancel for a cloud session; the start refuses `surface_unsupported` |
### Archived source lines 42

Rules: an attended start stops at `waiting_for_jim <agent> <surface> <app>: <what to click>`; the orchestrator never clicks a confirmation or permission dialog for Jim. No desktop session, an app that is not running, or a surface that is unsupported means a refusal and the Agent Inbox item, never a hidden start; the script never launches an app. Codex starts on `orca`, or on `vscode` through its seed turn, link and IPC (LIFE-1190); in the Claude app it refuses `surface_unsupported`. At most one live session per agent, decided from the real system (Orca's tab list, Claude's session list); no file or database of ours records liveness. A session an attended start opened is seen only after Jim presses Enter, so two dispatches before that can open two tabs.
### Archived source lines 50

| Forced command | repo `lifeos/edge/agent_start/mac/start-agent` and its helper `agent_sessions.py`, installed in `~/.lifeos/bin/` on the Mac (outside the checkout) | Takes `start <agent> <LIFE-nnn> <dispatch-key> [surface]`, `list`, `status <agent>`, `cancel <agent>` or `rename <agent> <new_name> [window]` (the registry entry only; works even when starts are switched off); gives a task to the agent's live session for the same ticket, a window Jim started himself, or a window that is idle or finished, and refuses `window_busy` for one still working on another ticket (LIFE-1191; it no longer starts a window beside it); runs `tidy` (close the tabs of ended agents) and `reusable` (an idle window of a program) before a program start; opens the agent where Jim can see it with a narrow allowlist. |
### Archived source lines 57

`command="/Users/<login>/.lifeos/bin/start-agent",restrict,no-pty,no-port-forwarding,no-agent-forwarding,no-X11-forwarding,from="<Oracle tailnet IP>" ssh-ed25519 <public key> orchestrator-start@lifeos-edge-01`
### Archived source lines 69

A session that signs in with the token has no account connectors, and Atlassian's own MCP server offers no Jira tools with an API token (checked Nov 29 2026: four graph tools only). So `start-agent` passes `--mcp-config ~/.lifeos/agent-start/secret/atlassian-mcp.json`, which runs a small local server (`lifeos/edge/agent_start/mac/atlassian_lite_mcp.py`, installed at `~/.lifeos/bin/atlassian_lite_mcp.py`) named `atlassian`, so its tools are `mcp__atlassian__*` as AGENTS.md expects (Jim, "999 J1, OC use the one on Oracle").
### Archived source lines 75

**Jira create in a started window (LIFE-1252, Dec 7 2026).** Cause: a started Claude or Codex window runs only the `atlassian` server above, and it had six tools and no create, so the allowlist entry `mcp__Atlassian_MCP__createJiraIssue` (a different server name, the account connector a token session does not have) could never apply: ORCA-CC2 on LIFE-1184 could comment but not file its UAT Task (comment 16626). Fix: one new tool, `createJiraIssue`, in the same server and the same credential file (no new credential, grant or server). It can only make a Task or Bug in project LIFE under LIFE-615 (project, parent and link type are fixed in code; other fields are refused), takes labels, components, fix versions and one `linkTo` LIFE key, and returns the existing issue instead of creating a second one with the same summary. No edit, delete, other project or admin call exists in the server. `tools/install_agent_start.sh` now installs `atlassian_lite_mcp.py` like the stdio client (previous copy kept as `atlassian_lite_mcp.py.rollback` when different; `--rollback` restores it and never removes it). A window started before the install keeps its old tool list. Rollback: `sh tools/install_agent_start.sh --rollback`, or revert the pull request.
### Archived source lines 77

**Concord in a started Codex window (LIFE-1175 reopened, Dec 4 2026).** Codex starts the `concord-oracle` MCP server itself, with the ssh shim first on PATH, so a bare `ssh` there is the guarded wrapper, which refused the entry's `-o ServerAliveInterval` and `-o ServerAliveCountMax` options: the server never started and the window had no Concord tools (the earlier receipt passed on a named missing tool). The entry in `codex-home-config.toml` now names `~/.lifeos/bin/lifeos-ssh` directly; the wrapper accepts those two keepalive options (digits only) and sets the keepalive itself. Same host, user, identity and remote command; the shell guard, sandbox and exec rules are unchanged. `tools/install_agent_start.sh` now installs the config (home filled in, mode 600, previous copy kept as `config.toml.rollback`; `--rollback` restores it).
### Archived source lines 79

**Oracle ssh for Claude and Codex windows (LIFE-1169 reopened, Dec 4 2026).** A Claude allowlist rule is a literal command prefix, so the host must follow `ssh` directly, or only the two harmless option pairs agents write: `-o BatchMode=yes` and `-o ConnectTimeout=5|10|15|30` (one of each kind, either order). Those forms are listed rule by rule in `start-agent` (a `*` inside a rule would also match `-o ProxyCommand=x`); `ssh *ProxyCommand*`, `*LocalCommand*` and `*ProxyJump*` are denied outright; every other option, host or option-after-host stays refused. `~/.lifeos/bin/lifeos-ssh` (LIFE-1172) is allowed by absolute path for scp and every other safe form: it refuses every other host and option itself. The old `scp * host:*` rules never matched and are gone. Cause of the reopen: a window ran `ssh -o BatchMode=yes -o ConnectTimeout=10 opc@lifeos-edge-01 hostname`, which no rule covered. The Codex rules and the wrapper accept the same two pairs, and forbid a dash word after the host in those forms too. Rollback: `sh tools/install_agent_start.sh --rollback`.
### Archived source lines 81

**Worktree and commits in a started Orca Codex window (LIFE-1233, Dec 5 2026).** Measured with `codex sandbox` on Codex 0.162: under `--sandbox workspace-write` every `.git` is read-only, so a window could not make a worktree, install a hook, make a branch or even commit (`index.lock`: Operation not permitted, ORCA-CX1 on LIFE-1140, comment 16268). Nothing loosens that. Instead `start-agent` does the setup on the host before the window opens, for a new Codex start in Orca only (a Claude start, a task for a live window, and VS Code are unchanged): a new worktree `<repo>/.claude/worktrees/<name>-<ticket>` on branch `life/<LIFE-nnn>/<name>` from `origin/main` (an existing one is reused only when it is that exact branch; otherwise `refused worktree_path_is_not_a_worktree` or `worktree_on_another_branch` and no tab opens; nothing is ever moved or deleted), the repository's own hooks installed by `tools/install_hooks.sh` (a hook that is not ours is `refused hooks_not_installed`, never overwritten), and one registry file `~/.lifeos/agent-start/worktrees/<name>-<ticket>` (path, branch, agent, ticket, dispatch key) that the sandbox can read and cannot write. The window starts inside that worktree with `LIFEOS_WORKTREE` set, so its ordinary edits work and a path outside it stays refused by the sandbox. It stages and commits only through `~/.lifeos/bin/lifeos-git add|commit`, the one command `rules/lifeos-git.rules` lets out of the sandbox. The wrapper refuses before git runs: any other verb (no push, reset, checkout, branch, worktree), the primary checkout, any other worktree even a registered one, a branch other than the registered one, `core.hooksPath`, missing hooks, a `GIT_*` variable, `-C`/`-c`/`--git-dir`, `--no-verify` in any spelling, and a changed `public_repo_guard.py` or `install_hooks.sh` (the hook runs the worktree's own copy, so it must equal `origin/main`'s). Install and rollback go through `tools/install_agent_start.sh` like the other files: the wrapper and `lifeos-git.rules` are new, so `--rollback` removes only them. Pushing and the pull request are not covered: a window needs a separate approval for those.
### Archived source lines 83

A started Codex window may reach the Oracle server and no other host (LIFE-1172, Jim, Nov 30 2026). It still runs `--sandbox workspace-write` (no network); `tools/install_agent_start.sh` writes `~/.lifeos/agent-start/codex-home/rules/lifeos-ssh.rules` (template `lifeos-ssh.rules.tmpl`), whose `prefix_rule` allows run outside the sandbox only `ssh lifeos-edge-01`, `ssh opc@lifeos-edge-01` and `~/.lifeos/bin/lifeos-ssh`. Codex prefixes cannot limit `scp` to one host, so scp goes only through that wrapper (`lifeos-ssh scp ... lifeos-edge-01:path`), which refuses any other host, any option except `-r -p -q`, and any non-ssh/scp verb with exit 2; any other `ssh`/`scp` stays in the sandbox and fails. ssh also takes options after the host (`ssh lifeos-edge-01 -oProxyCommand=x`), which a prefix cannot see, so the installer adds `codex-home/shim/ssh` (calls the wrapper, which refuses every option) and `start-agent` puts that folder first on the Codex window's PATH and sets `ZDOTDIR` to `codex-home/zdot`, whose startup files load Jim's own and then put the shim first again, because Codex runs each command in a login shell (`zsh -lc`) that otherwise moves the shim behind `/usr/bin` (found in the first live proof, Nov 30 2026, ORCA-CX1). Verify a rule with `codex execpolicy check --rules <file> -- <command...>` (the `--` is required).
### Archived source lines 85

Codex signs in with its own file (`~/.codex/auth.json`). A started Codex session does not use Jim's own Codex configuration (which loads computer use, analytics and other tools); `start-agent` points it at `CODEX_HOME=~/.lifeos/agent-start/codex-home`, whose `config.toml` (template: `lifeos/edge/agent_start/mac/codex-home-config.toml`) holds only two servers, Concord and the narrow Jira server above, with their tools pre-approved because nobody can answer a prompt, and `auth.json` is a link to Jim's. The script refuses (`no_codex_home`, exit 5) if that folder is not set up. Real starts proved Nov 29 2026 for OC (LIFE-1122), MC01 (LIFE-1123), MC02 (LIFE-1120) and Codex (LIFE-1124). Codex's Jira and Concord lines go through its own tools, so its start comment and Orca update may be merged or worded differently from Claude's.
### Archived source lines 89

Every window is named by where it runs: `<PLACE>-<PROG><N>` (Jim, Nov 30 2026). PLACE is `ORCA` (a tab in Orca), `APP` (the Claude Mac app) or `VSC` (VS Code); PROG is `CC` (Claude Code) or `CX` (Codex); N is a number. Names are labels, not permissions (LIFE-1294, Jim, Dec 9 2026): an off-pattern name is accepted, a window with no name is auto-named, and two windows with one name leave the most recently told one with it and the other relabeled with the next free number. Nothing is refused because of a name. Examples: `ORCA-CC1`, `APP-CC2`, `VSC-CX1`. Lowercase in markers, commands and Concord ids (`orca-cc1`); uppercase in signatures, trailers and Jira (`— ORCA-CC1`, `Agent: ORCA-CC1`). A window with no name is given the lowest free N at its place and program, and `agent_sessions.py` (asked of the real system each time, no file of ours) is the one source of who is live. A window's name comes from the most exact source first: `LIFEOS_AGENT` in its environment, then the Mac helper (`agent_sessions.py whoami`: the marker it was started with, or the name it registered). `sh tools/agent_name.sh` prints it, or UNKNOWN. A window Jim started himself asks for its name once with `sh tools/agent_name.sh --register` (no number): the helper takes the next free name for its place (APP from the Claude app, VSC from VS Code, ORCA from Orca) and program, and stores the name, the process start time and the surface in `~/.lifeos/agent-start/registered/<pid>`, forgetting it when that process ends (a name tag, not liveness: the process table stays the truth). Chat lists a registered window by its name (`key` = `registered`, ticket `-`); `agent_cancel` refuses it with `not_cancellable` and "close it in its app" (exit 8, `refused registered_window`), so Chat only ever stops a session Chat started. `agent_dispatch` takes either a program (`claude` or `codex`): it starts a new window and LIFE OS names it, or an existing name (`orca-cc1`): the task goes to that window only, with the optional `window` id still allowed, and a name that is not live is not started (`none_live_window`). The old names (oc, mc01, mc02, codex) are history; old tickets and comments are not rewritten.
### Archived source lines 91

## Talking to a running agent (Jim, Nov 30 2026)
### Archived source lines 93

`agent_dispatch` routes by what is really running, in this order: (1) Concord, when the agent is online there; if Concord cannot take the task over (`agent_ambiguous`, `concord_refused`) the answer carries `concord_failed` and the Mac decides; (2) a live session on the Mac, which is given the task (`delivered_to_live_session`, with `via` and `confirmed`); (3) a new start, which answers `started` only after the Mac's live list (the one `agent_sessions` reads, asked once more right after the start, no retry) shows that window on that ticket with a screen or transcript to read; if it does not, the answer is `start_unconfirmed` with the window name (`window`), `delivered: false`, never `started`, and the ticket line says so (LIFE-1180: a window that was running had been answered `gone` because the list could not see it); LIFE-1209: when the Mac's start call times out (`ssh_timeout`), the live list is asked once for a window on that ticket with that dispatch key, answering `started` with its name if one is there, else `start_unconfirmed`, never `failed`). The Mac helper's `deliver` has two ways in. **Orca tab:** Orca's own `terminal send --enter --wait-submit`; an unclear failure replays the same request id once (never typing twice), a recreated tab is found again once. **App window (Claude app, VS Code, a window Jim started himself):** the window's own message socket, found in Claude Code's registry `~/.claude/sessions/<pid>.json` (`messagingSocketPath`, `sessionId`) with the auth key file beside it (`<pid>.<hash>.key`, same user only, never printed); the socket must be ours and a real socket, the text goes as `{"type":"auth"}` then `{"type":"user"}` lines, and the window receives it as a message from another session, not typed keys. A window may hold or refuse such a message, and the socket answers nothing, so either way the task carries a one-time tag `(task xxxxxxxxxx)` and the answer says `confirmed` only when the tag was then seen in the Orca tab or the window's transcript, else `unconfirmed`. The socket format is Claude Code's own and not promised stable: a window with no socket or key is refused `window_not_promptable` with where it is (exit 16; LIFE-1187), never `session_live` beside Concord's `agent_offline` and never a second window started beside it. **Codex window Jim started himself (LIFE-1187, Dec 2 2026):** its process holds `~/.codex/thread-writer-locks/<thread id>.lock` open, so `lsof` on the window's own process names its thread and the transcript is `~/.codex/sessions/YYYY/MM/DD/rollout-<time>-<thread id>.jsonl` (of several threads it holds, the newest that is not a subagent's, not one started from here in VS Code, and not one seeded by `codex exec` with `"source":"exec"`, which is only opened in that panel; a dispatch to the window lands in that thread). It is read like a Claude window, from the last megabyte only (a rollout passes 60 MB): `state` from the last turn event (`task_complete` idle, anything after it working), the last 20 user, assistant and `tool: <name>` lines and the last-line time in CT. **Codex in VS Code (LIFE-1191, Dec 2 2026):** the Codex app-server itself speaks only stdio to its extension, but the extension runs Codex's IPC router on `~/.codex/ipc/ipc.sock` (this user only, 0600). A task goes there as `thread-follower-start-turn` (version 2: a 4-byte little-endian length, then JSON) for the window's thread; the router hands it to the window that owns the thread, which starts the turn itself as if Jim had typed it (no second writer on the thread, no keys typed, no new credential; the thread keeps its own model, approvals and sandbox). Only an idle or finished thread is given a turn (a running one is `window_busy`); a thread no window has open is `thread_not_open`, answered `window_not_promptable`. Since LIFE-1190 the turn is addressed to the window that owns the thread (`thread-owner-discovery` first, then `targetClientId`), and when the router's answer is lost (a timeout was seen while the turn ran) the tag in the rollout decides: seen means `delivered ... confirmed`. `confirmed` means the tag is in that thread's own rollout. Nothing is typed into a Codex window. Orca is launched when it was quit (`open -a Orca`, up to 25 seconds); a start still fails `orca_not_running` only when it will not open.
### Archived source lines 95

## Watching an agent: state and last event (Jim, Nov 30 2026)
### Archived source lines 97

Every row of `agent_sessions` and the answer of `agent_session_status` carries `state`: `working` (its screen says it can be interrupted, or its transcript ends on an unanswered message), `idle` (an empty prompt), `finished` (Concord's last record on the ticket is a finish_work, or the screen shows a turn summary such as `Worked for 14m 41s` above an empty prompt), `stopped` (Concord's last record is a blocker), `gone` (nothing live under that name), or `moved_unreadable` (its tab cannot be found and it has no transcript to read either: said so, never `working`; a tab Jim moved to the chat view is read from its transcript since LIFE-1180), or `unreadable` (a live window outside Orca with no transcript to read; LIFE-1187). `agent_status` fills Concord's row for a name the Mac has live from the Mac's live list (`online`, `state`, `window`, `readable`, `last_event`), so one window has one state; a window with no Concord record on a ticket has its transcript's last line as `last_event` (`kind: last_line`). `last_event` is what Concord last recorded on the ticket (`kind`, `at` in CT). The screen decides `working`; otherwise Concord decides `finished` or `stopped`. Codex renames its own tab, so `start-agent` keeps the tab's Orca handle in `~/.lifeos/agent-start/handles/<agent>.<ticket>.<key>`; `agent_sessions` checks it against the live tab list, so Codex output is readable and a task typed into a Codex window is delivered. A window started before handles were kept shows `moved_unreadable`. `agent_dispatch` reports `delivered: true` to a live window only when its one-time tag was then seen on the screen or in the transcript. Every dispatched agent is told to post one completion or blocker to the Orca room when it finishes or stops.
### Archived source lines 99

## Token guardrails (LIFE-1170, Jim, Nov 30 2026)
### Archived source lines 101

Why: Nov 24 to 30 used 14.47 billion tokens, 98% of them cache reads from long windows re-reading their history (LIFE-1166, comment 15261).
### Archived source lines 103

1. **One window per ticket.** A started agent is told to post its completion or blocker and then run `sh tools/end_session.sh`, which stops only a session whose command line carries `lifeos-agent=` (a window Jim started himself answers `not_dispatched`). A window name never starts a new window (LIFE-1191, Jim, Dec 2 2026): a named window takes the task when it is on the same ticket, Jim started it himself (ticket `-`), or it is idle or finished; one still working on another ticket is refused `window_busy` (exit 17), never typed into, and nothing starts beside it. A program (`claude`, `codex`) dispatched to Orca first takes an idle or finished window of that program started from here, and only then opens a tab.
### Archived source lines 105

   **Answer shape (LIFE-1191 target D).** Every `agent_dispatch` answer, for Claude chat, ChatGPT and the coding agents alike, carries `answer`: `delivered` (into a window that already existed, seen there), `started_new_window` (only for a program; `waiting_for_jim` says when it still needs Jim's Enter) or `refused <reason>`. `state` keeps its old words. Each answer also carries `say`, the one sentence a caller repeats to Jim word for word. For an Orca start it reads "Opened an Orca terminal tab (not a chat) for ORCA-CC2 on LIFE-n. Not yet confirmed working: the proof is ORCA-CC2's own Jira comment starting 'Started by orchestrator'." (Dec 3 2026: a caller kept reporting "started an Orca chat" for terminal tabs that had already stopped.) A window name can never answer `started_new_window` (LIFE-1253, Dec 7 2026): when the call to the Mac runs past its 25 s limit, the live list is asked once, and the row with this dispatch key on that exact window means `delivered`; no such row is `refused start_unconfirmed`.
### Archived source lines 107

   **Closing Orca tabs (LIFE-1191 target G, Jim: "You need to have a mechanism to close these").** No timer: every `list` (so every `agent_sessions` call) and every program start first runs the Mac helper's `tidy`. It closes the Orca tab of a window started from here (title marker or handle file) whose agent has ended, by its own `end_session.sh` or any exit, with Orca's own `terminal close --tab`, and removes its handle file; the name is free again because only live agents hold names. A tab whose agent is still running (working, idle, or stopped on a blocker), a window Jim started himself, and a tab whose prompt file is under 3 minutes old are never closed. A tab nobody knows is only reported (`orca_tabs.unknown`: tab id, minutes since its last output, title) for Jim to close; `orca_tabs.closed` lists what was closed.
### Archived source lines 108

2. **Size limit (Claude).** `start-agent` launches Claude with `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE=40` (auto-compact at 40% of the window; the lowest value Claude Code documents is 1, and the setting can only lower the default) and `--settings ~/.lifeos/bin/token-guard-settings.json`. That file hooks `UserPromptSubmit` and `PostToolUse` to `python3 tools/session_tokens.py --hook`, which counts the session's transcript (at most once every 30 seconds) and, past 150 million tokens, adds a notice to the agent's context: post a handoff and stop. The hook is silent unless `LIFEOS_TOKEN_GUARD` is set, so Jim's own windows are never touched. **Codex:** no token hook was found for Codex in this change, so a Codex window has no size limit and writes `Tokens: n/a` on its receipt; its use is still counted after the fact by LIFE-1166's method from `~/.codex/sessions`.
### Archived source lines 109

3. **Tokens on every receipt.** `python3 tools/session_tokens.py --own --line` prints `Tokens: <total> (cache read <n>)` for the session it runs in. It sums the four `message.usage` counters over every transcript line plus the session's sub-agent transcripts, which is LIFE-1166's method (it reproduces that report's Claude total, 14.158 billion, within 0.01%). The receipt template and the pull request template carry the line, and the pull request check (`tools/agent_trailer_check.py`) fails a description opened after Nov 30 2026, 7:00 PM CT that lacks it.
### Archived source lines 126

## Proofs on record (Nov 29 2026, LIFE-999)
### Archived source lines 128

Real starts by `agent_dispatch` from the Claude chat on throwaway tickets, each listed, read and cancelled with a `gone` answer: the Orca proofs for mc01 and mc02 (LIFE-1127) and the attended VS Code and Claude app proofs (LIFE-999 comments 15005, 15012, 15016, 15020). Unsupported and refused with `surface_unsupported`: cloud (Claude and Codex, no cancel) and Codex in the Claude app. Three bugs the live proofs found are fixed and tested: `launchctl asuser` is not usable from the forced ssh command (Orca and `open` are now reached directly), Claude overwrites the tab title that held the marker, and Orca 1.4.282 stopped reporting the pane title (liveness now comes from the process table).
### Archived source lines 134

An Orca session's permissions are the narrow allowlist in the script (an attended VS Code or Claude app session uses that app's own permission prompts, which Jim answers): files in the repo, `git`, `gh`, `sh tools/*` (also by full path in the repo or one of its worktrees, Dec 3 2026), `sh scripts/test-local` (Jim, Dec 3 2026: "go, including the test-local permission"), `python3` (the repo's own `.venv` Python 3.12 is first on PATH; the Mac's own is 3.9), Jira and Concord tools; `sudo`, `ssh`, `scp`, `curl`, `rm -rf`, `chmod` and `chown` are denied, and anything not listed is denied (no human answers a prompt). A denial covers that one command form, not Bash as a whole, and the start prompt says so. Every command runs only inside the repository folder, so the start prompt tells the agent to make its worktree with the EnterWorktree tool (under `.claude/worktrees`): on Dec 3 2026 a LIFE-1184 window made `../wt-1184` and every `cd`, `cat`, `gh` and `python3` there was refused.
### Archived source lines 138

## Native tools first (LIFE-1181, Dec 1 2026)
### Archived source lines 145

- **Notion fallbacks:** `notion_rows` (rows of the allow-listed Runtime Configuration database; the id lives in the environment as `LIFEOS_NOTION_RUNTIME_CONFIGURATION_SOURCE`, never in the repo) and `notion_block_parent` (a block's parent chain up to the top page, at most 6 hops and 20 blocks per call; the stable names are `<NAME>_BLOCK_ID`, read from the environment or else from the one active Runtime Configuration row of that Name, LIFE-1186).
### Archived source lines 149

## Which window made a request (SI-04, Option B; staged, not activated)

## Workflow step history (moved from workflow sources)

This YAML is the canonical history for workflow steps. `docs/workflows.md` is generated from it as a reference and is not agent guidance.

```yaml
# Workflow step history, moved from `.github/workflows-src/why.yml` (LIFE-1016). `tools/regen.py` renders the generated `docs/workflows.md` reference from this block.
# One list per part file, in step order; each entry is {step id or name: why}.
domains/010-gate.yml:
  - {"due": "Which domain jobs are due (LIFE-609) - one table, each job's last successful run; an unreadable history makes every job due"}
  - {"cover": "LIFE-775 - is the early run of this tick already started (the after-tick run then leaves the early jobs to it; no early run means it runs every job; unreadable leaves them out)"}
  - {"ran": "LIFE-856 - did the tick's hourly finish job run (the moved Network Leads and Cloud Fit backlog jobs run only then; unreadable counts as yes)"}
domains/010b-gate.yml:
  - {"Bitwarden helper from a saved, fingerprint-checked copy": "Bitwarden helper from a saved, fingerprint-checked copy (LIFE-406; downloads, with a long retry, only when no saved copy exists)"}
  - {"bws_settings": "Notion token from Bitwarden so the gate can read the V7 settings page (LIFE-703; read only; if it fails the GitHub values decide)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)"}
  - {"settings": "V7 settings page for the two switches a job condition needs (LIFE-703; names and counts only; an unreadable page changes nothing)"}
domains/020-jira.yml:
  - {"bws_jira": "Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 14; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)"}
  - {"Join the tailnet as the ephemeral tag:v7-runner node": "LIFE-85 - join the tailnet as the ephemeral tag:v7-runner node (the store's Oracle fallback; the policy admits it only to Oracle TCP 22 and 47341; a failed join only means no fallback)"}
  - {"bws_runtime_config": "Runtime Configuration source ID from Bitwarden so the settings read uses the new source (LIFE-859; read only, an address not a secret; if it fails the step runs exactly as before)"}
  - {"settings": "V7 settings page for the Jira base URL, boards and GTV epic (LIFE-699; names and counts only; an unreadable page changes nothing). Only this step holds the Notion token; the Jira steps get the values through the job environment"}
  - {"jrollauto": "Jira sprint rollover (scheduled; waits for the sprint to end and Monday 6 AM; live only when V7_LIVE)"}
domains/020b-jira.yml:
  - {"jrollwatch": "Jira rollover watch (pages the phone when the scheduled rollover has not worked for 3 hours; one private state row; counts only)"}
  - {"jreconcile": "Jira daily reconcile (LIFE-918 / LIFE-998; off unless MEJ_SPRINT_AUTOMATION is on; once a day at or after 8 AM CT; a manual force skips only today's date guard; dry run unless live; counts only)"}
domains/020c-jira.yml:
  - {"jrelease": "Auto-release (LIFE-727; moves ready tickets of an epic labelled auto-release to Agent Go, at most 3 an hour; written only when live; counts only)"}
  - {"jstalled": "Stall check (LIFE-729; read-only; names LIFE tickets idle with no waiting-on note)"}
  - {"jfill": "Parent, Component and Fix Version fill (LIFE-752; LIFE tickets updated in the last 2 days; one [sweep] comment each; written only when live; counts only)"}
  - {"jcapture": "Jira decision capture (LIFE-994; LIFE tickets updated in the last two hours, decision comments only, into the shared memory through the governed tools; the server filters sensitive text; counts only; dry run unless live)"}
domains/020d-jira.yml:
  - {"jwcheck": "Jira writer contract check (LIFE-918; manual only; GET requests only, nothing is written; booleans and counts only)"}
  - {"jwverify": "Jira writer verification on a throwaway sprint (LIFE-918 decision E; manual only; a dry run unless the third word of verify is yes; a fourth word keep keeps the test clone because the Jira Free plan cannot delete; only a ZZ-LIFE918-TEST sprint and the one named issue; counts and fixed codes only)"}
  - {"jsetterproof": "V2_OFFICIAL setter proof (LIFE-1026 Option A; manual only, never scheduled; the verify input is REVISION then yes; one same-value off-over-off update checked against the expected row, value and revision, then a whole-page read-back; never retried; codes only)"}
  - {"Fail the job if any stage step failed": "A failed stage step makes this job red after every stage has run (LIFE-649), so the report job pushes the phone"}
domains/030-followup.yml:
  - {"bws_followup": "Load the credentials from Bitwarden (LIFE-757, the store and its jump route, the existing Jira token, email, Outlook client id and Notion, Calendar and Gmail items, plus the two new FOLLOWUP_ items (Bytalos Gmail refresh token, Todoist token; Jim, Nov 16 2026); masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, port fails - names and codes only)"}
  - {"Join the tailnet as the ephemeral tag:v7-runner node": "LIFE-85 - join the tailnet as the ephemeral tag:v7-runner node (the store's Oracle fallback; the policy admits it only to Oracle TCP 22 and 47341; a failed join only means no fallback)"}
  - {"bws_runtime_config": "Runtime Configuration source ID from Bitwarden so the settings read uses the new source (LIFE-859; read only, an address not a secret; if it fails the step runs exactly as before)"}
domains/030b-followup.yml:
  - {"followup": "Followup lane (LIFE-757; LIVE on a scheduled or tick run while V7_LIVE is on, otherwise a dry run that writes nothing; reads only sources that have a credential and an expiry row)"}
  - {"Fail the job if any stage step failed": "A failed stage step makes this job red after the stage has run (LIFE-649), so the report job pushes the phone"}
domains/040-outlook.yml:
  - {"bws_outlook": "Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 12; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)"}
  - {"bws_settings": "Notion token from Bitwarden so this job can read the V7 settings page (LIFE-703; read only; if it fails the GitHub values stay as they are)"}
  - {"Join the tailnet as the ephemeral tag:v7-runner node": "LIFE-85 - join the tailnet as the ephemeral tag:v7-runner node (the store's Oracle fallback; the policy admits it only to Oracle TCP 22 and 47341; a failed join only means no fallback)"}
  - {"calsync": "Calendar sync (Outlook invites to Google; counts only; writes only when live; pages the phone when it has not worked for 3 hours)"}
  - {"Fail the job if any stage step failed": "A failed stage step makes this job red after every stage has run (LIFE-649), so the report job pushes the phone"}
domains/050-bills.yml:
  - {"bws_bills": "Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 12; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)"}
  - {"Join the tailnet as the ephemeral tag:v7-runner node": "LIFE-85 - join the tailnet as the ephemeral tag:v7-runner node (the store's Oracle fallback; the policy admits it only to Oracle TCP 22 and 47341; a failed join only means no fallback)"}
  - {"bws_runtime_config": "Runtime Configuration source ID from Bitwarden for the compare-only read (LIFE-858; read only, an address not a secret; if it fails the step runs exactly as before)"}
  - {"bpaid": "Bills Paid processor (before the snapshot; writes Notion only when live; counts only)"}
domains/050b-bills.yml:
  - {"bcard": "Bills card (saved snapshot only; writes only when live; a stale snapshot is shown as STALE, never as current)"}
  - {"Fail the job if any stage step failed": "A failed stage step makes this job red after every stage has run (LIFE-649), so the report job pushes the phone"}
domains/060-agenda.yml:
  - {"bws_agenda": "Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 12; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)"}
  - {"Join the tailnet as the ephemeral tag:v7-runner node": "LIFE-85 - join the tailnet as the ephemeral tag:v7-runner node (the store's Oracle fallback; the policy admits it only to Oracle TCP 22 and 47341; a failed join only means no fallback)"}
  - {"bws_runtime_config": "Runtime Configuration source ID from Bitwarden so the settings read uses the new source (LIFE-859; read only, an address not a secret; if it fails the step runs exactly as before)"}
domains/060b-agenda.yml:
  - {"Fail the job if any stage step failed": "A failed stage step makes this job red after every stage has run (LIFE-649), so the report job pushes the phone"}
domains/070-amazon.yml:
  - {"bws_amazon": "Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 4; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)"}
  - {"bws_runtime_config": "Runtime Configuration source ID from Bitwarden for the compare-only read (LIFE-858; read only, an address not a secret; if it fails the step runs exactly as before)"}
  - {"acard": "Amazon card (reads the canonical orders and, read-only, other stores' shipping mail; writes only when live; a failed sync is shown as DEGRADED)"}
domains/070b-amazon.yml:
  - {"Fail the job if any stage step failed": "A failed stage step makes this job red after every stage has run (LIFE-649), so the report job pushes the phone"}
domains/080-amazon_retention.yml:
  - {"bws_amazon_retention": "Load the migrated credentials from Bitwarden (EDGE-1.3, these 4 plus the 10 store names the interview_mail job already loads (LIFE-906, the checkpoint of what an old mail's read concluded); masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)"}
  - {"bws_settings": "Notion token from Bitwarden so this job can read the V7 settings page (LIFE-703; read only; if it fails the GitHub values stay as they are)"}
  - {"aretain": "Amazon retention (D139; mail older than 30 days to the Trash once its order is recorded; dry run unless live; counts only)"}
  - {"Fail the job if any stage step failed": "A failed stage step makes this job red after every stage has run (LIFE-649), so the report job pushes the phone"}
domains/090-mail.yml:
  - {"bws_mail": "Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 14; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)"}
  - {"Join the tailnet as the ephemeral tag:v7-runner node": "LIFE-85 - join the tailnet as the ephemeral tag:v7-runner node (the store's Oracle fallback; the policy admits it only to Oracle TCP 22 and 47341; a failed join only means no fallback)"}
  - {"mfile": "Physical Mail filing (LIFE-149; the vendor's no-reply notices marked read and moved to the Physical Mail label; nothing deleted; read-back; dry run unless live)"}
domains/090b-mail.yml:
  - {"bws_runtime_config": "Runtime Configuration source ID from Bitwarden so the settings read uses the new source (LIFE-859; read only, an address not a secret; if it fails the step runs exactly as before)"}
  - {"mcard": "Mail Alerts card (reads the stored state; writes only the Mail Alerts callout, with read-back; a failed ingest is shown as DEGRADED)"}
  - {"Fail the job if any stage step failed": "A failed stage step makes this job red after every stage has run (LIFE-649), so the report job pushes the phone"}
domains/100-hiring.yml:
  - {"bws_hiring": "Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 14; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)"}
  - {"Join the tailnet as the ephemeral tag:v7-runner node": "LIFE-85 - join the tailnet as the ephemeral tag:v7-runner node (the store's Oracle fallback; the policy admits it only to Oracle TCP 22 and 47341; a failed join only means no fallback)"}
  - {"bws_runtime_config": "Runtime Configuration source ID from Bitwarden so the settings read uses the new source (LIFE-859; read only, an address not a secret; if it fails the step runs exactly as before)"}
  - {"hiring": "Hiring Pipeline (Ledger, Notion pages and Calendar to the private state and the floating region; read-back and whole-page proof; a failed source is DEGRADED)"}
domains/100b-hiring.yml:
  - {"Fail the job if any stage step failed": "A failed stage step makes this job red after every stage has run (LIFE-649), so the report job pushes the phone"}
domains/110-megibow.yml:
  - {"bws_megibow": "Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 15; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)"}
  - {"Join the tailnet as the ephemeral tag:v7-runner node": "LIFE-85 - join the tailnet as the ephemeral tag:v7-runner node (the store's Oracle fallback; the policy admits it only to Oracle TCP 22 and 47341; a failed join only means no fallback)"}
  - {"bws_runtime_config": "Runtime Configuration source ID from Bitwarden so the settings read uses the new source (LIFE-859; read only, an address not a secret; if it fails the step runs exactly as before)"}
  - {"megibow": "MegIBOW (Gmail, Outlook and calendars to the Notion table; counts only; writes only when live; a failed source is DEGRADED)"}
domains/110b-megibow.yml:
  - {"Fail the job if any stage step failed": "A failed stage step makes this job red after every stage has run (LIFE-649), so the report job pushes the phone"}
domains/120-dcc.yml:
  - {"bws_dcc": "Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 2; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)"}
  - {"bws_runtime_config": "Runtime Configuration source ID from Bitwarden for the archive step (LIFE-933; read only, an address not a secret; if it fails the archive step finds no page and writes nothing)"}
  - {"dcccard": "Daily Command Center (rules over the cards' first lines; writes only its own callout when live; every other region proven unchanged)"}
  - {"archive": "Weekly Reports Archive (LIFE-933; the first run at or after 6 PM CT freezes one static Daily Report snapshot into the week's archive page and reads it back; Sunday also freezes the Notes, Monday resets them only after the snapshot re-verifies; the existing Notion token only)"}
  - {"Fail the job if any stage step failed": "A failed stage step makes this job red after every stage has run (LIFE-649), so the report job pushes the phone"}
domains/125-weekly_review.yml:
  - {"bws_weekly_review": "Load the Weekly Review credentials from Bitwarden (exactly these 4, all already used by other jobs; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)"}
  - {"bws_runtime_config": "Runtime Configuration source ID from Bitwarden for the settings read (LIFE-859; read only, an address not a secret; if it fails the stage finds no settings and writes nothing)"}
  - {"Join the tailnet as an ephemeral tag:v7-runner node": "Join the tailnet as an ephemeral tag:v7-runner node (the tailnet policy admits it only to Oracle TCP 47341; a failed join only means the Drive lane shows Degraded)"}
  - {"weeklyreview": "Weekly LIFE OS Review (LIFE-945; off unless WEEKLY_REVIEW is on; the first run at or after Friday 10 PM CT makes that week's one Weekly Reviews row from six read-only lanes, sets Status Generated, moves Current and the one pointer line; Reviewed and Applied are never written)"}
  - {"Fail the job if any stage step failed": "A failed stage step makes this job red after every stage has run (LIFE-649), so the report job pushes the phone"}
domains/130-recruiters.yml:
  - {"bws_recruiters": "Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 15; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)"}
  - {"Join the tailnet as the ephemeral tag:v7-runner node": "LIFE-85 - join the tailnet as the ephemeral tag:v7-runner node (the store's Oracle fallback; the policy admits it only to Oracle TCP 22 and 47341; a failed join only means no fallback)"}
  - {"bws_runtime_config": "Runtime Configuration source ID from Bitwarden for the compare-only read (LIFE-858; read only, an address not a secret; if it fails the step runs exactly as before)"}
domains/130b-recruiters.yml:
  - {"routreach": "Recruiter Outreach (LIFE-20; the Daily Report's one Recruiter Outreach table from the Recruiters data source, after the Recruiters stage; writes only when live AND the repo variable RECRUITER_OUTREACH is on; read-back and whole-page proof)"}
  - {"jpoutreach": "Job-page outreach (LIFE-10; the outreach table on each Job Ledger job page from Mark as Sent; writes only when live AND the repo variable JOB_PAGE_OUTREACH is on; page proof and read-back)"}
  - {"Fail the job if any stage step failed": "A failed stage step makes this job red after every stage has run (LIFE-649), so the report job pushes the phone"}
domains/135-network_surface.yml:
  - {"bws_network_surface": "Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 18; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)"}
  - {"Join the tailnet as the ephemeral tag:v7-runner node": "LIFE-85 - join the tailnet as the ephemeral tag:v7-runner node (the store's Oracle fallback and the Cloud Fit request; the policy admits it only to Oracle; a failed join only means no fallback)"}
  - {"bws_runtime_config": "Runtime Configuration source ID from Bitwarden so the settings read uses the new source (LIFE-859; read only, an address not a secret; if it fails the step runs exactly as before)"}
domains/135b-network_surface.yml:
  - {"network_surface": "Step 7c - Network Leads blocks on Ledger pages (NET-2.3; 41 pages a run, rotating; moved from the hourly finish job by LIFE-856, it runs beside the after-tick domains work; a failure fails this job and the report job pushes once)"}
  - {"Fail the job if any stage step failed": "A failed stage step makes this job red after every stage has run (LIFE-649), so the report job pushes the phone"}
domains/136-fit_cloud_backlog.yml:
  - {"bws_fit_cloud_backlog": "Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 16; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)"}
  - {"Join the tailnet as the ephemeral tag:v7-runner node": "LIFE-85 - join the tailnet as the ephemeral tag:v7-runner node (the store's Oracle fallback and the Cloud Fit request; the policy admits it only to Oracle; a failed join only means no fallback)"}
  - {"bws_runtime_config": "Runtime Configuration source ID from Bitwarden so the settings read uses the new source (LIFE-859; read only, an address not a secret; if it fails the step runs exactly as before)"}
domains/136b-fit_cloud_backlog.yml:
  - {"fit_cloud_backlog": "Step 6a2 - Cloud Fit backlog batch (LIFE-41 D219; after each tick when V7_CLOUD_FIT_SCHEDULED is set; moved from the hourly finish job, LIFE-856; one Oracle request at a time)"}
  - {"Fail the job if any stage step failed": "A failed stage step makes this job red after every stage has run (LIFE-649), so the report job pushes the phone"}
domains/137-last_seen_purge.yml:
  - {"bws_last_seen_purge": "Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 14; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)"}
  - {"Join the tailnet as the ephemeral tag:v7-runner node": "LIFE-85 - join the tailnet as the ephemeral tag:v7-runner node (the store's Oracle fallback and the Cloud Fit request; the policy admits it only to Oracle; a failed join only means no fallback)"}
  - {"bws_runtime_config": "Runtime Configuration source ID from Bitwarden so the settings read uses the new source (LIFE-859; read only, an address not a secret; if it fails the step runs exactly as before)"}
domains/137b-last_seen_purge.yml:
  - {"sync_seen": "Step 8 - Last Seen sync (daily; moved from the hourly finish job by LIFE-856, it runs beside the after-tick domains work)"}
  - {"purge": "Step 8b - retention purge (about weekly and catching up (the stage decides when it is due); moved from the hourly finish job by LIFE-856; pushes its own result to the phone, counts and fixed codes only)"}
  - {"Fail the job if any stage step failed": "A failed stage step makes this job red after every stage has run (LIFE-649), so the report job pushes the phone"}
domains/140-hiring_outcomes.yml:
  - {"bws_hiring_outcomes": "Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 12; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)"}
  - {"bws_settings": "Notion token from Bitwarden so this job can read the V7 settings page (LIFE-703; read only; if it fails the GitHub values stay as they are)"}
  - {"Join the tailnet as the ephemeral tag:v7-runner node": "LIFE-85 - join the tailnet as the ephemeral tag:v7-runner node (the store's Oracle fallback; the policy admits it only to Oracle TCP 22 and 47341; a failed join only means no fallback)"}
  - {"houtcomes": "Hiring outcome mail (D190; read-only Gmail and Outlook for the companies in the Hiring Pipeline, rejection or offer wording only; due every 12 hours; counts only)"}
domains/140b-hiring_outcomes.yml:
  - {"Fail the job if any stage step failed": "A failed stage step makes this job red after every stage has run (LIFE-649), so the report job pushes the phone"}
domains/145-interview_mail.yml:
  - {"bws_interview_mail": "Load the migrated credentials from Bitwarden (the same names the interview job loads, only the 16 a mail read needs; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)"}
  - {"Join the tailnet as the ephemeral tag:v7-runner node": "LIFE-85 - join the tailnet as the ephemeral tag:v7-runner node (the store's Oracle fallback; the policy admits it only to Oracle TCP 22 and 47341; a failed join only means no fallback)"}
  - {"interview_mail": "Interview OS mail, read early (LIFE-894; read only - Gmail and Outlook into the private store's snapshot table for the late Interview job; counts and fixed codes only)"}
  - {"Fail the job if any stage step failed": "A failed stage step makes this job red after every stage has run (LIFE-649), so the report job pushes the phone"}
domains/150-interview.yml:
  - {"bws_interview": "Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 16; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)"}
  - {"Join the tailnet as the ephemeral tag:v7-runner node": "LIFE-85 - join the tailnet as the ephemeral tag:v7-runner node (the store's Oracle fallback; the policy admits it only to Oracle TCP 22 and 47341; a failed join only means no fallback)"}
  - {"bws_runtime_config": "Runtime Configuration source ID from Bitwarden for the compare-only read (LIFE-858; read only, an address not a secret; if it fails the step runs exactly as before)"}
domains/150b-interview.yml:
  - {"interview": "Interview OS (LIFE-88; V7 is the only Interview OS writer - scheduling requests in Gmail and Outlook for jobs Jim applied to, accepted Calendar rounds, and the refresh of machine pages from the Ledger and each page's own identity; a dry run unless INTERVIEW_OS_WRITER is v7)"}
  - {"Fail the job if any stage step failed": "A failed stage step makes this job red after every stage has run (LIFE-649), so the report job pushes the phone"}
domains/160-imessage.yml:
  - {"bws_imessage": "Load the iMessage alert credentials from Bitwarden (exactly these 14; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)"}
  - {"Join the tailnet as an ephemeral tag:v7-runner node": "Join the tailnet as an ephemeral tag:v7-runner node (the tailnet policy admits it only to Oracle TCP 47341)"}
  - {"imsg": "iMessage urgent alerts (metadata only from Oracle; private alert state; counts-only push)"}
  - {"bws_runtime_config": "Runtime Configuration source ID from Bitwarden so the settings read uses the new source (LIFE-859; read only, an address not a secret; if it fails the step runs exactly as before)"}
domains/160b-imessage.yml:
  - {"comms": "Communications card, Messages row (7-day unread count and latest sender; counts only in the log; writes only when live)"}
  - {"Fail the job if any stage step failed": "A failed stage step makes this job red after every stage has run (LIFE-649), so the report job pushes the phone"}
domains/170-granola.yml:
  - {"bws_granola": "Load the Granola credentials from Bitwarden (exactly these 12; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)"}
  - {"bws_settings": "Notion token from Bitwarden so this job can read the V7 settings page (LIFE-703; read only; if it fails the GitHub values stay as they are)"}
  - {"Join the tailnet as an ephemeral tag:v7-runner node": "Join the tailnet as an ephemeral tag:v7-runner node (the tailnet policy admits it only to Oracle TCP 22 and 47341)"}
  - {"gran": "Granola auto (every meeting not yet carried; counts and fixed codes only; writes only when live and GRANOLA_AUTO is on)"}
domains/170b-granola.yml:
  - {"Granola auto stopped - fail this job": "Granola auto stopped - fail this job (LIFE-312) so the run is red and the report job pushes the phone"}
domains/180-report.yml:
  - {"Bitwarden helper from a saved, fingerprint-checked copy": "Bitwarden helper from a saved, fingerprint-checked copy (LIFE-406; downloads, with a long retry, only when no saved copy exists)"}
  - {"bws_report": "Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 1; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)"}
domains/190-chain.yml:
  - {"Chain receipt - Jobs, career and platform clocks": "The chain receipt - Jobs, career and full-platform clocks for this tick (counts, times and fixed codes only; never fails the run)"}
hourly/010-prep.yml:
  - {"Cloud Fit backlog runs alone": "Cloud Fit backlog runs alone (LIFE-41 D219) - cloud_backlog with any other action input fails here, before any credential or stage"}
  - {"Bitwarden helper from a saved, fingerprint-checked copy": "Bitwarden helper from a saved, fingerprint-checked copy (LIFE-406; downloads, with a long retry, only when no saved copy exists)"}
  - {"bws_prep": "Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 13; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)"}
  - {"pipeline": "Pipeline decision (LIFE-699; a live tick only on a scheduled run or a manual tick, and only while the Bitwarden switch V7_PIPELINE is true; an unreadable switch parks the tick, D208)"}
  - {"Join the tailnet as the ephemeral tag:v7-runner node": "LIFE-85 - join the tailnet as the ephemeral tag:v7-runner node (the store's Oracle fallback; the policy admits it only to Oracle TCP 22 and 47341; a failed join only means no fallback)"}
hourly/010b-prep.yml:
  - {"Gate - skip a run when another tick started recently": "Gate - skip a scheduled or tick run when another tick started in the last 50 minutes (manual runs do not count)"}
  - {"Start the early domains run now": "LIFE-775 - start the early domains run now (this tick passed its gate; every domain job that reads nothing the tick writes runs while the tick runs; the run that starts when the tick finishes does megibow, interview and granola, and every job if this dispatch fails, so a failure here costs only the time it saves; LIFE-1112 - the same step starts the once-a-day Fit profile sync, which replaced profile-sync's workflow_run trigger and its 24 skipped runs a day)"}
hourly/020-unit-tests.yml:
  - {"testgate": "Unit-test gate (LIFE-570; fail closed - the tests are skipped only when pr-tests is green on this exact commit)"}
  - {"Test-only dependency": "Test-only dependency (PyYAML, for the workflow contract tests; skipped if unavailable)"}
hourly/030-jobright.yml:
  - {"bws_jobright": "Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 15; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)"}
  - {"Join the tailnet as the ephemeral tag:v7-runner node": "LIFE-85 - join the tailnet as the ephemeral tag:v7-runner node (the store's Oracle fallback; the policy admits it only to Oracle TCP 22 and 47341; a failed join only means no fallback)"}
  - {"jobright_browser": "Browser install for the Jobright resolver (LIFE-604 item 13; the same shared step the finish job uses)"}
  - {"bws_runtime_config": "Runtime Configuration source ID from Bitwarden so the settings read uses the new source (LIFE-859; read only, an address not a secret; if it fails the step runs exactly as before)"}
hourly/040-linkedin.yml:
  - {"bws_linkedin": "Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 15; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)"}
  - {"Join the tailnet as the ephemeral tag:v7-runner node": "LIFE-85 - join the tailnet as the ephemeral tag:v7-runner node (the store's Oracle fallback; the policy admits it only to Oracle TCP 22 and 47341; a failed join only means no fallback)"}
  - {"bws_runtime_config": "Runtime Configuration source ID from Bitwarden so the settings read uses the new source (LIFE-859; read only, an address not a secret; if it fails the step runs exactly as before)"}
hourly/040b-linkedin.yml:
  - {"linkedin_search": "Step 5a - LinkedIn job search (guest, after the resolver; the same rows as the job alerts, D203)"}
hourly/050-lensa.yml:
  - {"bws_lensa": "Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 15; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)"}
  - {"Join the tailnet as the ephemeral tag:v7-runner node": "LIFE-85 - join the tailnet as the ephemeral tag:v7-runner node (the store's Oracle fallback; the policy admits it only to Oracle TCP 22 and 47341; a failed join only means no fallback)"}
  - {"bws_runtime_config": "Runtime Configuration source ID from Bitwarden so the settings read uses the new source (LIFE-859; read only, an address not a secret; if it fails the step runs exactly as before)"}
  - {"discover": "Step 5f - Scale-Up sponsors with no job board - find their jobs by web search (the job keeps its id `lensa`; Lensa itself is retired, D201)"}
hourly/060-finish.yml:
  - {'Bitwarden helper from a saved, fingerprint-checked copy': 'Bitwarden helper from a saved, fingerprint-checked copy (LIFE-406; downloads, with a long retry, only when no saved copy exists)'}
  - {bws_finish: 'Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 21, the last 3 used only by the cloud-Fit shadow, D214; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)'}
  - {Plain switches from Bitwarden: 'Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)'}
  - {Join the tailnet (Cloud-Fit shadow only): 'Cloud-Fit shadow only (D214, G6) - join the tailnet as the existing ephemeral tag:v7-runner node (the tailnet policy admits it only to Oracle TCP 47341)'}
  - {browser: 'Browser install (LIFE-573, LIFE-576, LIFE-604 item 13; the one shared step in .github/actions/browser, its own timed step with one log line naming the path)'}
  - {bws_runtime_config: 'Runtime Configuration source ID from Bitwarden for the compare-only read (LIFE-858; read only, an address not a secret; if it fails the step runs exactly as before)'}
hourly/060b-finish.yml:
  - {tick: 'Jobs tick - the whole chain in one process, fast path first, one store tunnel (LIFE-76 PR 4b, D208)'}
  - {Stage timing receipt: 'Stage timing receipt (LIFE-855; the tick''s stage_timing lines, names and numbers only, kept 14 days; the pinned upload action, no new permission)'}
hourly/060c-finish.yml:
  - {alerts: 'Alerts - detect, dedupe and push to the phone (counts only; a failure is the `alerts` lane (LIFE-653), so the run ends red and the report job pushes once)'}
hourly/061-manual_acquire.yml:
  - {'Bitwarden helper from a saved, fingerprint-checked copy': 'Bitwarden helper from a saved, fingerprint-checked copy (LIFE-406; downloads, with a long retry, only when no saved copy exists)'}
  - {bws_finish: 'Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 21, the last 3 used only by the cloud-Fit shadow, D214; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)'}
  - {Plain switches from Bitwarden: 'Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)'}
  - {Join the tailnet (Cloud-Fit shadow only): 'Cloud-Fit shadow only (D214, G6) - join the tailnet as the existing ephemeral tag:v7-runner node (the tailnet policy admits it only to Oracle TCP 47341)'}
  - {bws_runtime_config: 'Runtime Configuration source ID from Bitwarden for the compare-only read (LIFE-858; read only, an address not a secret; if it fails the step runs exactly as before)'}
hourly/062-manual_fit.yml:
  - {'Bitwarden helper from a saved, fingerprint-checked copy': 'Bitwarden helper from a saved, fingerprint-checked copy (LIFE-406; downloads, with a long retry, only when no saved copy exists)'}
  - {bws_finish: 'Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 21, the last 3 used only by the cloud-Fit shadow, D214; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)'}
  - {Plain switches from Bitwarden: 'Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)'}
  - {Join the tailnet (Cloud-Fit shadow only): 'Cloud-Fit shadow only (D214, G6) - join the tailnet as the existing ephemeral tag:v7-runner node (the tailnet policy admits it only to Oracle TCP 47341)'}
  - {bws_runtime_config: 'Runtime Configuration source ID from Bitwarden for the compare-only read (LIFE-858; read only, an address not a secret; if it fails the step runs exactly as before)'}
hourly/062c-manual_fit.yml:
  - {fit_cloud_backlog: Step 6a2 - Cloud Fit backlog batch (LIFE-41 D219; manual dispatch only here (the scheduled batch after each tick runs in domains.yml since LIFE-856); one Oracle request at a time)}
hourly/063-manual_publish.yml:
  - {'Bitwarden helper from a saved, fingerprint-checked copy': 'Bitwarden helper from a saved, fingerprint-checked copy (LIFE-406; downloads, with a long retry, only when no saved copy exists)'}
  - {bws_finish: 'Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 21, the last 3 used only by the cloud-Fit shadow, D214; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)'}
  - {Plain switches from Bitwarden: 'Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)'}
  - {Join the tailnet (Cloud-Fit shadow only): 'Cloud-Fit shadow only (D214, G6) - join the tailnet as the existing ephemeral tag:v7-runner node (the tailnet policy admits it only to Oracle TCP 47341)'}
  - {bws_runtime_config: 'Runtime Configuration source ID from Bitwarden for the compare-only read (LIFE-858; read only, an address not a secret; if it fails the step runs exactly as before)'}
hourly/063b-manual_publish.yml:
  - {holds: Step 7a - exclude jobs that have sat on HOLD for 7 days (so their newsletter mail can close)}
hourly/064-manual_scaleup.yml:
  - {'Bitwarden helper from a saved, fingerprint-checked copy': 'Bitwarden helper from a saved, fingerprint-checked copy (LIFE-406; downloads, with a long retry, only when no saved copy exists)'}
  - {bws_finish: 'Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 21, the last 3 used only by the cloud-Fit shadow, D214; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)'}
  - {Plain switches from Bitwarden: 'Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)'}
  - {Join the tailnet (Cloud-Fit shadow only): 'Cloud-Fit shadow only (D214, G6) - join the tailnet as the existing ephemeral tag:v7-runner node (the tailnet policy admits it only to Oracle TCP 47341)'}
  - {bws_runtime_config: 'Runtime Configuration source ID from Bitwarden for the compare-only read (LIFE-858; read only, an address not a secret; if it fails the step runs exactly as before)'}
hourly/064b-manual_scaleup.yml:
  - {titlewatch: 'Step 5d - Scale-Up title watch (roles a company''s own site lists but its board listing does not carry; free search, found roles arrive as Review)'}
hourly/065-manual_reports.yml:
  - {'Bitwarden helper from a saved, fingerprint-checked copy': 'Bitwarden helper from a saved, fingerprint-checked copy (LIFE-406; downloads, with a long retry, only when no saved copy exists)'}
  - {bws_finish: 'Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 21, the last 3 used only by the cloud-Fit shadow, D214; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)'}
  - {Plain switches from Bitwarden: 'Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)'}
  - {Join the tailnet (Cloud-Fit shadow only): 'Cloud-Fit shadow only (D214, G6) - join the tailnet as the existing ephemeral tag:v7-runner node (the tailnet policy admits it only to Oracle TCP 47341)'}
  - {bws_runtime_config: 'Runtime Configuration source ID from Bitwarden for the compare-only read (LIFE-858; read only, an address not a secret; if it fails the step runs exactly as before)'}
hourly/065b-manual_reports.yml:
  - {explain: 'Explain (dispatch only; report = company names; counts and short hashes only in the log, nothing written)'}
hourly/065c-manual_reports.yml:
  - {boardcheck: 'Board check (dispatch only; report = board:<companies>; one private Notion page, counts only in the log)'}
hourly/066-manual_maintenance.yml:
  - {'Bitwarden helper from a saved, fingerprint-checked copy': 'Bitwarden helper from a saved, fingerprint-checked copy (LIFE-406; downloads, with a long retry, only when no saved copy exists)'}
  - {bws_finish: 'Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 21, the last 3 used only by the cloud-Fit shadow, D214; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)'}
  - {Plain switches from Bitwarden: 'Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)'}
  - {Join the tailnet (Cloud-Fit shadow only): 'Cloud-Fit shadow only (D214, G6) - join the tailnet as the existing ephemeral tag:v7-runner node (the tailnet policy admits it only to Oracle TCP 47341)'}
  - {bws_runtime_config: 'Runtime Configuration source ID from Bitwarden for the compare-only read (LIFE-858; read only, an address not a secret; if it fails the step runs exactly as before)'}
hourly/066b-manual_maintenance.yml:
  - {sync_seen: 'Step 8 - Last Seen sync (daily; manual maintenance dispatch only here, the tick''s run is in domains.yml since LIFE-856)'}
  - {purge: 'Step 8b - retention purge (manual maintenance dispatch only here, the tick''s run is in domains.yml since LIFE-856; about weekly and catching up (the stage decides when it is due); pushes its own result to the phone, counts and fixed codes only)'}
hourly/070-interview.yml:
  - {"bws_interview": "Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 3, the Interview token and (LIFE-699) the two private acceptance cases that only the manual acceptance steps use; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)"}
  - {"bws_runtime_config": "Runtime Configuration source ID from Bitwarden so the settings read uses the new source (LIFE-859; read only, an address not a secret; if it fails the step runs exactly as before)"}
hourly/060-finish.yml:
  - {'Bitwarden helper from a saved, fingerprint-checked copy': 'Bitwarden helper from a saved, fingerprint-checked copy (LIFE-406; downloads, with a long retry, only when no saved copy exists)'}
  - {bws_finish: 'Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 21, the last 3 used only by the cloud-Fit shadow, D214; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)'}
  - {Plain switches from Bitwarden: 'Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)'}
  - {Join the tailnet (Cloud-Fit shadow only): 'Cloud-Fit shadow only (D214, G6) - join the tailnet as the existing ephemeral tag:v7-runner node (the tailnet policy admits it only to Oracle TCP 47341)'}
  - {browser: 'Browser install (LIFE-573, LIFE-576, LIFE-604 item 13; the one shared step in .github/actions/browser, its own timed step with one log line naming the path)'}
  - {bws_runtime_config: 'Runtime Configuration source ID from Bitwarden for the compare-only read (LIFE-858; read only, an address not a secret; if it fails the step runs exactly as before)'}
hourly/060b-finish.yml:
  - {tick: 'Jobs tick - the whole chain in one process, fast path first, one store tunnel (LIFE-76 PR 4b, D208)'}
  - {Stage timing receipt: 'Stage timing receipt (LIFE-855; the tick''s stage_timing lines, names and numbers only, kept 14 days; the pinned upload action, no new permission)'}
hourly/060c-finish.yml:
  - {alerts: 'Alerts - detect, dedupe and push to the phone (counts only; a failure is the `alerts` lane (LIFE-653), so the run ends red and the report job pushes once)'}
hourly/061-manual_acquire.yml:
  - {'Bitwarden helper from a saved, fingerprint-checked copy': 'Bitwarden helper from a saved, fingerprint-checked copy (LIFE-406; downloads, with a long retry, only when no saved copy exists)'}
  - {bws_finish: 'Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 21, the last 3 used only by the cloud-Fit shadow, D214; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)'}
  - {Plain switches from Bitwarden: 'Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)'}
  - {Join the tailnet (Cloud-Fit shadow only): 'Cloud-Fit shadow only (D214, G6) - join the tailnet as the existing ephemeral tag:v7-runner node (the tailnet policy admits it only to Oracle TCP 47341)'}
  - {bws_runtime_config: 'Runtime Configuration source ID from Bitwarden for the compare-only read (LIFE-858; read only, an address not a secret; if it fails the step runs exactly as before)'}
hourly/062-manual_fit.yml:
  - {'Bitwarden helper from a saved, fingerprint-checked copy': 'Bitwarden helper from a saved, fingerprint-checked copy (LIFE-406; downloads, with a long retry, only when no saved copy exists)'}
  - {bws_finish: 'Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 21, the last 3 used only by the cloud-Fit shadow, D214; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)'}
  - {Plain switches from Bitwarden: 'Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)'}
  - {Join the tailnet (Cloud-Fit shadow only): 'Cloud-Fit shadow only (D214, G6) - join the tailnet as the existing ephemeral tag:v7-runner node (the tailnet policy admits it only to Oracle TCP 47341)'}
  - {bws_runtime_config: 'Runtime Configuration source ID from Bitwarden for the compare-only read (LIFE-858; read only, an address not a secret; if it fails the step runs exactly as before)'}
hourly/062c-manual_fit.yml:
  - {fit_cloud_backlog: Step 6a2 - Cloud Fit backlog batch (LIFE-41 D219; manual dispatch only here (the scheduled batch after each tick runs in domains.yml since LIFE-856); one Oracle request at a time)}
hourly/063-manual_publish.yml:
  - {'Bitwarden helper from a saved, fingerprint-checked copy': 'Bitwarden helper from a saved, fingerprint-checked copy (LIFE-406; downloads, with a long retry, only when no saved copy exists)'}
  - {bws_finish: 'Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 21, the last 3 used only by the cloud-Fit shadow, D214; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)'}
  - {Plain switches from Bitwarden: 'Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)'}
  - {Join the tailnet (Cloud-Fit shadow only): 'Cloud-Fit shadow only (D214, G6) - join the tailnet as the existing ephemeral tag:v7-runner node (the tailnet policy admits it only to Oracle TCP 47341)'}
  - {bws_runtime_config: 'Runtime Configuration source ID from Bitwarden for the compare-only read (LIFE-858; read only, an address not a secret; if it fails the step runs exactly as before)'}
hourly/063b-manual_publish.yml:
  - {holds: Step 7a - exclude jobs that have sat on HOLD for 7 days (so their newsletter mail can close)}
hourly/064-manual_scaleup.yml:
  - {'Bitwarden helper from a saved, fingerprint-checked copy': 'Bitwarden helper from a saved, fingerprint-checked copy (LIFE-406; downloads, with a long retry, only when no saved copy exists)'}
  - {bws_finish: 'Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 21, the last 3 used only by the cloud-Fit shadow, D214; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)'}
  - {Plain switches from Bitwarden: 'Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)'}
  - {Join the tailnet (Cloud-Fit shadow only): 'Cloud-Fit shadow only (D214, G6) - join the tailnet as the existing ephemeral tag:v7-runner node (the tailnet policy admits it only to Oracle TCP 47341)'}
  - {bws_runtime_config: 'Runtime Configuration source ID from Bitwarden for the compare-only read (LIFE-858; read only, an address not a secret; if it fails the step runs exactly as before)'}
hourly/064b-manual_scaleup.yml:
  - {titlewatch: 'Step 5d - Scale-Up title watch (roles a company''s own site lists but its board listing does not carry; free search, found roles arrive as Review)'}
hourly/065-manual_reports.yml:
  - {'Bitwarden helper from a saved, fingerprint-checked copy': 'Bitwarden helper from a saved, fingerprint-checked copy (LIFE-406; downloads, with a long retry, only when no saved copy exists)'}
  - {bws_finish: 'Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 21, the last 3 used only by the cloud-Fit shadow, D214; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)'}
  - {Plain switches from Bitwarden: 'Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)'}
  - {Join the tailnet (Cloud-Fit shadow only): 'Cloud-Fit shadow only (D214, G6) - join the tailnet as the existing ephemeral tag:v7-runner node (the tailnet policy admits it only to Oracle TCP 47341)'}
  - {bws_runtime_config: 'Runtime Configuration source ID from Bitwarden for the compare-only read (LIFE-858; read only, an address not a secret; if it fails the step runs exactly as before)'}
hourly/065b-manual_reports.yml:
  - {explain: 'Explain (dispatch only; report = company names; counts and short hashes only in the log, nothing written)'}
hourly/065c-manual_reports.yml:
  - {boardcheck: 'Board check (dispatch only; report = board:<companies>; one private Notion page, counts only in the log)'}
hourly/066-manual_maintenance.yml:
  - {'Bitwarden helper from a saved, fingerprint-checked copy': 'Bitwarden helper from a saved, fingerprint-checked copy (LIFE-406; downloads, with a long retry, only when no saved copy exists)'}
  - {bws_finish: 'Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 21, the last 3 used only by the cloud-Fit shadow, D214; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)'}
  - {Plain switches from Bitwarden: 'Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)'}
  - {Join the tailnet (Cloud-Fit shadow only): 'Cloud-Fit shadow only (D214, G6) - join the tailnet as the existing ephemeral tag:v7-runner node (the tailnet policy admits it only to Oracle TCP 47341)'}
  - {bws_runtime_config: 'Runtime Configuration source ID from Bitwarden for the compare-only read (LIFE-858; read only, an address not a secret; if it fails the step runs exactly as before)'}
hourly/066b-manual_maintenance.yml:
  - {sync_seen: 'Step 8 - Last Seen sync (daily; manual maintenance dispatch only here, the tick''s run is in domains.yml since LIFE-856)'}
  - {purge: 'Step 8b - retention purge (manual maintenance dispatch only here, the tick''s run is in domains.yml since LIFE-856; about weekly and catching up (the stage decides when it is due); pushes its own result to the phone, counts and fixed codes only)'}
hourly/070b-interview.yml:
  - {"iaccneg": "Interview private acceptance - negative case (always a dry run; skipped when its secret is empty)"}
hourly/080-report.yml:
  - {"Bitwarden helper from a saved, fingerprint-checked copy": "Bitwarden helper from a saved, fingerprint-checked copy (LIFE-406; downloads, with a long retry, only when no saved copy exists)"}
  - {"bws_report": "Load the migrated credentials from Bitwarden (EDGE-1.3, exactly these 1; masked step outputs only, nothing exported job-wide; the job fails if retrieval fails, no fallback)"}
  - {"Plain switches from Bitwarden": "Plain switches from Bitwarden (LIFE-704; read WITHOUT masking, validated; fixed fail modes - dry run, cloud fit off, alerts on, port fails - names and codes only)"}
```
