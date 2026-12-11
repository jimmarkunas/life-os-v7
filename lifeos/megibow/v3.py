"""MegIBOW on the Jim & Matt V3 page: two registered callouts, weekly databases and both summary pages.

The legacy callout has a heading, stamp line, exact 7-row table, notes and `Summary for Claude: <page>`. The native
callout keeps only its heading, stamp, at most one bounded notes paragraph and summary link; native linked views live
outside the callout and are never structurally mutated by this writer.
"""

from datetime import date
import math
from statistics import median
import re
from urllib.parse import quote

from lifeos.megibow import classify as C, project as P, warnings as W
from lifeos.megibow.windows import chicago, elapsed_business_days, monday, visible_weeks
from lifeos.platform import readback
from lifeos.platform.notion import notion_pages, report_region
from lifeos.platform.notion.notion_adapter import NotionError, rich_text

DASH = "–"
ROWS, COLS = 7, 10
WIDTHS = (COLS, 8)  # Legacy 8-week table or six weeks plus Cumulative during the native-view cutover.
LABELS = ("Outreach", "Scheduled", "Networking calls", "Recruiter calls", "Company calls")
SUMMARY, DASH_NOTE, PHONE = "summary for claude:", "a dash means", "phone calls:"
SUMMARY_MAX = 1000
MIN_ENTERED = 4
REGISTER_TITLE = "V3 block ID register (Jim & Matt V3)"
MATT_SOURCE_TITLE = "Matt — MegIBOW weekly (manual)"
V3_PAGE_TITLE = "Jim & Matt V3"
HISTORY_TITLE = {"Jim": "Megibow history (Jim)", "Matt": "Megibow history (Matt)"}
TYPED_NOTE = "* typed by Jim in the weekly database, plus activities found since"
MATT_FIELDS = {"Week Start": "date", **{a: "number" for a in C.ACTIVITIES}}
VISIBLE_FIELD = "Dashboard visible"  # hidden checkbox the native view filters on; the hourly writer keeps it exact
MATT_NATIVE_FIELDS = {"Week": "title", **MATT_FIELDS, "Source": "select", "Total": "formula", VISIBLE_FIELD: "checkbox"}
SUMMARY_SOURCE = "Summary"
MATT_TOTAL_FORMULA = 'if(and(empty(prop("Outreach")), empty(prop("Scheduled")), empty(prop("Networking Calls")), empty(prop("Recruiter Calls")), empty(prop("Company Calls"))), "", prop("Outreach") + prop("Scheduled") + prop("Networking Calls") + prop("Recruiter Calls") + prop("Company Calls"))'


class V3Error(NotionError):
    """Fixed codes only."""


def _text(block):
    return report_region.plain(block).strip()


def _rich(parts, color=None):
    out = []
    for content, link in parts:
        item = {"type": "text", "text": {"content": content, **({"link": {"url": link}} if link else {})}}
        if color:
            item["annotations"] = {"color": color}
        out.append(item)
    return out


def _flat(parts):
    return "".join(t for t, _ in parts)


def _cells(row):
    return [
        report_region.plain({"type": "x", "x": {"rich_text": cell}})
        for cell in (row.get("table_row") or {}).get("cells") or []
    ]


def _get_block(client, block_id):
    try:
        return client.call("GET", f"/blocks/{quote(block_id, safe='')}")
    except NotionError as error:
        if "404" in str(error) or "400" in str(error):
            raise V3Error("MEGIBOW_V3_BLOCK_NOT_FOUND") from None
        raise


def is_v3(client, block_id):
    meta = _get_block(client, block_id)
    if not isinstance(meta, dict) or meta.get("type") != "callout":
        return False
    kids = report_region.children(client, block_id, V3Error)
    return bool(kids) and kids[0].get("type") in ("heading_2", "heading_3")


