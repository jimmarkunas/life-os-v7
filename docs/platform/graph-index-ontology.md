# Graph index: ontology and checkpoint contract (LIFE-1104, GI-1)

The AuraDB graph is a **derived, rebuildable relationship index**. Jira, Notion and GitHub stay canonical; Aura holds only ids, repo-scoped PR numbers, typed edges and an allowlisted status. If it is wrong or missing, a reader falls back to the canonical source. Code: `lifeos/platform/graph_index.py`; command: `tools/graph_index_sync.py`.

## What Aura may hold

| Node | Properties (nothing else) | Status values |
| --- | --- | --- |
| `Requirement` | `id` (`REQ-n`), `status`, `suppressed` | draft, approved, delivered, retired |
| `Ticket` | `key` (`LIFE-n`), `status`, `suppressed` | To Do, Agent Go, In Progress, Human UAT, Blocked, Done, Cancelled |
| `PullRequest` | `repo` (`owner/name`), `number`, `state`, `suppressed` | open, merged, closed |

Every node and edge also carries `ns`, the namespace of the load. Edges: `BLOCKS` and `CHILD_OF` (Ticket to Ticket), `IMPLEMENTS` (Ticket to Requirement), `DELIVERED_BY` (Ticket to PullRequest); property `suppressed` only. A title, text, Notion id, hash, URL or any other property fails validation before a write, as does a value shaped like a Notion id.

## The relationship ontology (Jim, Nov 30 2026: "Approved", reopening the Nov 27 slice)

The original REQ-85 design is restored in steps: Aura is the second brain's map of how everything relates, not a ticket graph. Jira owns work and is one source among several. New node kinds, each identified by a short slug or key and nothing else (no title, text, URL or Notion id): `Workspace` (`slug`, `personal`), `Project` (`slug`), `Decision` (`dec`, `DEC-<REQ>-<Qn>` style), `Agent` (`slug`), `Tool` (`slug`), `Host` (`slug`), `Repository` (`repo`), `Proof` (`proof`: `LIFE-n#<comment id>` or `owner/repo#<pr>`), `SourceRef` (`src`: `repo:<path>`, `jira:<key>` or `notion:REQ-n`, never a Notion id).

New edge types and the (source, destination) pairs each may join: `OWNS` (agent to tool, host, project or repository; project to requirement; workspace to agent, tool, host, project, repository or decision), `DEPENDS_ON` (tool to tool or host; project to project or tool; requirement to requirement), `VERIFIES` (proof to ticket, requirement, tool or pull request), `AFFECTS` (decision to requirement, project, agent, tool or host; pull request to tool), `DOCUMENTED_IN` (requirement, decision, project, agent, tool, host or repository to a source reference), `USES` (agent to tool or host; tool to tool or repository; project to tool). Every one of these edges carries its evidence and nothing else: `ws` (only `Personal` today), `evidence_at` (the day the evidence was seen), `basis` (`confirmed` or `inferred`) and `ref` (the source reference). A missing or malformed field fails validation before any write. `IMPLEMENTS` carries the same four fields when its source gives them (a requirement database row naming the ticket is `confirmed` with `ref` `notion:REQ-n`; a ticket that only mentions the number is `inferred` with `ref` `jira:LIFE-n`); an older bare `IMPLEMENTS` edge still loads and reads. `BLOCKS`, `CHILD_OF` and `DELIVERED_BY` carry none of this. **Freshness** of every edge is its `evidence_at` day inside a generation the checkpoint still serves (24 hours, `Rules` below); an edge older than its generation is never served, so no separate freshness field exists. An edge that leaves its source is suppressed, never deleted, so freshness and revocation work as before. The code is data-driven (`KINDS` and `EDGE_TYPES` in `graph_index.py`; every statement is generated from those tables, never from input).

