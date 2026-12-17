"""The weekly Megibow database: one row per week, never deleted, the source of the lifetime Cumulative.

Shown number: the typed count if filled (plus activities found after it, see reconcile); else the stored number of a
finished week; else the engine's reading. The engine writes a finished week once (Source = Engine) and never rewrites a
typed row. One derived all-time row (Source = Summary) is kept in step and never read as an input.
"""

from datetime import date
import hashlib
import json
import math
from urllib.parse import quote

from lifeos.megibow import classify as C, project as P
from lifeos.megibow.windows import monday
from lifeos.platform import readback
from lifeos.platform.notion.notion_adapter import NotionError, rich_text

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
LEGACY_FIELDS = dict(FIELDS)
RAW_FIELDS = {a: f"Input {a}" for a in C.ACTIVITIES}
DISPLAY_FIELDS = {a: a for a in C.ACTIVITIES}
RESOLVE_FIELD = "Resolve ambiguity"
VISIBLE_FIELD = "Dashboard visible"  # hidden checkbox the native view filters on; the hourly writer keeps it exact
NATIVE_FIELDS = {
    "Week": "title",
    "Week Start": "date",
    "Source": "select",
    **{n: "number" for n in RAW_FIELDS.values()},
    **{n: "number" for n in OVERRIDE.values()},
    **{n: "number" for n in DISPLAY_FIELDS.values()},
    RESOLVE_FIELD: "checkbox",
    VISIBLE_FIELD: "checkbox",
    "Total": "formula",
}
TOTAL_FORMULA = 'if(and(empty(prop("Outreach")), empty(prop("Scheduled")), empty(prop("Networking Calls")), empty(prop("Recruiter Calls")), empty(prop("Company Calls"))), "", prop("Outreach") + prop("Scheduled") + prop("Networking Calls") + prop("Recruiter Calls") + prop("Company Calls"))'
SUMMARY_SOURCE = "Summary"  # the one derived all-time row: excluded from every aggregation and warning


class WeeklyError(NotionError):
    """Fixed codes only."""


def _number(prop):
    value = (prop or {}).get("number")
    if value is None:
        return None
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or (isinstance(value, float) and not math.isfinite(value))
        or value < 0
        or value != int(value)
    ):
        raise ValueError
    return int(value)


def _native_row(p, stamp):
    required = {
        "Week",
        "Week Start",
        "Source",
        *RAW_FIELDS.values(),
        *OVERRIDE.values(),
        *DISPLAY_FIELDS.values(),
        RESOLVE_FIELD,
        VISIBLE_FIELD,
    }
    if not isinstance(p, dict) or not isinstance(stamp, str) or not stamp or any(name not in p for name in required):
        raise ValueError
    title = (p.get("Week") or {}).get("title")
    start = ((p.get("Week Start") or {}).get("date") or {}).get("start")
    source = ((p.get("Source") or {}).get("select") or {}).get("name")
    resolve = (p.get(RESOLVE_FIELD) or {}).get("checkbox")
    visible = (p.get(VISIBLE_FIELD) or {}).get("checkbox")
    if (
        not title
        or not start
        or not isinstance(source, str)
        or not source
        or not isinstance(resolve, bool)
        or not isinstance(visible, bool)
    ):
        raise ValueError
    for name in (*RAW_FIELDS.values(), *OVERRIDE.values(), *DISPLAY_FIELDS.values()):
        if not isinstance(p.get(name), dict) or "number" not in p[name]:
            raise ValueError
        _number(p[name])
    return start


def _native_summary(p, stamp):
    if not isinstance(p, dict) or not isinstance(stamp, str) or not stamp:
        raise ValueError
    title = (p.get("Week") or {}).get("title")
    source = ((p.get("Source") or {}).get("select") or {}).get("name")
    if not title or source != SUMMARY_SOURCE or not isinstance((p.get(VISIBLE_FIELD) or {}).get("checkbox"), bool):
        raise ValueError
    for name in DISPLAY_FIELDS.values():
        if name not in p or not isinstance(p[name], dict) or "number" not in p[name]:
            raise ValueError
        _number(p[name])


