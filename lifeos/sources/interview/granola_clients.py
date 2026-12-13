"""Granola meetings that are not interviews: each becomes one row of the Meetings database.

A meeting that matches no Interview OS round is routed by attendees: a client attendee gives TGP, only Bytalos people
(and personal mailboxes) give Bytalos, and with no attendee evidence the title decides. Anything else becomes an
Unfiled
row that the owner files by hand. A row carrying a transcript that is not ours is never touched. The caller
(granola_auto) owns the catalog, the purge and the per-run cap. Codes and counts only; never titles or names.
"""

# A meeting leaves Oracle only after its row is written and read back and the catalog row is saved and read back.
import re

from lifeos.platform.notion.notion_ids import notion_id
from lifeos.interview import create, granola_write, notion
from lifeos.interview.granola_match import central_day
from lifeos.platform import hidden
from lifeos.platform.notion import block_batch
from lifeos.platform.notion.notion_adapter import NotionError, rich_text

DATA_SOURCE = notion_id("DATA_SOURCE")
TITLE, DATE, STATUS, FILE_AS, FILED_TO, KEY, LINES = (
    "Meeting",
    "Meeting date",
    "Status",
    "File as",
    "Filed to",
    "Source key",
    "Transcript lines",
)
SCHEMA = {
    TITLE: "title",
    DATE: "date",
    STATUS: "select",
    FILE_AS: "select",
    FILED_TO: "select",
    KEY: "rich_text",
    LINES: "number",
}
CLIENT, INTERNAL, PERSONAL = "TGP", "Bytalos", "Personal"
UNFILED, FILED, DELETED = "Unfiled", "Filed", "Deleted"
CLIENT_DOMAIN, OWN_DOMAIN = "tgpinternational.com", "bytalos.com"
PERSONAL_DOMAINS = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "icloud.com", "me.com", "yahoo.com"}
CLIENT_WORDS, OWN_WORDS = ("tgp", "tpg"), ("bytalos",)
MAX_TITLE = 120
INBOX_SENDER = "Granola"


def _domains(attendees):
    return {a.rsplit("@", 1)[1].strip().lower() for a in attendees if "@" in a and a.rsplit("@", 1)[1].strip()}


def _words(text):
    return set(re.findall(r"[a-z0-9]+", (text or "").lower()))


def route(meeting):
    domains = _domains(meeting.attendees)
    if CLIENT_DOMAIN in domains:
        return CLIENT, "ROUTE_CLIENT_ATTENDEE"
    if OWN_DOMAIN in domains:
        if domains - {OWN_DOMAIN} - PERSONAL_DOMAINS:
            words = _words(meeting.title)  # guests from another company: only a title naming us (and not the client) places it
            if words & set(OWN_WORDS) and not words & set(CLIENT_WORDS):
                return INTERNAL, "ROUTE_INTERNAL_TITLE_GUESTS"
            return None, "ROUTE_OTHER_ATTENDEES"
        return INTERNAL, "ROUTE_INTERNAL_ATTENDEE"
    words = _words(meeting.title)
    client, own = bool(words & set(CLIENT_WORDS)), bool(words & set(OWN_WORDS))
    if client and own:
        return None, "ROUTE_TITLE_AMBIGUOUS"
    if client:
        return CLIENT, "ROUTE_CLIENT_TITLE"
    if own:
        return INTERNAL, "ROUTE_INTERNAL_TITLE"
    return None, "ROUTE_NONE"


def check(client):
    """-> "target_ok" | "target_mismatch" | "target_unreadable": the Meetings data source is reachable and has the
    written columns."""
    try:
        props = client.call("GET", f"/data_sources/{DATA_SOURCE}").get("properties") or {}
        return (
            "target_ok"
            if all((props.get(name) or {}).get("type") == kind for name, kind in SCHEMA.items())
            else "target_mismatch"
        )
    except (NotionError, KeyError, TypeError, ValueError, AttributeError):
        return "target_unreadable"


def title_of(meeting):
    day = central_day(meeting.start) or "undated"
    return f"{day} · {(meeting.title or 'Meeting').strip()}"[:MAX_TITLE]


