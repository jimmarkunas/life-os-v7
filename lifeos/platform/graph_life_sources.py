"""Jim's job search reduced to hashed keys: Job Ledger, Recruiter Outreach and calendar rows in, graph nodes and edges out.

The Job Ledger rows that have a Stage (the Hiring Pipeline), the Recruiter Outreach rows and the personal calendar's events become Company, Role, Person,
Meeting, Page and Goal nodes joined by AT, CONTACT_FOR, ATTENDED and ABOUT edges.

A node key is the first 16 hex characters of a sha256 over the kind and a normalized name or id: no company, role, person, title, email, URL, Notion id or text
leaves this module, and none is kept after the call. Names are read again at answer time from the canonical source, under the caller's own grant. A calendar
event becomes a Meeting only when its title or description names a company in the pipeline or a recruiter on file, so an unrelated event is never stored; a
person named in an event is an inferred attendee, since the calendar read never returns an attendee address. Only the Personal workspace is read. A row or
event of the wrong shape stops the read with a fixed code, so nothing partial is loaded."""

import re

from lifeos.platform import graph_index as gi
from lifeos.platform.graph_life_key import id_key as _id_key, key, norm
from lifeos.platform.graph_notion_sources import _day, _props, _select, _text
from lifeos.platform.graph_sources import SourceError

LEDGER_REF, OUTREACH_REF, CALENDAR_REF = "notion:job-ledger", "notion:recruiter-outreach", "calendar:personal"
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


def _has(haystack, needle):
    return len(needle) >= MIN_NAME and f" {needle} " in f" {haystack} "


def _page_day(page, today):
    stamp = str(page.get("last_edited_time") or "")[:10]
    return stamp if re.match(r"^20[0-9]{2}-[01][0-9]-[0-3][0-9]$", stamp) else today


class _Graph:
    def __init__(self):
        self.nodes, self.edges = {}, {}

    def node(self, kind, field, value):
        who = f"{kind}:{value}"
        self.nodes[who] = {"kind": kind, field: value}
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


def ledger_records(rows, today, graph, excluded, known):
    """The Hiring Pipeline: every Job Ledger row with a Stage. `known` receives (normalized company, normalized job, role key)."""
    goal = graph.node("Goal", "goal", key("goal", GOAL))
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
            co = graph.node("Company", "co", key("co", company))
            role = graph.node("Role", "role", _id_key("role", page["id"]))
            doc = graph.node("Page", "page", _id_key("page", page["id"]))
            known.append((norm(company), norm(job), role.split(":", 1)[1]))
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
        person = graph.node("Person", "person", key("person", name))
        people.append((norm(name), person.split(":", 1)[1]))
        graph.documented(person, OUTREACH_REF, day, "confirmed")
        if not norm(company):
            continue
        graph.edge(
            "CONTACT_FOR", person, graph.node("Company", "co", key("co", company)), OUTREACH_REF, day, "confirmed"
        )
        graph.documented("Company:" + key("co", company), OUTREACH_REF, day, "confirmed")
        for known_company, known_job, role_key in known:
            if known_company == norm(company) and norm(job) and (norm(job) in known_job or known_job in norm(job)):
                graph.edge("CONTACT_FOR", person, f"Role:{role_key}", OUTREACH_REF, day, "inferred")


def calendar_records(events, today, graph, excluded, known, people):
    """A personal-calendar event that names a pipeline company or a recruiter on file becomes a Meeting. The attendee is inferred from the title."""
    companies = {c for c, _, _ in known}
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
        meeting = graph.node("Meeting", "meet", _id_key("meet", event["id"]))
        graph.documented(meeting, CALENDAR_REF, day, "inferred")
        graph.edge("ABOUT", meeting, "Goal:" + key("goal", GOAL), CALENDAR_REF, day, "inferred")
        for company in named_companies:
            graph.edge("ABOUT", meeting, "Company:" + key("co", company), CALENDAR_REF, day, "inferred")
        for _, person in named_people:
            graph.edge("ATTENDED", f"Person:{person}", meeting, CALENDAR_REF, day, "inferred")


def life_records(ledger_rows, outreach_rows, calendar_events, today, excluded=None):
    """-> (nodes, edges) from the Job Ledger, Recruiter Outreach and the personal calendar's events. `excluded` receives counts only.
    Validated by the graph's own rules before anything leaves."""
    excluded = {} if excluded is None else excluded
    for name in (
        "ledger_no_stage",
        "ledger_no_name",
        "outreach_no_name",
        "calendar_cancelled",
        "calendar_unrelated",
    ):
        excluded[name] = 0
    graph, known, people = _Graph(), [], []
    ledger_records(ledger_rows, today, graph, excluded, known)
    outreach_records(outreach_rows, today, graph, excluded, known, people)
    calendar_records(calendar_events, today, graph, excluded, known, people)
    node_list, edge_list = sorted(graph.nodes.values(), key=gi.node_id), sorted(graph.edges.values(), key=gi.edge_key)
    try:
        gi.validate_all(node_list, edge_list)
    except gi.Refused:
        raise SourceError("SOURCE_SHAPE") from None
    return node_list, edge_list
