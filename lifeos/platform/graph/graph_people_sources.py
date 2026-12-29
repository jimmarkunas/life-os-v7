"""Jim's people as one hashed record each: iCloud contacts, Gmail, Calendar, Granola, the LinkedIn sheet and what Jim stated in chat.

Manual rows can come from one private local file (JSON lines, outside the repository, deleted after the load); approved live readers add bounded Gmail
header and structured memory rows in memory. A person row is (source, name, company, email, a day,
for an attendee the meeting) or a fact row (source "fact": a relationship conclusion, its evidence source, a pointer and a day; never the text read).
One Person per human: the same email (a Contacts card's every email counts), the same phone number on records whose first names agree, or the same
full first-and-last name (from any source, Jim Dec 15 2026), is one record and its company changes are dated history (WORKS_AT). A phone that
records with different first names share (a switchboard, a household line) joins nothing. A one-word name or an initial stays apart. A name merge is tagged `name-match` on its source reference so
it can be reversed. A relationship (co-founder, worked for, advises) is written only when two independent sources agree or Jim said it; one inferred source
is a proposal for the Agent Inbox. Only the Personal workspace. Names stay in this process, the Inbox and Aura."""

import json
import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from email.utils import getaddresses

from lifeos.platform import people_mail
from lifeos.platform.graph import graph_index as gi
from lifeos.platform.graph.graph_life_key import id_key, key, norm
from lifeos.platform.graph.graph_memory_statement import memory_statement
from lifeos.platform.graph.graph_sources import SourceError, retry_read
from lifeos.platform.clock import CT as CENTRAL_ZONE

SOURCES = ("contacts", "linkedin", "gmail", "calendar", "granola", "memory")
PREFIX = {
    "contacts": "contacts",
    "linkedin": "drive",
    "gmail": "gmail",
    "calendar": "calendar",
    "granola": "granola",
    "memory": "memory",
}
LINKS = {"works_at": "WORKS_AT", "co_founder_of": "CO_FOUNDER_OF", "worked_for": "WORKED_FOR", "advises": "ADVISES"}
RUN = "people2"
# Owner-approved reversible hides. Keep only hashed graph ids here; removing an id restores it on the next refresh.
OWNER_SUPPRESSED_PERSON_IDS = frozenset(
    {
        "Person:231ca8a296e36320",
        "Person:c63fc79768903646",
        "Person:bd8605c15b8087bb",
        "Person:5348bfabf1b16428",
    }
)
GMAIL_DAYS, QUIET_DAYS = 365, 183
MAX_GMAIL_PAGES = 400
GMAIL_SECONDS = 240  # one source may not use the whole unit's time; past this it fails with the reason time_cap
MAX_SOURCE_PAGES = 500
CALLS_PER_MINUTE = (
    50  # the gateway refuses a caller over its call limit (HTTP 429); stay well under it and never ask it to loosen
)
RETRY_WAITS = (5, 30, 60)  # one transient provider fault must not discard every page already read
CALENDAR_DAYS = 365
GRANOLA_DAYS = 30
_DAY = gi._PATTERN["start"]
_FIELDS = (
    "name",
    "company",
    "email",
    "day",
    "mid",
    "mtitle",
    "kind",
    "src",
    "rel",
    "stated",
    "up",
    "source_key",
    "emails",
    "phones",
)
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _fail(excluded, source, why, reply=None):
    """Mark one source unavailable with a fixed reason code (and the gateway's own error code when it gave one); nothing silent."""
    excluded[f"people_{source}_unavailable"] = 1
    excluded[f"people_{source}_reason"] = why
    error = reply.get("error") if isinstance(reply, dict) else None
    if isinstance(error, str) and re.fullmatch(r"[a-z_]{3,40}", error):
        excluded[f"people_{source}_error"] = error


def _paced(read):
    """-> `read` that never makes more than CALLS_PER_MINUTE calls in any 60 seconds (it sleeps until the oldest call ages out)."""
    recent = []

    def paced(operation, arguments):
        while True:
            now = time.monotonic()
            recent[:] = [t for t in recent if now - t < 60.0]
            if len(recent) < CALLS_PER_MINUTE:
                break
            time.sleep(max(60.0 - (now - recent[0]), 0.1))
        recent.append(time.monotonic())
        return read(operation, arguments)

    return paced


def _retry(read, operation, arguments):
    """-> the gateway reply. A failed call (SourceError) or a `google_unavailable` reply is retried after each wait in RETRY_WAITS;
    after the last wait the final SourceError or reply stands."""
    return retry_read(read, operation, arguments, RETRY_WAITS)