def locate(client, block_id):
    """Locate either the bounded legacy table or a native-view callout; never treat a native view as a table."""
    meta = _get_block(client, block_id)
    if not isinstance(meta, dict) or meta.get("type") != "callout":
        raise V3Error("MEGIBOW_V3_BLOCK_NOT_FOUND")
    kids = report_region.children(client, block_id, V3Error)
    tables = [i for i, b in enumerate(kids) if b.get("type") == "table"]
    if len(kids) < 3 or kids[0].get("type") not in ("heading_2", "heading_3") or kids[1].get("type") != "paragraph":
        raise V3Error("MEGIBOW_V3_BLOCK_SHAPE")
    mode, table_block, rows = "legacy", None, []
    if len(tables) == 1 and tables[0] == 2 and (kids[2].get("table") or {}).get("table_width") in WIDTHS:
        table_block = kids[2]
        cols = table_block["table"]["table_width"]
        rows = report_region.children(client, table_block["id"], V3Error)
        if len(rows) != ROWS or any(len(_cells(r)) != cols for r in rows):
            raise V3Error("MEGIBOW_V3_BLOCK_SHAPE")
        anchor = 2
    elif not tables and not any(b.get("type") == "table" for b in kids):
        views = [i for i, b in enumerate(kids) if b.get("type") == "child_database"]
        middle = kids[2:-1]
        if (
            any(b.get("type") not in ("paragraph", "child_database") for b in middle)
            or len(views) > 1
            or sum(b.get("type") == "paragraph" for b in middle) > 1
        ):
            raise V3Error("MEGIBOW_V3_BLOCK_SHAPE")
        mode, cols, anchor = "native", 8, views[-1] if views else 1
    else:
        raise V3Error("MEGIBOW_V3_BLOCK_SHAPE")
    last = kids[-1]
    mention = [
        p
        for p in (last.get("paragraph") or {}).get("rich_text") or []
        if p.get("type") == "mention" and (p.get("mention") or {}).get("type") == "page"
    ]
    if last.get("type") != "paragraph" or not _text(last).lower().startswith(SUMMARY) or len(mention) != 1:
        raise V3Error("MEGIBOW_V3_BLOCK_SHAPE")
    if mode == "legacy" and kids[3].get("type") == "paragraph" and _text(kids[3]).lower().startswith(DASH_NOTE):
        anchor = 3
    after = kids[anchor + 1] if anchor + 1 < len(kids) - 1 else None
    notes = (
        after
        if after is not None and after.get("type") == "paragraph" and not _text(after).lower().startswith(PHONE)
        else None
    )
    return {
        "stamp": kids[1],
        "table": table_block,
        "rows": rows,
        "notes": notes,
        "cols": cols,
        "mode": mode,
        "anchor": kids[anchor]["id"],
        "summary": mention[0]["mention"]["page"]["id"],
    }


def write(client, block_id, stamp, table_rows, notes, live):
    """stamp: the gray first line; table_rows: ROWS x width strings, a function of the weeks the block's table holds
    (width - 2), or None (leave the table); notes: [(text, link)] or None. -> counts incl. `cols`."""
    found = locate(client, block_id)
    if found["mode"] == "legacy" and callable(table_rows):
        table_rows = table_rows(found["cols"] - 2)
    if found["mode"] == "native":
        table_rows = None
    if table_rows is not None and (len(table_rows) != ROWS or any(len(r) != found["cols"] for r in table_rows)):
        raise V3Error("MEGIBOW_V3_RENDER_SHAPE")
    changed = [(r["id"], want) for r, want in zip(found["rows"], table_rows or [], strict=False) if _cells(r) != want]
    stamp_changed = _text(found["stamp"]) != stamp
    notes_changed = notes is not None and (found["notes"] is None or _text(found["notes"]) != _flat(notes).strip())
    out = {
        "rows_written": 0,
        "stamp_written": False,
        "notes_written": False,
        "rows_changed": len(changed),
        "summary_page": found["summary"],
        "cols": found["cols"],
        "verified": True,
    }
    if not live or not (changed or stamp_changed or notes_changed):
        return out
    for row_id, want in changed:
        client.call_once(
            "PATCH",
            f"/blocks/{quote(row_id, safe='')}",
            {"table_row": {"cells": [[{"type": "text", "text": {"content": c}}] for c in want]}},
        )
        out["rows_written"] += 1
    if stamp_changed:
        client.call_once(
            "PATCH",
            f"/blocks/{quote(found['stamp']['id'], safe='')}",
            {"paragraph": {"rich_text": _rich([(stamp, None)], "gray")}},
        )
        out["stamp_written"] = True
    if notes_changed:
        body = {"paragraph": {"rich_text": _rich(notes)}}
        if found["notes"] is not None:
            client.call_once("PATCH", f"/blocks/{quote(found['notes']['id'], safe='')}", body)
        else:
            client.call_once(
                "PATCH",
                f"/blocks/{quote(block_id, safe='')}/children",
                {"children": [{"object": "block", "type": "paragraph", **body}], "after": found["anchor"]},
            )
        out["notes_written"] = True

    def matches(after):
        return (
            _text(after["stamp"]) == stamp
            and (table_rows is None or after["mode"] == "native" or [_cells(r) for r in after["rows"]] == table_rows)
            and (notes is None or (after["notes"] is not None and _text(after["notes"]) == _flat(notes).strip()))
        )

    ok, _ = readback.confirmed(lambda: locate(client, block_id), matches)
    if not ok:
        raise V3Error("MEGIBOW_V3_VERIFY_FAILED")
    return out


