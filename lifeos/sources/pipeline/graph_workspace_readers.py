"""One reader for each approved source (gate G2) that had none, over the clients the system already has.

`readers()` -> {(workspace, list item): read}. A read returns (records, links, left out): records and links in the
model's shape for `graph_workspace_sources.from_source_rows`, the workspace set by the source. Every row passes
`graph_workspace_exclude.left_out` before it is made. No rows is "read and empty"; a source that cannot be read raises.
Only a short label, a date and a reference are kept: no page text, description, transcript, subject or address.
"""

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone

from lifeos.platform import db, followup_threads, google_read, todoist
from lifeos.platform.graph import (
    graph_index as gi,
    graph_life_live,
    graph_people_sources,
    graph_sources,
    graph_workspace as gw,
)
from lifeos.platform.graph import graph_workspace_exclude as exclude
from lifeos.platform.graph.graph_life_key import id_key, key, term
from lifeos.platform.notion import notion_pages
from lifeos.platform.notion.notion_adapter import Client as Notion
from lifeos.platform.notion.notion_ids import configured_id
from lifeos.sources.interview import granola_clients as meetings

PERSONAL_PROJECTS = ("inbox", "home", "to do list")
OWN_WORD = meetings.OWN_WORDS[0]
MAX_TASKS, MAX_PAGES, MAX_THREADS = 2000, 40, 1000
_DAY = re.compile(r"^20\d\d-\d\d-\d\d")
_ADDRESS = re.compile(r"[^\s@]+@[^\s@]+\.[A-Za-z]{2,}")
# The name this module knows a secret by -> its name in the secrets manager. The run's own environment wins.
SECRETS = {
    "notion": "lifeos/edge/NOTION_READONLY_TOKEN",
    "FOLLOWUP_TODOIST_PERSONAL_TOKEN": "lifeos/github-actions/TODOIST_READ_ACCESS",
    "jira_email": "openclaw/jira/email",
    "jira_token": "LIFEOS-OpenClaw-Jira",
    **{
        name: f"lifeos/edge/{name}"
        for name in (
            "GOOGLE_READ_CLIENT_ID",
            "GOOGLE_READ_CLIENT_SECRET",
            "GOOGLE_READ_PERSONAL_DRIVE_REFRESH",
            "GOOGLE_RW_BYTALOS_REFRESH",
        )
    },
    **graph_people_sources.HOSTINGER_NAMES,
}


Unavailable = graph_sources.SourceError  # a fixed code: today's logins did not read the whole source


def _fail(*_):
    return Unavailable("SOURCE_INCOMPLETE")


class Rows:
    """One source's rows. `raw` is what the source holds for a row; the exclusion step reads it all first."""

    def __init__(self, workspace, source, today):
        self.ws, self.source, self.today = workspace, source, today
        self.records, self.links, self.left = {}, [], []

    def leave(self, kind, reason="DOUBTFUL_LEFT_OUT"):
        self.left.append({"source": self.source, "kind": kind, "reason": reason})

    def keep(self, kind, ident, date, raw, **fields):
        """-> the record id, or None when the row is left out. A Personal row that names Bytalos is never Personal: it is
        left out and counted. TGP, email text and secrets are the exclusion step's alone: no second rule for them is kept here."""
        if self.ws == "Personal" and exclude.names_bytalos([raw, fields]):
            return self.leave(kind, "WORKSPACE_UNCLEAR")
        reason = exclude.left_out([raw, fields])
        reason = reason or ("DOUBTFUL_LEFT_OUT" if any(_ADDRESS.search(t) for t in exclude.texts(fields)) else None)
        if reason:
            return self.leave(kind, reason)
        found = _DAY.match(str(date or ""))
        row = {"kind": kind, "ws": self.ws, "key": ident, "source": self.source}
        row["source_version"] = found.group(0) if found else self.today
        row.update({name: value for name, value in fields.items() if value})
        title = gw.title_name(kind, row)
        if kind in gw.TITLE_KINDS:
            for field in ("title", "statement", "text"):
                row.pop(field, None)
        if title:
            row["name"] = title
        self.records.setdefault(gw.record_id(row), row)
        return gw.record_id(row)

    def link(self, kind, src, dst):
        row = {"type": kind, "src": src, "dst": dst, "ws": self.ws, "source": self.source, "basis": "confirmed"}
        self.links.append({**row, "source_version": self.records[dst]["source_version"]})

    def done(self):
        return list(self.records.values()), self.links, self.left


