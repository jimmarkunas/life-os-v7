"""Jim's job search reduced to hashed keys: Job Ledger, Recruiter Outreach and calendar rows in, graph nodes and edges out.

The Job Ledger rows that have a Stage (the Hiring Pipeline), the Recruiter Outreach rows, the verified recruiters on the machine-owned opportunity pages and the personal calendar's events become Company, Role, Person,
Meeting, Page and Goal nodes joined by AT, CONTACT_FOR, ATTENDED and ABOUT edges.

A node key is the first 16 hex characters of a sha256 over the kind and a normalized name or id: no company, role, person, title, email, URL, Notion id or text
leaves this module, and none is kept after the call. Names are read again at answer time from the canonical source, under the caller's own grant. A calendar
event becomes a Meeting only when its title or description names a company in the pipeline or a recruiter on file, so an unrelated event is never stored; a
person named in an event is an inferred attendee, since the calendar read never returns an attendee address. Only the Personal workspace is read. A row or
event of the wrong shape stops the read with a fixed code, so nothing partial is loaded."""

from datetime import datetime
import re

from lifeos.platform.graph import graph_index as gi
from lifeos.platform.graph.graph_life_key import id_key as _id_key, key, norm
from lifeos.platform.graph.graph_notion_sources import _day, _props, _select, _text
from lifeos.platform.graph.graph_sources import SourceError

LEDGER_REF, OUTREACH_REF, CALENDAR_REF = "notion:job-ledger", "notion:recruiter-outreach", "calendar:personal"
NOTES_REF = "notion:hiring-pipeline"
NO_PERSON = (
    "no verified",
    "not verified",
    "degraded",
    "interviewer not",
    "unavailable",
)  # the opportunity page's own placeholders
GOAL = "job-search"
STAGES = ("Found", "Applied", "Interviewing", "Offer", "Working", "Ended")
JOB_WORDS = (
    "interview",
    "recruit",
    "hiring",
    "resume",
    "job search",
    "apply for",
    "phone screen",
)  # generic job-search words in an event title
MIN_NAME = 4  # a shorter name is too likely to appear inside another word or title
REPEAT_MIN = (
    3  # one title at one clock time on this many days is a recurring block, though the calendar gave no series id
)
_INSTANCE = re.compile(
    r"^([A-Za-z0-9]+)_[0-9]{8}(T[0-9]{6}Z?)?$"
)  # a Google recurring instance: `<series id>_<original start>`


def _has(haystack, needle):
    return len(needle) >= MIN_NAME and f" {needle} " in f" {haystack} "


def _page_day(page, today):
    stamp = str(page.get("last_edited_time") or "")[:10]
    return stamp if re.match(r"^20[0-9]{2}-[01][0-9]-[0-3][0-9]$", stamp) else today


class _Graph:
    def __init__(self):
        self.nodes, self.edges = {}, {}
        self.meetings = []  # one per calendar Meeting: node, its event, local day and the company nodes its title names

    def node(self, kind, field, value, name=None):
        """One node. `name` is the readable text kept in Aura only; a later call without one never erases an earlier one."""
        who = f"{kind}:{value}"
        node = {"kind": kind, field: value}
        text = " ".join(str(name or "").split())[: gi.TEXT_LIMIT].strip()
        if text:
            node["name"] = text
        elif "name" in self.nodes.get(who, {}):
            node["name"] = self.nodes[who]["name"]
        self.nodes[who] = node
        return who

    def edge(self, etype, src, dst, ref, day, basis):
        self.edges[(etype, src, dst)] = {
            "type": etype,
            "src": src,
            "dst": dst,
            "ws": "Personal",
            "evidence_at": day,
            "basis": basis,
            "ref": ref,
        }

    def documented(self, who, ref, day, basis):
        self.nodes["SourceRef:" + ref] = {"kind": "SourceRef", "src": ref}
        self.edge("DOCUMENTED_IN", who, "SourceRef:" + ref, ref, day, basis)


