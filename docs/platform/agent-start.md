# Agent window documentation route

This file only routes readers to the current topic contracts.

- [Starting and stopping a window](../agent/start.md)
- [Session state and replies](../agent/sessions.md)
- [Names and signatures](../agent/windows.md)
- [Buzz updates and handoffs](../agent/buzz.md)
- [Concord overlap notes](../agent/concord.md)
- [Tool selection](../agent/tool-order.md)
- [Mac and edge operations](../agent/edge.md)
- Naming, starting, tasks, replies and cancel are one file: life-os-v8, `connector/agents.py`. A task for ORCA-CC5 or ORCA-CX5 opens its chat when it is closed; a VS Code or Claude app chat is opened by Jim.
- An agent works in its own git worktree of the repository its task names.
- A started Orca Codex window can run `~/.lifeos/bin/lifeos-git push` with no arguments to push only its registered branch to `origin` (it drops `GIT_PAGER` and refuses any other `GIT_*` variable); creating a pull request remains outside this route.
- It can run `~/.lifeos/bin/lifeos-test` (no arguments) to run the full suite, boxed by the wrapper: loopback only, writes to its worktree and temp, no credential folders, Keychain or app launch.
- It can run `~/.lifeos/bin/lifeos-pr` (no arguments) to open one PR from its registered `life/LIFE-nnn/<agent>` branch to `main`; the wrapper refuses other branches and accepts only the latest commit message as its title and body source.

Historical dated and ticket-specific notes from the former contract are in [the documentation changelog](../changelog.md#life-1299-contract-split-source-notes).