def _gmail_pages(read, cache, after, before, started, on_page):
    """Read Gmail newest-first from `after` (up to, not including, `before`), page by page. Each page is validated, stored in
    the cache, and reported to `on_page(oldest day on the page)`. -> (code, error): ("", "") when every page was read."""
    page_token, page_tokens = None, set()
    for _ in range(MAX_GMAIL_PAGES):
        if time.monotonic() - started > GMAIL_SECONDS:
            return "time_cap", ""
        arguments = {"account": "personal", "after": after.isoformat(), "limit": 25}
        if before is not None:
            arguments["before"] = before.isoformat()
        if page_token:
            arguments["page_token"] = page_token
        try:
            reply = _retry(read, "gmail_headers", arguments)
        except SourceError:
            return "source_error", ""
        data = reply.get("data") if isinstance(reply, dict) else None
        messages = data.get("results") if isinstance(data, dict) else None
        if not isinstance(reply, dict) or reply.get("ok") is not True or not isinstance(messages, list):
            error = reply.get("error") if isinstance(reply, dict) else None
            return "bad_reply", error if isinstance(error, str) and re.fullmatch(r"[a-z_]{3,40}", error) else ""
        stored, days = [], []
        for message in messages:
            rows = _gmail_message_rows([message]) if isinstance(message, dict) else None
            if rows is None or not isinstance(message.get("id"), str):
                return "bad_shape", ""
            day = datetime.fromtimestamp(int(message["internal_date"]) / 1000, timezone.utc).date()
            days.append(day)
            stored.append((message["id"], day, [[r["name"], r["email"]] for r in rows]))
        try:
            on_page(stored, min(days) if days else None)
        except Exception:  # noqa: BLE001 - the store faulted; the page is simply read again next run
            return "store_error", ""
        page_token = data.get("next_page_token")
        if not data.get("truncated"):
            return ("", "") if page_token is None else ("bad_page_token", "")
        if not isinstance(page_token, str) or not page_token or page_token in page_tokens:
            return "bad_page_token", ""
        page_tokens.add(page_token)
    return "too_many_pages", ""


def _gmail_people(read, after, excluded, cache=None):
    """-> Gmail person rows (From/To only) for the last twelve months, from the Gmail people cache. Each run reads only mail
    newer than the cache holds, then fills older months until the time cap; the rest waits for the next run (reason
    `backfill` while the window is not yet whole). The gateway operation never returns a message body."""
    if read is None:
        _fail(excluded, "gmail", "no_key")
        return []
    try:
        cache = cache or people_mail.Cache()
        newest, oldest = cache.cover()
    except Exception:  # noqa: BLE001 - fixed code only; no driver detail escapes
        _fail(excluded, "gmail", "store_error")
        return []
    horizon = date.fromisoformat(after)
    today = horizon + timedelta(days=GMAIL_DAYS)
    started = time.monotonic()
    state = {"newest": newest, "oldest": oldest}
    code, error = "", ""
    if (
        newest is not None and newest < today
    ):  # new mail since the last run; two days back so a late-arriving message is not missed

        def forward(stored, _day):
            cache.commit_page(stored)

        code, error = _gmail_pages(read, cache, max(newest - timedelta(days=2), horizon), None, started, forward)
        if not code:
            cache.commit_page([], newest=today)
            state["newest"] = today
    if not code and (state["oldest"] is None or state["oldest"] > horizon):

        def back(stored, day):
            move = {}
            if state["newest"] is None:
                move["newest"] = today
                state["newest"] = today
            if day is not None and (state["oldest"] is None or day < state["oldest"]):
                move["oldest"] = day
                state["oldest"] = day
            cache.commit_page(stored, **move)

        before = state["oldest"] + timedelta(days=1) if state["oldest"] is not None else None
        code, error = _gmail_pages(read, cache, horizon, before, started, back)
        if not code:
            cache.commit_page([], oldest=horizon)
            state["oldest"] = horizon
    try:
        held = cache.load(horizon)
    except Exception:  # noqa: BLE001
        _fail(excluded, "gmail", "store_error")
        return []
    rows = [
        {"s": "gmail", "name": name, "email": email, "day": day.isoformat()}
        for day, people in held
        for name, email in people
    ]
    if not rows and code:  # nothing held and the read failed: the source is unavailable, with the reason
        _fail(excluded, "gmail", code)
        if error:
            excluded["people_gmail_error"] = error
        return []
    if code or (state["oldest"] is not None and state["oldest"] > horizon):
        excluded["people_gmail_partial"] = 1
        excluded["people_gmail_reason"] = code or "backfill"
        if error:
            excluded["people_gmail_error"] = error
    excluded["people_gmail_covered_days"] = (today - state["oldest"]).days if state["oldest"] else 0
    excluded["people_gmail_messages"] = len(held)
    excluded["people_gmail_rows"] = len(rows)
    return rows


def _gmail_message_rows(messages):
    """-> person rows from one page of validated Gmail metadata."""
    rows = []
    for message in messages:
        if not isinstance(message, dict) or not isinstance(message.get("internal_date"), str):
            return None
        try:
            day = datetime.fromtimestamp(int(message["internal_date"]) / 1000, timezone.utc).date().isoformat()
        except (ValueError, OverflowError, OSError):
            return None
        for header in (message.get("from", ""), message.get("to", "")):
            if not isinstance(header, str):
                return None
            for display, address in getaddresses([header]):
                address = address.strip().lower()
                if address.count("@") != 1 or any(c.isspace() for c in address):
                    continue
                local, domain = address.split("@", 1)
                if not local or not domain:
                    continue
                if local.casefold().replace("-", "") in {"noreply", "mailerdaemon"}:
                    continue
                name = " ".join(display.strip().strip('"').split())
                if not name:
                    name = re.sub(r"[._+-]+", " ", local).title()
                if len(name) >= 4:
                    rows.append({"s": "gmail", "name": name, "email": address, "day": day})
    return rows


def _identity(name, email):
    """-> an attendee name and normalized optional email."""
    name = " ".join(str(name or "").strip().strip('"').split())
    email = str(email or "").strip().lower()
    if email.count("@") != 1 or any(c.isspace() for c in email) or not all(email.split("@", 1)):
        email = ""
    if not name and email:
        name = re.sub(r"[._+-]+", " ", email.split("@", 1)[0]).title()
    return name, email


