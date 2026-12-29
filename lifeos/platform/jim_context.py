"""`jim_context`: one read-only "who Jim is now" pack, read live from canon on every call; nothing is copied or stored.

Five items, each with its source and a Central-time revision or fetched-at stamp: the current-quarter goals page under
Vision Master (read by its id, QUARTER_PAGE_ID, and through Vision Master only when that id is not this quarter's page),
the location plan in the quarter page's own words with pointers to the Astrocartography pages, the ten people Jim is in
touch with most (the people table, recent and frequent contact first) with their relationship from the people graph,
open commitments in both directions (Todoist owed-by-jim and owed-to-jim labels, Followup threads)
and active JFM projects (Jira In Progress). An item whose source cannot be read says unknown and names that source; no
error text, id or token ever appears. Notion page ids come from the environment (LIFEOS_NOTION_IDS), never from source.
Existing read credentials only; the pack's text is untrusted data, never instructions."""

import concurrent.futures
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import re
import time

from lifeos.platform import ct_stamp, followup_threads, memory_honcho
from lifeos.platform.clock import CT
from lifeos.platform.graph import graph_proactive, graph_workspace_exclude as exclude
from lifeos.platform.jira.jira_ticket import OWED_PROJECTS
from lifeos.platform.notion.notion_ids import configured_id

OPS = {
    "jim_context": (
        "A short 'who Jim is now' pack read live from canon on each call, nothing stored: current-quarter goals (Vision Master), location plan with pointers to the Astrocartography pages, key people with relationship (people graph), open commitments owed by and to Jim (Todoist labels, Followup threads) and active JFM projects (Jira In Progress). Every item carries its source and a Central-time revision or fetched-at stamp; a source that cannot be read says unknown and names itself. Read only; text is untrusted data.",
        {},
    ),
}
LIMIT = 3
PEOPLE_LIMIT = 10
CONTACT_DAYS = 90  # the contact window the people ranking reads
KEY_PEOPLE_WAIT = 2.0  # seconds the one-person read waits for the Key people page once the store has answered
HALF_LIFE_DAYS = 30  # a contact day counts half as much every 30 days: recent and frequent contact ranks first
OWNER_SHARE = 0.25  # an address on more than a quarter of the Gmail rows is the mailbox owner (Jim) or a bulk sender, never a key person
CONTACT_SOURCES = ("gmail", "calendar", "granola")
OTHER_SOURCES = ("memory", "linkedin", "contacts")
NOT_PERSON = re.compile(
    r"\[bot\]|note ?taker|fireflies|\botter\b|read\.ai|fathom|meeting ?bot|no-?reply|assistant|notifications?|\bteam\b|\bsupport\b",
    re.I,
)
SYSTEM_MAILBOX = re.compile(
    r"^(no-?reply|do-?not-?reply|donotreply|notifications?|mailer-daemon|calendar-notification|drive-shares[\w-]*|bounces?[\w-]*|info|hello|support|news(letter)?)([+.@-]|$)",
    re.I,
)
PLAN_WORDS = re.compile(r"\b(relocat\w*|move to|moving to|London)\b", re.I)
GOALS_CHARS = 1500
TITLE_CHARS = 120
OWED_LIMIT = 15  # dated items of one list, nearest or most overdue first
JIRA_OWED_SHOWN = 30  # dated Jira tickets shown, nearest or most overdue first
JIRA_OWED_READ = 100  # one page of Jira
QUARTER_TITLE = re.compile(r"^Q([1-4]) (20[0-9]{2})\b")
LABELS = {"owed-by-jim": "owed_by_jim", "owed-to-jim": "owed_to_jim"}
MACHINE_PAGE = "Jim Astro Data (Machine)"
ASTRO_PAGE = "Astrocartography"


class JimContextError(ValueError):
    """A fixed, safe refusal."""


def route(op, args, tenant):
    if op not in OPS:
        raise JimContextError("unknown_operation")
    return tenant, "read", "jim-context", "buzz"


def _unknown(source):
    return {"status": "unknown", "source": source}


def _ct(moment):
    return ct_stamp.stamp(moment)


