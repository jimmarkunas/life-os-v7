# Window names, signing and crossing

Read when: you start a session, sign something for others, or meet a ticket another window holds. Index: [agent-reference.md](../agent-reference.md).

- Every Claude Code or Codex window is named by where it runs: `<PLACE>-<PROG><N>`. PLACE is `ORCA` (Orca), `APP` (the Claude Mac app) or `VSC` (VS Code). PROG is `CC` (Claude Code) or `CX` (Codex). N is 1 to 99, given by LIFE OS and never picked by hand (`ORCA-CC1`, `APP-CC2`, `VSC-CX1`). <!-- rule:window-names -->
- First command of every session: `sh tools/agent_name.sh`. It prints your name. On UNKNOWN run `sh tools/agent_name.sh --register` (it takes the next free name for your place and program), then the command again. A name in Chat's start prompt is the same name.
- Use the name in every signature, claim and `Agent:` trailer for the whole session. Both the Mac and Oracle are reachable from any window: the name says where the window runs, not what it may touch.
- Sign every Buzz post, Jira comment, PR body and anything else you write for others with your full name, for example `— ORCA-CC1` or `— APP-CC2`. A claim comment starts `Claimed by ORCA-CC1`.
- A ticket In Progress claimed by another window is theirs: do not comment on, build, deploy or move it. A ticket whose `Executing agent:` names a window is only for that window; any other value means first to claim.
- Chat orchestrators are named by slot, with a CHAT prefix (Jim, Dec 8 2026): `CHAT-CL1` is the Claude chat (claude.ai or the Claude app; before, "Claude Chat Web") and `CHAT-GPT1` is the ChatGPT chat. Both are addressable Buzz recipients; `Claude-Chat`, `ChatGPT-Chat` and `chatgpt` stay as aliases. Chats hold no claims. "CC" always means Claude Code.
- The old names (OC, MC01, MC02, Codex) in old tickets, comments and memory are history: they name no live window and are not rewritten. A prompt, comment or table addressed to another window is not for you.
