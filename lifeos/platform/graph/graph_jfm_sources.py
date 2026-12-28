"""JFM goals and tasks as one additive source of the personal graph.

Each JFM Epic becomes a Goal node (readable name, status word, quarter label) and each child issue of those epics a Task node (name, status word, due date) with a
PART_OF edge to its epic. An epic whose quarter has a Notion quarter page under Vision Master gets that page as a Page node with an ABOUT edge. Keys are 16-character
hashes of the Jira key or Notion id, like every personal-graph key; the readable text lives in Aura only. JFM is read-only and is one source among several: nothing
here replaces the Job Ledger, outreach or calendar records, and the same loader can take other sources beside it without a reload. A read of the wrong shape, or one past
its bound, is SOURCE_INCOMPLETE, so nothing partial is loaded. Counts leave here, never a name."""

import re

from lifeos.platform.graph import graph_index as gi, graph_workspace_exclude as workspace_exclude
from lifeos.platform.graph.graph_life_key import id_key
from lifeos.platform.graph.graph_sources import SourceError, search

PROJECT = "JFM"
REF = "jira:jfm"
QUARTER_REF = "notion:vision-master"
EPIC_FIELDS = "summary,status,labels"
TASK_FIELDS = "summary,status,duedate,parent"
CHUNK = 40  # epics per child query
_KEY = re.compile(r"^JFM-[0-9]{1,6}$")
_QUARTER = re.compile(r"^goals-(20[0-9]{2})-q([1-4])$")
_TITLE_QN = re.compile(r"\bq([1-4])\b", re.I)
_TITLE_YEAR = re.compile(r"\b(20[0-9]{2})\b")


def _text(value, limit):
    return " ".join(str(value or "").split())[:limit].strip()


def _status(fields):
    return _text((fields.get("status") or {}).get("name"), 40) if isinstance(fields.get("status"), dict) else ""


def _quarter(fields):
    found = sorted(x for x in (fields.get("labels") or []) if isinstance(x, str) and _QUARTER.match(x))
    return found[-1] if found else None


def _evidence(day):
    return {"ws": "Personal", "evidence_at": day, "basis": "confirmed", "ref": REF}


def _node(kind, field, ident, name, status, **more):
    node = {"kind": kind, field: id_key(kind.lower(), ident)}
    for prop, value in (("name", name), ("status", status), *more.items()):
        if value:
            node[prop] = value
    return node


def jfm_records(jira, today, excluded, quarter_pages=None, workspace_g2=False):
    """-> (nodes, edges). `jira.get(path, params)` is the read-only Jira client; `quarter_pages` is a list of (page id, title) under Vision Master, or None when that
    page is not configured. `excluded` receives counts only."""
    epic_fields = EPIC_FIELDS + (",description" if workspace_g2 else "")
    task_fields = TASK_FIELDS + (",description" if workspace_g2 else "")
    epics = search(jira, f"project = {PROJECT} AND issuetype = Epic ORDER BY key ASC", epic_fields)
    nodes, edges, by_key, quarters = {}, {}, {}, {}
    for issue in epics:
        key, fields = issue.get("key"), issue.get("fields")
        if not (isinstance(key, str) and _KEY.match(key) and isinstance(fields, dict)):
            raise SourceError("SOURCE_SHAPE")
        reason = (
            ("WORKSPACE_UNCLEAR" if workspace_exclude.names_bytalos(issue) else workspace_exclude.left_out(issue))
            if workspace_g2
            else None
        )
        if reason:
            excluded["jfm_g2_" + reason.lower()] = excluded.get("jfm_g2_" + reason.lower(), 0) + 1
            continue
        quarter = _quarter(fields)
        node = _node("Goal", "goal", key, _text(fields.get("summary"), gi.TEXT_LIMIT), _status(fields), quarter=quarter)
        by_key[key] = gi.node_id(node)
        nodes[by_key[key]] = node
        quarters[by_key[key]] = quarter
    tasks = 0
    keys = sorted(by_key)
    for start in range(0, len(keys), CHUNK):
        chunk = ", ".join(keys[start : start + CHUNK])
        for issue in search(jira, f"parent in ({chunk}) ORDER BY key ASC", task_fields):
            key, fields = issue.get("key"), issue.get("fields")
            parent = ((fields or {}).get("parent") or {}).get("key") if isinstance(fields, dict) else None
            if not (isinstance(key, str) and _KEY.match(key) and parent in by_key):
                raise SourceError("SOURCE_SHAPE")
            reason = (
                ("WORKSPACE_UNCLEAR" if workspace_exclude.names_bytalos(issue) else workspace_exclude.left_out(issue))
                if workspace_g2
                else None
            )
            if reason:
                excluded["jfm_g2_" + reason.lower()] = excluded.get("jfm_g2_" + reason.lower(), 0) + 1
                continue
            due = fields.get("duedate")
            node = _node(
                "Task",
                "task",
                key,
                _text(fields.get("summary"), gi.TEXT_LIMIT),
                _status(fields),
                due=due if isinstance(due, str) and gi._PATTERN["due"].match(due) else None,
            )
            nodes[gi.node_id(node)] = node
            edges[("PART_OF", gi.node_id(node), by_key[parent])] = {
                "type": "PART_OF",
                "src": gi.node_id(node),
                "dst": by_key[parent],
                **_evidence(today),
            }
            tasks += 1
    if nodes:
        nodes["SourceRef:" + REF] = {"kind": "SourceRef", "src": REF}
    for goal in by_key.values():
        edges[("DOCUMENTED_IN", goal, "SourceRef:" + REF)] = {
            "type": "DOCUMENTED_IN",
            "src": goal,
            "dst": "SourceRef:" + REF,
            **_evidence(today),
        }
    linked = _link_quarter_pages(nodes, edges, quarters, quarter_pages, today, excluded)
    excluded.update(jfm_goals=len(by_key), jfm_tasks=tasks, jfm_quarter_pages_configured=int(quarter_pages is not None))
    excluded.update(jfm_goals_with_quarter_page=linked)
    return list(nodes.values()), list(edges.values())


def _link_quarter_pages(nodes, edges, quarters, pages, today, excluded):
    """A Page node and an ABOUT edge for each epic whose quarter has exactly one page titled for it (`Q1 2027`, in either order); anything else is counted, never guessed."""
    if pages is None:
        return 0
    by_quarter = {}
    for page_id, title in pages:
        n, year = _TITLE_QN.search(title or ""), _TITLE_YEAR.search(title or "")
        if n and year:
            by_quarter.setdefault(f"goals-{year.group(1)}-q{n.group(1)}", []).append((page_id, title))
    linked = 0
    for goal, quarter in quarters.items():
        found = by_quarter.get(quarter or "", [])
        if len(found) != 1:
            excluded["jfm_quarter_page_" + ("ambiguous" if found else "missing")] = excluded.get(
                "jfm_quarter_page_" + ("ambiguous" if found else "missing"), 0
            ) + int(bool(quarter))
            continue
        page_id, title = found[0]
        page = {"kind": "Page", "page": id_key("page", page_id), "name": _text(title, gi.TEXT_LIMIT)}
        nodes[gi.node_id(page)] = page
        edges[("ABOUT", gi.node_id(page), goal)] = {
            "type": "ABOUT",
            "src": gi.node_id(page),
            "dst": goal,
            "ws": "Personal",
            "evidence_at": today,
            "basis": "confirmed",
            "ref": QUARTER_REF,
        }
        linked += 1
    return linked
