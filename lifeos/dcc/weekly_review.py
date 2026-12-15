"""The Weekly LIFE OS Review: one row per Week Ending, made by the first run after Friday 10 PM CT.

A rerun does nothing unless the row is still Degraded within REFRESH, when it is rebuilt. Off unless `WEEKLY_REVIEW`
is on; a dry run writes nothing."""

import os
from datetime import date, datetime, timedelta
from urllib.parse import quote

from lifeos.dcc import security_section, weekly_archive, weekly_lanes as wl
from lifeos.platform import branches, oracle_drive
from lifeos.platform.inbox import inbox_send
from lifeos.platform.notion.notion_adapter import Client, NotionError, rich_text
from lifeos.platform.clock import CT as CENTRAL_ZONE

TZ = CENTRAL_ZONE
FRIDAY, DUE_HOUR = 4, 22
REFRESH = timedelta(hours=48)  # window after Friday 10 PM to rebuild a Degraded row or catch up a missed week
BACKFILL = (date(2026, 11, 20),)  # weeks made once on the first run
WORKFLOWS = ("hourly.yml", "domains.yml")


class ReviewError(NotionError):
    """Fixed codes only."""


def _fail(code):
    return ReviewError("WEEKLY_REVIEW_" + code)


def label(day):
    return f"{day.strftime('%B')} {day.day}, {day.year}"


def short(day):
    return f"{day.strftime('%a %b')} {day.day}"


def due_moment(friday):
    return datetime(friday.year, friday.month, friday.day, DUE_HOUR, tzinfo=TZ)


def latest_friday(now):
    back = (now.weekday() - FRIDAY) % 7
    friday = now.date() - timedelta(days=back)
    return friday - timedelta(days=7) if now < due_moment(friday) else friday


def wanted(now, have):
    """[(Friday, "natural" or "backfill")] to make: the latest Friday if missing and within REFRESH,
    plus missing backfill weeks."""
    out = []
    friday = latest_friday(now)
    if friday not in have and now - due_moment(friday) <= REFRESH:
        out.append((friday, "natural"))
    out.extend((day, "backfill") for day in BACKFILL if day not in have and day not in [d for d, _ in out])
    return out


def _on(raw):
    return (raw or "").strip().lower() in ("on", "true", "1", "yes")


def _date_prop(day):
    return {"date": {"start": day.isoformat()}}


def _choice(schema, name, value):
    kind = (schema.get(name) or {}).get("type", "select")
    if kind not in ("select", "status"):
        raise _fail("SCHEMA")
    return {kind: {"name": value}}


def properties(schema, friday, health, open_count, now, current):
    return {
        "Review": {"title": rich_text("Week Ending " + label(friday))},
        "Week Ending": _date_prop(friday),
        "Week Start": _date_prop(friday - timedelta(days=6)),
        "Generated At": {"date": {"start": now.replace(microsecond=0).isoformat()}},
        "Status": _choice(schema, "Status", "Generated"),
        "Source Health": _choice(schema, "Source Health", health),
        "Open Decisions": {"number": open_count},
        "Current": {"checkbox": bool(current)},
    }


def _t(content, bold=False):
    node = {"type": "text", "text": {"content": content[:1900]}}
    if bold:
        node["annotations"] = {"bold": True}
    return node


def _block(kind, content, **extra):
    body = {"rich_text": [_t(content)], **extra}
    return {"object": "block", "type": kind, kind: body}


