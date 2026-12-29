# Code map and commands

Read when: running a command, finding code, Jira ids, GitHub from a session. Index: [agent-reference.md](../agent-reference.md).

## Map

- **Code map:** Run `python -m lifeos.sources.devtools.codemap` to write untracked `docs/CODEMAP.md` (one line per package); `... codemap find <text>` answers one question. `docs/codemap.json` is generated, not committed (LIFE-644).
- **Code layout:** `lifeos/platform/` shared clients (imports only downward); `jobs|interview|jira|outlook|calendar_bridge/` one OS each; `sources/` producers; `lifeos/run.py` stage registry (one lazy line per stage). `hourly.yml` runs stages; `workflow_dispatch` has a 25-input limit. `tests/` mirrors `lifeos/`, fakes are in `tests/kit`, contracts in `tests/contracts/`.
- **Docs:** Generate `INDEX.md`, `docs/index.json`, `docs/README.md`, `docs/DECISIONS_INDEX.md` with `python tools/gen_indexes.py`; never edit them. Add docs to `docs/index-source.json`, decisions as `## D<n>` headings; claim numbers with `python -m lifeos.sources.devtools.decisions claim`, show one with `... decisions show D<n>` (never read all `docs/DECISIONS.md`). `docs/SETUP.md` covers secrets/manual steps; roadmap is dated evidence, priorities in Jira `LOS`, status in `LIFE`.

## Graph and AuraDB

`graph_*` and `auradb_related` read only published, fresh AuraDB namespaces matching the checkpoint: `build-v1` (agents, tickets) and `gi3-prod-v1` (people, companies, meetings). AuraDB holds derived, sourced edges; Jira and Notion stay canonical. `auradb_related` takes a name, `Person:<name>` or typed id; it returns up to 25 related nodes a page with edge sources, read time and namespace, or 3 ids if ambiguous. Identity links (works at, founded, worked for) come first, then meetings newest first; `meetings` gives the meeting count and the 3 newest, and `next_cursor` passed back as `cursor` reads the next page.

## Commands

- **Buzz:** never community `life-os` (hosted, read-only); `bytalos` is never the default; `buzz_publish` operations `message`, `progress`, `blocker`. Channels: `life-os-main`, `life-os-test`, `life-os-llm-council`, `life-369-shared-ai-tools`; ids: `list_channels`; check: `python3 -I ~/.lifeos/bin/buzz_selfcheck.py`.
<!-- gateway-ops:start -->
### Gateway operations (generated)

- `buzz_read`: agent_cancel, agent_dispatch, agent_lookup, agent_messages, agent_native, agent_native_report, agent_rename, agent_reply, agent_session_status, agent_sessions, agent_status, ask_sources, auradb_related, brain_find, brain_map, brain_read, brain_search, calendar_event_create, calendar_event_update, calendar_events, calendar_list, channel_info, chatgpt_trigger, drive_file_create, drive_file_update, drive_read, drive_search, fidelity_read, figma_revision, followup_threads, get_addressed, get_event, get_evidence, get_messages, get_thread, gmail_draft_create, gmail_headers, gmail_label_modify, gmail_read, gmail_search, granola_read, granola_search, graph_blockers_of, graph_delivered_by, graph_dependency_chain, graph_related, graph_requirements_for_ticket, graph_see, graph_tickets_for_requirement, jim_context, jira_open_work, jira_ticket, list_agents, list_channels, list_communities, memory_ask, memory_correct, memory_recall, memory_revoke, memory_store, notion_block_parent, notion_rows, notion_search, notion_write, search_messages, send_to_jim, source_read, system_status, todoist_comment_add, todoist_comments, todoist_projects, todoist_task_complete, todoist_task_create, todoist_task_move, todoist_task_reopen, todoist_task_update, todoist_tasks, watch
- `buzz_publish`: blocker, completion, council_contribution, evidence, handoff_ack, handoff_request, message, progress, reply
- Operation schemas and identity grants: `lifeos/buzz/gateway_ops.json`. The access table, capability catalog and release manifest are generated from it.
<!-- gateway-ops:end -->
- **Memory:** `memory_recall` at task start for logins, vault entries and personal pointers; else say so. Store only Jim's own words (`memory_store`, rules 4a, 4b).
- **Jira:** cloudId `jimmarkunas.atlassian.net`, project `LIFE`; start/Done transitions `14`/`15`. `agent_dispatch`: `started`, `waiting_for_jim`, or `failed`; `answer`: `delivered`, `started_new_window`, or `refused` (LIFE-1191; a name never starts a window).
- **Research tickets:** a `research`/`verdict` ticket has no PR: post findings, then transition 15.
- **Rate limits:** Never poll or loop on rate-limited APIs (GitHub, Notion REST): use git for repo state, batch single calls.
- **Format:** run `ruff format lifeos tools` before you commit; CI runs `ruff format --check` on both.
- **Tests:** locally run only `sh scripts/test-local` (quick gate; CI runs the full suite; never a command over 3 minutes); `sh tools/automerge.sh <pr>` exits 4 without its PASS for HEAD; one file `python -m unittest <module>`; setup `sh tools/setup-dev.sh`. Tickets on the same files may share one PR.
- **Jira connector:** the Atlassian MCP connector only (AGENTS.md names it); read the tool names your session actually loaded, `.claude/settings.json` lists the Claude Code CLI ones. Pass `fields` on reads (docs/platform/agent-jira-settings.md); receipts: docs/platform/receipt-template.md.
- **New tickets:** Create under an epic (bugs under LIFE-615); set Component/Fix Version only to override defaults.
- `git add` new files BEFORE running the suite (the privacy test checks staged files only).
- **GitHub from a session** (GraphQL blocked: `gh pr create`/`gh pr ready` fail): (R=repos/jimmarkunas/life-os-v7) open a PR with `gh api $R/pulls --input pr.json`; draft to ready with `gh api -X POST $R/pulls/N/ccr/ready_for_review`; merge with `gh api -X PUT $R/pulls/N/merge -f merge_method=squash`.
- **Updating your own pushed branch:** after a rebase or amend of your `life/...` branch run `sh tools/push_life_branch.sh` (lease on the fetched tip, current `life/*` branch only); else plain `git push`. Force, delete, `+refspec` pushes and `git branch -d/-D` stay denied.
- **After a squash merge** the Stop hook's "unpushed commits" warning is stale (they are in main): `git fetch origin main && git checkout -B main origin/main`. Real on an unmerged branch.
- **Jira workflows** cannot be edited through the Atlassian connection: use the Jira admin page once; do not retry via the API. Jira search lags after a write: read the issue by key.