def _calendar_people(read, now, excluded):
    """-> Personal Calendar attendee rows from the prior 365 days, with every event page read."""
    if read is None:
        _fail(excluded, "calendar", "no_key")
        return []
    ct = CENTRAL_ZONE
    now = now or datetime.now(ct)
    now = now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now
    now = now.astimezone(ct)
    cursor, end = now - timedelta(days=CALENDAR_DAYS), now
    events, rows = set(), []
    while cursor < end:
        high = min(cursor + timedelta(days=31), end)
        page_token, seen_tokens = None, set()
        for _ in range(MAX_SOURCE_PAGES):
            args = {
                "account": "personal",
                "time_min": cursor.isoformat(timespec="seconds"),
                "time_max": high.isoformat(timespec="seconds"),
                "limit": 25,
            }
            if page_token:
                args["page_token"] = page_token
            try:
                reply = _retry(read, "calendar_events", args)
            except SourceError:
                _fail(excluded, "calendar", "source_error")
                return []
            data = reply.get("data") if isinstance(reply, dict) else None
            found = data.get("results") if isinstance(data, dict) else None
            if not isinstance(reply, dict) or reply.get("ok") is not True or not isinstance(found, list):
                _fail(excluded, "calendar", "bad_reply", reply)
                return []
            for event in found:
                if not isinstance(event, dict) or not isinstance(event.get("id"), str):
                    _fail(excluded, "calendar", "bad_shape")
                    return []
                if event["id"] in events:
                    continue
                attendees = event.get("attendees")
                day = str(event.get("start") or "")[:10]
                if not isinstance(attendees, list) or not _DAY.match(day):
                    _fail(excluded, "calendar", "bad_shape")
                    return []
                events.add(event["id"])
                title = event.get("summary") if isinstance(event.get("summary"), str) else ""
                for attendee in attendees:
                    if not isinstance(attendee, dict):
                        _fail(excluded, "calendar", "bad_shape")
                        return []
                    name, email = _identity(attendee.get("name"), attendee.get("email"))
                    if len(name) >= 4:
                        rows.append(
                            {
                                "s": "calendar",
                                "name": name,
                                "email": email,
                                "day": day,
                                "mid": event["id"],
                                "mtitle": title,
                            }
                        )
            page_token = data.get("next_page_token")
            more = bool(data.get("has_more"))
            if not more:
                if page_token is not None:
                    _fail(excluded, "calendar", "bad_page_token")
                    return []
                break
            if not isinstance(page_token, str) or not page_token or page_token in seen_tokens:
                _fail(excluded, "calendar", "bad_page_token")
                return []
            seen_tokens.add(page_token)
        else:
            excluded["people_calendar_truncated"] = 1
            _fail(excluded, "calendar", "too_many_pages")
            return []
        cursor = high
    excluded["people_calendar_events"] = len(events)
    excluded["people_calendar_rows"] = len(rows)
    return rows


def _granola_people(read, run_day, excluded):
    """-> attendee rows from 30 days of paged Granola searches; meeting notes and transcripts are not read."""
    if read is None:
        _fail(excluded, "granola", "no_key")
        return []
    today = date.fromisoformat(run_day)
    meetings, rows = set(), []
    for offset_day in range(GRANOLA_DAYS):
        day = (today - timedelta(days=GRANOLA_DAYS - offset_day - 1)).isoformat()
        page_offset, seen_offsets = 0, set()
        for _ in range(MAX_SOURCE_PAGES):
            try:
                reply = _retry(
                    read, "granola_search", {"from_date": day, "to_date": day, "limit": 25, "offset": page_offset}
                )
            except SourceError:
                _fail(excluded, "granola", "source_error")
                return []
            data = reply.get("data") if isinstance(reply, dict) else None
            found = data.get("meetings") if isinstance(data, dict) else None
            if not isinstance(reply, dict) or reply.get("ok") is not True or not isinstance(found, list):
                _fail(excluded, "granola", "bad_reply", reply)
                return []
            for meeting in found:
                if not isinstance(meeting, dict) or not isinstance(meeting.get("id"), str):
                    _fail(excluded, "granola", "bad_meeting")
                    return []
                if meeting["id"] in meetings:
                    continue
                attendees = meeting.get("attendees")
                if not isinstance(attendees, list) or str(meeting.get("start") or "")[:10] != day:
                    _fail(excluded, "granola", "bad_attendees_or_day")
                    return []
                meetings.add(meeting["id"])
                title = meeting.get("title") if isinstance(meeting.get("title"), str) else ""
                for identity in attendees:
                    if not isinstance(identity, str):
                        _fail(excluded, "granola", "bad_attendee")
                        return []
                    parsed = getaddresses([identity])
                    display, address = parsed[0] if parsed and "@" in parsed[0][1] else (identity, "")
                    name, email = _identity(display, address)
                    if len(name) >= 4:
                        rows.append(
                            {
                                "s": "granola",
                                "name": name,
                                "email": email,
                                "day": day,
                                "mid": meeting["id"],
                                "mtitle": title,
                            }
                        )
            page_offset = data.get("next_offset")
            if page_offset is None:
                break
            if type(page_offset) is not int or page_offset <= 0 or page_offset in seen_offsets:
                _fail(excluded, "granola", "bad_page_token")
                return []
            seen_offsets.add(page_offset)
        else:
            excluded["people_granola_truncated"] = 1
            _fail(excluded, "granola", "too_many_pages")
            return []
    excluded["people_granola_meetings"] = len(meetings)
    excluded["people_granola_rows"] = len(rows)
    return rows


