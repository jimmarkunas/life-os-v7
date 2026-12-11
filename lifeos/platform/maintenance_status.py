"""The one writer of the Maintenance Run Status rows: derived columns only, one row per stable Job key.

Rows are seeded and keyed by `Job key`. This module reads them, derives each workload's status from its receipts
(lifeos.platform.scheduled_jobs.status_rows) and updates only Run status, Last verified run, Next expected, Result,
Last checked, Execution mode and Evidence. It never creates, deletes or reorders a row, never touches a page body, the Job,
Day, Time or Runtime columns or the view, and writes nothing for a row whose derived values are unchanged (Last checked
alone is refreshed at most every six hours). A row whose key is missing or duplicated is reported, not written. The
destination is the private setting MAINTENANCE_RUN_STATUS_SOURCE.
"""

import datetime as dt
import json
import os
import sys
import urllib.request

from lifeos.platform import scheduled_jobs as sj
from lifeos.platform.notion import report_region
from lifeos.platform.notion.notion_adapter import NotionError

REFRESH_MINUTES = 360
UNREAD_GRACE_MINUTES = (
    180  # a row whose receipt source is unreadable keeps its last status this long, then reads Not verified
)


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
        # Notion keeps a date-time to the minute, so compare to the minute or every dated row looks changed on each run.
        return dt.datetime.fromisoformat(a.replace("Z", "+00:00")).replace(second=0, microsecond=0) == (
            dt.datetime.fromisoformat(b.replace("Z", "+00:00")).replace(second=0, microsecond=0)
        )
    except ValueError:
        return a == b


