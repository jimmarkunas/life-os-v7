"""The weekly Megibow database: one row per week, never deleted, the source of the lifetime Cumulative.

Shown number: the typed count if filled (plus activities found after it, see reconcile); else the stored number of a
finished week; else the engine's reading. The engine writes a finished week once (Source = Engine) and never rewrites a
typed row. One derived all-time row (Source = Summary) is kept in step and never read as an input.
"""

from datetime import date
from urllib.parse import quote

from lifeos.megibow import classify as C, project as P
from lifeos.megibow.windows import monday
from lifeos.platform import readback
from lifeos.platform.notion_client import NotionError, rich_text

JIM_SOURCE_TITLE = "Jim — MegIBOW weekly"
OVERRIDE = {
    "Outreach": "Outreach override",
    "Scheduled": "Scheduled override",
    "Networking Calls": "Networking override",
    "Recruiter Calls": "Recruiter override",
    "Company Calls": "Company override",
}
FIELDS = {
    "Week Start": "date",
    "Source": "select",
    **{a: "number" for a in C.ACTIVITIES},
    **{o: "number" for o in OVERRIDE.values()},
}
SUMMARY_SOURCE = "Summary"  # the one derived all-time row: excluded from every aggregation and warning


class WeeklyError(NotionError):
    """Fixed codes only."""


def _number(prop):
    value = (prop or {}).get("number")
    if value is None:
        return None
    if value < 0 or value != int(value):
        raise ValueError
    return int(value)


class Weeks(dict):
    """{monday: row}; `.summary` is the derived all-time row {id, counts} or None. Never an input."""

    summary = None


def read(client, source_id):
    """-> ({monday: {stored, over: {activity: n or None}, source, id}}, rows ignored)."""
    meta = client.call("GET", f"/data_sources/{quote(source_id, safe='')}")
    props = (meta or {}).get("properties") or {}
    if any((props.get(n) or {}).get("type") != t for n, t in FIELDS.items()):
        raise WeeklyError("MEGIBOW_WEEKLY_SCHEMA")
    weeks, edited, ignored, cursor = Weeks(), {}, 0, None
    for _ in range(20):
        page = client.query_data_source(source_id, {"page_size": 100, **({"start_cursor": cursor} if cursor else {})})
        for row in page.get("results") or []:
            p = row.get("properties") or {}
            if ((p.get("Source") or {}).get("select") or {}).get("name") == SUMMARY_SOURCE:
                if weeks.summary is None:  # a second one is a stray: ignored, never counted
                    weeks.summary = {"id": row.get("id"), "counts": {a: (p.get(a) or {}).get("number") for a in C.ACTIVITIES}}
                else:
                    ignored += 1
                continue
            try:
                week = monday(
                    date.fromisoformat((((p.get("Week Start") or {}).get("date") or {}).get("start") or "")[:10])
                )
                stored = {a: _number(p.get(a)) for a in C.ACTIVITIES}
                over = {a: _number(p.get(o)) for a, o in OVERRIDE.items()}
            except ValueError:
                ignored += 1
                continue
            stamp = row.get("last_edited_time") or ""
            if week in weeks:
                ignored += 1
                if stamp <= edited[week]:
                    continue
            weeks[week], edited[week] = (
                {
                    "stored": None
                    if all(n is None for n in stored.values())
                    else {a: n or 0 for a, n in stored.items()},
                    "over": over,
                    "source": ((p.get("Source") or {}).get("select") or {}).get("name") or "",
                    "id": row.get("id"),
                },
                stamp,
            )
        if not page.get("has_more"):
            return weeks, ignored
        cursor = page.get("next_cursor")
    raise WeeklyError("MEGIBOW_WEEKLY_READ_INCOMPLETE")


def shown(week, current, row, engine, extra=None):
    """Typed count + the activities found after it (`extra`, from reconcile); an untyped cell is the stored or engine
    number. A typed 0 is a number, a blank is not."""
    over = (row or {}).get("over") or {}
    base = engine if week == current or row is None or row["stored"] is None else row["stored"]
    if base is None and all(n is None for n in over.values()):
        return None, frozenset()
    extra = extra or {}
    return (
        {
            a: over[a] + extra.get(a, 0) if over.get(a) is not None else (base or {}).get(a, 0)
            for a in C.ACTIVITIES
        },
        frozenset(a for a in C.ACTIVITIES if over.get(a) is not None),
    )


def project(proj, rows, extra=None):
    """The engine projection with weekly rows laid over it: shown counts, `typed` {monday: activities}, lifetime
    Cumulative. extra: {monday: {activity: n}} found after the typed count."""
    extra = extra or {}
    counts, typed = {}, {}
    for w in proj["weeks"]:
        counts[w], typed[w] = shown(w, proj["current"], rows.get(w), proj["counts"][w], extra.get(w))
    lifetime = P.zero()
    for w in set(rows) | set(proj["weeks"]):
        if w > proj["current"]:
            continue
        c = counts[w] if w in counts else shown(w, proj["current"], rows.get(w), None, extra.get(w))[0]
        for a in C.ACTIVITIES:
            lifetime[a] += (c or {}).get(a, 0)
    return {**proj, "counts": counts, "cumulative": lifetime, "typed": typed}


def _props(week, counts, source):
    return {
        "Week": {"title": rich_text(f"Week of {week.strftime('%b')} {week.day}")},
        "Week Start": {"date": {"start": week.isoformat()}},
        "Source": {"select": {"name": source}},
        **{a: {"number": counts[a]} for a in C.ACTIVITIES},
    }


def sync_summary(client, source_id, rows, lifetime, live):
    """Keep the one derived all-time row equal to the lifetime Cumulative (all historical weeks, not a filtered sum).
    No date, so it never joins a week. -> "created" | "updated" | "same"."""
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
                    **numbers,
                },
            },
        )
        result = "created"
    ok, _ = readback.confirmed(
        lambda: read(client, source_id)[0], lambda after: after.summary is not None and after.summary["counts"] == want
    )
    if not ok:
        raise WeeklyError("MEGIBOW_WEEKLY_VERIFY_FAILED")
    return result


def close(client, source_id, rows, proj, live):
    """Write each finished visible week that has no row once (Source = Engine); existing rows are never rewritten.
    -> {created, finalized (always 0, kept for the receipt shape)}."""
    out = {"created": 0, "finalized": 0}
    if not live:
        return out
    wanted = {}
    for w in proj["weeks"]:
        engine, row = proj["counts"][w], rows.get(w)
        if w >= proj["current"] or engine is None:
            continue
        if row is None:
            client.call_once(
                "POST",
                "/pages",
                {
                    "parent": {"type": "data_source_id", "data_source_id": source_id},
                    "properties": _props(w, engine, "Engine"),
                },
            )
            out["created"] += 1
            wanted[w] = engine
        # LIFE-1184: a typed row is never rewritten. The old path replaced the sheet numbers of the week open at load
        # with the engine's reading once it ended, which discarded what Jim had typed.
    if wanted:
        ok, _ = readback.confirmed(
            lambda: read(client, source_id)[0],
            lambda after: all((after.get(w) or {}).get("stored") == c for w, c in wanted.items()),
        )
        if not ok:
            raise WeeklyError("MEGIBOW_WEEKLY_VERIFY_FAILED")
    return out