# ------------------------------------------------------------------------------------------------------------ Notion


def _words(value):
    """The words of a Notion value: its texts, option names, column names and formula results, and the words inside its
    links and addresses (split, so a long link never looks like a secret). Never its ids."""
    if isinstance(value, list):
        return [word for item in value for word in _words(item)]
    if not isinstance(value, dict):
        return []
    found = [exclude.address_words(value[n]) for n in ("plain_text", "name", "string") if isinstance(value.get(n), str)]
    linked = [value[n] for n in ("url", "href", "email") if isinstance(value.get(n), str)]
    found += [exclude.address_words(text) for text in linked]
    found += [str(name) for name, item in value.items() if isinstance(item, dict) and "type" in item]
    return found + [word for item in value.values() if isinstance(item, (dict, list)) for word in _words(item)]


def _title(found):
    if isinstance(found.get("child_page"), dict):
        return str(found["child_page"].get("title") or "")
    rich = found.get("title")
    if not isinstance(rich, list):
        props = (found.get("properties") or {}).values()
        rich = next((p.get("title") for p in props if isinstance(p, dict) and p.get("type") == "title"), [])
    return "".join(str(part.get("plain_text", "")) for part in rich or []).strip()


def _above(client, found):
    """The titles above a page or database that the login can read, up to the first one it cannot. A parent that is
    not shared on purpose never stops the read: the exclusion then rests on the page itself."""
    paths = {"page_id": "pages", "database_id": "databases", "data_source_id": "data_sources", "block_id": "blocks"}
    names, parent = [], found.get("parent") or {}
    for _ in range(10):
        kind = parent.get("type")
        if kind not in paths or not parent.get(kind):
            break
        try:
            above = client.call("GET", f"/{paths[kind]}/{parent[kind]}")
        except Exception:  # noqa: BLE001 - not shared with the login: the titles above it stay unknown
            break
        if not isinstance(above, dict):
            break
        names.append(_title(above))
        parent = above.get("parent") or {}
    return names


def _live(found):
    return not (found.get("archived") or found.get("in_trash"))


# The approved pages and databases, by the start of a sha256 of the id: this repository is public, so it holds no title
# and no id. Each is read straight by its id; Notion's title search is incomplete and slow to index, so it finds none.
MOVE_PAGES = ("8f205959501fba4c", "c855e9a12abdb7d6", "9cd7db765ffa2abe", "4f0133c34f489872")
BUSINESS_PLAN = ("04fbc9a7ab285e73",)
BUYER_RESEARCH = ("05856d5287f4da15",)
MARKET_RESEARCH = ("6919a33381968a8b",)
SKILLS_AND_TOOLS = ("262241ea751d05fe",)  # the live data source; its archived copy has another mark and never counts
TARGET_COMPANIES = ("99d7080f718d7bad",)
_ID = re.compile(r"[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}")


def page_mark(ident):
    return hashlib.sha256(str(ident).replace("-", "").lower().encode()).hexdigest()[:16]


def known_ids(environ):
    """{mark: id} from the private id lists the system already holds, never from this repository: every id in
    LIFEOS_NOTION_IDS and the LIFEOS_NOTION_<NAME> variables, and every page, data source and page link in the
    Notion scan's manifest (NOTION_AUDIT_MANIFEST): a link names a page that the scan's own logins cannot open. An id is only ever read when its mark is approved."""
    texts = [str(value) for name, value in environ.items() if name.startswith("LIFEOS_NOTION_") and value]
    path = str(environ.get("NOTION_AUDIT_MANIFEST") or "").strip()
    if path:
        try:
            with open(path, encoding="utf-8") as handle:
                manifest = json.load(handle)
            texts += [str(k) for part in ("pages", "data_sources") for k in (manifest.get(part) or {})]
            texts += [str(page.get("links") or "") for page in (manifest.get("pages") or {}).values()]
        except (OSError, ValueError, AttributeError, TypeError):
            pass  # no manifest here: the ids it would give stay missing, and their sources unavailable
    return {page_mark(ident): ident.replace("-", "").lower() for text in texts for ident in _ID.findall(text)}