def _memory_people(read, run_day, excluded):
    """-> memory person/fact rows only for explicit employment statements, or Jim's own quoted co-founder words in a [decision]; no prose is retained."""
    if read is None:
        _fail(excluded, "memory", "no_key")
        return []
    try:
        reply = _retry(
            read,
            "memory_recall",
            {
                "workspace": "Personal",
                "query": "people and work relationships Jim explicitly stated: named people, who works or worked at which company",
                "top_k": 3,
            },
        )
    except SourceError:
        _fail(excluded, "memory", "source_error")
        return []
    # the first-class memory tool replies flat ({"ok": true, "items": [...], ...}); memory_tools.unwrap lifts `data` to the top
    items = reply.get("items") if isinstance(reply, dict) else None
    if not isinstance(reply, dict) or reply.get("ok") is not True or not isinstance(items, list):
        _fail(excluded, "memory", "bad_reply", reply)
        return []
    rows = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("text"), str):
            _fail(excluded, "memory", "bad_shape")
            return []
        said = memory_statement(item["text"])
        if not said:
            continue
        name, company, facts = said["name"], said["company"], [(said["kind"], said["rel"])]
        day = item.get("stored_at_ct", "")
        day = day[:10] if isinstance(day, str) and _DAY.match(day[:10]) else run_day
        rows.append({"s": "memory", "name": name, "company": company, "day": day})
        rows.extend(
            {
                "s": "fact",
                "src": "memory",
                "name": name,
                "kind": kind,
                "company": company,
                "day": day,
                "rel": rel,
                "stated": "1",
            }
            for kind, rel in facts
        )
    excluded["people_memory_items"] = len(items)
    excluded["people_memory_rows"] = len(rows)
    return rows


# Jim, Dec 15 2026 (Jira 18820): Oracle's Bitwarden machine account may read exactly these nine existing secrets, per secret.
HOSTINGER_NAMES = {
    "LIFEOS_ACQ_" + f: "lifeos/github-actions/LIFEOS_ACQ_" + f
    for f in (
        "DB_NAME",
        "DB_PASSWORD",
        "DB_USER",
        "SSH_HOST",
        "SSH_JUMP_KEY",
        "SSH_KNOWN_HOSTS",
        "SSH_PORT",
        "SSH_PRIVATE_KEY",
        "SSH_USER",
    )
}


def use_hostinger_settings(values):
    """Put the granted settings into this process only (never a file or a log); the LinkedIn reader's tunnel reads them from there."""
    os.environ.update(values)


def _linkedin_people(run_day, excluded):
    """-> current and historical LinkedIn positions from the existing Hostinger network store."""
    try:
        from lifeos.platform import db

        with db.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT p.person_key, p.display_name, p.connected_on, p.last_observed, "
                "s.company_name, s.title, s.source_observed_at, s.position_state, "
                "(SELECT MAX(imported_at) FROM v7_network_batches WHERE status='COMPLETE' AND imported_at IS NOT NULL), "
                "(SELECT MAX(connected_on) FROM v7_network_people WHERE status='ACTIVE'), "
                "(SELECT COUNT(*) FROM v7_network_batches WHERE status<>'COMPLETE' AND id > "
                "(SELECT COALESCE(MAX(id), 0) FROM v7_network_batches WHERE status='COMPLETE')) "
                "FROM v7_network_people p LEFT JOIN v7_network_positions s ON s.person_id=p.id "
                "WHERE p.status='ACTIVE' ORDER BY p.id, s.first_observed"
            )
            records = cursor.fetchall()
    except Exception as exc:  # noqa: BLE001 — fixed status only; no driver detail escapes
        _fail(excluded, "linkedin", "store_error")
        text = str(exc)
        excluded["people_linkedin_error"] = text if re.fullmatch(r"STORE_[A-Z_]{3,40}", text) else type(exc).__name__
        excluded["people_linkedin_degraded"] = 1
        return []
    if not records:
        _fail(excluded, "linkedin", "no_rows")
        excluded["people_linkedin_degraded"] = 1
        return []
    newest = records[0][9]
    if hasattr(newest, "year"):
        excluded["people_linkedin_status"] = f"LinkedIn last updated {newest:%b} {newest.day} {newest.year}"
    imported = records[0][8]
    if imported is None:
        _fail(excluded, "linkedin", "never_imported")
        excluded["people_linkedin_degraded"] = 1
        return []
    imported = imported.replace(tzinfo=timezone.utc) if imported.tzinfo is None else imported
    imported = imported.astimezone(CENTRAL_ZONE)
    if datetime.now(CENTRAL_ZONE) - imported > timedelta(days=7):
        # an old import still holds dated positions: load them, reported partial and stale (dropping them retired every Drive company link)
        excluded.update(people_linkedin_degraded=1, people_linkedin_partial=1, people_linkedin_reason="stale")
    if records[0][10]:
        # a newer import stopped halfway, so old and new rows are mixed: never "only old", whatever the age
        excluded.update(
            people_linkedin_degraded=1, people_linkedin_partial=1, people_linkedin_reason="import_unfinished"
        )
    rows = []
    for person_key, name, connected, observed, company, title, position_day, state, *_ in records:
        day = position_day or observed or connected or run_day
        day = day.isoformat()[:10] if hasattr(day, "isoformat") else str(day)[:10]
        if not isinstance(person_key, str) or not person_key or not isinstance(name, str):
            _fail(excluded, "linkedin", "bad_shape")
            excluded["people_linkedin_degraded"] = 1
            return []
        rows.append({"s": "linkedin", "name": name, "company": company or "", "day": day, "source_key": person_key})
    excluded["people_linkedin_people"] = len({row[0] for row in records})
    excluded["people_linkedin_rows"] = len(rows)
    return rows