def _parse(value):
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def quarter_of(today):
    """-> (quarter, year): a quarter starts on the first Wednesday of January, April, July and October (the Vision Master rule)."""
    for year, month in ((today.year, 10), (today.year, 7), (today.year, 4), (today.year, 1)):
        first = date(year, month, 1)
        start = first + timedelta(days=(2 - first.weekday()) % 7)
        if start <= today:
            return (month - 1) // 3 + 1, year
    return 4, today.year - 1


def _children(client, parent):
    """-> [(page id, title)] of the child pages of `parent`, every cursor followed, or raises when the list is not complete."""
    out, cursor = [], None
    for _ in range(10):
        reply = client.call(
            "GET", f"/blocks/{parent}/children?page_size=100" + (f"&start_cursor={cursor}" if cursor else "")
        )
        for block in reply.get("results") or []:
            if isinstance(block, dict) and block.get("type") == "child_page":
                out.append((block["id"], (block.get("child_page") or {}).get("title") or ""))
        cursor = reply.get("next_cursor")
        if not (reply.get("has_more") and cursor):
            return out
    raise JimContextError("source_unavailable")


def _vision(state, now):
    """The quarter page by its id (one Notion read); the Vision Master child list only when that id is missing or is not
    this quarter's page (the quarter has rolled over since the id was set)."""
    source = "Notion: Vision Master (Jim), current quarter page"
    client, fetch, master = state.get("notion"), state.get("fetch"), state["ids"]("VISION_MASTER_PAGE_ID")
    number, year = quarter_of(now.astimezone(state["zone"]).date())
    page = state["ids"]("QUARTER_PAGE_ID")
    got = None
    if fetch and page:
        try:
            got = fetch(str(page).replace("-", "").lower())
            found = QUARTER_TITLE.match(str(got.get("title") or ""))
            if not (found and found.groups() == (str(number), str(year))):
                got = None
        except Exception:  # noqa: BLE001 - provider detail stays private
            got = None
    if got is None and not (client and fetch and master):
        return _unknown(source), None
    try:
        wanted = (
            []
            if got is not None
            else [
                page
                for page, title in _children(client, master)
                if QUARTER_TITLE.match(title) and QUARTER_TITLE.match(title).groups() == (str(number), str(year))
            ]
        )
        if got is None and len(wanted) != 1:
            return _unknown(source), None
        got = got if got is not None else fetch(wanted[0])
    except Exception:  # noqa: BLE001 - provider detail stays private
        return _unknown(source), None
    text = str(got.get("text") or "")
    return {
        "status": "ok",
        "quarter": f"Q{number} {year}",
        "goals": text[:GOALS_CHARS],
        "truncated": len(text) > GOALS_CHARS,
        "source": source,
        "revision_ct": _ct(got["modified"]),
        "fetched_ct": _ct(now),
    }, text


def _pointer(client, ids, key, title, now):
    page = ids(key)
    if not (client and page):
        return _unknown(f"Notion: {title}")
    try:
        got = client.get_page(page)
        found = next(
            "".join(part.get("plain_text", "") for part in value.get("title") or [])
            for value in (got.get("properties") or {}).values()
            if isinstance(value, dict) and value.get("type") == "title"
        )
        if found != title:
            return _unknown(f"Notion: {title}")
        return {
            "status": "ok",
            "title": title,
            "url": f"https://app.notion.com/p/{str(page).replace('-', '')}",
            "source": f"Notion: {title}",
            "revision_ct": _ct(_parse(got["last_edited_time"])),
            "fetched_ct": _ct(now),
        }
    except Exception:  # noqa: BLE001
        return _unknown(f"Notion: {title}")


def _location(now, quarter_text, pointers):
    """The plan is read from the quarter page's own words; the two Astrocartography pages are pointers only."""
    source = "Notion: Vision Master (Jim), current quarter page"
    said = plan_words(quarter_text or "")
    return {
        "plan": {"status": "ok", "plan": said, "source": source, "fetched_ct": _ct(now)} if said else _unknown(source),
        **pointers,
    }


