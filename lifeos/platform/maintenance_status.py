"""The one writer of the Maintenance Run Status rows: derived columns only, one row per stable Job key.

Rows are seeded and keyed by `Job key`. This module reads them, derives each workload's status from its receipts
(lifeos.platform.scheduled_jobs.status_rows) and updates only Run status, Last verified run, Next expected, Result,
Last checked, Execution mode and Evidence. It never creates, deletes or reorders a row, never touches a page body, the Job,
Day, Time or Runtime columns or the view, and writes nothing for a row whose derived values are unchanged (Last checked
alone is refreshed at most every six hours). A row whose key is missing or duplicated is reported, not written. The
destination is the private setting MAINTENANCE_RUN_STATUS_SOURCE.
"""

import datetime as dt

from lifeos.platform import scheduled_jobs as sj
from lifeos.platform.notion_client import NotionError

SOURCE_NAME = "MAINTENANCE_RUN_STATUS_SOURCE"  # the private setting that names the status table
REFRESH_MINUTES = 360


class StatusError(Exception):
    """Fixed codes: MAINTENANCE_NOT_CONFIGURED, MAINTENANCE_READ_FAILED."""


def _text(prop):
    return "".join(p.get("plain_text", "") for p in (prop or {}).get("rich_text", []) or (prop or {}).get("title", []))


def _select(prop):
    return ((prop or {}).get("select") or {}).get("name") or ""


def _date(prop):
    return ((prop or {}).get("date") or {}).get("start") or ""


def read_rows(client, source):
    if not source:
        raise StatusError("MAINTENANCE_NOT_CONFIGURED")
    pages, cursor = [], None
    for _ in range(10):
        try:
            reply = client.call(
                "POST",
                f"/data_sources/{source}/query",
                {"page_size": 100, **({"start_cursor": cursor} if cursor else {})},
            )
        except NotionError:
            raise StatusError("MAINTENANCE_READ_FAILED") from None
        for page in reply.get("results", []):
            props = page.get("properties", {})
            pages.append(
                {
                    "page": page["id"],
                    "key": _text(props.get("Job key")),
                    "status": _select(props.get("Run status")),
                    "verified": _date(props.get("Last verified run")),
                    "next": _date(props.get("Next expected")),
                    "result": _text(props.get("Result")),
                    "checked": _date(props.get("Last checked")),
                    "mode": _select(props.get("Execution mode")),
                    "evidence": (props.get("Evidence") or {}).get("url") or "",
                }
            )
        cursor = reply.get("next_cursor") if reply.get("has_more") else None
        if not cursor:
            return pages
    raise StatusError("MAINTENANCE_READ_FAILED")


def _iso(when):
    return when.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z") if when else ""


def _same_instant(a, b):
    if not a or not b:
        return a == b
    try:
        return dt.datetime.fromisoformat(a.replace("Z", "+00:00")) == dt.datetime.fromisoformat(
            b.replace("Z", "+00:00")
        )
    except ValueError:
        return a == b


def plan(rows, pages, now):
    """-> {"writes": [(page id, properties, key)], "unchanged": [key], "problems": {key: code}}."""
    by_key = {}
    for page in pages:
        by_key.setdefault(page["key"], []).append(page)
    out = {"writes": [], "unchanged": [], "problems": {}}
    for row in rows:
        found = by_key.get(row["key"], [])
        if len(found) != 1:
            out["problems"][row["key"]] = "row_missing" if not found else "row_duplicated"
            continue
        page = found[0]
        want = {
            "status": row["run_status"],
            "verified": _iso(row["last_verified"]),
            "next": _iso(row["next_expected"]),
            "result": row["result"],
            "mode": row["mode"],
            "evidence": row["evidence"] or page["evidence"],  # never blank an existing link
        }
        same = (
            page["status"] == want["status"]
            and _same_instant(page["verified"], want["verified"])
            and _same_instant(page["next"], want["next"])
            and page["result"] == want["result"]
            and page["mode"] == want["mode"]
            and page["evidence"] == want["evidence"]
        )
        fresh = False
        if page["checked"]:
            try:
                last = dt.datetime.fromisoformat(page["checked"].replace("Z", "+00:00"))
                last = last if last.tzinfo else last.replace(tzinfo=dt.timezone.utc)
                fresh = (now - last).total_seconds() < REFRESH_MINUTES * 60 and page["checked"][:10] == now.astimezone(
                    sj.CT
                ).strftime("%Y-%m-%d")
            except ValueError:
                fresh = False
        if same and fresh:
            out["unchanged"].append(row["key"])
            continue
        props = {
            "Run status": {"select": {"name": want["status"]}},
            "Result": {"rich_text": [{"type": "text", "text": {"content": want["result"][:1900]}}]},
            "Last checked": {"date": {"start": _iso(now)}},
            "Last verified run": {"date": {"start": want["verified"]} if want["verified"] else None},
            "Next expected": {"date": {"start": want["next"]} if want["next"] else None},
        }
        if want["mode"] in ("Live", "Dry run", "Read-only", "Mixed", "Unknown"):
            props["Execution mode"] = {"select": {"name": want["mode"]}}
        if want["evidence"]:
            props["Evidence"] = {"url": want["evidence"]}
        out["writes"].append((page["page"], props, row["key"]))
    return out


def apply(client, planned):
    """Writes each planned row once and reads it back; -> {"written": [...], "failed": {key: code}}."""
    result = {"written": [], "failed": {}}
    for page_id, props, key in planned["writes"]:
        try:
            client.update_page_properties(page_id, props)
            back = client.get_page(page_id).get("properties", {})
            ok = _select(back.get("Run status")) == props["Run status"]["select"]["name"]
        except NotionError:
            result["failed"][key] = "write_failed"
            continue
        if ok:
            result["written"].append(key)
        else:
            result["failed"][key] = "readback_mismatch"
    return result


def run(client, source, now, runs, oracle=None, mac=None):
    """The whole job: derive rows from receipts, plan against the table, write only what changed."""
    rows = sj.status_rows(now, runs, oracle, mac)
    planned = plan(rows, read_rows(client, source), now)
    done = apply(client, planned)
    return {"rows": rows, "plan": planned, "applied": done, "summary": sj.summary(rows, now)}