def write_summary(client, page_id, text, live):
    """The summary page: one paragraph of at most SUMMARY_MAX characters, edited in place and read back."""
    text = text[:SUMMARY_MAX]
    kids = report_region.children(client, page_id, V3Error)
    if len(kids) != 1 or kids[0].get("type") != "paragraph":
        raise V3Error("MEGIBOW_V3_SUMMARY_SHAPE")
    if _text(kids[0]) == text.strip() or not live:
        return False
    client.call_once(
        "PATCH", f"/blocks/{quote(kids[0]['id'], safe='')}", {"paragraph": {"rich_text": _rich([(text, None)])}}
    )
    ok, _ = readback.confirmed(
        lambda: report_region.children(client, page_id, V3Error),
        lambda after: len(after) == 1 and _text(after[0]) == text.strip(),
    )
    if not ok:
        raise V3Error("MEGIBOW_V3_VERIFY_FAILED")
    return True


def _cell(value):
    return DASH if value is None else str(value)


def table(weeks, counts, cumulative, typed=None):
    typed = typed or {}
    rows = [["Activity"] + [f"{w.strftime('%b')} {w.day}" for w in weeks] + ["Cumulative"]]
    for activity, label in zip(C.ACTIVITIES, LABELS, strict=True):
        rows.append(
            [label]
            + [
                _cell(counts[w][activity] if counts[w] else None) + ("*" if activity in typed.get(w, ()) else "")
                for w in weeks
            ]
            + [_cell(cumulative[activity] if cumulative else None)]
        )
    rows.append(
        ["Total"]
        + [_cell(P.total(counts[w]) if counts[w] else None) for w in weeks]
        + [_cell(P.total(cumulative) if cumulative else None)]
    )
    return rows


def summary(who, stamp, weeks, counts, cumulative, notes):
    def line(c):
        return DASH if not c else "/".join(str(c[a]) for a in C.ACTIVITIES) + f" = {P.total(c)}"

    lines = [
        f"Megibow ({who}) · {stamp}",
        "Each week: Outreach/Scheduled/Networking/Recruiter/Company = Total; a dash is a week with no entry.",
    ]
    lines += (
        [f"Week of {w.strftime('%b')} {w.day}: {line(counts[w])}" for w in weeks]
        + [f"Cumulative: {line(cumulative)}"]
        + list(notes)
    )
    while len("\n".join(lines)) > SUMMARY_MAX and len(lines) > len(weeks) + 3:
        lines.pop()
    return "\n".join(lines)[:SUMMARY_MAX]


def _title(obj):
    if isinstance(obj.get("title"), list):
        return "".join(p.get("plain_text") or "" for p in obj["title"])
    for prop in (obj.get("properties") or {}).values():
        if isinstance(prop, dict) and prop.get("type") == "title":
            return "".join(p.get("plain_text") or "" for p in prop.get("title") or [])
    return ""


def find(client, title, kind):
    """The one page or data source titled exactly `title` (none or several: MEGIBOW_V3_TARGET_NOT_FOUND)."""
    found = notion_pages.search_all(
        client, title, kind, V3Error, incomplete="MEGIBOW_V3_TARGET_NOT_FOUND", capped="MEGIBOW_V3_TARGET_NOT_FOUND"
    )
    hits = [
        r["id"]
        for r in found
        if isinstance(r, dict) and _title(r).strip() == title and not r.get("in_trash") and not r.get("archived")
    ]
    if len(hits) != 1:
        raise V3Error("MEGIBOW_V3_TARGET_NOT_FOUND")
    return hits[0]


def registered(client, key):
    """A callout id from the V3 block ID register row `key`, accepted only when it sits on the Jim & Matt V3 page;
    else MEGIBOW_V3_TARGET_NOT_FOUND."""
    pattern = re.compile(r"(?:^|\s)" + re.escape(key) + r"\s+([0-9a-fA-F-]{32,36})\b")
    register = find(client, REGISTER_TITLE, "page")
    for block in report_region.children(client, register, V3Error):
        match = pattern.search(report_region.plain(block))
        if match:
            block_id = match.group(1)
            parent = (_get_block(client, block_id).get("parent") or {}).get("page_id") or ""
            if not parent or _title(client.call("GET", f"/pages/{quote(parent, safe='')}")).strip() != V3_PAGE_TITLE:
                raise V3Error("MEGIBOW_V3_TARGET_NOT_FOUND")
            return block_id
    raise V3Error("MEGIBOW_V3_TARGET_NOT_FOUND")


