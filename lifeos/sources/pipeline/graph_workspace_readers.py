"""One reader for each approved source (gate G2) that had none, over the clients the system already has.

`readers()` -> {(workspace, list item): read}. A read returns (records, links, left out): records and links in the
model's shape for `graph_workspace_sources.from_source_rows`, the workspace set by the source. Every row passes
`graph_workspace_exclude.left_out` before it is made. No rows is "read and empty"; a source that cannot be read raises.
Only a short label, a date and a reference are kept: no page text, description, transcript, subject or address.
"""

import re
from datetime import datetime, timedelta, timezone

from lifeos.platform import db, followup_threads, google_read, todoist
from lifeos.platform.graph import graph_index as gi, graph_sources, graph_workspace as gw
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
_OWN = re.compile(r"(?<![A-Za-z0-9])bytalos(?![A-Za-z0-9])", re.I)
_TGP = re.compile(r"(?<![A-Za-z0-9])(?:tgp|tpg)(?![A-Za-z0-9])", re.I)  # TGP, also written TPG
_SECRET = re.compile(
    r"(?:sk|pk|ghp|gho|xox[abp]|AKIA)[-_A-Za-z0-9]{16,}|(?<![A-Za-z0-9])[A-Za-z0-9+/_-]{32,}(?![A-Za-z0-9])|"
    r"(?:password|passwd|secret|token|api[_ -]?key)\s*[:=]",
    re.I,
)
# The name this module knows a secret by -> its name in the secrets manager. The run's own environment wins.
SECRETS = {
    "notion": "lifeos/edge/NOTION_READONLY_TOKEN",
    "FOLLOWUP_TODOIST_PERSONAL_TOKEN": "lifeos/github-actions/TODOIST_READ_ACCESS",
    **{
        name: f"lifeos/edge/{name}"
        for name in (
            "GOOGLE_READ_CLIENT_ID",
            "GOOGLE_READ_CLIENT_SECRET",
            "GOOGLE_READ_PERSONAL_DRIVE_REFRESH",
            "GOOGLE_RW_BYTALOS_REFRESH",
        )
    },
}


Unavailable = graph_sources.SourceError  # a fixed code: today's logins did not read the whole source


def _fail(*_):
    return Unavailable("SOURCE_INCOMPLETE")


_ASK = {"incomplete": "SOURCE_INCOMPLETE", "read": "SOURCE_INCOMPLETE"}  # what notion_pages.pages needs


class Rows:
    """One source's rows. `raw` is what the source holds for a row; the exclusion step reads it all first."""

    def __init__(self, workspace, source, today):
        self.ws, self.source, self.today = workspace, source, today
        self.records, self.links, self.left = {}, [], []

    def leave(self, kind, reason="DOUBTFUL_LEFT_OUT"):
        self.left.append({"source": self.source, "kind": kind, "reason": reason})

    def keep(self, kind, ident, date, raw, lenient=False, **fields):
        """-> the record id, or None when the row is left out. A Personal row that names Bytalos is never Personal: it is
        left out and counted. `lenient` (Personal tasks): only TGP, a real email address and a secret stay out."""
        found = list(exclude.texts([raw, fields]))
        if self.ws == "Personal" and any(_OWN.search(t) for t in found):
            return self.leave(kind, "WORKSPACE_UNCLEAR")
        if lenient:
            reason = "TGP_LEFT_OUT" if any(_TGP.search(t) for t in found) else None
            reason = reason or (
                "DOUBTFUL_LEFT_OUT" if any(_ADDRESS.search(t) or _SECRET.search(t) for t in found) else None
            )
        else:
            reason = exclude.left_out([raw, fields])
            reason = reason or ("DOUBTFUL_LEFT_OUT" if _ADDRESS.search(str(fields.get("name", ""))) else None)
        if reason:
            return self.leave(kind, reason)
        found = _DAY.match(str(date or ""))
        row = {"kind": kind, "ws": self.ws, "key": ident, "source": self.source}
        row["source_version"] = found.group(0) if found else self.today
        row.update({name: value for name, value in fields.items() if value})
        self.records.setdefault(gw.record_id(row), row)
        return gw.record_id(row)

    def link(self, kind, src, dst):
        row = {"type": kind, "src": src, "dst": dst, "ws": self.ws, "source": self.source, "basis": "confirmed"}
        self.links.append({**row, "source_version": self.records[dst]["source_version"]})

    def done(self):
        return list(self.records.values()), self.links, self.left