Sources, in order. **The repository source is built** (`lifeos/platform/graph_repo_sources.py`, no network, ids only): the capability catalog (a `working` capability makes an Agent, its Tool, its Host and a dated `USES` edge whose `ref` is the file that states it), the MCP access file (a live Personal grant is a `USES` edge dated the day of the load; revoked, expired and other-workspace grants are left out and counted), and `lifeos/platform/graph_architecture.json` (curated systems, hosts and owner decisions; each edge names the repo file or `notion:REQ-n` that states it, and a test checks every repo reference exists). `python tools/graph_index_sync.py --source repo --preview` prints counts only. A repo-only load is never live (`REPO_SOURCE_NOT_LIVE`), because one namespace holds every source and a load of only one would suppress the others; the real load (`--source real`) adds the repo records to the Jira, GitHub and requirement records and still needs Jim's yes and `GI3_PROD_LOAD_APPROVED=1`. **The Notion source is built** (`lifeos/platform/graph_notion_sources.py`): the agent directory (`Agent ID`, Space, Host, Evidence, Last Checked) gives agents with a host edge, the software registry (approved software in Personal) gives tools; both read with the existing read-only Notion token, only when their data-source ids are set (`LIFEOS_NOTION_AGENT_DIRECTORY_SOURCE`, `LIFEOS_NOTION_SOFTWARE_REGISTRY_SOURCE`); only slugs, a day and the constants `notion:agent-directory` and `notion:software-registry` leave it, and other workspaces, retired agents and unapproved software are left out and counted. **Concord and Buzz relationships are built** (from the orchestrator code, in the repo source). **Retrieval:** the gateway op `graph_related` (`entity` = `Agent:<slug>`, `Tool:<slug>`, `Host:<slug>`, `Decision:<id>`, `Project:<slug>`, `Repository:<repo>`, `Workspace:<slug>`, a `LIFE-n` or a `REQ-n`) returns every relationship link of that node, each with its direction, evidence day, confirmed or inferred, and source reference, at most 200, from the served graph only (no Jira fallback). It is granted to the same nine clients as the other graph reads. The real load ran on Nov 30 2026 (generation 13, 2,029 nodes, 2,736 edges); the refresh timer reloads it every four hours.

## Rules of a load

* **Namespaces:** only `gi1-fixture-v1` is allowed today (synthetic records). Any other namespace, or a namespace holding foreign content (another label, an unlisted property, an edge crossing out), stops with a non-zero exit **before any write**. Caps: 20,000 nodes and 40,000 relationships.
* **Additive only:** a load merges and sets; it never deletes. A record that leaves the source is **suppressed** (`suppressed = true`), and it returns by being written again. The live client has no delete or wipe; a wipe-and-rebuild exists on the in-memory client only.
* **Idempotent:** loading the same records twice gives the same graph and the same checksums. A live load into a namespace that holds anything other than the same records is refused.
* **Dry run first:** the command plans against an empty in-memory graph by default. A remote write needs `--apply` and `--live`, and runs on Oracle with the Bitwarden credentials by name.

## The checkpoint

Table `v7_graph_index_checkpoint`, in its **own** MySQL database (Bitwarden `lifeos/edge/CKPT_DB_HOST`, `_NAME`, `_USER`, `_PASSWORD`). It is not in the V7 store, and nothing in this code imports the V7 store connection or uses an SSH key or tunnel.

| Column | Meaning |
| --- | --- |
| `ns`, `generation` | primary key; one row per run, generation counts up from 1 |
| `status` | `building` when the run opens, `published` when it ends cleanly |
| `nodes`, `edges` | counts of everything stored, suppressed included |
| `checksum` | sha256 of every stored record (the graph as written) |
| `membership_digest` | sha256 of the active (not suppressed) records: the set a reader may serve |
| `created_at`, `published_at` | UTC |

Rules: a run inserts its row as `building`, writes, **reads the namespace back**, and only then marks the same row `published`; it never updates a published row and never deletes or replaces one. Two runs that pick the same generation collide on the primary key and the second stops; a `building` row younger than 15 minutes blocks a new run. A run that fails after it opened leaves its row `building`, so no half-built graph is ever served.

## What a reader may serve

Only the active records of the namespace, and only while the newest row is `published`, is at most **24 hours** old, and equals what is stored (checksum and membership digest). Otherwise the graph is **unserved**: `CHECKPOINT_MISSING`, `CHECKPOINT_BUILDING`, `CHECKPOINT_STALE` or `CHECKPOINT_MISMATCH`. A suppressed record, and an edge that touches one, is outside the membership and is never returned. There is no schedule: the bound only says how old a published generation may be.

## Not here

Real Jira, Notion or GitHub reads, remote deletion, client grants, schedules, and the gateway retrieval tools (GI-2, GI-3).

## The real load (GI-3)