def body(friday, lanes, queue, now, kind, security=None):
    """The page: the callout line, the Decision Queue and the Drive hygiene note. Every lane is still read; Source
    Health and the callout name the Degraded ones."""
    start, end = friday - timedelta(days=6), friday
    by = {lane.name: lane for lane in lanes}
    degraded = [lane for lane in lanes if lane.health != "Healthy"]
    blocks = [
        _block(
            "callout",
            f"Weekly review for {short(start)} to {short(end)}: the Decision Queue and the Drive hygiene note. "
            f"Generated {wl.when_text(now)} by V7 from read-only sources. "
            + (
                "Source Health Degraded: " + ", ".join(f"{lane.name} ({lane.reason})" for lane in degraded) + "."
                if degraded
                else "Source Health Healthy: all six sources read cleanly."
            ),
            icon={"type": "emoji", "emoji": "🔄"},
            color="blue_background",
        )
    ]
    if kind == "backfill":
        blocks.append(
            _block(
                "callout",
                f"Backfill: this week was made on {short(now.date())} from the sources as they are now, not as they were on {short(end)}. The numbers describe today.",
                icon={"type": "emoji", "emoji": "🕘"},
                color="gray_background",
            )
        )
    if security is not None:
        head, rows = security
        blocks.append(_block("callout", head, icon={"type": "emoji", "emoji": "🛡️"}, color="gray_background"))
        blocks.extend(_block("bulleted_list_item", row) for row in rows)
    blocks.append(_block("heading_2", "Decision Queue"))
    if not queue:
        blocks.append(_block("paragraph", "No decisions are waiting."))
    for group in wl.GROUPS:
        items = [text for g, text in queue if g == group]
        if items:
            blocks.append(_block("heading_3", group))
            blocks.extend(_block("to_do", text, checked=False) for text in items)
    drive = by["Drive"]
    blocks.append(_block("heading_2", "Drive hygiene"))
    blocks.append(
        _block(
            "paragraph",
            f"{drive.name}: {drive.health}"
            + (f" ({drive.reason})" if drive.reason else "")
            + (f" · source written {drive.at}" if drive.at else ""),
        )
    )
    blocks.extend(_block("bulleted_list_item", line) for line in drive.lines)
    return blocks


def github_runs(environ, friday, opener=None):
    """{workflow file: [(conclusion, finished at)]} for the review week; None if unreadable."""
    repo, token = environ.get("GITHUB_REPOSITORY"), environ.get("GITHUB_TOKEN")
    if not repo or not token:
        return None
    window = f"{(friday - timedelta(days=6)).isoformat()}..{(friday + timedelta(days=1)).isoformat()}"
    out = {}
    try:
        for name in WORKFLOWS:
            doc = (
                branches.gh(
                    f"/repos/{repo}/actions/workflows/{name}/runs?per_page=100&created={quote(window, safe='.')}",
                    token,
                    **({"opener": opener} if opener else {}),
                )
                or {}
            )
            out[name] = [(r.get("conclusion"), r.get("updated_at")) for r in doc.get("workflow_runs", [])]
    except (OSError, ValueError, KeyError, TypeError, NotionError):
        return None
    return out


def _children(client, page_id):
    return wl.kids(client, page_id)


def _rows(client, source, flt=None):
    out, cursor = [], None
    for _ in range(20):
        query = {"page_size": 100, **({"filter": flt} if flt else {}), **({"start_cursor": cursor} if cursor else {})}
        page = client.query_data_source(source, query)
        out.extend(page.get("results", []))
        if not page.get("has_more"):
            return out
        cursor = page.get("next_cursor")
    raise _fail("QUERY_LOOP")


def _row_date(row):
    start = (((row.get("properties") or {}).get("Week Ending") or {}).get("date") or {}).get("start")
    return date.fromisoformat(start[:10]) if start else None