def ledger_records(rows, today, graph, excluded, known, by_job=None):
    """The Hiring Pipeline: every Job Ledger row with a Stage. `known` receives (normalized company, normalized job, role key)."""
    goal = graph.node("Goal", "goal", key("goal", GOAL), "Job search")
    for page in rows:
        props = _props(page)
        if props is None:
            continue
        company, job, stage = _text(props.get("Company")), _text(props.get("Job")), _select(props.get("Stage"))
        if stage not in STAGES:
            excluded["ledger_no_stage"] += 1
        elif not (norm(company) and norm(job) and page.get("id")):
            excluded["ledger_no_name"] += 1
        else:
            day = _page_day(page, today)
            co = graph.node("Company", "co", key("co", company), company)
            role = graph.node("Role", "role", _id_key("role", page["id"]), job)
            doc = graph.node("Page", "page", _id_key("page", page["id"]), f"{company}: {job}")
            known.append((norm(company), norm(job), role.split(":", 1)[1]))
            stable = _text(props.get("Stable Job Key")).strip()
            if by_job is not None and stable:
                by_job.setdefault(stable, set()).add((co, role))
            graph.edge("AT", role, co, LEDGER_REF, day, "confirmed")
            graph.edge("ABOUT", doc, role, LEDGER_REF, day, "confirmed")
            graph.edge("ABOUT", doc, co, LEDGER_REF, day, "confirmed")
            graph.edge("ABOUT", doc, goal, LEDGER_REF, day, "confirmed")
            for who in (co, role, doc, goal):
                graph.documented(who, LEDGER_REF, day, "confirmed")


def outreach_records(rows, today, graph, excluded, known, people):
    """Recruiter Outreach: a recruiter who wrote about a company, and about a role when that role is in the pipeline. `people` receives (normalized name, person key)."""
    for page in rows:
        props = _props(page)
        if props is None:
            continue
        name, company, job = _text(props.get("Recruiter")), _text(props.get("Company")), _text(props.get("Role"))
        if not norm(name):
            excluded["outreach_no_name"] += 1
            continue
        day = _day(props.get("Last Contact"), _page_day(page, today))
        person = graph.node("Person", "person", key("person", name), name)
        people.append((norm(name), person.split(":", 1)[1]))
        graph.documented(person, OUTREACH_REF, day, "confirmed")
        if not norm(company):
            continue
        graph.edge(
            "CONTACT_FOR",
            person,
            graph.node("Company", "co", key("co", company), company),
            OUTREACH_REF,
            day,
            "confirmed",
        )
        graph.documented("Company:" + key("co", company), OUTREACH_REF, day, "confirmed")
        for known_company, known_job, role_key in known:
            if known_company == norm(company) and norm(job) and (norm(job) in known_job or known_job in norm(job)):
                graph.edge("CONTACT_FOR", person, f"Role:{role_key}", OUTREACH_REF, day, "inferred")


def notes_records(notes, today, graph, excluded, by_job, people):
    """Verified recruiters and coordinators from the opportunity pages (`lifeos/sources/pipeline/graph_notes`): each is tied to its role and company by the page's explicit Stable Job Key,
    never by a name mention. A job key that matches no Ledger row or more than one is left out and counted; a placeholder or too-short name is not a person; a link that
    Recruiter Outreach already holds is kept as it is (the same hashed person key, one edge)."""
    for note in notes:
        if (
            not isinstance(note, dict)
            or not isinstance(note.get("job"), str)
            or not isinstance(note.get("people"), list)
        ):
            raise SourceError("SOURCE_SHAPE")
        matches = by_job.get(note["job"], set())
        if not matches:
            excluded["notes_no_ledger_row"] += 1
            continue
        if len(matches) > 1:
            excluded["notes_ambiguous_job"] += 1
            continue
        ((company, role),) = matches
        edited = str(note.get("edited") or "")
        day = (
            edited if re.match(r"^20[0-9]{2}-[01][0-9]-[0-3][0-9]$", edited) else today
        )  # the page's day, not the load's
        for name in note["people"]:
            clean = norm(name) if isinstance(name, str) else ""
            if len(clean) < MIN_NAME or any(clean.startswith(p) for p in NO_PERSON):
                excluded["notes_no_person"] += 1
                continue
            person = graph.node("Person", "person", key("person", name), name)
            people.append((clean, person.split(":", 1)[1]))
            graph.documented(person, NOTES_REF, day, "confirmed")
            for target in (company, role):
                if ("CONTACT_FOR", person, target) in graph.edges:
                    excluded["notes_duplicate"] += 1
                else:
                    graph.edge("CONTACT_FOR", person, target, NOTES_REF, day, "confirmed")