* **Namespaces:** `gi3-prod-v1` is the one served index; `gi3-rebuild-v1` is loaded with the same records in the same run to prove a rebuild and is never served (a reader asking for it gets `NAMESPACE_NEVER_SERVED`). The synthetic `gi1-fixture-v1` stays for tests.
* **Sources, ids only** (`lifeos/platform/graph_sources.py`): Jira tickets of the one project (key, status, `Blocks` links, parent) and the repository's pull requests (number, state, the ticket key in the title). The Product Requirements database in Notion is read for ids and status only (`REQ-n`, Draft/Researching/Proposed as draft, Approved as approved, Superseded as retired, and the `LIFE keys` column as `IMPLEMENTS` edges), through the existing read-only Notion token; titles and page text are never read. A `REQ-n` number found only in a ticket's summary or description still makes a requirement node (status `unknown`) and an `IMPLEMENTS` edge; the text itself is dropped. The index is reloaded every four hours by an Oracle timer (`docs/production-contract/02-platform.md`, Graph index refresh). A status outside the list becomes `Other`. A link or parent outside the project is left out and only counted.
* **Gates:** a record outside the project, with an unusable shape, or a read that returns nothing or runs past its page bound stops the whole load with `SOURCE_WORKSPACE`, `SOURCE_SHAPE` or `SOURCE_INCOMPLETE`; nothing is published. `--preview` prints counts only. A real write needs `--apply`, `--live` and, in that run's environment, `GI3_PROD_LOAD_APPROVED=1`; the value alone authorizes nothing, the approval is on the ticket.
* **Transport:** Aura is reached over HTTPS with the standard library (`lifeos/platform/graph_aura.py`), which sends only statements on its list; the gateway's client is built read-only and cannot send a write.

## Multi-source questions: `ask_sources`

One read tool answers a question from the fewest sources it needs, never a blind union and never Jira as a default step. `memory_router.plan` picks the sources from the wording (graph for relationships, Honcho for what Jim usually does or decided, Notion and GitHub for formal knowledge and procedures, Jira only for work status); a target the caller names (`entity`, `github_path`, `notion_page`, `ticket`) adds its source, and a canonical source with no named target is reported `no_target`. Each source is checked against the **caller's own live grant** for the matching tool (`graph_related`, `memory_recall`, `source_read`, `jira_ticket`) before and after it is asked; a source that is denied, down or stale is named in `skipped` and contributes nothing, so nothing leaks. Every fact carries its source and citation. A derived fact (graph, Honcho) that disagrees with a canonical one (for example the graph says a ticket is Done and Jira says In Progress) is dropped and listed in `conflicts`: canonical wins. No evidence at all is `UNKNOWN`; some sources missing is `DEGRADED`. Grants: read only, Personal, the same nine clients and expiry as `graph_related`.

## What each source gives (Nov 30 2026)

Jira and GitHub: tickets, `BLOCKS`, `CHILD_OF`, pull requests, `DELIVERED_BY`, and `IMPLEMENTS` (inferred from a ticket's mention). Requirements database: requirement status and `IMPLEMENTS` (confirmed). Repository files: agents, tools, hosts, decisions, `Project` and `Repository` facts that each name the file or requirement stating them. Notion registries: agents and tools. A merged pull request whose title names a ticket is a `Proof` (`owner/repo#number`) with a `VERIFIES` edge to that ticket, `inferred` (the link is read from the title) and dated by its merge day; it proves the code landed, not that the outcome was accepted. Receipt comments on tickets (`LIFE-n#comment`) are not read yet.

**GitHub pull-request read:** unauthenticated (no GitHub token exists in the Bitwarden project the Oracle job reads), so 60 calls an hour per host against about twenty pages of pull requests. The loader reads them newest-update-first and stops at the first page older than its last sync (one hour of margin), keeping the rest in a private cache file in the service's state folder (`github-pulls.json`: number, title, state, merged_at, updated_at); a refresh with nothing new costs one call, and the first run or a lost cache reads everything. A 304 answer is not free without a token, so conditional requests are not used.

`ask_sources` with `check: "untraced_work"` answers "which active work is not traceably tied to a stated objective": the active tickets (Agent Go, In Progress, Human UAT) for which neither the ticket nor any ticket above it (`CHILD_OF`) has an `IMPLEMENTS` link to a requirement that is not retired. It reports the absence of a link in the graph, never a reason or a goal; the answer is a derived fact with its generation, and a ticket whose requirement lives only in prose is listed until a source states the link.

`ask_sources` with `check: "eligible_owner"` and `entity: "Tool:<name>"` answers "who may be routed this tool": the agents the graph says use it are only **candidates**. Each is re-checked against the live grant file (an unrevoked, unexpired Personal read grant for that tool, today), and then against Concord's claims through the orchestrator's `agent_status`, which only a caller holding that grant may read (`denied` for everyone else, `unknown` when the source is unreachable, never `free`). An agent is `eligible` only with a live grant and no claim on it; `route` lists free agents first. The answer is `OK` only when the claim check ran, `DEGRADED` when it could not, and `UNKNOWN` when nobody is eligible. A graph edge never grants anything.