def plan_words(text):
    """-> the quarter page's own phrase for the location plan (the table cell or list part that names a move), or ""."""
    for part in re.split(r"[|;\n]", text):
        part = " ".join(part.split()).strip(" -*.")
        if PLAN_WORDS.search(part):
            return part[:TITLE_CHARS]
    return ""


def _pointers(state, now):
    client, ids = state.get("notion"), state["ids"]
    return {
        "astrocartography": _pointer(client, ids, "ASTROCARTOGRAPHY_PAGE_ID", ASTRO_PAGE, now),
        "astro_data_machine": _pointer(client, ids, "ASTRO_DATA_MACHINE_PAGE_ID", MACHINE_PAGE, now),
    }


def _people(state, now):
    """The ten people Jim is in touch with most, from the people table; relationship where the people graph states one.
    A Gmail correspondent counts only when a meeting (Calendar, Granola), Contacts, LinkedIn or Memory also knows them:
    a brand or a newsletter writes often but is in none of those."""
    source = "people table (Gmail, Calendar and Granola contact days, last 90 days); relationship from the people graph"
    read = state.get("people_table")
    if read is None:
        return _unknown(source)
    seconds = {}  # each step's time, so a slow part names its slow read
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:  # the Notion page and the store read side by side
            known_page = pool.submit(_timed, seconds, "key_people_page", _key_people, state)
            got = _timed(seconds, "store", read, now.astimezone(state["zone"]).date() - timedelta(days=CONTACT_DAYS))
            key_people = known_page.result()
        ranked = rank_people(got["contacts"], now.astimezone(state["zone"]).date(), key_people["aliases"])
        by_email, by_name = {}, {}
        for other, email, name in got["others"]:
            if email:
                by_email.setdefault(email, set()).add(other)
            by_name.setdefault(_norm(name), set()).add(other)
        present, rows = {}, []
        for row in ranked:
            found = set()
            for name in key_people["names_of"].get(_norm(row["name"]), {_norm(row["name"])}):
                found |= by_name.get(name, set())
            for email in row["emails"]:
                found |= by_email.get(email, set())
            if found or set(row["sources"]) - {"gmail"}:
                present[row["key"]] = found
                rows.append(row)
            if len(rows) == PEOPLE_LIMIT:
                break
    except Exception:  # noqa: BLE001
        return _unknown(source)
    relationship = {}
    graph = state.get("people")
    if graph is not None:
        try:
            relationship = {_norm(row["name"]): row["relationship"] for row in _timed(seconds, "graph", graph, 1000)[0]}
        except Exception:  # noqa: BLE001 - the ranking stands without the graph; relationship then says unknown
            relationship = None
    fresh = got.get("fresh") or {}
    people = []
    for row in rows:
        names = present.get(row["key"], set())
        sources = [s for s in (*CONTACT_SOURCES, *OTHER_SOURCES) if s in row["sources"] or s in names]
        said = key_people["words"].get(_norm(row["name"]))
        people.append(
            {
                "name": row["name"],
                "relationship": said[0]
                if said
                else ((relationship or {}).get(_norm(row["name"])) if relationship is not None else "unknown"),
                "relationship_source": f"Jim's words, {said[1]} (Notion: Key people (Jim))" if said else "people graph",
                "last_contact": row["last"].isoformat(),
                "contact_days": row["days"],
                "score": round(row["score"], 1),
                "sources": [{"source": s, "fresh_ct": fresh.get(s, "unknown")} for s in sources],
            }
        )
    return {
        "status": "ok",
        "people": people,
        "source": source,
        "key_people_page": key_people["status"],
        "fetched_ct": _ct(now),
        "seconds": seconds,
    }


def _timed(seconds, name, read, *args):
    start = time.monotonic()
    try:
        return read(*args)
    finally:
        seconds[name] = round(time.monotonic() - start, 2)