def _series(event):
    """-> the recurring series id of an event, or None: the event's own recurring id, else a Google instance id (`<series>_<start stamp>`)."""
    for name in ("recurringEventId", "recurring_event_id"):
        if isinstance(event.get(name), str) and event[name]:
            return event[name]
    found = _INSTANCE.match(event["id"])
    return found.group(1) if found else None


def _slot(event):
    """(normalized title, clock time): the same block repeating on a schedule shares both."""
    return norm(event.get("summary")), str(event.get("start") or "")[11:16]


def _meeting_edges(graph, meeting, day, named_companies, named_people):
    graph.documented(meeting, CALENDAR_REF, day, "inferred")
    graph.edge("ABOUT", meeting, "Goal:" + key("goal", GOAL), CALENDAR_REF, day, "inferred")
    for company in named_companies:
        graph.edge("ABOUT", meeting, "Company:" + key("co", company), CALENDAR_REF, day, "inferred")
    for _, person in named_people:
        graph.edge("ATTENDED", f"Person:{person}", meeting, CALENDAR_REF, day, "inferred")


def _series_records(graph, ident, items, today):
    """ONE Meeting for a recurring series: the next occurrence names it, with its day (`next`) and the occurrences read (`count`)."""
    items.sort(key=lambda i: str(i[0].get("start") or ""))
    ahead = [i for i in items if i[1] >= today]
    meeting = graph.node("Meeting", "meet", ident, (ahead[0] if ahead else items[-1])[0].get("summary"))
    graph.nodes[meeting].update(count=len(items), **({"next": ahead[0][1]} if ahead else {}))
    past = [i for i in items if i[1] <= today]
    # every occurrence still matches its transcript or Granola record, to the one node
    for event, day, named_companies, _ in items:
        graph.meetings.append(
            {
                "node": meeting,
                "event": event,
                "day": day,
                "companies": {"Company:" + key("co", c) for c in named_companies},
            }
        )
    _meeting_edges(
        graph,
        meeting,
        (past[-1] if past else items[0])[1],  # the evidence is the latest occurrence seen
        sorted({c for i in items for c in i[2]}),
        sorted({p for i in items for p in i[3]}),
    )


def calendar_records(events, today, graph, excluded, known, people):
    """A personal-calendar event that names a pipeline company or a recruiter on file becomes a Meeting. The attendee is inferred from the title.
    A recurring event (one series id, or one title at one clock time on REPEAT_MIN days or more) is ONE Meeting for the series, never one per
    day; a one-off event stays its own Meeting, keyed by its event id as before."""
    companies = {c for c, _, _ in known}
    found = []
    for event in events:
        if not isinstance(event, dict) or not isinstance(event.get("id"), str):
            raise SourceError("SOURCE_SHAPE")
        if event.get("status") == "cancelled":
            excluded["calendar_cancelled"] += 1
            continue
        text = norm(f"{event.get('summary') or ''} {event.get('description') or ''}")
        named_companies = sorted(c for c in companies if _has(text, c))
        named_people = [(n, k) for n, k in people if _has(text, n)]
        about_jobs = any(word in text for word in JOB_WORDS)
        if not named_companies and not named_people and not about_jobs:
            excluded["calendar_unrelated"] += 1
            continue
        day = str(event.get("start") or "")[:10]
        day = day if re.match(r"^20[0-9]{2}-[01][0-9]-[0-3][0-9]$", day) else today
        found.append((event, day, named_companies, named_people))
    repeats = {}
    for event, *_ in found:
        if _series(event) is None and _slot(event)[0]:
            repeats[_slot(event)] = repeats.get(_slot(event), 0) + 1
    series = {}
    for item in found:
        event, day, named_companies, named_people = item
        if _series(event) is not None:
            series.setdefault(_id_key("series", _series(event)), []).append(item)
        elif repeats.get(_slot(event), 0) >= REPEAT_MIN:
            series.setdefault(key("series", " ".join(_slot(event))), []).append(item)
        else:  # a one-off, exactly as before
            meeting = graph.node("Meeting", "meet", _id_key("meet", event["id"]), event.get("summary"))
            graph.meetings.append(
                {
                    "node": meeting,
                    "event": event,
                    "day": day,
                    "companies": {"Company:" + key("co", c) for c in named_companies},
                }
            )
            _meeting_edges(graph, meeting, day, named_companies, named_people)
    for ident, items in sorted(series.items()):
        _series_records(graph, ident, items, today)
        excluded["calendar_series_occurrences"] += len(items)