def _read(client, kind, ident):
    """One approved page or data source, read by its id. No id, no read or not live: the source is unavailable."""
    if not ident:
        raise Unavailable("SOURCE_INCOMPLETE")  # no private list holds its id: unavailable, never read and empty
    try:
        found = client.call("GET", f"/{kind}/{ident}")
    except Exception:  # noqa: BLE001 - not shared with the login
        raise Unavailable("SOURCE_INCOMPLETE") from None
    if not isinstance(found, dict) or page_mark(found.get("id")) != page_mark(ident) or not _live(found):
        raise Unavailable("SOURCE_INCOMPLETE")
    return found


def with_subpages(client, approved, ids):
    """`ids`, and when an approved page is missing there, the pages filed straight under the approved business plan."""
    plan = ids.get(BUSINESS_PLAN[0])
    if not plan or all(mark in ids for mark in approved):
        return ids
    below = [
        str(block.get("id"))
        for page in notion_pages.children(client, plan, _fail, incomplete="SOURCE_INCOMPLETE", read="SOURCE_INCOMPLETE")
        for block in page["results"]
        if block.get("type") == "child_page"
    ]
    return {**{page_mark(ident): ident for ident in below}, **ids}


def pages(client, rows, approved, ids):
    """The approved pages and no other, each read by its id. One that the login cannot read makes the source
    unavailable: never read in part."""
    for mark in dict.fromkeys(approved):
        page = _read(client, "pages", ids.get(mark))
        title = _title(page)
        raw = [title, _above(client, page)]
        rows.keep("Page", id_key("page", page["id"]), page.get("last_edited_time"), raw, name=title[: gi.TEXT_LIMIT])
    return rows.done()


# The target-company list's columns, kept on its Company records: field -> column. The Notes column is read by the
# exclusion step only; its text is never kept.
TARGET_COLUMNS = {"visa_route": "Visa Route", "search_tier": "Search Tier", "markets": "Markets"}


def _prop_text(prop):
    """The short text of one Notion property: a choice, the choices of a multi-select, or plain text. Else empty."""
    if not isinstance(prop, dict):
        return ""
    for name in ("select", "status"):
        if isinstance(prop.get(name), dict):
            return str(prop[name].get("name") or "")
    if isinstance(prop.get("multi_select"), list):
        return ", ".join(str(o.get("name") or "") for o in prop["multi_select"] if isinstance(o, dict))
    for name in ("rich_text", "title"):
        if isinstance(prop.get(name), list):
            return "".join(str(c.get("plain_text") or "") for c in prop[name] if isinstance(c, dict))
    return ""


def _short(text):
    return " ".join(text.split())[: gi.TEXT_LIMIT]


def database(client, rows, approved, kind, field, ids, columns=None):
    """One approved data source, read by its id: a record for each row's title, and the `columns` it keeps as short
    text (field -> column). One filed under an archive never counts."""
    if len(approved) != 1:
        raise Unavailable("SOURCE_INCOMPLETE")
    source = _read(client, "data_sources", ids.get(approved[0]))
    if any("archive" in name.lower() for name in _above(client, source)):
        raise Unavailable("SOURCE_INCOMPLETE")  # the archived copy: never a guess
    body = {"page_size": 100}
    for page in notion_pages.query(client, source["id"], body, _fail, incomplete="SOURCE_INCOMPLETE"):
        for row in page["results"]:
            name = _title(row)
            if not name or not _live(row):
                continue
            ident = key(field, term(name) if kind == "Skill" else name)
            raw = _words(row.get("properties") or {})
            props = row.get("properties") or {}
            kept = {f: _short(_prop_text(props.get(c))) for f, c in (columns or {}).items()}
            rows.keep(kind, ident, row.get("last_edited_time"), raw, name=name[: gi.TEXT_LIMIT], **kept)
    return rows.done()