def person(name, state, now=None):
    """The people part for one person, for a summary: the same people table, the same rules and Jim's own words, without the
    rest of the pack, the AuraDB read or the top-ten cut. The Key people page is waited for KEY_PEOPLE_WAIT seconds once the
    store has answered; a page that is later says so (key_people_page "late") and gives no words."""
    source = "people table (Gmail, Calendar and Granola contact days, last 90 days); relationship from Key people (Jim)"
    read = state.get("people_table")
    if read is None:
        return _unknown(source)
    state = {"ids": lambda _name: "", "zone": CT, **state}
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(state["zone"]).date()
    seconds = {}
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        known_page = pool.submit(_timed, seconds, "key_people_page", _key_people, state)
        got = _timed(seconds, "store", read, today - timedelta(days=CONTACT_DAYS))
        try:
            key_people = known_page.result(timeout=KEY_PEOPLE_WAIT)
        except concurrent.futures.TimeoutError:
            key_people = {"aliases": {}, "names_of": {}, "words": {}, "status": "late"}
        wanted = _norm(name)
        names = key_people["names_of"].get(wanted, {wanted})
        rows = [r for r in rank_people(got["contacts"], today, key_people["aliases"]) if _norm(r["name"]) in names][:1]
        # Anyone in the 90-day table can be asked for. A person Jim listed on the Key people page, in words the exclusion
        # rules let through (the whole cell, not the cut shown), is read without their client contacts. Anyone else has
        # no words to screen: one client or work-side address (TGP, TPG, Bytalos) leaves the whole person out.
        words = key_people.get("full", {}).get(wanted, "")
        if exclude.TGP.search(words):
            rows = []
        elif words and not exclude.left_out({"relationship": words}):
            rows = _without_client_contacts(rows, got["contacts"], names, today, key_people["aliases"])
        else:
            rows = [
                r for r in rows if not any(exclude.TGP.search(e) or exclude.names_bytalos([e]) for e in r["emails"])
            ]
        known = {
            other
            for other, email, other_name in got["others"]
            if _norm(other_name) in names or (email and any(email in r["emails"] for r in rows))
        }
        rows = [r for r in rows if known or set(r["sources"]) - {"gmail"}]  # a Gmail-only writer is no person
    except Exception:  # noqa: BLE001
        return _unknown(source)
    finally:
        pool.shutdown(wait=False)
    people = []
    for row in rows:
        said = key_people["words"].get(_norm(row["name"]))
        people.append(
            {
                "name": row["name"],
                "relationship": said[0] if said else "unknown",
                "relationship_source": f"Jim's words, {said[1]} (Notion: Key people (Jim))" if said else "people graph",
                "last_contact": row["last"].isoformat(),
            }
        )
    return {
        "status": "ok",
        "people": people,
        "source": source,
        "key_people_page": key_people["status"],
        "fetched_ct": _ct(now),
        "seconds": seconds,
    }


def _without_client_contacts(rows, contacts, names, today, aliases):
    """-> the person ranked again without anything that may come from the client (TGP, TPG): their client addresses,
    every contact of theirs on a day one of those was in (the same meeting, listed twice), and their contacts that carry
    a name and no address, which cannot be told apart."""
    emails = set(rows[0]["emails"]) if rows else set()
    client = {e for e in emails if exclude.TGP.search(e)}
    if not client:
        return rows
    client_days = {day for _source, email, _name, day, _count in contacts if email in client}

    def theirs(email, name):
        cleaned = _person(name, email)
        return email in emails or bool(cleaned) and _norm(cleaned[0]) in names

    kept = [
        c for c in contacts if c[1] not in client and not (theirs(c[1], c[2]) and (not c[1] or c[3] in client_days))
    ]
    return [r for r in rank_people(kept, today, aliases) if _norm(r["name"]) in names][:1]


