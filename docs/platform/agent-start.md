# Agent window documentation route

This file only routes readers to the current topic contracts.

- [Starting and stopping a window](../agent/start.md)
- [Session state and replies](../agent/sessions.md)
- [Names and signatures](../agent/windows.md)
- [Buzz updates and handoffs](../agent/buzz.md)
- [Concord overlap notes](../agent/concord.md)
- [Tool selection](../agent/tool-order.md)
- [Mac and edge operations](../agent/edge.md)
- A started Orca agent opens as an Orca chat: no command allowlist or Codex sandbox applies to it; the token guard does. Orca has no stop for a chat, so cancel ends its processes. `touch ~/.lifeos/agent-start/ORCA_TERMINAL` goes back to terminal tabs; the wrappers below serve those, and in a chat take the worktree from the folder they run in. In an Orca Codex chat a PreToolUse hook (`tools/codex_deny.py`) refuses what `.claude/settings.json` denies; trust it once with `/hooks`.
- **Checkout before every task (LIFE-1333, Jim, Dec 16 2026, Jira comment 19146).** Before `start-agent` hands a task to a live window it makes that window's checkout for the ticket ready (`mac_checkout.py`): its registered checkout for the ticket, else its own clean, pushed folder switched in place to `life/<ticket>/<name>` (old branch kept), else a new worktree `.claude/worktrees/<name>-<ticket>`; hooks installed, registry file written last, a branch held by another folder never taken (`-2`, `-3`). The task then names the checkout. When none can be made, the task goes to another live window that already has one (`rerouted_from <name> <why>`), else `refused no_checkout` (exit 18). A window working on another ticket is never touched. Proof: `python3 tools/dispatch_window_check.py --ticket LIFE-nnn` sends one read-only task to every live Orca and VS Code window through the gateway and fails unless each starts work.
- A started Orca Codex window can run `~/.lifeos/bin/lifeos-git push` with no arguments to push only its registered branch to `origin` (it drops `GIT_PAGER` and refuses any other `GIT_*` variable); creating a pull request remains outside this route.
- It can run `~/.lifeos/bin/lifeos-test` (no arguments) to run the full suite, boxed by the wrapper: loopback only, writes to its worktree and temp, no credential folders, Keychain or app launch.
- It can run `~/.lifeos/bin/lifeos-pr` (no arguments) to open one PR from its registered `life/LIFE-nnn/<agent>` branch to `main`; the wrapper refuses other branches and accepts only the latest commit message as its title and body source.

Historical dated and ticket-specific notes from the former contract are in [the documentation changelog](../changelog.md#life-1299-contract-split-source-notes).
