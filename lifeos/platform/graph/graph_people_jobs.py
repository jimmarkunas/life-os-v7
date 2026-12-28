"""The six people-source jobs and the table reader the graph refresh uses.

`run_job(source, ...)` is one source's small job: it reads only that source, replaces only that source's rows in the people table
(`lifeos.platform.people_table`) and records its own last success; a failed or stale read keeps the last good rows and records why.
`table_people_records(...)` is the refresh side: it reads the table and makes no call to any source. A source is stale when its job
says its data is stale, or when its last success is older than its STALE_HOURS (its job has stopped running).
"""

import json
from datetime import datetime, timedelta

from lifeos.platform import people_table
from lifeos.platform.ct_stamp import stamp as ct_stamp
from lifeos.platform.graph import graph_people_sources as P

SOURCES = people_table.SOURCES
STALE_HOURS = {
    "gmail": 2,
    "calendar": 2,
    "granola": 2,
    "memory": 2,
    "linkedin": 2,
    "contacts": 24 * 8,
}  # hourly jobs; Contacts is pushed from the Mac


def _detail(source, excluded, rows):
    pick = excluded.get
    return {
        "gmail": f"{pick('people_gmail_messages', 0)} messages, {pick('people_gmail_covered_days', 0)} days held",
        "calendar": f"{pick('people_calendar_events', 0)} events",
        "granola": f"{pick('people_granola_meetings', 0)} meetings",
        "memory": f"{pick('people_memory_items', 0)} items",
        "linkedin": pick("people_linkedin_status", "LinkedIn last updated unknown"),
        "contacts": f"{len(rows)} contacts",
    }[source]


def run_job(source, table, read=None, run_day=None, contacts=None, now=None):
    """Run one source's job once. -> {"source", "state", "reason", "rows"}; the table holds the outcome."""
    now = now or people_table.now_ct()
    run_day = run_day or now.date().isoformat()
    excluded = {}
    try:
        if source == "gmail":
            rows = P._gmail_people(
                read, (datetime.fromisoformat(run_day) - timedelta(days=P.GMAIL_DAYS)).date().isoformat(), excluded
            )
        elif source == "calendar":
            rows = P._calendar_people(read, None, excluded)
        elif source == "granola":
            rows = P._granola_people(read, run_day, excluded)
        elif source == "memory":
            rows = P._memory_people(read, run_day, excluded)
        elif source == "linkedin":
            rows = P._linkedin_people(run_day, excluded)
        elif source == "contacts":
            rows = list(contacts or [])
            if not rows:  # an empty push (Contacts permission missing) must never wipe the held contacts
                P._fail(excluded, "contacts", "no_rows")
        else:
            raise ValueError("unknown source")
    except Exception as exc:  # noqa: BLE001 - a fixed code and the class name only; no private detail
        table.record(source, "error", "job_error", type(exc).__name__[:40], now=now)
        return {"source": source, "state": "error", "reason": "job_error", "rows": 0}
    reason = excluded.get(f"people_{source}_reason", "")
    detail = _detail(source, excluded, rows)
    if excluded.get(f"people_{source}_unavailable"):
        state = "stale" if (source == "linkedin" and reason == "stale") else "error"
        table.record(source, state, reason, excluded.get(f"people_{source}_error", ""), detail, now=now)
        return {"source": source, "state": state, "reason": reason, "rows": 0}
    state = "partial" if excluded.get(f"people_{source}_partial") else "ok"
    table.replace(source, rows, detail, reason if state == "partial" else "", state, now=now)
    return {"source": source, "state": state, "reason": reason, "rows": len(rows)}


def contacts_from_lines(lines):
    """-> normalized Contacts rows from JSON lines (the Mac reader's output); a line of the wrong shape stops the load.
    Empty fields are left out, so each stored row passes the refresh's own row check again (an empty "src" would not)."""
    rows = []
    for line in lines:
        if line.strip():
            try:
                checked = P._row(json.loads(line))
            except ValueError:
                raise P.SourceError("SOURCE_SHAPE") from None
            rows.append({k: v for k, v in checked.items() if v})
    if any(row["s"] != "contacts" for row in rows):
        raise P.SourceError("SOURCE_SHAPE")
    return rows


def _only_old(found):
    """True when the stored run was whole: ok, or marked down for nothing but the import's age."""
    return found["state"] == "ok" or (found["state"] in ("partial", "stale") and found["reason"] == "stale")


def source_report(table, now=None):
    """-> [{"source", "state", "reason", "rows", "fresh_ct", "detail"}] and the rows of all six sources, from the table only."""
    now = now or people_table.now_ct()
    statuses, held = table.statuses(), table.rows()
    report, rows = [], []
    for source in SOURCES:
        found, mine = statuses.get(source), held.get(source, [])
        rows.extend(mine)
        if found is None:
            report.append(
                {
                    "source": source,
                    "state": "unavailable",
                    "reason": "never_run",
                    "rows": 0,
                    "fresh_ct": "never",
                    "detail": "",
                }
            )
            continue
        success = found["last_success_ct"]
        state, reason = found["state"], found["reason"]
        if state == "error":
            state = "error" if success else "unavailable"
        elif state in ("ok", "partial") and success and now - success > timedelta(hours=STALE_HOURS[source]):
            state, reason = "stale", "job_not_run"
        fresh = ct_stamp(success.replace(tzinfo=people_table.CT)) if success else "never"
        report.append(
            {
                "source": source,
                "state": state,
                "reason": reason,
                "rows": len(mine),
                "fresh_ct": fresh,
                "detail": found["detail"],
            }
        )
    return report, rows


def table_people_records(run_day, excluded, table=None, now=None, only=None, old_ok=()):
    """-> (nodes, edges, per-source report) for the personal graph, from the people table only. With `only`, no row of
    another source, nor of one that is stale, partial or failed, takes part in any record.

    A source in `old_ok` counts as read when its age is its only fault, and its links carry the date of its own rows,
    not the run day. The workspace loader alone passes it, for the LinkedIn export."""
    table = table or people_table.Table()
    report, rows = source_report(table, now)
    held = table.statuses() if old_ok else {}
    for row in report:
        found = held.get(row["source"]) if row["source"] in old_ok else None
        if found and found["last_success_ct"] and row["rows"] and _only_old(found):
            row.update(state="ok", reason="old_import")
    if only is not None:
        good = {r["source"] for r in report if r["state"] == "ok" and r["source"] in only}
        rows = [r for r in rows if (r.get("src", "contacts") if r.get("s") == "fact" else r.get("s")) in good]
    counts, proposals, info = {}, [], {}
    nodes, edges, people = P.people_records(rows, run_day, counts, proposals, info, dated=old_ok)
    excluded.update(counts)
    excluded["people_live_records"] = len(people)
    return nodes, edges, report