def _select(name):
    return {"select": {"name": name}}


def _state(status, filed_to=None, lines=None):
    out = {STATUS: _select(status)}
    if filed_to:
        out[FILED_TO] = _select(filed_to)
    if lines is not None:
        out[LINES] = {"number": lines}
    return out


def _props(meeting, key, status, filed_to=None, lines=None):
    day = central_day(meeting.start)
    return {
        TITLE: {"title": rich_text(title_of(meeting))},
        KEY: {"rich_text": rich_text(key)},
        **_state(status, filed_to, lines),
        **({DATE: {"date": {"start": day}}} if day else {}),
    }


def _plain(prop):
    kind = (prop or {}).get("type")
    parts = (prop or {}).get(kind) or []
    if kind in ("title", "rich_text"):
        return "".join(p.get("plain_text", (p.get("text") or {}).get("content", "")) for p in parts)
    if kind == "select":
        return (parts or {}).get("name") if isinstance(parts, dict) else None
    return None


def find(client, key):
    reply = client.query_data_source(
        DATA_SOURCE, {"page_size": 3, "filter": {"property": KEY, "rich_text": {"equals": key}}}
    )
    rows = reply.get("results") if isinstance(reply, dict) else None
    if not isinstance(rows, list) or len(rows) > 1:
        raise NotionError("MEETINGS_ROW_AMBIGUOUS")
    return rows[0] if rows else None


def rows_where(client, status, with_choice):
    """-> [(page id, key, File as)] for rows with this Status; with_choice keeps only rows with a File as picked.
    Complete or NotionError."""
    flt = (
        {
            "and": [
                {"property": STATUS, "select": {"equals": status}},
                {"property": FILE_AS, "select": {"is_not_empty": True}},
            ]
        }
        if with_choice
        else {"property": STATUS, "select": {"equals": status}}
    )
    out, cursor = [], None
    for _ in range(20):
        body = {"page_size": 100, "filter": flt, **({"start_cursor": cursor} if cursor else {})}
        reply = client.query_data_source(DATA_SOURCE, body)
        if not isinstance(reply, dict) or not isinstance(reply.get("results"), list):
            raise NotionError("MEETINGS_READ_INCOMPLETE")
        out += [
            (r["id"], _plain(r["properties"].get(KEY)), _plain(r["properties"].get(FILE_AS))) for r in reply["results"]
        ]
        if not reply.get("has_more"):
            return out
        cursor = reply.get("next_cursor")
    raise NotionError("MEETINGS_READ_INCOMPLETE")


def unfiled_row(client, meeting, key, live):
    if find(client, key):
        return "exists"
    if not live:
        return "planned"
    client.call(
        "POST",
        "/pages",
        {
            "parent": {"type": "data_source_id", "data_source_id": DATA_SOURCE},
            "properties": _props(meeting, key, UNFILED),
        },
    )
    return "created"


def ask_jim(client, meeting, key, notify, environ):
    """One Agent Inbox item per Unfiled meeting (the row's source key makes a rerun a duplicate, never a second item).
    -> "sent" | "exists" | "failed". A meeting nobody can place never waits silent."""
    try:
        row = find(client, key) or {}
        item = {
            "from": INBOX_SENDER,
            "subject": f"Pick File as for this meeting: {title_of(meeting)}"[:160],
            "urgency": "Today",
            "workspace": "Personal",
            "link": str(row.get("url") or ""),
            "details": "LIFE OS could not place it. Open the row in Meetings and set File as to Bytalos, TGP or Personal; the hourly job then files the transcript word for word.",
            "key": f"granola-unfiled-{key}",
        }
        out = notify(item, environ)
    except (NotionError, KeyError, TypeError, ValueError, AttributeError):
        return "failed"
    return ("exists" if out.get("duplicate") else "sent") if out.get("ok") else "failed"


def set_status(client, page_id, status, filed_to=None, lines=None):
    client.call_once("PATCH", f"/pages/{page_id}", {"properties": _state(status, filed_to, lines)})


def _marker_block(marker):
    return {"object": "block", "type": "paragraph", "paragraph": {"rich_text": [hidden.run(marker)]}}


