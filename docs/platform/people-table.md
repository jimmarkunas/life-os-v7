# The people table (find it, read it, extend it)

**What it is.** One table, `v7_people`, in the existing Hostinger private store holds every people row from all six sources (Gmail, Calendar, Granola, memory, LinkedIn, Contacts). Each source has its own small job and its own cache; a job replaces only its own rows and records its own last success in `v7_people_source`. The graph refresh reads only these two tables and calls no source, so a slow or stale source cannot block or empty the others. Gmail's own message cache is [people-mail-cache.md](people-mail-cache.md).

| What | Where |
|---|---|
| Tables | `v7_people` (source, seq, name, email, day, row_json, fresh_ct in Central time) and `v7_people_source` (source, state `ok`/`partial`/`stale`/`error`, reason, error, last_success_ct, last_attempt_ct, row_count, detail) |
| Code | [lifeos/platform/people_table.py](../../lifeos/platform/people_table.py) (`Table`: `statuses()`, `rows()`, `replace()`, `record()`); [lifeos/platform/graph/graph_people_jobs.py](../../lifeos/platform/graph/graph_people_jobs.py) (`run_job`, `source_report`, `table_people_records`) |
| Jobs | [tools/graph_people_job.py](../../tools/graph_people_job.py) `<source>`; Oracle unit `lifeos-people-jobs.service` + `.timer` (hourly at :05 Central; linkedin, granola, memory, calendar, gmail, each its own process); Contacts: launchd `ai.lifeos.people-contacts` on the Mac (daily 6:20 AM CT; install with `sh tools/install_people_contacts.sh`, which builds the reader with its own Contacts permission; `sh tools/people_contacts_push.sh` pushes once by hand) |
| Refresh | `tools/graph_index_sync.py` (prod load) prints one status per source: rows, state, reason, `fresh_ct`, detail |
| Registry | `lifeos/jobs/store.py` (`SCHEMA`, `TABLES`) creates both tables |

**Rules.** A failed or stale read keeps the source's last good rows and records why; only a success replaces them. A source is `stale` when its job says its data is stale (LinkedIn's 7-day rule is unchanged) or its last success is older than `STALE_HOURS` (2 h for the hourly jobs, 8 days for Contacts). An empty Contacts push never replaces held contacts. Pause one source with `/var/lib/lifeos-graph-refresh/people-pause-<source>` (remove it to resume). Ask the graph, not the table; read the table only for a job that needs the raw rows, and keep names and addresses inside the process (counts and states only reach a ticket, a log or the repository).