def team_meetings(client, source_id, rows):
    """The Meetings database, the rows filed to Bytalos."""
    if not source_id:
        raise Unavailable("SOURCE_INCOMPLETE")
    body = {"filter": {"property": meetings.FILED_TO, "select": {"equals": meetings.INTERNAL}}, "page_size": 100}
    for page in notion_pages.query(client, source_id, body, _fail, incomplete="SOURCE_INCOMPLETE"):
        for row in page["results"]:
            props = row.get("properties") or {}
            day = ((props.get(meetings.DATE) or {}).get("date") or {}).get("start")
            name = _title(row).split("·", 1)[-1].strip()
            if not name or not day or not _live(row):
                rows.leave("Meeting")
                continue
            if meetings.CLIENT_DOMAIN in str(props).lower():
                rows.leave("Meeting", "TGP_LEFT_OUT")
                continue
            rows.keep("Meeting", id_key("meet", row["id"]), day, _words(props), name=name[: gi.TEXT_LIMIT])
    return rows.done()


# ------------------------------------------------------------------------------------------------------------ Google


SPONSOR_WORKBOOK, file_mark = google_read.SPONSOR_WORKBOOK, google_read.file_mark


def workbook(google, rows, approved=SPONSOR_WORKBOOK):
    """The sponsor workbook as a reference only: the Drive reader does not open spreadsheets. The search only lists files;
    the approved one is known by the mark of its id."""
    found = [f for f in google.drive_search("personal", "sponsor")["results"] if file_mark(f.get("id")) == approved]
    if len(found) != 1:
        raise Unavailable("SOURCE_INCOMPLETE")  # not shared with the login, or not listed: never another file
    rows.keep("Page", id_key("page", found[0]["id"]), found[0]["modified"], found[0]["name"], name="Sponsor workbook")
    return rows.done()


def _events(google, low, high, attendees):
    out, token = [], None
    for _ in range(MAX_PAGES):
        got = google.calendar_events(
            "bytalos", low, high, page_token=token, include_attendees=attendees, limit=google_read.MAX_EVENTS
        )
        out += got["results"]
        token = got.get("next_page_token")
        if not token:
            return out
    raise Unavailable("SOURCE_INCOMPLETE")


class GoogleReader:
    """Use direct Google credentials where present, otherwise the gateway's existing scoped read operations."""

    def __init__(self, credentials, read):
        self.credentials, self.read = credentials, read
        self.direct = google_read.Google(credentials) if credentials else None

    def _gateway(self, operation, arguments):
        if not self.read:
            raise _fail()
        reply = graph_sources.retry_read(self.read, operation, arguments)
        data = reply.get("data") if isinstance(reply, dict) and reply.get("ok") is True else None
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            raise _fail()
        return data

    def drive_search(self, account, query, limit=google_read.MAX_HITS):
        direct = self.credentials(account, "drive") if self.credentials else None
        if direct:
            return self.direct.drive_search(account, query, limit=limit)
        return self._gateway("drive_search", {"account": account, "query": query, "limit": limit})

    def calendar_events(
        self,
        account,
        time_min,
        time_max,
        calendar_id="primary",
        limit=google_read.MAX_EVENTS,
        page_token=None,
        include_attendees=False,
    ):
        direct = self.credentials(account, "calendar") if self.credentials else None
        if direct:
            return self.direct.calendar_events(
                account,
                time_min,
                time_max,
                calendar_id=calendar_id,
                limit=limit,
                page_token=page_token,
                include_attendees=include_attendees,
            )
        if account != "bytalos" or calendar_id != "primary":
            raise _fail()  # the gateway gives this client people but no titles here: unavailable, never "read and empty"
        arguments = {"account": account, "time_min": time_min, "time_max": time_max, "limit": limit}
        data = self._gateway("calendar_events", {**arguments, **({"page_token": page_token} if page_token else {})})
        if any("summary" not in event for event in data["results"]):
            raise _fail()  # a gateway from before this reply has no titles
        return data


def _doubt(title, people):
    """None for a Bytalos meeting with clear people, else the reason it is left out."""
    emails = [str(p.get("email") or "").lower() for p in people]
    domains = meetings._domains(emails)
    if meetings.CLIENT_DOMAIN in domains or meetings._words(title) & set(meetings.CLIENT_WORDS):
        return "TGP_LEFT_OUT"
    clear = emails and all("@" in e for e in emails) and domains <= {meetings.OWN_DOMAIN} | meetings.PERSONAL_DOMAINS
    if clear and (meetings.OWN_DOMAIN in domains or OWN_WORD in meetings._words(title)):
        return None
    return "DOUBTFUL_LEFT_OUT"