# ------------------------------------------------------------------------------------------------------------ Notion


def _words(value):
    """The words of a Notion value: its texts and option names, never its ids or links."""
    if isinstance(value, list):
        return [word for item in value for word in _words(item)]
    if not isinstance(value, dict):
        return []
    found = [value[n] for n in ("plain_text", "name") if isinstance(value.get(n), str)]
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
    """The titles above a page or database, or None when one of them cannot be read."""
    paths = {"page_id": "pages", "database_id": "databases", "data_source_id": "data_sources", "block_id": "blocks"}
    names, parent = [], found.get("parent") or {}
    for _ in range(10):
        kind = parent.get("type")
        if kind in (None, "workspace"):
            return names
        try:
            above = client.call("GET", f"/{paths[kind]}/{parent[kind]}")
        except Exception:  # noqa: BLE001 - an ancestor the login cannot read leaves the row in doubt
            return None
        names.append(_title(above))
        parent = above.get("parent") or {}
    return None


def _live(found):
    return not (found.get("archived") or found.get("in_trash"))


def pages(client, rows, words, mentions, exact):
    """The pages whose title is one the list names. A title that only mentions the subject is left out and counted."""
    seen, exact_found = set(), 0
    for word in words:
        for page in notion_pages.search_all(client, word, "page", _fail, **_ASK):
            title = _title(page)
            if page.get("id") in seen or not _live(page) or not mentions.search(title):
                continue
            seen.add(page.get("id"))
            if not exact.fullmatch(title):
                rows.leave("Page")  # it only mentions the subject
                continue
            above = _above(client, page)
            if above is None:
                raise Unavailable("SOURCE_INCOMPLETE")  # a page whose parents the login cannot see: never read
            exact_found += 1
            if any("archive" in name.lower() for name in above):
                rows.leave("Page")
                continue
            raw = [title, above]
            rows.keep(
                "Page", id_key("page", page["id"]), page.get("last_edited_time"), raw, name=title[: gi.TEXT_LIMIT]
            )
    if not exact_found:
        raise Unavailable("SOURCE_INCOMPLETE")  # not shared with the login: unavailable, never read and empty
    return rows.done()


def database(client, rows, title, kind, field):
    """One named database: a record for each row's title."""
    found = []
    for source in notion_pages.search_all(client, title, "data_source", _fail, **_ASK):
        if _title(source) == title and _live(source):
            above = _above(client, source)
            if above is not None and not any("archive" in name.lower() for name in above):
                found.append(source)
    if len(found) != 1:
        raise Unavailable("SOURCE_INCOMPLETE")  # not shared with the login, or two live ones: never a guess
    body = {"page_size": 100}
    for page in notion_pages.query(client, found[0]["id"], body, _fail, incomplete="SOURCE_INCOMPLETE"):
        for row in page["results"]:
            name = _title(row)
            if not name or not _live(row):
                continue
            ident = key(field, term(name) if kind == "Skill" else name)
            raw = _words(row.get("properties") or {})
            rows.keep(kind, ident, row.get("last_edited_time"), raw, name=name[: gi.TEXT_LIMIT])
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
            rows.keep("Meeting", id_key("meet", row["id"]), day, _words(props), name=name[: gi.TEXT_LIMIT])
    return rows.done()


# ------------------------------------------------------------------------------------------------------------ Google


def workbook(google, rows):
    """The sponsor workbook as a reference only: the Drive reader does not open spreadsheets."""
    found = [
        f
        for f in google.drive_search("personal", "sponsor")["results"]
        if "spreadsheet" in str(f.get("mime_type")) or str(f.get("name", "")).lower().endswith(".xlsx")
    ]
    found = [f for f in found if "sponsor" in str(f.get("name", "")).lower()]
    if len(found) != 1:
        raise Unavailable("SOURCE_INCOMPLETE")  # not shared with the login, or two of them: never a guess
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
        if own != (rows.ws == "Bytalos") or (not own and project.lower() not in PERSONAL_PROJECTS):
            continue
        due = str((task.get("due") or {}).get("date") or "")[:10]
        rows.keep(
            "Task",
            id_key("task", f"todoist-{task['id']}"),
            task.get("updated_at") or task.get("added_at"),
            [content, task.get("description"), labels, project],
            lenient=rows.ws == "Personal",
            name=content[: gi.TEXT_LIMIT],
            status="open",
            due=due,
        )
    return rows.done()