def registered_source(client, key, title):
    """Resolve a stable data-source id from the register and validate the exact canonical title."""
    pattern = re.compile(r"(?:^|\s)" + re.escape(key) + r"\s+([0-9a-fA-F-]{32,36})\b")
    register = find(client, REGISTER_TITLE, "page")
    ids = [
        m.group(1)
        for b in report_region.children(client, register, V3Error)
        if (m := pattern.search(report_region.plain(b)))
    ]
    if len(ids) != 1:
        raise V3Error("MEGIBOW_V3_TARGET_NOT_FOUND")
    meta = client.call("GET", f"/data_sources/{quote(ids[0], safe='')}")
    if _title(meta).strip() != title:
        raise V3Error("MEGIBOW_V3_TARGET_NOT_FOUND")
    return ids[0]


def matt_block(client):
    return registered(client, "matt.megibow")


class MattWeeks(dict):
    summary = None
    summary_count = 0
    duplicates = 0
    meta = None  # {monday: {"id", "visible"}} of the native rows: metadata only, never a count


def _native_matt_row(p, stamp):
    if not isinstance(p, dict) or not isinstance(stamp, str) or not stamp:
        raise ValueError
    required = {"Week", "Week Start", "Source", VISIBLE_FIELD, *C.ACTIVITIES}
    if any(name not in p for name in required):
        raise ValueError
    title = (p.get("Week") or {}).get("title")
    start = ((p.get("Week Start") or {}).get("date") or {}).get("start")
    # Matt's own rows are typed by hand with an empty Source: valid. Only the engine's placeholders set one.
    if not title or not start or not isinstance((p.get(VISIBLE_FIELD) or {}).get("checkbox"), bool):
        raise ValueError
    numbers = {}
    for activity in C.ACTIVITIES:
        prop = p.get(activity)
        if not isinstance(prop, dict) or "number" not in prop:
            raise ValueError
        value = prop["number"]
        if value is not None and (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or (isinstance(value, float) and not math.isfinite(value))
            or value < 0
            or value != int(value)
        ):
            raise ValueError
        numbers[activity] = value
    return start, numbers


def _native_matt_summary(p, stamp):
    if not isinstance(p, dict) or not isinstance(stamp, str) or not stamp:
        raise ValueError
    title = (p.get("Week") or {}).get("title")
    source = ((p.get("Source") or {}).get("select") or {}).get("name")
    if not title or source != SUMMARY_SOURCE or not isinstance((p.get(VISIBLE_FIELD) or {}).get("checkbox"), bool):
        raise ValueError
    for activity in C.ACTIVITIES:
        prop = p.get(activity)
        if not isinstance(prop, dict) or "number" not in prop:
            raise ValueError
        value = prop["number"]
        if value is not None and (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or (isinstance(value, float) and not math.isfinite(value))
            or value < 0
            or value != int(value)
        ):
            raise ValueError