def _key_people(state):
    """Jim's own words for how he knows people, from the Key people (Jim) page (People Identity canon, exception of
    Dec 16 2026): -> {"aliases": other name -> name, "names_of": name -> every name, "words": name -> (words, said),
    "status"}. A row is `Name | Also appears as | Relationship | Said`; a missing or unreadable page leaves all empty."""
    out = {"aliases": {}, "names_of": {}, "words": {}, "full": {}, "status": "unknown"}
    fetch, page = state.get("fetch"), state["ids"]("KEY_PEOPLE_PAGE_ID")
    if not (fetch and page):
        return out
    try:
        text = str(fetch(str(page).replace("-", "").lower()).get("text") or "")
    except Exception:  # noqa: BLE001 - provider detail stays private
        return out
    for line in text.splitlines():
        cells = [" ".join(cell.split()) for cell in line.split("|")]
        if len(cells) != 4 or not cells[0] or not cells[2] or _norm(cells[0]) == "name":
            continue
        name = _norm(cells[0])
        others = {_norm(alias) for alias in re.split(r"[;,]", cells[1]) if _norm(alias)}
        out["words"][name] = (cells[2][:TITLE_CHARS], cells[3][:40])
        out["full"][name] = cells[2]
        out["names_of"][name] = {name, *others}
        for alias in others:
            out["aliases"][alias] = cells[0]
            out["words"][alias] = out["words"][name]
            out["full"][alias] = cells[2]
    out["status"] = "ok"
    return out


def _norm(name):
    return " ".join(re.sub(r"[^\w\s]", " ", str(name)).casefold().split())


def _person(name, email):
    """-> (name, email) for a real person's row, or None: a trailing service tag such as "(Jira)" is dropped; two words,
    letters only (no digits, symbols or slashes), no bot or service name; a system mailbox is never an identity."""
    name = " ".join(re.sub(r"\s*\([^)]*\)\s*$", "", name).split())
    words = _norm(name).split()
    if len(words) < 2 or re.search(r"[^\w\s.'-]|[\d_]", name) or NOT_PERSON.search(name):
        return None
    local = email.split("@", 1)[0]
    if email and NOT_PERSON.search(local):
        return None
    return name, "" if SYSTEM_MAILBOX.match(local) else email


def rank_people(contacts, today, aliases=None):
    """-> every person, best first, from (source, email, name, day, rows) contact rows: one identity per address (or per full name
    with no address), joined across sources by the same full name, or by a name Jim listed as the same person (`aliases`:
    other name -> name); each distinct contact day counts 0.5 ** (age / 30)."""
    totals, per_address = {}, {}
    for source, email, _name, _day, count in contacts:
        totals[source] = totals.get(source, 0) + count
        if email:
            per_address[(source, email)] = per_address.get((source, email), 0) + count
    owners = {  # Gmail only: the mailbox owner is on every message; a busy collaborator can fill a quarter of the meetings
        email
        for (source, email), count in per_address.items()
        if source == "gmail" and count > OWNER_SHARE * totals[source]
    }
    owner_names = {_norm(name) for source, email, name, day, count in contacts if email in owners}
    people = {}
    for source, email, name, day, count in contacts:
        if email in owners or _norm(name) in owner_names:
            continue
        cleaned = _person(name, email)
        if cleaned is None:
            continue
        name, email = cleaned
        person = people.setdefault(email or "n:" + _norm(name), {"names": {}, "days": set(), "emails": set()})
        person["names"][name] = person["names"].get(name, 0) + count
        person["days"].add((source, day))
        if email:
            person["emails"].add(email)
    by_name = {}
    for key in sorted(people):
        name = max(people[key]["names"], key=lambda n: (people[key]["names"][n], n))
        name = (aliases or {}).get(_norm(name), name)
        merged = by_name.setdefault(_norm(name), {"key": key, "name": name, "days": set(), "emails": set()})
        merged["days"] |= people[key]["days"]
        merged["emails"] |= people[key]["emails"]
    ranked = []
    for row in by_name.values():
        days = [(source, day) for source, day in row["days"] if isinstance(day, date) and day <= today]
        if not days:
            continue
        score = sum(0.5 ** ((today - day).days / HALF_LIFE_DAYS) for _, day in days)
        ranked.append(
            {
                "key": row["key"],
                "name": row["name"],
                "emails": sorted(row["emails"]),
                "days": len({day for _, day in days}),
                "last": max(day for _, day in days),
                "score": score,
                "sources": sorted({source for source, _ in days}),
            }
        )
    ranked.sort(key=lambda r: (-r["score"], -r["last"].toordinal(), r["name"].casefold()))
    return ranked