def work_calendar(google, rows, now):
    """62 days back and 62 ahead of the Bytalos calendar. The same events are asked twice: once for what they say, once
    for who is in them."""
    moment = now.replace(tzinfo=timezone.utc, microsecond=0)
    span = timedelta(days=google_read.MAX_WINDOW_DAYS)
    for start, end in ((moment - span, moment), (moment, moment + span)):
        low, high = start.isoformat(), end.isoformat()
        people = {e["id"]: e.get("attendees") or [] for e in _events(google, low, high, True)}
        for event in _events(google, low, high, False):
            title, present = str(event.get("summary") or "").strip(), people.get(event.get("id"), [])
            if event.get("status") == "cancelled":
                continue
            reason = _doubt(title, present)
            if meetings.CLIENT_DOMAIN in str([event, present]).lower():
                reason = "TGP_LEFT_OUT"
            if reason or not title:
                rows.leave("Meeting", reason or "DOUBTFUL_LEFT_OUT")
                continue
            raw = [event.get("location"), event.get("description"), present]
            meeting = rows.keep(
                "Meeting", id_key("meet", event["id"]), event.get("start"), raw, name=title[: gi.TEXT_LIMIT]
            )
            for person in present if meeting else ():
                name = str(person.get("name") or "").strip()
                if name and "@" not in name:
                    who = rows.keep("Person", key("person", name), event.get("start"), name, name=name[: gi.TEXT_LIMIT])
                    if who:
                        rows.link("ATTENDED", who, meeting)
    return rows.done()


# ------------------------------------------------------------------------------------------------- Todoist, follow-ups


def tasks(client, rows):
    """Personal: the three projects. Bytalos: only a task labelled, filed or named Bytalos."""
    projects, cursor = {}, None
    for _ in range(MAX_PAGES):
        page = client.get("/projects", {"limit": 200, **({"cursor": cursor} if cursor else {})})
        projects.update({p["id"]: str(p.get("name") or "") for p in page["results"]})
        cursor = page.get("next_cursor")
        if not cursor:
            break
    listed = client.tasks(MAX_TASKS + 1)
    if cursor or len(listed) > MAX_TASKS:
        raise Unavailable("SOURCE_INCOMPLETE")
    for task in todoist.top_level(listed):
        project, content = projects.get(task.get("project_id"), ""), str(task.get("content") or "").strip()
        labels = [str(label) for label in task.get("labels") or []]
        own = OWN_WORD in meetings._words(" ".join([project, content, *labels]))
        if task.get("project_id") not in projects:
            rows.leave("Task", "WORKSPACE_UNCLEAR")  # its project is not in the list the login sees
            continue
        if own != (rows.ws == "Bytalos") or (not own and project.lower() not in PERSONAL_PROJECTS):
            rows.leave(
                "Task", "TASK_OTHER_WORKSPACE"
            )  # counted, so a source with 0 records says how many it passed over
            continue
        due = str((task.get("due") or {}).get("date") or "")[:10]
        rows.keep(
            "Task",
            id_key("task", f"todoist-{task['id']}"),
            task.get("updated_at") or task.get("added_at"),
            [content, task.get("description"), labels, project],
            name=content[: gi.TEXT_LIMIT],
            status="open",
            due=due,
        )
    return rows.done()