def collect(client, environ, friday, now, drive_read, opener=None):
    try:
        page = weekly_archive._page_of(client, weekly_archive._clean(environ.get("JIRA_CARD_BLOCK_ID")))
        regions = wl.read_regions(client, page)
        report = client.call("GET", f"/pages/{quote(page, safe='')}")
        edited = datetime.fromisoformat(report["last_edited_time"].replace("Z", "+00:00")).astimezone(TZ)
        hub = bool(
            client.call(
                "GET", f"/pages/{quote(weekly_archive._clean(environ.get('WEEKLY_REVIEW_PAGE_ID')), safe='')}"
            ).get("id")
        )
    except (NotionError, KeyError, ValueError):
        regions, edited, hub = {}, None, False
    runs = github_runs(environ, friday, opener)
    parsed = (
        None
        if runs is None
        else {k: [(c, datetime.fromisoformat(t.replace("Z", "+00:00"))) for c, t in v if t] for k, v in runs.items()}
    )
    return [
        wl.jira(regions, now),
        wl.calendar(regions, now),
        wl.mail(regions, now),
        wl.notion_hygiene(regions, hub, edited, now),
        wl.automation(parsed, now),
        wl.drive(drive_read),
    ]


def commitments(client):
    """-> (open Followup rows in the Agent Inbox, the earliest due as "Dec 15"); (None, "") when the Inbox cannot be read."""
    flt = {
        "and": [
            {"property": "From", "rich_text": {"equals": "Followup"}},
            {"property": "Status", "select": {"equals": "New"}},
        ]
    }
    try:
        rows = client.query_data_source(inbox_send.agent_inbox.locate(client), {"page_size": 100, "filter": flt}).get(
            "results", []
        )
        dues = sorted((r["properties"]["Due"].get("date") or {}).get("start", "")[:10] for r in rows)
        return len(rows), next((datetime.fromisoformat(d).strftime("%b %-d") for d in dues if d), "")
    except Exception:  # noqa: BLE001  a missing count is said as unreadable
        return None, ""


def send_risk(client, lanes, friday, now):
    """Deliver the week's one qualified risk to the Agent Inbox (the same key never adds a second row); a failure is a word, never an error."""
    item = wl.risk_item(lanes, friday, commitments(client))
    if item is None:
        return {"risk_item": "none"}
    try:
        got = inbox_send.deliver(item, client, now)
    except Exception:  # noqa: BLE001  the page is the product; the item is extra
        return {"risk_item": "failed"}
    return {
        "risk_item": next((k for k in ("created", "updated", "duplicate") if got.get(k)), got.get("reason", "failed"))
    }


def _unavailable():
    raise OSError("DRIVE_ROUTE_NOT_CONNECTED")


def write_week(client, source, environ, friday, kind, now, live, drive_read, existing=None, newest=True, opener=None):
    """Make the row for one Friday, or rebuild `existing`; returns a receipt."""
    lanes = collect(client, environ, friday, now, drive_read, opener)
    section = security_section.read(environ, friday, opener)
    section = security_section.overlay(section, security_section.notion_scan(client, friday))
    queue = sorted(
        wl.decisions(lanes) + security_section.queue_items(section), key=lambda item: wl.GROUPS.index(item[0])
    )
    health = "Healthy" if all(lane.health == "Healthy" for lane in lanes) else "Degraded"
    receipt = {
        "week_ending": friday.isoformat(),
        "kind": kind,
        "health": health,
        "open_decisions": len(queue),
        "degraded": [lane.name for lane in lanes if lane.health != "Healthy"],
        "reasons": {lane.name: lane.reason for lane in lanes if lane.health != "Healthy"},
    }
    if not live:
        receipt["action"] = "would_rebuild" if existing else "would_create"
        return receipt
    schema = (client.call("GET", f"/data_sources/{quote(source, safe='')}") or {}).get("properties") or {}
    blocks = body(friday, lanes, queue, now, kind, security_section.lines(section, wl.when_text(now)))
    props = properties(schema, friday, health, len(queue), now, newest)
    if existing:
        for child in _children(client, existing):
            client.call_once("PATCH", f"/blocks/{quote(child['id'], safe='')}", {"archived": True})
        client.call_once("PATCH", f"/pages/{quote(existing, safe='')}", {"properties": props})
        page = existing
        for start in range(0, len(blocks), 90):
            client.call("PATCH", f"/blocks/{quote(page, safe='')}/children", {"children": blocks[start : start + 90]})
    else:
        page = client.create(props, blocks)
    read = [b for b in _children(client, page) if b.get("type") != "child_page"]
    if len(read) < len(blocks):
        raise _fail("READBACK_SHORT")
    receipt.update(action="rebuilt" if existing else "created", page=page, blocks=len(read))
    receipt.update(send_risk(client, lanes, friday, now))
    return receipt


