# Gmail people cache (find it, read it, extend it)

**What it is.** One row per Personal Gmail message (who was on From and To, and the message's day) in the existing Hostinger private store. No body, subject or snippet is kept. It exists because reading twelve months of Gmail through the gateway takes far longer than one graph refresh may run (the provider answers about 4 messages a second); the refresh reads only new mail and fills the older months a little more each run.

**Where it is.**

| What | Where |
|---|---|
| Tables | `v7_people_mail` (message_id, day, people JSON) and `v7_people_mail_cover` (`newest`, `oldest`: the cache holds every message from oldest through newest) |
| Code | [lifeos/platform/people_mail.py](../../lifeos/platform/people_mail.py): `Cache().cover()`, `.load(since_day)`, `.commit_page(...)` |
| Filled by | `_gmail_people` in [lifeos/platform/graph/graph_people_sources.py](../../lifeos/platform/graph/graph_people_sources.py), inside the Oracle graph-refresh unit (every 4 hours) |
| Table registry | `lifeos/jobs/store.py` (`SCHEMA`, `TABLES`): `store.ensure_schema` creates both |
| Job output | `gmail_reason` is `backfill:` while the window is not yet whole, `gmail_partial`, `gmail_covered_days`, `gmail_messages`, `gmail_rows` |

**How an agent uses it.** Ask the graph (the people nodes carry the Gmail evidence), not the table. Read the table directly only for a job that needs the raw From/To rows, with `Cache().load(since_day)`, and keep every name and address inside the process: counts and ids only reach a ticket, a log or the repository.

**How it fills.** First run: newest-first from today back to the 365-day horizon, one page at a time, until the 240 s Gmail cap. Each page is stored before the cover moves, so a stop loses nothing. Later runs: one small forward read (from two days before `newest`), then the older months from `oldest` back to the horizon. A message is stored once (`INSERT IGNORE`). The gateway's `gmail_headers` takes an optional `before` day for this.

**Rules.** The 365-day window, the 240 s cap and the 900 s unit timeout are unchanged. Do not add a second Gmail store; extend this one.