def followups(connect, rows, now, named=None):
    """The open stored threads of one workspace, read as `followup_threads` reads them: a date and a reference. The store
    holds no person, and the outcome (a mail subject) is never selected. Only an account whose payload is fresh and says
    PASS or DEGRADED is read; any other account makes the source unavailable.

    With the commitments switch on (`named` is a dict) a thread also says who owes whom and whether its date is a guess,
    and `named` takes {record id: the person its words seem to name}, for `link_people`. The words are not kept."""
    workspace, moment = rows.ws.lower(), now.replace(tzinfo=timezone.utc)
    with connect() as connection:
        cursor = connection.cursor()
        cursor.execute(
            "SELECT scope_key, generated_at, state FROM v7_followup_payload WHERE LEFT(scope_key,%s)=%s ORDER BY scope_key",
            (len(workspace) + 1, workspace + "|"),
        )
        scopes = cursor.fetchall()
        fresh = []
        for scope, stamp, state in scopes:
            try:
                age = (moment - datetime.fromisoformat(stamp).astimezone(timezone.utc)).total_seconds()
            except (TypeError, ValueError):
                raise Unavailable("SOURCE_INCOMPLETE") from None
            if state not in ("PASS", "DEGRADED") or not -300 <= age <= followup_threads.MAX_AGE_SECONDS:
                raise Unavailable("SOURCE_INCOMPLETE")
            fresh.append(str(scope)[len(workspace) + 1 :])
        if not fresh:  # nothing stored for this workspace: the store was never filled, which is not the same as empty
            raise Unavailable("FOLLOWUPS_NOT_COLLECTED")  # today's collection run reads the personal workspace only
        threads = []
        if fresh:
            more = "" if named is None else ", t.owner, t.outcome, t.checkpoint_basis, o.checkpoint_at"
            cursor.execute(
                f"SELECT t.thread_id, COALESCE(o.checkpoint_at, t.checkpoint_at), t.last_accepted{more} "
                "FROM v7_followup_threads t LEFT JOIN v7_followup_overrides o ON o.thread_id=t.thread_id "
                f"WHERE t.workspace=%s AND t.resolution='open' AND t.account IN ({','.join(['%s'] * len(fresh))}) "
                f"ORDER BY t.thread_id LIMIT {MAX_THREADS + 1}",
                (workspace, *fresh),
            )
            threads = cursor.fetchall()
    if len(threads) > MAX_THREADS:
        raise Unavailable("SOURCE_INCOMPLETE")
    for ident, checkpoint, accepted, *extra in threads:
        due = str(checkpoint or "")[:10]
        if not extra:
            rows.keep("Commitment", ident[:16], accepted, [], status="open", due=due)
            continue
        owner, outcome, basis, override = extra
        said = followup_threads.date_basis(basis, override, due)
        kept = rows.keep(
            "Commitment",
            ident[:16],
            accepted,
            [outcome],  # the exclusion step reads the words; none of them is kept
            status="open",
            due=due,
            owed={"jim": "by_jim", "external": "to_jim"}.get(owner, gw.UNKNOWN),
            due_basis="" if not due else "guess" if said == "guess" else "source",
        )
        person = followup_threads.person_in(outcome)
        if kept and person:
            named[kept] = person
    return rows.done()


def link_people(records, named):
    """-> OWES links, marked as a guess, from each commitment to the one person of its own workspace whose name (or first
    name) its words give. No person, or more than one, gives no link. Nothing creates a person."""
    links = []
    for row in records:
        person = named.get(gw.record_id(row), "").casefold() if row["kind"] == "Commitment" else ""
        if not person or row.get("owed") not in ("by_jim", "to_jim"):
            continue
        people = [p for p in records if p["kind"] == "Person" and p["ws"] == row["ws"]]
        found = [p for p in people if str(p.get("name", "")).casefold() == person] or [
            p for p in people if str(p.get("name", "")).casefold().split()[:1] == [person]
        ]
        if len(found) != 1:
            continue
        other, mine = gw.record_id(found[0]), gw.record_id(row)
        src, dst = (other, mine) if row["owed"] == "to_jim" else (mine, other)
        link = {"type": "OWES", "src": src, "dst": dst, "ws": row["ws"], "basis": "inferred", "confidence": "low"}
        link.update(source=row["source"], source_version=row["source_version"], seen_on=row["source_version"])
        links.append({**link, "true_from": gw.UNKNOWN, "true_until": gw.UNKNOWN, "suppressed": False})
    return links


# ------------------------------------------------------------------------------------------------------------ the list