def run(limit, live, environ=os.environ, client=None, now=None, drive_read=None, opener=None):
    if not _on(environ.get("WEEKLY_REVIEW")):
        return {"status": "off"}
    source = weekly_archive._clean(environ.get("NOTION_WEEKLY_REVIEWS_DATA_SOURCE_ID"))
    if (
        not source
        or not weekly_archive._clean(environ.get("JIRA_CARD_BLOCK_ID"))
        or not weekly_archive._clean(environ.get("WEEKLY_REVIEW_PAGE_ID"))
    ):
        return {"status": "not_configured"}
    now = now or datetime.now(TZ)
    now = now.replace(tzinfo=TZ) if now.tzinfo is None else now.astimezone(TZ)
    client = client or Client(
        {
            "NOTION_API_TOKEN": (environ.get("NOTION_JIRA_TOKEN") or "").strip(),
            "NOTION_WEEKLY_REVIEWS_DATA_SOURCE_ID": source,
        },
        source_name="NOTION_WEEKLY_REVIEWS_DATA_SOURCE_ID",
    )
    rows = _rows(client, source)
    have = {}
    for row in rows:
        day = _row_date(row)
        if day:
            have.setdefault(day, []).append(row)
    out = {"status": "ok", "live": bool(live), "rows": len(rows), "weeks": []}
    duplicates = [d.isoformat() for d, found in have.items() if len(found) > 1]
    if duplicates:
        out["status"] = "duplicate_weeks"
        out["duplicates"] = duplicates
        return out
    host = (environ.get("IMESSAGE_ALERTS_HOST") or "").strip()
    drive_read = drive_read or (oracle_drive.reader(host) if host else _unavailable)
    todo = wanted(now, have)
    friday = latest_friday(now)
    prior = have.get(friday)
    if prior and now - due_moment(friday) <= REFRESH:
        row = prior[0]
        props = row.get("properties") or {}
        health = (
            ((props.get("Source Health") or {}).get("select") or (props.get("Source Health") or {}).get("status")) or {}
        ).get("name")
        created = datetime.fromisoformat(row["created_time"].replace("Z", "+00:00")).astimezone(TZ)
        if health == "Degraded" and now - created <= REFRESH:
            out["weeks"].append(
                write_week(
                    client,
                    source,
                    environ,
                    friday,
                    "natural",
                    now,
                    live,
                    drive_read,
                    existing=row["id"],
                    newest=True,
                    opener=opener,
                )
            )
    for day, kind in todo:
        newest = day >= max(have, default=day)
        out["weeks"].append(
            write_week(client, source, environ, day, kind, now, live, drive_read, newest=newest, opener=opener)
        )
    if live and not out["weeks"]:  # the week already has its row: the item is still sent once, by its key
        out.update(send_risk(client, collect(client, environ, friday, now, drive_read, opener), friday, now))
    made = [w for w in out["weeks"] if w.get("action") in ("created", "rebuilt")]
    if live and made:
        current = [r for r in _rows(client, source, {"property": "Current", "checkbox": {"equals": True}})]
        newest_made = max(made, key=lambda w: w["week_ending"])
        for row in current:
            if row["id"].replace("-", "") != newest_made["page"].replace("-", "") and (
                _row_date(row) or date.min
            ) < date.fromisoformat(newest_made["week_ending"]):
                client.call_once(
                    "PATCH", f"/pages/{quote(row['id'], safe='')}", {"properties": {"Current": {"checkbox": False}}}
                )
    return out
