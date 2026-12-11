"""Jim's Career Evidence: the reviewed rows of a private Notion data source in, personal-graph nodes and edges out.

Each loaded row is one past job: a Company and a Role joined by AT, the Role SUPPORTS the job-search Goal, and the row's systems and tools (Skill) and industry
(Industry) hang off the Role (USES, IN_INDUSTRY), so a job post can be matched to the work behind it. Only rows whose Status is Reviewed load; a Draft row and a
row marked On resume = No are left out and counted. Keys are the personal graph's hashed keys; the readable name kept on a node is only the employer, the
role title, a system or an industry, and a Role also keeps its first and last day. Outcomes, programs, scale, source links and Jim's review are never read
into a node. Every edge is dated by the row's end day (else its start) and names the constant `notion:career-evidence`, never a Notion id. Only the Personal
workspace is written; nothing goes to memory. A row of the wrong shape stops the read with a fixed code, so nothing partial is loaded."""

import re

from lifeos.platform.graph import graph_index as gi
from lifeos.platform.graph.graph_life_key import id_key, key, norm, term
from lifeos.platform.graph.graph_life_live import query_all
from lifeos.platform.graph.graph_life_sources import GOAL, _Graph
from lifeos.platform.graph.graph_notion_sources import _props, _text
from lifeos.platform.graph.graph_sources import SourceError

CAREER_REF = "notion:career-evidence"
REVIEWED = "reviewed"
_DAY = re.compile(r"^20[0-9]{2}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$")
_SPLIT = re.compile(r"[,;\n]+")
COUNTS = (
    "career_rows_read",
    "career_rows_loaded",
    "career_draft",
    "career_not_on_resume",
    "career_no_name",
)


def _choice(prop):
    """The name of a select or status property, else ''."""
    prop = prop or {}
    return str(((prop.get("select") or prop.get("status")) or {}).get("name") or "").strip()


def _values(prop):
    """The values of a multi-select, select or text property; text is split on commas, semicolons and new lines."""
    prop = prop or {}
    if isinstance(prop.get("multi_select"), list):
        found = [o.get("name") or "" for o in prop["multi_select"] if isinstance(o, dict)]
    elif _choice(prop):
        found = [_choice(prop)]
    else:
        found = _SPLIT.split(_text(prop))
    return [" ".join(str(v).split()) for v in found if norm(term(v))]


def _day(value):
    value = str(value or "")[:10]
    return value if _DAY.match(value) else ""


def career_rows(rows, today, graph, excluded):
    """Every reviewed row that may go on a resume becomes a Company, a Role and the Role's Skill and Industry nodes."""
    goal = graph.node("Goal", "goal", key("goal", GOAL), "Job search")
    for page in rows:
        props = _props(page)
        if props is None:
            continue
        excluded["career_rows_read"] += 1
        if _choice(props.get("Status")).lower() != REVIEWED:
            excluded["career_draft"] += 1
            continue
        if _choice(props.get("On resume")).lower() == "no":
            excluded["career_not_on_resume"] += 1
            continue
        employer, title = " ".join(_text(props.get("Employer or client")).split()), _text(props.get("Role and level"))
        if not (norm(employer) and isinstance(page.get("id"), str) and page["id"]):
            excluded["career_no_name"] += 1
            continue
        dates = (props.get("Dates") or {}).get("date") or {}
        start, end = _day(dates.get("start")), _day(dates.get("end"))
        day = end or start or today
        co = graph.node("Company", "co", key("co", employer), employer)
        role = graph.node("Role", "role", id_key("role", page["id"]), title)
        for name, value in (("start", start), ("end", end)):
            if value:
                graph.nodes[role][name] = value
        graph.edge("AT", role, co, CAREER_REF, day, "confirmed")
        graph.edge("SUPPORTS", role, goal, CAREER_REF, day, "confirmed")
        linked = [co, role, goal]
        for kind, field, etype, prop in (
            ("Skill", "skill", "USES", "Systems and tools"),
            ("Industry", "industry", "IN_INDUSTRY", "Industry"),
        ):
            for value in _values(props.get(prop)):
                who = graph.node(kind, field, key(field, term(value)), value)
                graph.edge(etype, role, who, CAREER_REF, day, "confirmed")
                linked.append(who)
        for who in dict.fromkeys(linked):
            graph.documented(who, CAREER_REF, day, "confirmed")
        excluded["career_rows_loaded"] += 1


def career_records(rows, today, excluded=None):
    """-> (nodes, edges) from the Career Evidence rows. `excluded` receives counts only. Validated by the graph's own rules before anything leaves."""
    excluded = {} if excluded is None else excluded
    for name in COUNTS:
        excluded[name] = 0
    graph = _Graph()
    career_rows(rows, today, graph, excluded)
    node_list, edge_list = sorted(graph.nodes.values(), key=gi.node_id), sorted(graph.edges.values(), key=gi.edge_key)
    try:
        gi.validate_all(node_list, edge_list)
    except gi.Refused:
        raise SourceError("SOURCE_SHAPE") from None
    return node_list, edge_list


def live_career_records(query, source, today, excluded):
    """-> (nodes, edges) read through `query` (the read-only Notion token's data-source query). The source is optional: with no id it is left out and
    counted (`life_career_configured` 0) and nothing is read."""
    excluded["life_career_configured"] = int(bool(source))
    if not source:
        for name in COUNTS:
            excluded[name] = 0
        return [], []
    return career_records(query_all(query, source), today, excluded)