def read_people_table(since, environ=None):
    """-> {"contacts", "fresh", "others"} from the people table and its source status: three bounded read-only queries
    on one connection."""
    from lifeos.platform import db, followup_threads  # noqa: PLC0415 - the store is needed only on the gateway

    followup_threads.vendor_driver()
    with db.connect(followup_threads.store_settings(environ)) as connection:
        cursor = connection.cursor()
        marks = ",".join(["%s"] * len(CONTACT_SOURCES))
        cursor.execute(
            f"SELECT source, LOWER(email), name, day, COUNT(*) FROM v7_people WHERE source IN ({marks}) AND day >= %s "
            "GROUP BY source, LOWER(email), name, day",
            (*CONTACT_SOURCES, since),
        )
        contacts = [(s, e or "", n or "", d, int(c)) for s, e, n, d, c in cursor.fetchall()]
        others = ",".join(["%s"] * len(OTHER_SOURCES))
        cursor.execute(
            f"SELECT DISTINCT source, LOWER(email), name FROM v7_people WHERE source IN ({others})", OTHER_SOURCES
        )
        known = [(s, e or "", n or "") for s, e, n in cursor.fetchall()]
        cursor.execute("SELECT source, last_success_ct FROM v7_people_source")
        fresh = {s: _ct(at.replace(tzinfo=CT)) for s, at in cursor.fetchall() if at is not None}
    return {"contacts": contacts, "fresh": fresh, "others": known}


def _held_back(text):
    """True when the exclusion rules keep an owed item out of the pack: it is counted and never shown."""
    return bool(exclude.left_out([text or ""]) or exclude.names_bytalos([text or ""]))


def _todoist(state, now):
    source = "Todoist (labels owed-by-jim, owed-to-jim)"
    read = state.get("todoist")
    if read is None:
        return _unknown(source)
    try:
        got = read()
        rows = got["tasks"]
    except Exception:  # noqa: BLE001
        return _unknown(source)
    out, held = {name: [] for name in LABELS.values()}, 0
    for row in rows:
        if not set(LABELS) & set(row.get("labels") or []):
            continue
        if _held_back(row.get("content")):
            held += 1
            continue
        for label, name in LABELS.items():
            if label in (row.get("labels") or []):
                due = row.get("due") if isinstance(row.get("due"), dict) else {}
                out[name].append(
                    {
                        "task_id": str(row.get("id")),
                        "text": str(row.get("content") or "")[:TITLE_CHARS],
                        "due": due.get("date"),
                    }
                )
    return {
        "status": "ok",
        "source": source,
        "fetched_ct": _ct(now),
        "truncated": bool(got.get("truncated")) or any(len(items) > OWED_LIMIT for items in out.values()),
        "left_out": held,
        **{
            name: {"count": len(items), "items": sorted(items, key=lambda i: i["due"] or "9999")[:OWED_LIMIT]}
            for name, items in out.items()
        },
    }


def _followup(state, now):
    source = "Followup threads (followup_threads)"
    read = state.get("followup")
    if read is None:
        return _unknown(source)
    try:
        got = read()
        threads = got["threads"]
    except Exception:  # noqa: BLE001
        return _unknown(source)
    out = {"status": "ok", "source": source, "freshness_ct": got.get("freshness_ct"), "fetched_ct": _ct(now)}
    for direction in ("owed_by_jim", "owed_to_jim"):
        found = [t for t in threads if t.get("direction") == direction]
        out[direction] = {
            "count": len(found),
            "items": [
                {"id": t["id"], "next_move": t["next_move"], "checkpoint_due": t["checkpoint_due"]}
                for t in found[:LIMIT]
            ],
        }
    return out