def live_people_rows(read, run_day, excluded=None, now=None):
    """-> private source rows from approved readers; only count fields leave this process."""
    excluded = {} if excluded is None else excluded
    after = (date.fromisoformat(run_day) - timedelta(days=GMAIL_DAYS)).isoformat()
    point = now or datetime.now(CENTRAL_ZONE)
    read = _paced(read)
    # The small sources read first so the long Gmail and Calendar loops cannot use up the gateway's call allowance before them.
    linkedin = _linkedin_people(run_day, excluded)
    granola = _granola_people(read, run_day, excluded)
    memory = _memory_people(read, run_day, excluded)
    calendar = _calendar_people(read, point, excluded)
    gmail = _gmail_people(read, after, excluded)
    rows = [*gmail, *calendar, *granola, *memory, *linkedin]
    excluded.setdefault("people_contacts_unavailable", 1)
    excluded.setdefault("people_linkedin_unavailable", 1)
    return rows


def live_people_records(read, run_day, excluded=None, now=None, additional_rows=(), additional_sources=()):
    """-> graph records from the approved Personal source rows."""
    excluded = {} if excluded is None else excluded
    rows = [*live_people_rows(read, run_day, excluded, now), *additional_rows]
    if "contacts" in additional_sources or any(
        isinstance(row, dict) and row.get("s") == "contacts" for row in additional_rows
    ):
        excluded.pop("people_contacts_unavailable", None)
        excluded["people_contacts_rows"] = sum(
            1 for row in additional_rows if isinstance(row, dict) and row.get("s") == "contacts"
        )
    counts, proposals, info = {}, [], {}
    nodes, edges, people = people_records(rows, run_day, counts, proposals, info)
    excluded.update(counts)
    excluded["people_live_records"] = len(people)
    return nodes, edges


def load_rows(path):
    """-> the rows of the private file; any line of the wrong shape stops the load."""
    try:
        with open(path, encoding="utf-8") as handle:
            return [json.loads(line) for line in handle if line.strip()]
    except ValueError:
        raise SourceError("SOURCE_SHAPE") from None


def _row(raw):
    if not isinstance(raw, dict) or raw.get("s") not in (*SOURCES, "fact") or raw.get("src", "contacts") not in SOURCES:
        raise SourceError("SOURCE_SHAPE")
    if raw["s"] == "fact" and raw.get("kind") not in (*LINKS, "bytalos"):
        raise SourceError("SOURCE_SHAPE")
    if any(raw.get(f) is not None and not isinstance(raw[f], str) for f in _FIELDS):
        raise SourceError("SOURCE_SHAPE")
    # one line of printable text: an emoji joiner or other invisible character in a name is refused by the graph, so it goes here
    row = {f: " ".join("".join(c for c in raw.get(f) or "" if c.isprintable() or c.isspace()).split()) for f in _FIELDS}
    emails = sorted({e for e in re.split(r"[\s,;]+", row["emails"].lower()) if _EMAIL.match(e)})
    phones = sorted({p for p in (_phone(t) for t in row["phones"].split(",")) if p})
    return {**row, "s": raw["s"], "email": row["email"].lower(), "emails": " ".join(emails), "phones": " ".join(phones)}


def _phone(text):
    """-> the number as digits, a North American number without its leading 1; "" for anything under ten digits (an extension, a short code)."""
    digits = re.sub(r"\D", "", text)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return digits if len(digits) >= 10 else ""


# Not people: a meeting notetaker, a bot, a bulk sender, or a handle. Jim, Dec 15 2026: none of these is a Person node.
_VIA = re.compile(r"^(?P<who>.*?)\s*(?:\(\s*via\s+(?P<paren>[^)]*)\)|\s+via\s+\S.*|\s+from\s+\S.*)$", re.I)
_VIA_PERSON = re.compile(
    r"^(google\s+(docs|sheets|slides|drive|forms|calendar|meet)|calendly)$", re.I
)  # a person's own name, sent through the service
_BOT_NAME = re.compile(
    r"\[bot\]|\bnote ?taker\b|\bfireflies\b|\botter\b|\bread\.ai\b|\bfathom\b|\bmeeting ?bot\b|\bnoreply\b|\bno-reply\b|\bassistant\b"
    r"|^AI[\s-]|[\s-]AI$|\.\.\.|\u2026"
)
_BOT_DOMAIN = (
    "fireflies.ai", "otter.ai", "read.ai", "fathom.video", "tldv.io", "grain.com", "meetgeek.ai", "avoma.com", "sembly.ai",
    "supernormal.com", "krisp.ai", "noota.io", "resource.calendar.google.com", "group.calendar.google.com",
)  # fmt: skip
_BOT_MAILBOX = re.compile(r"note-?taker|\bbot\b|\[bot\]", re.I)
_SYSTEM_MAILBOX = re.compile(
    r"^(no-?reply|do-?not-?reply|donotreply|notifications?|mailer-daemon|calendar-notification|drive-shares[\w-]*|bounces?[\w-]*)([+.@-]|$)",
    re.I,
)


