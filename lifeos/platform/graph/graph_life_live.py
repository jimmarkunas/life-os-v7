"""Reads the live sources of the personal graph: Job Ledger, Recruiter Outreach (read-only Notion) and the personal calendar (the gateway read).

The Job Ledger rows with a Stage and the Recruiter Outreach rows come through the existing read-only Notion token; the personal calendar's events come through
the gateway's `calendar_events`, one week at a time. Each source is optional: one that is not configured is left out and counted, so a load never fails
because a source is not set up yet. Only `graph_life_sources.life_records` sees the rows; nothing is kept or printed."""

from datetime import datetime, timedelta, timezone

from lifeos.platform.graph import graph_life_sources
from lifeos.platform.graph.graph_sources import GATEWAY_RETRY_WAITS, NOTION_PAGES, SourceError, retry_read

DAYS_BACK, DAYS_AHEAD = 14, 28
PER_DAY = 25  # the calendar read's own limit for one call
RETRY_WAITS = GATEWAY_RETRY_WAITS  # the calendar is 42 reads in a row: one gateway restart or Google fault is waited out, a lasting one still stops


def retrying(read):
    """-> `read` with each call retried through `retry_read`, or None when there is no read."""
    if read is None:
        return None
    return lambda operation, arguments: retry_read(read, operation, arguments, RETRY_WAITS)


def query_all(query, source_id, body=None):
    """Every page of a Notion data source query (token paging, bounded). A page of the wrong shape or one past the bound is SOURCE_INCOMPLETE."""
    out, cursor = [], None
    for _ in range(NOTION_PAGES):
        reply = query(source_id, {"page_size": 100, **(body or {}), **({"start_cursor": cursor} if cursor else {})})
        results = reply.get("results") if isinstance(reply, dict) else None
        if not isinstance(results, list):
            raise SourceError("SOURCE_INCOMPLETE")
        out.extend(results)
        cursor = reply.get("next_cursor")
        if not (reply.get("has_more") and cursor):
            return out
    raise SourceError("SOURCE_INCOMPLETE")