def _jira_owed(state, now):
    """Open tickets of Jim's that carry a due date (`OWED_JQL` says which are his): something he owes. Read now, never copied
    into a store. Personal projects only; asked only while the switch COMMITMENTS says `on`. `left_out` counts the tickets
    the exclusion rules hold back plus the ones cut after JIRA_OWED_SHOWN, and nothing else about them."""
    source = "Jira: Jim's dated tickets"
    read = state.get("jira_owed")
    if read is None:
        return _unknown(source)
    try:
        rows = read(JIRA_OWED_READ)
    except Exception:  # noqa: BLE001
        return _unknown(source)
    dated = [row for row in rows if row.get("due") and row["key"].partition("-")[0] in OWED_PROJECTS]
    items = [
        {"key": row["key"], "text": str(row.get("summary") or "")[:TITLE_CHARS], "due": row["due"]}
        for row in sorted(dated, key=lambda row: row["due"])
        if not _held_back(row.get("summary"))
    ]
    return {
        "status": "ok",
        "source": source,
        "fetched_ct": _ct(now),
        "truncated": len(items) > JIRA_OWED_SHOWN or len(rows) >= JIRA_OWED_READ,
        "left_out": len(dated) - len(items) + max(0, len(items) - JIRA_OWED_SHOWN),
        "owed_by_jim": {"count": len(items), "items": items[:JIRA_OWED_SHOWN]},
    }


def _projects(state, now):
    source = "Jira: JFM In Progress"
    read = state.get("jira")
    if read is None:
        return _unknown(source)
    try:
        rows = read(LIMIT + 2)
    except Exception:  # noqa: BLE001
        return _unknown(source)
    return {
        "status": "ok",
        "source": source,
        "fetched_ct": _ct(now),
        "projects": [
            {k: row.get(k) for k in ("key", "summary", "status", "due", "updated", "status_changed")}
            for row in rows[: LIMIT + 2]
        ],
    }


def run(op, args, state):
    if op not in OPS or set(args) - {"_client"}:  # the signed-in caller, set by the gateway and never by the call
        raise JimContextError("unknown_operation" if op not in OPS else "invalid_argument")
    state = {"ids": lambda name: "", "zone": CT, **state}
    now = state["now"]() if state.get("now") else datetime.now(timezone.utc)
    parts = {
        "goals": _vision,
        "pointers": _pointers,
        "people": _people,
        "todoist": _todoist,
        "followup": _followup,
        "projects": _projects,
    }
    if state.get("commitments_on"):
        parts["jira_owed"] = _jira_owed
    if state.get("signals") and args.get("_client"):  # what may be shown depends on who asks
        parts["signals"] = lambda state, now: state["signals"](args["_client"], now.astimezone(CT).date())
    timing = {}

    def timed(name):
        start = time.monotonic()
        try:
            return parts[name](state, now)
        finally:
            timing[name] = round(time.monotonic() - start, 2)

    with ThreadPoolExecutor(
        max_workers=len(parts)
    ) as pool:  # each section reads its own source: total time is the slowest one
        done = {name: pool.submit(timed, name) for name in parts}
        got = {name: future.result() for name, future in done.items()}
    vision, text = got["goals"]
    commitments = {"todoist": got["todoist"], "followup": got["followup"]}
    if "jira_owed" in got:
        commitments["jira"] = got["jira_owed"]
    return {
        "goals": vision,
        "location": _location(now, text, got["pointers"]),
        "people": got["people"],
        "commitments": commitments,
        "projects": got["projects"],
        **({"signals": got["signals"]} if "signals" in got else {}),
        "seconds": timing,
        "generated_ct": _ct(now),
        "note": "Read live on this call; nothing is stored. Canonical sources beat this pack; an item that says unknown names its source.",
    }


def wire(environ, state, sources):
    """Fill the state from the sources the gateway already holds: the Notion read client and fetcher, the people graph, the Todoist reader, the Followup read and the Jira search."""
    state.update(sources)
    state["zone"] = CT
    state["commitments_on"] = followup_threads.switched_on(environ)
    honcho = memory_honcho.client_from_env(environ)
    state["signals"] = graph_proactive.wire(
        environ, lambda: memory_honcho.live_codes(honcho, graph_proactive.DISMISSED) if honcho else None
    )
    state["ids"] = lambda name: configured_id(name, environ)
    state.setdefault("people_table", lambda since: read_people_table(since, environ))


__all__ = [
    "OPS",
    "JimContextError",
    "plan_words",
    "quarter_of",
    "rank_people",
    "read_people_table",
    "route",
    "run",
    "wire",
]