def matt_rows(client, source_id, native=False):
    """Matt's typed weeks -> ({monday: counts}, rows ignored). A row counts when any number is filled (blanks are 0);
    of two rows for one week the most recently edited wins."""
    meta = client.call("GET", f"/data_sources/{quote(source_id, safe='')}")
    props = (meta or {}).get("properties") or {}
    required = MATT_NATIVE_FIELDS if native else MATT_FIELDS
    if any((props.get(n) or {}).get("type") != t for n, t in required.items()):
        raise V3Error("MEGIBOW_V3_MATT_SCHEMA")
    if native and ((props.get("Total") or {}).get("formula") or {}).get("expression") != MATT_TOTAL_FORMULA:
        raise V3Error("MEGIBOW_V3_MATT_SCHEMA")
    weeks, edited, ignored, cursor = MattWeeks(), {}, 0, None
    weeks.meta = {}
    for _ in range(20):
        body = {"page_size": 100, **({"start_cursor": cursor} if cursor else {})}
        page = client.query_data_source(source_id, body)
        for row in page.get("results") or []:
            p = row.get("properties") or {}
            source_prop = p.get("Source") if isinstance(p, dict) else None
            source_select = source_prop.get("select") if isinstance(source_prop, dict) else None
            source = source_select.get("name") if isinstance(source_select, dict) else None
            if source == SUMMARY_SOURCE:
                if native:
                    try:
                        _native_matt_summary(p, row.get("last_edited_time") or "")
                    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
                        raise V3Error("MEGIBOW_V3_MATT_ROW_INVALID") from None
                weeks.summary_count += 1
                if weeks.summary is None:
                    weeks.summary = {
                        "id": row.get("id"),
                        "counts": {a: (p.get(a) or {}).get("number") for a in C.ACTIVITIES},
                        "visible": bool((p.get(VISIBLE_FIELD) or {}).get("checkbox")),
                    }
                continue
            try:
                stamp = row.get("last_edited_time") or ""
                if native:
                    start, numbers = _native_matt_row(p, stamp)
                else:
                    start = ((p.get("Week Start") or {}).get("date") or {}).get("start") or ""
                    numbers = {a: (p.get(a) or {}).get("number") for a in C.ACTIVITIES}
                week = monday(date.fromisoformat(start[:10]))
                if not native and any(n is not None and (n < 0 or n != int(n)) for n in numbers.values()):
                    raise ValueError
            except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
                if native:
                    raise V3Error("MEGIBOW_V3_MATT_ROW_INVALID") from None
                ignored += 1
                continue
            blank = all(n is None for n in numbers.values())
            if blank and not native:
                continue
            counts = None if blank else {a: int(n or 0) for a, n in numbers.items()}
            if week in weeks:
                ignored += 1
                weeks.duplicates += 1
                if stamp <= edited[week]:
                    continue
            weeks[week], edited[week] = counts, stamp
            weeks.meta[week] = {"id": row.get("id"), "visible": bool((p.get(VISIBLE_FIELD) or {}).get("checkbox"))}
        if not page.get("has_more"):
            if native and weeks.duplicates:
                raise V3Error("MEGIBOW_V3_MATT_DUPLICATE_WEEK")
            if native and weeks.summary_count > 1:
                raise V3Error("MEGIBOW_V3_MATT_DUPLICATE_SUMMARY")
            return weeks, ignored
        cursor = page.get("next_cursor")
    raise V3Error("MEGIBOW_V3_MATT_READ_INCOMPLETE")


def ensure_matt_visible_rows(client, source_id, rows, weeks, live):
    """Create blank dated placeholders only; never write a human week's count."""
    if rows.duplicates:
        raise V3Error("MEGIBOW_V3_MATT_DUPLICATE_WEEK")
    missing = [w for w in weeks if w not in rows]
    if not live:
        return 0
    before = dict(rows)
    for week in missing:
        client.call_once(
            "POST",
            "/pages",
            {
                "parent": {"type": "data_source_id", "data_source_id": source_id},
                "properties": {
                    "Week": {"title": rich_text(f"Week of {week.strftime('%b')} {week.day}")},
                    "Week Start": {"date": {"start": week.isoformat()}},
                    "Source": {"select": {"name": "Engine"}},
                    VISIBLE_FIELD: {"checkbox": True},
                    **{a: {"number": None} for a in C.ACTIVITIES},
                },
            },
        )
    after, _ = matt_rows(client, source_id, native=True)
    if after.duplicates or any(w not in after for w in weeks):
        raise V3Error("MEGIBOW_V3_MATT_VERIFY_FAILED")
    if any(after.get(w) != counts for w, counts in before.items()) or any(after[w] is not None for w in missing):
        raise V3Error("MEGIBOW_V3_MATT_CONCURRENT_EDIT")
    return len(missing)


def sync_matt_summary(client, source_id, rows, lifetime, live):
    """Persist lifetime counts as one derived row, never modifying Matt's weekly human rows."""
    if rows.summary_count > 1:
        raise V3Error("MEGIBOW_V3_MATT_DUPLICATE_SUMMARY")
    if live:
        before, _ = matt_rows(client, source_id, native=True)
        if dict(before) != dict(rows):
            raise V3Error("MEGIBOW_V3_MATT_CONCURRENT_EDIT")
    want = {a: lifetime[a] for a in C.ACTIVITIES}
    have = rows.summary
    if have and have["counts"] == want:
        return "same"
    if not live:
        return "same"
    numbers = {a: {"number": want[a]} for a in C.ACTIVITIES}
    if have:
        client.update_page_properties(have["id"], numbers)
        result = "updated"
    else:
        client.call_once(
            "POST",
            "/pages",
            {
                "parent": {"type": "data_source_id", "data_source_id": source_id},
                "properties": {
                    "Week": {"title": rich_text("All time")},
                    "Source": {"select": {"name": SUMMARY_SOURCE}},
                    VISIBLE_FIELD: {"checkbox": True},
                    **numbers,
                },
            },
        )
        result = "created"
    after, _ = matt_rows(client, source_id, native=True)
    if dict(after) != dict(rows) or after.summary is None or after.summary["counts"] != want:
        raise V3Error("MEGIBOW_V3_MATT_VERIFY_FAILED")
    return result