def _instant(value):
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else None


def link_records(notes, granola, graph, excluded, by_job):
    """Two source-backed pointers from a calendar Meeting, both only on an exact match and never a guess: (1) the round's accepted Full Transcript page, when the round's date
    is the Meeting's day and the round's own Job Ledger company is one the Meeting names; (2) the Granola record, when its start instant and normalized title both equal the
    event's. Nothing else comes from Granola (no person, role, project or decision). An unmatched or ambiguous one is left out and counted."""
    for note in notes:
        for rnd in note.get("rounds") or []:
            if not (
                isinstance(rnd, dict)
                and re.match(r"^20[0-9]{2}-[01][0-9]-[0-3][0-9]$", str(rnd.get("day")))
                and isinstance(rnd.get("page"), str)
                and rnd["page"]
            ):
                raise SourceError("SOURCE_SHAPE")
            matches = by_job.get(note["job"], set())
            if len(matches) != 1:
                excluded["links_transcript_no_unique_job"] += 1
                continue
            ((company, _role),) = matches
            found = [m for m in graph.meetings if m["day"] == rnd["day"] and company in m["companies"]]
            if len(found) != 1:
                excluded["links_transcript_ambiguous" if found else "links_transcript_unmatched"] += 1
                continue
            graph.documented(
                found[0]["node"], "notion:transcript-" + _id_key("transcript", rnd["page"]), rnd["day"], "confirmed"
            )
    for meeting in granola:
        if not (
            isinstance(meeting, dict)
            and all(isinstance(meeting.get(k), str) and meeting[k] for k in ("id", "start", "title"))
        ):
            raise SourceError("SOURCE_SHAPE")
        when, title = _instant(meeting["start"]), norm(meeting["title"])
        found = [
            m
            for m in graph.meetings
            if when is not None
            and title
            and _instant(m["event"].get("start")) == when
            and norm(m["event"].get("summary")) == title
        ]
        if len(found) != 1:
            excluded["links_granola_ambiguous" if found else "links_granola_unmatched"] += 1
            continue
        graph.documented(found[0]["node"], "granola:" + _id_key("granola", meeting["id"]), found[0]["day"], "confirmed")


def life_records(ledger_rows, outreach_rows, calendar_events, today, excluded=None, notes=None, granola=None):
    """-> (nodes, edges) from the Job Ledger, Recruiter Outreach and the personal calendar's events. `excluded` receives counts only.
    Validated by the graph's own rules before anything leaves."""
    excluded = {} if excluded is None else excluded
    for name in (
        "ledger_no_stage",
        "ledger_no_name",
        "outreach_no_name",
        "calendar_cancelled",
        "calendar_unrelated",
        "calendar_series_occurrences",
    ):
        excluded[name] = 0
    for name in (
        (
            "notes_no_ledger_row",
            "notes_ambiguous_job",
            "notes_no_person",
            "notes_duplicate",
            "links_transcript_no_unique_job",
            "links_transcript_ambiguous",
            "links_transcript_unmatched",
            "links_granola_ambiguous",
            "links_granola_unmatched",
        )
        if notes is not None
        else ()
    ):
        excluded[name] = 0
    graph, known, people, by_job = _Graph(), [], [], {}
    ledger_records(ledger_rows, today, graph, excluded, known, by_job)
    outreach_records(outreach_rows, today, graph, excluded, known, people)
    notes_records(notes or [], today, graph, excluded, by_job, people)
    calendar_records(calendar_events, today, graph, excluded, known, people)
    if notes is not None:
        link_records(notes, granola or [], graph, excluded, by_job)
    node_list, edge_list = sorted(graph.nodes.values(), key=gi.node_id), sorted(graph.edges.values(), key=gi.edge_key)
    try:
        gi.validate_all(node_list, edge_list)
    except gi.Refused:
        raise SourceError("SOURCE_SHAPE") from None
    return node_list, edge_list