def readers(environ, now, load_secrets, named=None, jira_factory=None):
    """{(workspace, list item): read} with the logins of today. A login that is missing makes its sources unavailable."""
    now = now.replace(tzinfo=None)
    named = named if followup_threads.switched_on(environ) else None
    today, held = now.date().isoformat(), {}

    def secrets():
        if "env" not in held:  # the secrets manager, then whatever the run's own environment holds
            held["env"] = {**load_secrets({}, optional=SECRETS), **{k: v for k, v in environ.items() if v}}
        return held["env"]

    def need(value):
        if not value:
            raise _fail()
        return value

    def notion():
        token = need(secrets().get("notion"))
        return Notion({"NOTION_READONLY_TOKEN": token}, token_name="NOTION_READONLY_TOKEN", allow_missing_source=True)

    def google():
        values = secrets()
        credentials = google_read.creds_from_env(values)
        gateway = graph_life_live.gateway_read((environ.get("LIFEOS_GATEWAY_KEY") or "").strip())
        return GoogleReader(credentials, gateway)

    def todo():
        return todoist.Todoist(need(secrets().get("FOLLOWUP_TODOIST_PERSONAL_TOKEN")))

    def connect():
        followup_threads.vendor_driver()
        return db.connect(followup_threads.store_settings(secrets()))

    def rows(workspace, source):
        return Rows(workspace, source, today)

    def ids():
        return known_ids({**environ, **secrets()})

    def page_reader(workspace, source, approved):
        return lambda: pages(notion(), rows(workspace, source), approved, ids())

    def research(source, approved):
        return lambda: pages(notion(), rows("Bytalos", source), approved, with_subpages(notion(), approved, ids()))

    def base(source, approved, kind, field, columns=None):
        return database(notion(), rows("Personal", source), approved, kind, field, ids(), columns)

    def career_evidence():
        from lifeos.sources.pipeline import graph_workspace_career as career

        source_id = configured_id("CAREER_EVIDENCE_SOURCE", secrets())
        if not source_id:
            raise _fail()
        raw = [
            row
            for page in notion_pages.query(
                notion(), source_id, {"page_size": 100}, _fail, incomplete="SOURCE_INCOMPLETE", read="SOURCE_INCOMPLETE"
            )
            for row in page["results"]
        ]
        return career.records(raw, today)

    def jira_projects():
        from lifeos.sources.pipeline import graph_workspace_jira as projects

        values = secrets()
        if jira_factory is None:
            raise Unavailable("SOURCE_INCOMPLETE")
        jira = jira_factory(
            (environ.get("JIRA_BASE_URL") or "").strip(), values.get("jira_email", ""), values.get("jira_token", "")
        )
        return projects.records(jira, today)

    return {
        ("Personal", "move pages"): page_reader("Personal", "notion:move-pages", MOVE_PAGES),
        ("Personal", "career evidence"): career_evidence,
        ("Personal", "Jira work and move tickets"): jira_projects,
        ("Personal", "skills and tools"): lambda: base("notion:skills-and-tools", SKILLS_AND_TOOLS, "Skill", "skill"),
        ("Personal", "target companies"): lambda: base(
            "notion:target-companies", TARGET_COMPANIES, "Company", "co", TARGET_COLUMNS
        ),
        ("Personal", "target companies workbook"): lambda: workbook(
            google(), rows("Personal", "drive:target-companies")
        ),
        ("Personal", "tasks"): lambda: tasks(todo(), rows("Personal", "todoist:personal-tasks")),
        ("Personal", "follow-ups"): lambda: followups(connect, rows("Personal", "followup:personal"), now, named),
        ("Bytalos", "business plan"): page_reader("Bytalos", "notion:business-plan", BUSINESS_PLAN),
        ("Bytalos", "buyer research"): research("notion:buyer-research", BUYER_RESEARCH),
        ("Bytalos", "market research"): research("notion:market-research", MARKET_RESEARCH),
        ("Bytalos", "work calendar matches"): lambda: work_calendar(google(), rows("Bytalos", "calendar:work"), now),
        ("Bytalos", "team meeting notes"): lambda: team_meetings(
            notion(), configured_id("DATA_SOURCE", secrets()), rows("Bytalos", "notion:team-meeting-notes")
        ),
        ("Bytalos", "tasks"): lambda: tasks(todo(), rows("Bytalos", "todoist:bytalos-tasks")),
        ("Bytalos", "follow-ups"): lambda: followups(connect, rows("Bytalos", "followup:bytalos"), now, named),
    }