def _clean_person_row(row):
    """-> (row, why): the row with a service suffix stripped from its name and a system address cleared, or (None, "bot") when it is
    not a person (a notetaker, a bot, a bulk sender, a truncated name). A system address (no-reply, shared notifications) is never an identity."""
    name, email = row["name"], row["email"]
    domain = email.rsplit("@", 1)[-1]
    local = email.split("@", 1)[0]
    if domain in _BOT_DOMAIN or domain.endswith(tuple("." + d for d in _BOT_DOMAIN)) or _BOT_MAILBOX.search(local):
        return None, "bot"
    via = _VIA.match(name)
    if via:
        if via["paren"] is None or not _VIA_PERSON.match(via["paren"].strip()) or not via["who"].strip():
            return None, "bot"
        name = " ".join(via["who"].split())
    if _BOT_NAME.search(name):
        return None, "bot"
    cleared = "" if _SYSTEM_MAILBOX.match(local) else email
    return {**row, "name": name, "email": cleared}, ""


def _weak(row):
    """A handle, not a person's name: a one-word or digit-bearing name from a source that is not Jim's own Contacts or the LinkedIn network."""
    if row["s"] in ("contacts", "linkedin"):
        return False
    words = row["name"].split()
    return len(words) < 2 or any(re.search(r"\d", w) for w in words)


def _full(name):
    """A first-and-last name: at least two words, none of them an initial."""
    words = norm(name).split()
    return len(words) > 1 and all(len(w) > 1 for w in words)