def sync_matt_visibility(client, source_id, window, live):
    """Keep `Dashboard visible` exact: true for the Chicago-Monday window and the one summary row, false for every other
    dated row. Metadata only: no count, no row deleted, no view touched. -> number of rows changed."""
    rows, _ = matt_rows(client, source_id, native=True)
    if rows.duplicates or rows.summary_count > 1:
        raise V3Error("MEGIBOW_V3_MATT_DUPLICATE_WEEK" if rows.duplicates else "MEGIBOW_V3_MATT_DUPLICATE_SUMMARY")
    want = {meta["id"]: week in window for week, meta in rows.meta.items()}
    if rows.summary:
        want[rows.summary["id"]] = True
    have = {meta["id"]: meta["visible"] for meta in rows.meta.values()}
    if rows.summary:
        have[rows.summary["id"]] = rows.summary["visible"]
    changed = {i: v for i, v in want.items() if have.get(i) != v}
    if not changed or not live:
        return len(changed)
    for page_id, visible in changed.items():
        client.update_page_properties(page_id, {VISIBLE_FIELD: {"checkbox": visible}})
    after, _ = matt_rows(client, source_id, native=True)
    if dict(after) != dict(rows):
        raise V3Error("MEGIBOW_V3_MATT_CONCURRENT_EDIT")
    now_have = {meta["id"]: meta["visible"] for meta in after.meta.values()}
    if after.summary:
        now_have[after.summary["id"]] = after.summary["visible"]
    if any(now_have.get(i) != v for i, v in want.items()):
        raise V3Error("MEGIBOW_V3_MATT_VERIFY_FAILED")
    return len(changed)


def matt_project(entered, today):
    """-> {weeks, counts (None = not entered), cumulative, entered}."""
    weeks = visible_weeks(today)
    counts = {w: entered.get(w) for w in weeks}
    upto = [c for w, c in entered.items() if w <= weeks[-1] and c is not None]
    cumulative = {a: sum(c[a] for c in upto) for a in C.ACTIVITIES} if upto else None
    return {
        "weeks": weeks,
        "counts": counts,
        "cumulative": cumulative,
        "entered": sum(1 for c in counts.values() if c is not None),
    }


def matt_warnings(proj, now):
    """Counts-only warnings (no meetings, outreach drop, conversation drop); none until MIN_ENTERED weeks are entered.
    -> (warnings, suppressed)."""
    current = proj["counts"][proj["weeks"][-1]]
    baseline = [c for w in proj["weeks"][:-1] for c in [proj["counts"][w]] if c]
    if proj["entered"] < MIN_ENTERED or current is None:
        return [], True
    weekday, elapsed = chicago(now).weekday(), elapsed_business_days(now)
    out = []
    if weekday >= 3 and current[C.SCHEDULED] == 0:
        out.append(W.NO_MEETINGS)
    trend = len(baseline) >= MIN_ENTERED
    med_out = median([c[C.OUTREACH] for c in baseline]) if baseline else 0
    med_calls = median([W.calls(c) for c in baseline]) if baseline else 0
    if trend and med_out >= 3 and weekday >= 2 and current[C.OUTREACH] < 0.6 * med_out * elapsed / 5:
        out.append(W.OUTREACH_DROP)
    if (
        trend
        and med_calls >= 2
        and (
            (weekday >= 5 and W.calls(current) < 0.5 * med_calls)
            or (weekday == 4 and W.calls(current) == 0 and med_calls >= 3)
        )
    ):
        out.append(W.CONVERSATION_DROP)
    return out[: W.MAX], False


def history_link(client, who):
    """-> the notion.so address of that person's "Megibow history" page, or None."""
    try:
        return "https://www.notion.so/" + find(client, HISTORY_TITLE[who], "page").replace("-", "")
    except NotionError:
        return None