def _resolution_revision(stamp, stored, over):
    snapshot = json.dumps([stamp, stored, over], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(snapshot.encode()).hexdigest()


class Weeks(dict):
    """{monday: row}; `.summary` is the derived all-time row {id, counts} or None. Never an input."""

    summary = None
    summary_count = 0
    duplicates = 0
    native = False


def read(client, source_id, native=False):
    """-> ({monday: {stored, over: {activity: n or None}, source, id}}, rows ignored)."""
    meta = client.call("GET", f"/data_sources/{quote(source_id, safe='')}")
    props = (meta or {}).get("properties") or {}
    required = NATIVE_FIELDS if native else LEGACY_FIELDS
    if any((props.get(n) or {}).get("type") != t for n, t in required.items()):
        raise WeeklyError("MEGIBOW_WEEKLY_SCHEMA")
    if native and ((props.get("Total") or {}).get("formula") or {}).get("expression") != TOTAL_FORMULA:
        raise WeeklyError("MEGIBOW_WEEKLY_SCHEMA")
    weeks, edited, ignored, cursor = Weeks(), {}, 0, None
    weeks.native = native
    for _ in range(20):
        page = client.query_data_source(source_id, {"page_size": 100, **({"start_cursor": cursor} if cursor else {})})
        for row in page.get("results") or []:
            p = row.get("properties") or {}
            if not isinstance(p, dict):
                if native:
                    raise WeeklyError("MEGIBOW_WEEKLY_ROW_INVALID")
                ignored += 1
                continue
            source_prop = p.get("Source")
            source_select = source_prop.get("select") if isinstance(source_prop, dict) else None
            source = source_select.get("name") if isinstance(source_select, dict) else None
            if source == SUMMARY_SOURCE:
                if native:
                    try:
                        _native_summary(p, row.get("last_edited_time") or "")
                    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
                        raise WeeklyError("MEGIBOW_WEEKLY_ROW_INVALID") from None
                weeks.summary_count += 1
                if weeks.summary is None:  # a second one is a stray: ignored, never counted
                    weeks.summary = {
                        "id": row.get("id"),
                        "counts": {
                            a: ((p.get(DISPLAY_FIELDS[a]) if native else p.get(a)) or {}).get("number")
                            for a in C.ACTIVITIES
                        },
                        "visible": bool((p.get(VISIBLE_FIELD) or {}).get("checkbox")),
                    }
                else:
                    ignored += 1
                continue
            stamp = row.get("last_edited_time") or ""
            try:
                start = (
                    _native_row(p, stamp)
                    if native
                    else (((p.get("Week Start") or {}).get("date") or {}).get("start") or "")
                )
                week = monday(date.fromisoformat(start[:10]))
                stored = {a: _number(p.get(RAW_FIELDS[a] if native else a)) for a in C.ACTIVITIES}
                over = {a: _number(p.get(o)) for a, o in OVERRIDE.items()}
            except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
                if native:
                    raise WeeklyError("MEGIBOW_WEEKLY_ROW_INVALID") from None
                ignored += 1
                continue
            if week in weeks:
                ignored += 1
                weeks.duplicates += 1
                if stamp <= edited[week]:
                    continue
            weeks[week], edited[week] = (
                {
                    "stored": None
                    if all(n is None for n in stored.values())
                    else {a: n or 0 for a, n in stored.items()},
                    "stored_raw": stored,
                    "over": over,
                    "source": ((p.get("Source") or {}).get("select") or {}).get("name") or "",
                    "id": row.get("id"),
                    "edited": stamp,
                    "revision": _resolution_revision(stamp, stored, over) if native else None,
                    "resolve": bool((p.get(RESOLVE_FIELD) or {}).get("checkbox")),
                    "visible": bool((p.get(VISIBLE_FIELD) or {}).get("checkbox")),
                    "displayed": {a: (p.get(DISPLAY_FIELDS[a]) or {}).get("number") for a in C.ACTIVITIES},
                },
                stamp,
            )
        if not page.get("has_more"):
            if native and weeks.duplicates:
                raise WeeklyError("MEGIBOW_WEEKLY_DUPLICATE_WEEK")
            if native and weeks.summary_count > 1:
                raise WeeklyError("MEGIBOW_WEEKLY_DUPLICATE_SUMMARY")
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
        {a: over[a] + extra.get(a, 0) if over.get(a) is not None else (base or {}).get(a, 0) for a in C.ACTIVITIES},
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
    if rows.summary_count > 1:
        raise WeeklyError("MEGIBOW_WEEKLY_DUPLICATE_SUMMARY")
    if rows.native and live:
        before, _ = read(client, source_id, native=True)
        if _input_snapshot(before) != _input_snapshot(rows):
            raise WeeklyError("MEGIBOW_WEEKLY_CONCURRENT_EDIT")
    have = rows.summary
    if have and have["counts"] == want:
        return "same"
    if not live:
        return "same"
    fields = DISPLAY_FIELDS if rows.native else {a: a for a in C.ACTIVITIES}
    numbers = {fields[a]: {"number": want[a]} for a in C.ACTIVITIES}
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
                    **({VISIBLE_FIELD: {"checkbox": True}} if rows.native else {}),
                    **numbers,
                },
            },
        )
        result = "created"
    ok, _ = readback.confirmed(
        lambda: read(client, source_id, native=rows.native)[0],
        lambda after: (
            after.summary is not None
            and after.summary["counts"] == want
            and (not rows.native or _input_snapshot(after) == _input_snapshot(rows))
        ),
    )
    if not ok:
        raise WeeklyError("MEGIBOW_WEEKLY_VERIFY_FAILED")
    return result