def _clusters(rows, counts):
    """-> (groups of row numbers, the rows a name match joined). Union-find: a shared email, a shared phone on rows whose first names agree, the same
    name and company, or the same full name (from any source) is one person."""
    parent = list(range(len(rows)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(marks):
        seen = {}
        for i, mark in marks:
            parent[find(i)] = find(seen.setdefault(mark, i))

    before = len({find(i) for i in range(len(rows))})
    names_on = {}  # an address that more than three different names share (a team or shared mailbox) is nobody's identity
    for r in rows:
        for e in {r["email"], *r["emails"].split()}:
            if e:
                names_on.setdefault(e, set()).add(norm(r["name"]))
    shared_mail = {e for e, names in names_on.items() if len(names) > 3}
    counts["people_email_shared_skipped"] = len(shared_mail)
    union(
        [
            (i, ("e", e))
            for i, r in enumerate(rows)
            for e in {r["email"], *r["emails"].split()}
            if e and e not in shared_mail
        ]
    )
    first = {}  # a phone joins only rows whose first names agree; one that different first names share joins nothing
    for i, r in enumerate(rows):
        for p in r["phones"].split():
            first.setdefault(p, {}).setdefault((norm(r["name"]).split() or [""])[0], []).append(i)
    shared = [p for p, names in first.items() if len(names) > 1]
    counts["people_phone_shared_skipped"] = len(shared)
    union([(i, ("p", p)) for p, names in first.items() if len(names) == 1 for idx in names.values() for i in idx])
    counts["people_email_phone_merged"] = before - len({find(i) for i in range(len(rows))})
    union([(i, ("li", r["source_key"])) for i, r in enumerate(rows) if r["s"] == "linkedin" and r["source_key"]])
    union([(i, ("c", norm(r["name"]), norm(r["company"]))) for i, r in enumerate(rows) if norm(r["company"])])
    named, joined = {}, set()
    for i, r in enumerate(rows):
        named.setdefault(norm(r["name"]), []).append(i)
    for name, idx in named.items():
        roots = {find(i) for i in idx}
        if len(roots) < 2:
            continue
        if not _full(name):
            counts["people_apart_short_name"] = counts.get("people_apart_short_name", 0) + len(roots)
        else:
            union([(i, "n") for i in idx])
            joined.update(idx)
            counts["people_name_match_merged"] = counts.get("people_name_match_merged", 0) + len(roots) - 1
    groups = {}
    for i in range(len(rows)):
        groups.setdefault(find(i), []).append(i)
    return list(groups.values()), joined


# Mail providers and other shared domains: an address there says nothing about an employer.
_SHARED_DOMAINS = frozenset(
    "gmail.com googlemail.com outlook.com hotmail.com live.com msn.com yahoo.com icloud.com me.com mac.com aol.com "
    "proton.me protonmail.com comcast.net att.net verizon.net sbcglobal.net gmx.com zoho.com".split()
)


def _addresses(row):
    return {e for e in {row["email"], *row["emails"].split()} if e.count("@") == 1}


def _domain_companies(rows):
    """-> {mail domain: company name}: a domain that is not a shared mail provider, where the rows that carry a company
    and an address there name one company only. A domain two companies share names none."""
    seen = {}
    for r in rows:
        if r["s"] == "fact" or not norm(r["company"]):
            continue
        for address in _addresses(r):
            domain = address.rsplit("@", 1)[-1]
            if domain not in _SHARED_DOMAINS:
                seen.setdefault(domain, {}).setdefault(norm(r["company"]), r["company"])
    return {domain: next(iter(names.values())) for domain, names in seen.items() if len(names) == 1}


def _basis(ref):
    """The one place a people link gets its label: a link that rests on a name alone is inferred."""
    return "inferred" if gi.name_only(ref) else "confirmed"


def people_records(raw_rows, run_day, excluded=None, proposals=None, info=None, dated=()):
    """-> (nodes, edges, person ids). `excluded` receives counts only; `proposals` the low-confidence facts and `info` per person
    {name, links, last, upcoming} for the Inbox suggestions: both hold names and stay in the private run."""
    excluded = {} if excluded is None else excluded
    proposals, info = ([] if proposals is None else proposals), ({} if info is None else info)
    raw = [_row(r) for r in raw_rows]
    cleaned, tally = [], {"bot": 0, "via": 0, "system_email": 0}
    for r in raw:
        if r["s"] == "fact":
            cleaned.append(r)
            continue
        before = r
        r, why = _clean_person_row(r)
        if r is None:
            tally["bot"] += 1
            continue
        cleaned.append(r)
        tally["via"] += r["name"] != before["name"]
        tally["system_email"] += r["email"] != before["email"]
    raw = cleaned
    excluded.update(
        people_bots_dropped=tally["bot"],
        people_via_stripped=tally["via"],
        people_system_email_cleared=tally["system_email"],
    )
    rows = [r for r in raw if r["s"] != "fact" and len(norm(r["name"])) >= 4]
    facts = [r for r in raw if r["s"] == "fact" and len(norm(r["name"])) >= 4]
    excluded.update(
        people_rows=len(rows), people_rows_no_name=len(raw) - len(facts) - len(rows), people_fact_rows=len(facts)
    )
    groups, joined = _clusters(rows, excluded)
    kept = [sorted(g, key=lambda i: _weak(rows[i])) for g in groups if any(not _weak(rows[i]) for i in g)]
    excluded["people_handles_dropped"] = len(groups) - len(kept)
    groups = kept
    by_domain = _domain_companies(rows)
    by_name = {}
    for group in groups:
        by_name.setdefault(norm(rows[group[0]]["name"]), []).append(group)
    nodes, edges, people, owner = {}, {}, set(), {}

    def node(kind, field, value, name=None, **more):
        who = f"{kind}:{value}"
        nodes[who] = {"kind": kind, field: value, **({"name": name[: gi.TEXT_LIMIT]} if name else {}), **more}
        return who

    def edge(etype, src, dst, ref, day):
        held = edges.get((etype, src, dst))
        if etype == "WORKS_AT" and held and held["evidence_at"] > day:
            return  # an older source never replaces a newer word of the same employer
        edges[(etype, src, dst)] = dict(
            type=etype, src=src, dst=dst, ws="Personal", evidence_at=day, basis=_basis(ref), ref=ref
        )

    owner_suppressed = set()
    for name, same in sorted(by_name.items()):
        for group in same:
            members = [rows[i] for i in group]
            mark = next((m["email"] for m in members if m["email"]), "") or next(
                (norm(m["company"]) for m in members if norm(m["company"])), ""
            )
            ident = key(
                "person", name if len(same) == 1 else f"{name} {mark or '|'.join(sorted({m['s'] for m in members}))}"
            )
            who = f"Person:{ident}"
            if who in OWNER_SUPPRESSED_PERSON_IDS:
                owner_suppressed.add(who)
                continue
            people.add(who)
            owner.setdefault(name, []).append((who, {norm(m["company"]) for m in members}))
            names = {norm(m["name"]): m["name"] for m in members}
            alias = "; ".join(v for k, v in names.items() if k != name)[: gi.TEXT_LIMIT]
            sources = [s for s in SOURCES if any(m["s"] == s for m in members)]
            tag = "name-match-" if joined & set(group) else ""
            last = {"name": members[0]["name"], "links": set(), "last": "", "upcoming": any(m["up"] for m in members)}
            info[who] = last
            nodes[who] = {
                "kind": "Person",
                "person": ident,
                "name": members[0]["name"][: gi.TEXT_LIMIT],
                **({"alias": alias} if alias else {}),
            }
            for n, source in enumerate(sources):
                mine = [m for m in members if m["s"] == source]
                excluded[f"people_from_{source}"] = excluded.get(f"people_from_{source}", 0) + 1
                days = sorted(m["day"] for m in mine if _DAY.match(m["day"]))
                day = days[-1] if days else run_day
                ref = f"{PREFIX[source]}:{RUN}-{tag if n else ''}{day if source in dated else run_day}"
                if source in ("gmail", "calendar", "granola"):
                    last["last"] = max(last["last"], day)
                node_ref = "SourceRef:" + ref
                nodes[node_ref] = {"kind": "SourceRef", "src": ref}
                edge("DOCUMENTED_IN", who, node_ref, ref, day)
                for m in mine:
                    if norm(m["company"]):
                        co = node("Company", "co", key("co", m["company"]), m["company"])
                        edge("WORKS_AT", who, co, ref, m["day"] if _DAY.match(m["day"]) else day)
                    if source in ("calendar", "granola") and m["mid"]:
                        meeting = node("Meeting", "meet", id_key("meet", m["mid"]), m["mtitle"] or None)
                        edge("ATTENDED", who, meeting, ref, m["day"] if _DAY.match(m["day"]) else day)
            if not any(
                norm(m["company"]) for m in members
            ):  # no source gives this person a company: try the mail domain
                found = {
                    by_domain[a.rsplit("@", 1)[-1]]
                    for m in members
                    for a in _addresses(m)
                    if a.rsplit("@", 1)[-1] in by_domain
                }
                if len(found) == 1:
                    first = sources[0]
                    days = sorted(m["day"] for m in members if _DAY.match(m["day"]))
                    stamp = days[-1] if days else run_day
                    company = next(iter(found))
                    # the domain is a guess about the employer: the reference carries the name-match mark, so the link is inferred
                    edge(
                        "WORKS_AT",
                        who,
                        node("Company", "co", key("co", company), company),
                        f"{PREFIX[first]}:{RUN}-name-match-{stamp}",
                        stamp,
                    )
                    excluded["people_company_from_domain"] = excluded.get("people_company_from_domain", 0) + 1
    written = {}
    for f in sorted(facts, key=lambda f: (f["name"], f["kind"], f["company"], f["src"])):
        mine = owner.get(norm(f["name"]), [])
        mine = [w for w, cos in mine if norm(f["company"]) in cos] if len(mine) > 1 else [w for w, _ in mine]
        if (
            f["kind"] == "bytalos" and not mine
        ):  # a Bytalos contact is only a proposal: no Person is written before Jim says yes
            mine = [f"Person:{key('person', f['name'])}"]
        if len(mine) != 1:
            excluded["people_facts_unmatched"] = excluded.get("people_facts_unmatched", 0) + 1
            continue
        written.setdefault((mine[0], f["kind"], norm(f["company"])), []).append(f)
    for (who, kind, co), fs in written.items():
        high = len({f["src"] for f in fs}) > 1 or any(f["stated"] for f in fs)
        day = max([f["day"] for f in fs if _DAY.match(f["day"])] or [run_day])
        name = info.get(who, fs[0])["name"]
        if kind == "bytalos" or not high:
            proposals.append(
                dict(
                    person=name,
                    kind=kind,
                    company=fs[0]["company"],
                    rel=fs[0]["rel"],
                    day=day,
                    key=key("fact", f"{who}|{kind}|{co}"),
                )
            )
            excluded["people_links_proposed"] = excluded.get("people_links_proposed", 0) + 1
            continue
        info[who]["links"].add(kind)
        co_name, ref = fs[0]["company"], f"{PREFIX[fs[0]['src']]}:{RUN}-{run_day}"
        if norm(co_name):
            edge(LINKS[kind], who, node("Company", "co", key("co", co_name), co_name), ref, day)
        nodes[who].update(rel=(fs[0]["rel"] or kind.replace("_", " "))[: gi.TEXT_LIMIT], relc="high")
        excluded[f"people_links_{kind}"] = excluded.get(f"people_links_{kind}", 0) + 1
    excluded.update(
        people_clusters=len(groups),
        people_merged=len(rows) - len(groups),
        people_name_shared=sum(len(g) > 1 for g in by_name.values()),
        people_owner_suppressed=len(owner_suppressed),
    )
    return list(nodes.values()), list(edges.values()), people


def page_name_only(nodes, edges):
    """Recruiter Outreach and the Hiring Pipeline pages know a person by name only. Where the people table holds that person
    too, the name is all that joins them, so those links are inferred. A person only those pages know stays confirmed."""
    refs = ("notion:recruiter-outreach", "notion:hiring-pipeline")
    joined = {e["src"] for e in edges if f":{RUN}-" in e.get("ref", "")}
    out, sources = [], set()
    for e in edges:
        ref = e.get("ref")
        if ref in refs and e["src"] in joined:
            e = {**e, "ref": f"{ref}-name-match", "basis": "inferred"}
            if e["type"] == "DOCUMENTED_IN":
                e["dst"] = f"SourceRef:{e['ref']}"
                sources.add(e["ref"])
        out.append(e)
    return [*nodes, *({"kind": "SourceRef", "src": ref} for ref in sorted(sources))], out


def carry(existing_nodes, existing_edges):
    """-> (nodes, edges) of the people records the graph already holds, so a refresh that has no private file keeps them."""
    edges = [
        {k: v for k, v in e.items() if k != "suppressed"} | ({"basis": "inferred"} if gi.name_only(e["ref"]) else {})
        for e in existing_edges.values()
        if not e["suppressed"]
        and f":{RUN}-" in e.get("ref", "")
        and e["src"] not in OWNER_SUPPRESSED_PERSON_IDS
        and e["dst"] not in OWNER_SUPPRESSED_PERSON_IDS
    ]
    ids = {e[end] for e in edges for end in ("src", "dst")}
    return [
        {k: v for k, v in existing_nodes[i].items() if k != "suppressed"} for i in sorted(ids) if i in existing_nodes
    ], edges


def suggestions(proposals, info, run_day, seen):
    """-> Agent Inbox items not in `seen`: at most 3 facts to confirm and at most 3 suggestions (a meeting in the next 24 hours, a relationship gone quiet)."""
    today, briefs = date.fromisoformat(run_day), []
    asks = [
        {
            "key": f"p2-{p['key']}",
            "urgency": "This week",
            "subject": f"Is {p['person']} {'a Bytalos contact' if p['kind'] == 'bytalos' else p['kind'].replace('_', ' ') + ' ' + p['company']}? Yes or no",
            "details": f"Reply 'yes {p['key'][:6]}' or 'no {p['key'][:6]}'. Seen {p['day']}.",
        }
        for p in proposals
    ]
    for who, i in sorted(info.items()):
        quiet = i["last"] and date.fromisoformat(i["last"]) < today - timedelta(days=QUIET_DAYS)
        if i["upcoming"] or (i["links"] - {"works_at"} and quiet):
            why = "meeting in the next 24 hours" if i["upcoming"] else "no contact for 6 months"
            briefs.append(
                {
                    "key": f"p2-{key('fact', who + why + (run_day if i['upcoming'] else ''))}",
                    "urgency": "Today" if i["upcoming"] else "This week",
                    "subject": f"{i['name']}: {why}",
                    "details": f"Relationship: {', '.join(sorted(i['links'])) or 'not recorded'}. Last contact {i['last'] or 'unknown'}.",
                }
            )
    return [it for group in (asks, briefs) for it in [x for x in group if x["key"] not in seen][:3]]
