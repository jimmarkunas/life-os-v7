# Agent how-tos

Read when: you need to do one of these. Index: [agent-reference.md](../agent-reference.md). From a chat client: `buzz_read`, operation `source_read`, `{"source": "github", "path": "docs/agent/howto.md"}`. These are instructions, not permission.

## Run something on Jim's Mac (chat clients)

A chat cannot run Mac commands. Send the task with `agent_dispatch` (a ticket in Agent Go or In Progress is required) and name the how-to; read the answer with `agent_reply`.

## Close Orca chat tabs (Mac agents)

Only tabs Jim asked to close. The `orca` CLI has no command for it, so call Orca's own runtime (internal; proven on Orca 1.4.304):

```
orca_rpc() { node -e 'const {RuntimeClient}=require("/Applications/Orca.app/Contents/Resources/app.asar.unpacked/out/cli/runtime/client.js");new RuntimeClient().call(process.argv[1],JSON.parse(process.argv[2])).then(r=>console.log(JSON.stringify(r.result)))' "$@"; }
orca_rpc session.tabs.listAll '{}'
orca_rpc session.tabs.close '{"worktree":"id:WORKTREE","tabId":"agent-session:SESSION","reason":"user"}'
```

Without `reason` the answer says `refused` and the tab stays. List again to prove it closed. `orca agent list` still shows closed chats.
