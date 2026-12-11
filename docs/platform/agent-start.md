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
- A started Orca Codex window can run `~/.lifeos/bin/lifeos-git push` with no arguments to push only its registered branch to `origin` (it drops `GIT_PAGER` and refuses any other `GIT_*` variable); creating a pull request remains outside this route.
- It can run `~/.lifeos/bin/lifeos-test` (no arguments) to run the full suite, boxed by the wrapper: loopback only, writes to its worktree and temp, no credential folders, Keychain or app launch.
- It can run `~/.lifeos/bin/lifeos-pr` (no arguments) to open one PR from its registered `life/LIFE-nnn/<agent>` branch to `main`; the wrapper refuses other branches and accepts only the latest commit message as its title and body source.

Historical dated and ticket-specific notes from the former contract are in [the documentation changelog](../changelog.md#life-1299-contract-split-source-notes).