def _read_back(client, page_id):
    """(marker, transcript lines, block count, first paragraph). A row compacted into ordered child pages (a valid
    reconstruction manifest on the page) is read as the original ordered blocks rebuilt from them and proved against the
    manifest's recorded length and SHA-256; any manifest that does not check out raises BatchError. An intact row is read
    exactly as before."""
    found = notion.children(client, page_id, [400])
    budget = [400]
    rebuilt = block_batch.rebuilt_top_level(found, lambda block_id: notion.children(client, block_id, budget))
    found = found if rebuilt is None else rebuilt
    paras = [b for b in found if b.get("type") == "paragraph"]
    texts = [notion.text(b) for b in paras]
    first = (hidden.refs(paras[0]) or [texts[0] if texts else ""])[0] if paras else ""
    return first, texts[2:], len(found), (paras[0] if paras else None)


def write(client, filed_to, meeting, key, envelope, live, header=()):
    """File one meeting's transcript on its Meetings row, creating the row if it has none. -> (code, counts), code
    being a TRANSCRIPT_* or CLIENT_PAGE_NOT_OURS constant."""
    counts = {
        "segments": len(envelope.segments),
        "blocks_planned": 0,
        "blocks_written": 0,
        "readback_ok": 0,
        "readback_failed": 0,
    }
    marker = f"{create.ACCEPTED}{envelope.source_content_sha256}"
    body = granola_write.blocks(envelope, header)
    body[0] = _marker_block(marker)
    want = granola_write.header_lines(header) + granola_write.lines(envelope)
    counts["blocks_planned"] = len(body)
    row = find(client, key)
    page = row["id"] if row else None
    if page:
        try:
            first, got, total, head = _read_back(client, page)
        except block_batch.BatchError:  # a compacted row that does not rebuild is never called filed and never touched
            counts["readback_failed"] = 1
            return "TRANSCRIPT_READBACK_MISMATCH", counts
        if first == marker:  # a page of ours counts as filed only if it reads back whole, never on the marker alone
            if granola_write.digest(got) != granola_write.digest(want) or total != len(body):
                counts["readback_failed"] = 1
                return "TRANSCRIPT_READBACK_MISMATCH", counts
            if live and head is not None and not hidden.refs(head):
                try:
                    client.call_once(
                        "PATCH", f"/blocks/{head['id']}", {"paragraph": _marker_block(marker)["paragraph"]}
                    )
                except NotionError:
                    pass
            if live and _plain(row["properties"].get(STATUS)) != FILED:
                set_status(client, page, FILED, filed_to, len(envelope.segments))
            return "TRANSCRIPT_NOOP", counts
        if total:
            return (
                "CLIENT_PAGE_NOT_OURS",
                counts,
            )  # the page already holds something that is not this transcript: never touched
    if not live:
        return "TRANSCRIPT_PLANNED", counts
    batch = granola_write.FIRST_BATCH
    try:
        if page is None:
            page = client.call(
                "POST",
                "/pages",
                {
                    "parent": {"type": "data_source_id", "data_source_id": DATA_SOURCE},
                    "properties": _props(meeting, key, UNFILED),
                    "children": body[:batch],
                },
            )["id"]
            counts["blocks_written"] = min(len(body), batch)
            start = batch
        else:
            start = 0
        for at in range(start, len(body), batch):
            client.call("PATCH", f"/blocks/{page}/children", {"children": body[at : at + batch]})
            counts["blocks_written"] = min(len(body), at + batch)
    except NotionError:
        return "TRANSCRIPT_WRITE_FAILED", counts
    try:
        first, got, total, _ = _read_back(client, page)
    except NotionError:
        return "TRANSCRIPT_READBACK_MISMATCH", counts
    if first == marker and granola_write.digest(got) == granola_write.digest(want) and total == len(body):
        counts["readback_ok"] = 1
        try:
            set_status(client, page, FILED, filed_to, len(envelope.segments))
        except NotionError:
            pass
        return "TRANSCRIPT_WRITTEN", counts
    counts["readback_failed"] = 1
    return "TRANSCRIPT_READBACK_MISMATCH", counts