def _input_fingerprint(row):
    return (row.get("stored_raw"), row.get("over"))


def _input_snapshot(rows):
    return {week: _input_fingerprint(row) for week, row in rows.items()}


def sync_displayed(client, source_id, rows, displayed, live):
    """Persist only derived outputs for native linked views; create blank-input placeholders for visible weeks."""
    if rows.duplicates or rows.summary_count > 1:
        raise WeeklyError("MEGIBOW_WEEKLY_AMBIGUOUS_ROWS")
    if not live:
        return {"created": 0, "updated": 0, "verified": True}
    before = {w: _input_fingerprint(row) for w, row in rows.items() if w in displayed}
    created = updated = 0
    for week, counts in displayed.items():
        values = {DISPLAY_FIELDS[a]: {"number": (counts or {}).get(a)} for a in C.ACTIVITIES}
        row = rows.get(week)
        if row is None:
            client.call_once(
                "POST",
                "/pages",
                {
                    "parent": {"type": "data_source_id", "data_source_id": source_id},
                    "properties": {
                        "Week": {"title": rich_text(f"Week of {week.strftime('%b')} {week.day}")},
                        "Week Start": {"date": {"start": week.isoformat()}},
                        "Source": {"select": {"name": "Engine"}},
                        **{RAW_FIELDS[a]: {"number": None} for a in C.ACTIVITIES},
                        **{o: {"number": None} for o in OVERRIDE.values()},
                        RESOLVE_FIELD: {"checkbox": False},
                        VISIBLE_FIELD: {"checkbox": True},
                        **values,
                    },
                },
            )
            created += 1
        elif row.get("displayed") != counts:
            client.update_page_properties(row["id"], values)
            updated += 1
    after, _ = read(client, source_id, native=True)
    if after.duplicates or after.summary_count > 1:
        raise WeeklyError("MEGIBOW_WEEKLY_AMBIGUOUS_ROWS")
    for week, counts in displayed.items():
        row = after.get(week)
        expected = counts or {a: None for a in C.ACTIVITIES}
        if row is None or row["displayed"] != expected:
            raise WeeklyError("MEGIBOW_WEEKLY_VERIFY_FAILED")
        if week in before and _input_fingerprint(row) != before[week]:
            raise WeeklyError("MEGIBOW_WEEKLY_CONCURRENT_EDIT")
        if week not in before and (row["stored"] is not None or any(v is not None for v in row["over"].values())):
            raise WeeklyError("MEGIBOW_WEEKLY_CONCURRENT_EDIT")
    return {"created": created, "updated": updated, "verified": True}