def calendar_events(read, now, excluded):
    """Personal-calendar events from 14 days back to 28 ahead, one day per read. `read(operation, arguments)` is the gateway read; a day with more events than one call returns is counted, never failed."""
    start = (now - timedelta(days=DAYS_BACK)).replace(hour=0, minute=0, second=0, microsecond=0)
    events = []
    for day in range(DAYS_BACK + DAYS_AHEAD):
        low = start + timedelta(days=day)
        reply = read(
            "calendar_events",
            {
                "account": "personal",
                "time_min": low.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "time_max": (low + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "limit": PER_DAY,
            },
        )
        data = reply.get("data") if isinstance(reply, dict) else None
        found = data.get("results") if isinstance(data, dict) else None
        if not isinstance(found, list):
            raise SourceError("SOURCE_INCOMPLETE")
        excluded["calendar_days_truncated"] += int(bool(data.get("has_more")))
        events.extend(found)
    seen = {}
    for event in events:  # an event that spans midnight is returned for both days
        if isinstance(event, dict) and isinstance(event.get("id"), str):
            seen[event["id"]] = event
        else:
            raise SourceError("SOURCE_SHAPE")
    return list(seen.values())


def round_day_events(read, days, excluded):
    """Personal-calendar events on exactly the given local days (the dated rounds that hold an accepted transcript), two UTC days read per local day and only events that start on that
    local day kept, so a Meeting for an old round is reachable without widening the window. One bounded read per day."""
    out = []
    for day in days:
        low = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        for part in range(2):
            start = low + timedelta(days=part)
            reply = read(
                "calendar_events",
                {
                    "account": "personal",
                    "time_min": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "time_max": (start + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "limit": PER_DAY,
                },
            )
            data = reply.get("data") if isinstance(reply, dict) else None
            found = data.get("results") if isinstance(data, dict) else None
            if not isinstance(found, list):
                raise SourceError("SOURCE_INCOMPLETE")
            excluded["calendar_days_truncated"] += int(bool(data.get("has_more")))
            out.extend(e for e in found if isinstance(e, dict) and str(e.get("start") or "")[:10] == day)
    return out


def granola_on_days(read, days, excluded):
    """-> the Granola meetings (id, start, title) of exactly those days, one `granola_search` per day. Granola is optional: a refusal or any other answer than a meeting list leaves it
    out and is counted, so the load never fails because the gateway key has no Granola grant; nothing else is read from it (no attendee, note or transcript)."""
    out = []
    for day in days:
        try:
            reply = read("granola_search", {"from_date": day, "to_date": day, "limit": 25})
        except SourceError:
            excluded["life_granola_unavailable"] += 1
            continue
        data = reply.get("data") if isinstance(reply, dict) else None
        found = data.get("meetings") if isinstance(data, dict) else None
        if not isinstance(found, list):
            excluded["life_granola_unavailable"] += 1
            continue
        out.extend({k: m.get(k) for k in ("id", "start", "title")} for m in found if isinstance(m, dict))
    return out


def live_life_records(
    query, ledger_source, outreach_source, read, today, now=None, excluded=None, notes=None, rounds=None
):
    """-> (nodes, edges) for the personal graph. A source with no id (or, for the calendar, no `read`) is left out and counted in `excluded`."""
    excluded = {} if excluded is None else excluded
    excluded.update(
        life_ledger_configured=int(bool(ledger_source)), life_outreach_configured=int(bool(outreach_source))
    )
    excluded.update(
        life_calendar_configured=int(read is not None), calendar_days_truncated=0, life_granola_unavailable=0
    )
    ledger = (
        query_all(query, ledger_source, {"filter": {"property": "Stage", "select": {"is_not_empty": True}}})
        if ledger_source
        else []
    )
    outreach = query_all(query, outreach_source) if outreach_source else []
    found = (
        notes() if notes is not None else None
    )  # the opportunity pages' verified recruiters and accepted-transcript rounds (lifeos/sources/pipeline/graph_notes), only when the Hiring Pipeline page is configured
    excluded.update(life_notes_configured=int(notes is not None))
    if rounds is not None and ledger:  # the Job Ledger rows' own interview rounds with an accepted transcript page
        found = (found or []) + rounds(ledger)
    now = now or datetime.now(timezone.utc)
    read = retrying(read)
    events = calendar_events(read, now, excluded) if read is not None else []
    granola, old = [], []
    if read is not None and found:
        days = sorted(
            {
                r["day"]
                for n in found
                for r in n.get("rounds") or []
                if isinstance(r, dict) and isinstance(r.get("day"), str)
            }
        )
        first, last = (
            (now - timedelta(days=DAYS_BACK)).date().isoformat(),
            (now + timedelta(days=DAYS_AHEAD)).date().isoformat(),
        )
        old = [d for d in days if not first <= d < last]  # a round inside the window is already read
        seen = {e["id"] for e in events if isinstance(e, dict)}
        for event in round_day_events(read, old, excluded):
            if event.get("id") not in seen:
                seen.add(event.get("id"))
                events.append(event)
        granola = granola_on_days(read, days, excluded)
    excluded.update(life_round_days_outside_window=len(old))
    return graph_life_sources.life_records(ledger, outreach, events, today, excluded, found, granola)


def gateway_read(key, url="http://127.0.0.1:8787/mcp", opener=None):
    """-> `read(operation, arguments)` that calls the gateway's read tool on loopback with one scoped key, or None when no key is set. The key is sent only in
    the request header and is never printed."""
    if not key:
        return None
    import json
    import urllib.request

    def read(operation, arguments):
        tool_name = operation if operation in {"memory_recall"} else "buzz_read"
        tool_arguments = arguments if tool_name == operation else {"operation": operation, "arguments": arguments}
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": tool_arguments},
        }
        request = urllib.request.Request(
            url,
            data=json.dumps(body).encode(),
            method="POST",
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "MCP-Protocol-Version": "2025-06-18",
            },
        )
        try:
            with (opener or urllib.request.urlopen)(request, timeout=30) as reply:
                return json.loads(json.loads(reply.read())["result"]["content"][0]["text"])
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            raise SourceError("SOURCE_INCOMPLETE") from None

    return read