def followups(connect, rows, now):
    """The open stored threads of one workspace, read as `followup_threads` reads them: a date and a reference. The store
    holds no person, and the outcome (a mail subject) is never selected. Only an account whose payload is fresh and says
    PASS or DEGRADED is read; any other account makes the source unavailable."""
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
        # Personal is refreshed every run; a workspace with nothing stored at all has nothing to be stale.
        if not fresh and workspace == "personal":
            raise Unavailable("SOURCE_INCOMPLETE")
        threads = []
        if fresh:
            cursor.execute(
                "SELECT t.thread_id, COALESCE(o.checkpoint_at, t.checkpoint_at), t.last_accepted "
                "FROM v7_followup_threads t LEFT JOIN v7_followup_overrides o ON o.thread_id=t.thread_id "
                f"WHERE t.workspace=%s AND t.resolution='open' AND t.account IN ({','.join(['%s'] * len(fresh))}) "
                f"ORDER BY t.thread_id LIMIT {MAX_THREADS + 1}",
                (workspace, *fresh),
            )
            threads = cursor.fetchall()
    if len(threads) > MAX_THREADS:
        raise Unavailable("SOURCE_INCOMPLETE")
    for ident, checkpoint, accepted in threads:
        due = str(checkpoint or "")[:10]
        rows.keep("Commitment", ident[:16], accepted, [], status="open", due=due)
    return rows.done()


# ------------------------------------------------------------------------------------------------------------ the list


def readers(environ, now, load_secrets):
    """{(workspace, list item): read} with the logins of today. A login that is missing makes its sources unavailable."""
    now = now.replace(tzinfo=None)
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
        return google_read.Google(need(google_read.creds_from_env(secrets())))

    def todo():
        return todoist.Todoist(need(secrets().get("FOLLOWUP_TODOIST_PERSONAL_TOKEN")))

    def connect():
        followup_threads.vendor_driver()
        return db.connect(followup_threads.store_settings(environ))

    def rows(workspace, source):
        return Rows(workspace, source, today)

    def page_reader(workspace, source, words, mentions, exact):
        mentions, exact = re.compile(mentions, re.I), re.compile(exact)
        return lambda: pages(notion(), rows(workspace, source), words, mentions, exact)

    def base(source, title, kind, field):
        return database(notion(), rows("Personal", source), title, kind, field)

    def companies():
        records, links, left = base("notion:target-companies", "Target Companies", "Company", "co")
        more = workbook(google(), rows("Personal", "drive:target-companies"))
        return records + more[0], links, left + more[2]

    research = r"\bresearch\b"
    return {
        ("Personal", "move pages"): page_reader(
            "Personal",
            "notion:move-pages",
            ("London", "Visa"),
            r"\b(london|visa)\b",
            r"London 20\d\d|Visa",
        ),
        ("Personal", "skills and tools"): lambda: base("notion:skills-and-tools", "Skills & Tools", "Skill", "skill"),
        ("Personal", "target companies"): companies,
        ("Personal", "tasks"): lambda: tasks(todo(), rows("Personal", "todoist:personal-tasks")),
        ("Personal", "follow-ups"): lambda: followups(connect, rows("Personal", "followup:personal"), now),
        ("Bytalos", "business plan"): page_reader(
            "Bytalos",
            "notion:business-plan",
            ("Bytalos Business Plan",),
            r"\bbusiness plan\b",
            "Bytalos Business Plan",
        ),
        ("Bytalos", "buyer research"): page_reader(
            "Bytalos",
            "notion:buyer-research",
            ("Bytalos Buyer Research",),
            r"\bbuyer\b.*" + research,
            "Bytalos Buyer Research",
        ),
        ("Bytalos", "market research"): page_reader(
            "Bytalos",
            "notion:market-research",
            ("Bytalos Market Evidence",),
            r"\bmarket (evidence|research)\b",
            "Bytalos Market (Evidence|Research)",
        ),
        ("Bytalos", "work calendar matches"): lambda: work_calendar(google(), rows("Bytalos", "calendar:work"), now),
        ("Bytalos", "team meeting notes"): lambda: team_meetings(
            notion(), configured_id("DATA_SOURCE", secrets()), rows("Bytalos", "notion:team-meeting-notes")
        ),
        ("Bytalos", "tasks"): lambda: tasks(todo(), rows("Bytalos", "todoist:bytalos-tasks")),
        ("Bytalos", "follow-ups"): lambda: followups(connect, rows("Bytalos", "followup:bytalos"), now),
    }