def sync_visibility(client, source_id, window, live):
    """Keep `Dashboard visible` exact: true for the Chicago-Monday window (current week + previous five) and the one
    summary row, false for every other dated row (expired weeks are hidden, never deleted). Metadata only: no count or
    typed input is written, and the view structure is the view owner's. -> number of rows changed."""
    rows, _ = read(client, source_id, native=True)
    if rows.duplicates or rows.summary_count > 1:
        raise WeeklyError("MEGIBOW_WEEKLY_AMBIGUOUS_ROWS")
    want = {row["id"]: week in window for week, row in rows.items()}
    have = {row["id"]: row["visible"] for row in rows.values()}
    if rows.summary:
        want[rows.summary["id"]], have[rows.summary["id"]] = True, rows.summary["visible"]
    changed = {i: v for i, v in want.items() if have.get(i) != v}
    if not changed or not live:
        return len(changed)
    for page_id, visible in changed.items():
        client.update_page_properties(page_id, {VISIBLE_FIELD: {"checkbox": visible}})
    after, _ = read(client, source_id, native=True)
    if _input_snapshot(after) != _input_snapshot(rows):
        raise WeeklyError("MEGIBOW_WEEKLY_CONCURRENT_EDIT")
    now_have = {row["id"]: row["visible"] for row in after.values()}
    if after.summary:
        now_have[after.summary["id"]] = after.summary["visible"]
    if any(now_have.get(i) != v for i, v in want.items()):
        raise WeeklyError("MEGIBOW_WEEKLY_VERIFY_FAILED")
    return len(changed)


def verify_native(client, source_id, rows, displayed, lifetime):
    """Final pre-stamp check: inputs, six visible values and the full-history row still match the projection."""
    after, _ = read(client, source_id, native=True)
    if _input_snapshot(after) != _input_snapshot(rows):
        raise WeeklyError("MEGIBOW_WEEKLY_CONCURRENT_EDIT")
    if any(
        (after.get(w) or {}).get("displayed") != (counts or {a: None for a in C.ACTIVITIES})
        for w, counts in displayed.items()
    ):
        raise WeeklyError("MEGIBOW_WEEKLY_VERIFY_FAILED")
    if after.summary is None or after.summary["counts"] != lifetime:
        raise WeeklyError("MEGIBOW_WEEKLY_VERIFY_FAILED")


def clear_resolutions(client, source_id, rows, live):
    """Consume explicit one-shot ambiguity confirmations only after the reconciliation state has been saved."""
    pending = [row for row in rows.values() if row.get("resolve")]
    if not pending or not live:
        return 0
    before, _ = read(client, source_id, native=True)
    before_by_id = {row.get("id"): row for row in before.values()}
    for row in pending:
        current = before_by_id.get(row.get("id"))
        if current is None or current.get("revision") != row.get("revision") or not current.get("resolve"):
            raise WeeklyError("MEGIBOW_WEEKLY_CONCURRENT_EDIT")
    for row in pending:
        client.update_page_properties(row["id"], {RESOLVE_FIELD: {"checkbox": False}})
    after, _ = read(client, source_id, native=True)
    weeks = {row["id"]: week for week, row in rows.items()}
    for old in pending:
        week = weeks.get(old["id"])
        if (
            week is None
            or week not in after
            or after[week].get("resolve")
            or after[week].get("id") != old.get("id")
            or _input_fingerprint(after[week]) != _input_fingerprint(old)
        ):
            raise WeeklyError("MEGIBOW_WEEKLY_RESOLUTION_VERIFY_FAILED")
    return len(pending)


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
            properties = _props(w, engine, "Engine")
            if rows.native:
                properties = {k: v for k, v in properties.items() if k not in C.ACTIVITIES}
                properties.update({RAW_FIELDS[a]: {"number": engine[a]} for a in C.ACTIVITIES})
                properties.update({o: {"number": None} for o in OVERRIDE.values()})
                properties.update({n: {"number": None} for n in DISPLAY_FIELDS.values()})
                properties[RESOLVE_FIELD] = {"checkbox": False}
            client.call_once(
                "POST",
                "/pages",
                {
                    "parent": {"type": "data_source_id", "data_source_id": source_id},
                    "properties": properties,
                },
            )
            out["created"] += 1
            wanted[w] = engine
        # A typed row is never rewritten: finalizing it with the engine reading discards human-entered values.
    if wanted:
        ok, _ = readback.confirmed(
            lambda: read(client, source_id)[0],
            lambda after: all((after.get(w) or {}).get("stored") == c for w, c in wanted.items()),
        )
        if not ok:
            raise WeeklyError("MEGIBOW_WEEKLY_VERIFY_FAILED")
    return out