def _checked_at(text):
    try:
        when = dt.datetime.fromisoformat((text or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=dt.timezone.utc)


def _age_minutes(text, now):
    when = _checked_at(text)
    return (now - when).total_seconds() / 60 if when else float("inf")


def _same_ct_day(text, now):
    when = _checked_at(text)  # the stored time is UTC: read it in Central Time before comparing days
    return bool(when) and when.astimezone(sj.CT).strftime("%Y-%m-%d") == now.astimezone(sj.CT).strftime("%Y-%m-%d")


def plan(rows, pages, now):
    """-> {"writes": [(page id, properties, key)], "unchanged": [key], "problems": {key: code}}."""
    by_key = {}
    for page in pages:
        by_key.setdefault(page["key"], []).append(page)
    out = {"writes": [], "unchanged": [], "problems": {}, "effective": {}, "checked": {}}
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
        if row.get("unread") and page["status"]:
            # No receipt could be read this time (source down, or not supplied): keep the last valid receipt and its age,
            # and say so once the stored check is old enough that "unverified" is the honest answer.
            if page["checked"] and _age_minutes(page["checked"], now) < UNREAD_GRACE_MINUTES:
                out["unchanged"].append(row["key"])
                out["effective"][row["key"]] = page["status"]
                out["checked"][row["key"]] = page["checked"]
                continue
            want.update(
                status=sj.NOT_VERIFIED,
                verified=page["verified"],
                next=page["next"] or want["next"],
                result="Receipt source unreadable; last valid receipt kept, not verified.",
                mode=page["mode"] or want["mode"],
            )
        same = (
            page["status"] == want["status"]
            and _same_instant(page["verified"], want["verified"])
            and _same_instant(page["next"], want["next"])
            and page["result"] == want["result"]
            and page["mode"] == want["mode"]
            and page["evidence"] == want["evidence"]
        )
        fresh = _age_minutes(page["checked"], now) < REFRESH_MINUTES and _same_ct_day(page["checked"], now)
        if same and fresh:
            out["unchanged"].append(row["key"])
            out["effective"][row["key"]] = want["status"]
            out["checked"][row["key"]] = page["checked"]
            continue
        out["effective"][row["key"]] = want["status"]
        out["checked"][row["key"]] = _iso(now)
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


def table_summary(planned, pages, done, now):
    """The callout line, from the statuses the table now holds (what was written, else what it already had)."""
    held = {p["key"]: p["status"] for p in pages if p["status"]}
    states = {**planned["effective"]}
    for key in done["failed"]:
        states[key] = held.get(key, sj.NOT_VERIFIED)  # a failed write left the old value
    stamps = [_checked_at(v) for k, v in planned["checked"].items() if k not in done["failed"]]
    as_of = max((s for s in stamps if s), default=now)
    return sj.summary([{"run_status": s} for s in states.values()], as_of)


def callout_text(client, block_id):
    block = client.call("GET", f"/blocks/{block_id}")
    if block.get("type") != "callout":
        return None
    return "".join(t.get("plain_text", "") for t in block["callout"].get("rich_text", []))


def write_callout(client, block_id, text):
    """Rewrite the one owned callout's text in place and read it back. -> a fixed code."""
    if not block_id:
        return "CALLOUT_NOT_CONFIGURED"
    try:
        current = callout_text(client, block_id)
        if current is None:
            return "CALLOUT_NOT_A_CALLOUT"
        if current == text:
            return "CALLOUT_UNCHANGED"
        client.call(
            "PATCH", f"/blocks/{block_id}", {"callout": {"rich_text": [{"type": "text", "text": {"content": text}}]}}
        )
        return "CALLOUT_WRITTEN" if callout_text(client, block_id) == text else "CALLOUT_READBACK_MISMATCH"
    except NotionError:
        return "CALLOUT_WRITE_FAILED"


def run(client, source, now, runs, oracle=None, mac=None, callout=None):
    """The whole job: derive rows from receipts, plan against the table, write only what changed, then the callout."""
    rows = sj.status_rows(now, runs, oracle, mac)
    pages = read_rows(client, source)
    planned = plan(rows, pages, now)
    done = apply(client, planned)
    summary = table_summary(planned, pages, done, now)
    out = {"rows": rows, "plan": planned, "applied": done, "summary": summary}
    if callout is not None:
        out["callout"] = write_callout(client, callout, summary)
    return out


# ---- the entry point: one hourly run from the Oracle tick's dispatch of branches.yml ------------------------------------
RECEIPT_KEYS = ("Result", "ExecMainStatus", "ExecMainExitTimestamp", "ActiveState", "NextElapseUSecRealtime")
RECEIPT_MAX_CHARS = 16000
RECEIPT_MAX_AGE_MINUTES = 180


def parse_receipts(text, now, jobs=None):
    """-> ({unit: systemctl properties}, code). The input is the Oracle tick's bounded, redacted receipt JSON
    ({"at": ISO time, "units": {unit: {property: text}}}): only registry units, only the five properties, short text.
    Anything else, or a stale `at`, leaves the Oracle rows unread (never green)."""
    if not (text or "").strip():
        return {}, "RECEIPTS_NONE"
    if len(text) > RECEIPT_MAX_CHARS:
        return {}, "RECEIPTS_TOO_LARGE"
    try:
        doc = json.loads(text)
        at = _checked_at(doc["at"])
        units = doc["units"]
    except (ValueError, KeyError, TypeError):
        return {}, "RECEIPTS_UNREADABLE"
    if at is None or abs((now - at).total_seconds()) > RECEIPT_MAX_AGE_MINUTES * 60 or not isinstance(units, dict):
        return {}, "RECEIPTS_STALE"
    known = {j["unit"] for j in jobs or sj.all_jobs() if j.get("unit", "").endswith(".timer")}
    out = {}
    for unit, props in units.items():
        if unit in known and isinstance(props, dict):
            clean = {k: str(v)[:64] for k, v in props.items() if k in RECEIPT_KEYS and isinstance(v, (str, int))}
            if clean:
                out[unit] = clean
    return out, "RECEIPTS_OK"


def parse_mac_receipts(text, now, jobs=None):
    """-> {unit: {"exit": 0, "when": time}} for the Mac jobs the Oracle tick vouches for: the newest archive in
    the Oracle backup inbox is the Mac backup's receipt. Same freshness rule as parse_receipts; anything else is left out."""
    if not (text or "").strip() or len(text) > RECEIPT_MAX_CHARS:
        return {}
    try:
        doc = json.loads(text)
        at = _checked_at(doc["at"])
        mac = doc.get("mac") or {}
    except (ValueError, KeyError, TypeError, AttributeError):
        return {}
    if at is None or abs((now - at).total_seconds()) > RECEIPT_MAX_AGE_MINUTES * 60 or not isinstance(mac, dict):
        return {}
    known = {j["unit"] for j in jobs or sj.all_jobs() if j.get("host") == "mac" and j.get("local") and j.get("unit")}
    out = {}
    for unit, props in mac.items():
        when = _checked_at(props.get("when")) if unit in known and isinstance(props, dict) else None
        if when is not None and when <= now:
            out[unit] = {"exit": 0, "when": when}
    return out


def github_api(repo, token):
    def api(path):
        request = urllib.request.Request(
            f"https://api.github.com/repos/{repo}/{path}",
            headers={
                "Accept": "application/vnd.github+json",
                **({"Authorization": f"Bearer {token}"} if token else {}),
            },
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read())

    return api


def main(environ=None, now=None, client=None, api=None):
    """Reads the private settings from the environment, writes the table and callout, prints counts and fixed codes."""
    environ = os.environ if environ is None else environ
    now = now or dt.datetime.now(dt.timezone.utc)
    source = report_region.clean_id(environ.get("LIFEOS_NOTION_MAINTENANCE_RUN_STATUS_SOURCE") or "")
    block = report_region.clean_id(environ.get("LIFEOS_NOTION_MAINTENANCE_CALLOUT_BLOCK") or "")
    oracle, receipts = parse_receipts(environ.get("MAINTENANCE_RECEIPTS", ""), now)
    mac = parse_mac_receipts(environ.get("MAINTENANCE_RECEIPTS", ""), now)
    try:
        if client is None:
            from lifeos.platform import branches  # noqa: PLC0415 - the existing Notion report writer's client

            client = branches.writer(environ)
        api = api or github_api(environ.get("GITHUB_REPOSITORY", ""), environ.get("GITHUB_TOKEN"))
        runs = sj.fetch(api, sj.all_jobs(), now)
        out = run(client, source, now, runs, oracle, mac, block)
    except StatusError as error:
        print(f"maintenance-status: {error}")
        return 1
    failed = out["applied"]["failed"]
    problems = out["plan"]["problems"]
    counts = {
        "rows": len(out["rows"]),
        "written": len(out["applied"]["written"]),
        "unchanged": len(out["plan"]["unchanged"]),
        "failed": len(failed),
        "problems": len(problems),
        "receipts": receipts,
        "oracle_units": len(oracle),
        "mac_units": len(mac),
        "callout": out.get("callout"),
    }
    print("maintenance-status: " + json.dumps(counts, sort_keys=True))
    path = environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a") as f:
            f.write(f"## Maintenance status\n\n- {out['summary']}\n- {json.dumps(counts, sort_keys=True)}\n")
    bad = failed or problems or out.get("callout") in ("CALLOUT_READBACK_MISMATCH", "CALLOUT_WRITE_FAILED")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
