"""Project the already approved JFM Epic and child-task Jira reads into workspace rows."""

import re

from lifeos.platform.graph import graph_index as gi, graph_workspace as gw, graph_workspace_exclude as exclude
from lifeos.platform.graph.graph_life_key import id_key
from lifeos.platform.graph.graph_sources import SourceError, search

SOURCE = "jira:jfm"
PROJECT = "JFM"
EPIC_FIELDS = "summary,status,duedate,issuelinks,description,labels"
TASK_FIELDS = "summary,status,duedate,parent,description,labels"
_KEY = re.compile(r"^JFM-[0-9]{1,6}$")


def _link(kind, src, dst, today, basis="confirmed"):
    return {
        "type": kind,
        "src": src,
        "dst": dst,
        "ws": "Personal",
        "true_from": gw.UNKNOWN,
        "true_until": gw.UNKNOWN,
        "seen_on": today,
        "source": SOURCE,
        "source_version": today,
        "basis": basis,
        "confidence": "high" if basis == "confirmed" else "medium",
        "suppressed": False,
    }


def _issue_id(kind, key):
    return id_key(kind.lower(), key)


def _reason(issue):
    checked = exclude.jira_without_link_addresses(issue)
    return "WORKSPACE_UNCLEAR" if exclude.names_bytalos(checked) else exclude.ticket_left_out(checked)


def records(jira, today):
    """Read all approved JFM epics and their child tasks; return the same epic as Goal for existing readers to merge."""
    epics = search(jira, f"project = {PROJECT} AND issuetype = Epic ORDER BY key ASC", EPIC_FIELDS)
    kept, rejected, goals, projects, links, pending = {}, [], {}, {}, {}, []
    for issue in epics:
        fields = issue.get("fields") if isinstance(issue, dict) else None
        key = issue.get("key") if isinstance(issue, dict) else None
        if not isinstance(key, str) or not _KEY.fullmatch(key) or not isinstance(fields, dict):
            raise ValueError("SOURCE_SHAPE")
        reason = _reason(issue)
        if reason:
            rejected.append({"source": SOURCE, "kind": "Project", "reason": reason})
            continue
        raw_status = fields.get("status")
        status = ((raw_status or {}).get("name") or "").strip()[:40] if isinstance(raw_status, dict) else ""
        if not status:
            raise SourceError("SOURCE_INCOMPLETE")
        category = ((fields.get("status") or {}).get("statusCategory") or {}).get("key")
        if category not in ("new", "indeterminate", "done") or not status:
            continue
        title = " ".join(str(fields.get("summary") or "").split())[: gi.TEXT_LIMIT]
        if not title:
            rejected.append({"source": SOURCE, "kind": "Project", "reason": "SOURCE_SHAPE"})
            continue
        project = {
            "kind": "Project",
            "ws": "Personal",
            "key": _issue_id("project", key),
            "source": SOURCE,
            "source_version": today,
            "name": title,
            "status": status,
        }
        due = fields.get("duedate")
        if isinstance(due, str) and gi._PATTERN["due"].fullmatch(due):
            project["due"] = due
        goal = {
            "kind": "Goal",
            "ws": "Personal",
            "key": _issue_id("goal", key),
            "source": SOURCE,
            "source_version": today,
            "name": title,
            "status": status,
        }
        projects[key], goals[key] = project, goal
        kept[gw.record_id(project)] = project
        kept[gw.record_id(goal)] = goal
        for relation in fields.get("issuelinks") or []:
            other = (relation.get("outwardIssue") or relation.get("inwardIssue") or {}).get("key")
            if not isinstance(other, str):
                continue
            # A Project-to-Goal link exists only when Jira explicitly links the two epics.
            if other in goals:
                edge = _link("MAY_RELATE_TO", gw.record_id(project), gw.record_id(goals[other]), today, "inferred")
                links[gw.link_id(edge)] = edge
            else:
                # The other epic may appear later; resolve after all epics have been read.
                pending.append((key, other, relation))

    for key, other, relation in pending:
        if other not in goals:
            continue
        issue = {"key": key, "fields": {"issuelinks": [relation]}}
        reason = _reason(issue)
        if reason:
            rejected.append({"source": SOURCE, "kind": "MAY_RELATE_TO", "reason": reason})
            continue
        edge = _link("MAY_RELATE_TO", gw.record_id(projects[key]), gw.record_id(goals[other]), today, "inferred")
        links[gw.link_id(edge)] = edge

    epic_keys = sorted(projects)
    tasks = []
    for start in range(0, len(epic_keys), 40):
        chunk = ", ".join(epic_keys[start : start + 40])
        tasks.extend(search(jira, f"parent in ({chunk}) ORDER BY key ASC", TASK_FIELDS))
    task_projects = {}
    for issue in tasks:
        fields = issue.get("fields") if isinstance(issue, dict) else None
        key = issue.get("key") if isinstance(issue, dict) else None
        parent = (fields.get("parent") or {}).get("key") if isinstance(fields, dict) else None
        if (
            not isinstance(key, str)
            or not _KEY.fullmatch(key)
            or not isinstance(fields, dict)
            or parent not in projects
        ):
            raise ValueError("SOURCE_SHAPE")
        reason = _reason(issue)
        if reason:
            rejected.append({"source": SOURCE, "kind": "Task", "reason": reason})
            continue
        title = " ".join(str(fields.get("summary") or "").split())[: gi.TEXT_LIMIT]
        status = ((fields.get("status") or {}).get("name") or "").strip()[:40]
        if not title or not status:
            rejected.append({"source": SOURCE, "kind": "Task", "reason": "SOURCE_SHAPE"})
            continue
        node = {
            "kind": "Task",
            "ws": "Personal",
            "key": _issue_id("task", key),
            "source": SOURCE,
            "source_version": today,
            "name": title,
            "status": status,
        }
        due = fields.get("duedate")
        if isinstance(due, str) and gi._PATTERN["due"].fullmatch(due):
            node["due"] = due
        kept[gw.record_id(node)] = node
        task_projects[key] = parent
        edge = _link("PART_OF", gw.record_id(node), gw.record_id(projects[parent]), today)
        links[gw.link_id(edge)] = edge

    task_keys = sorted(task_projects)
    subtasks = []
    for start in range(0, len(task_keys), 40):
        chunk = ", ".join(task_keys[start : start + 40])
        subtasks.extend(search(jira, f"parent in ({chunk}) ORDER BY key ASC", TASK_FIELDS))
    by_parent = {}
    for issue in subtasks:
        fields = issue.get("fields") if isinstance(issue, dict) else None
        key = issue.get("key") if isinstance(issue, dict) else None
        parent = (fields.get("parent") or {}).get("key") if isinstance(fields, dict) else None
        if (
            not isinstance(key, str)
            or not _KEY.fullmatch(key)
            or not isinstance(fields, dict)
            or parent not in task_projects
        ):
            raise ValueError("SOURCE_SHAPE")
        reason = _reason(issue)
        if reason:
            rejected.append({"source": SOURCE, "kind": "Task", "reason": reason})
            continue
        title = " ".join(str(fields.get("summary") or "").split())[: gi.TEXT_LIMIT]
        status = ((fields.get("status") or {}).get("name") or "").strip()[:40]
        if not title or not status:
            rejected.append({"source": SOURCE, "kind": "Task", "reason": "SOURCE_SHAPE"})
            continue
        node = {
            "kind": "Task",
            "ws": "Personal",
            "key": _issue_id("task", key),
            "source": SOURCE,
            "source_version": today,
            "name": title,
            "status": status,
        }
        due = fields.get("duedate")
        if isinstance(due, str) and gi._PATTERN["due"].fullmatch(due):
            node["due"] = due
        kept[gw.record_id(node)] = node
        parent_id = _issue_id("task", parent)
        edge = _link(
            "PART_OF", gw.record_id(node), gw.record_id({"kind": "Task", "ws": "Personal", "key": parent_id}), today
        )
        links[gw.link_id(edge)] = edge
        if "due" in node:
            by_parent.setdefault(parent, []).append(node)
    for edge in due_order(by_parent, today):
        links[gw.link_id(edge)] = edge
    return list(kept.values()), list(links.values()), rejected


def due_order(by_parent, today):
    """DUE_BEFORE links between the dated sub-tasks of one ticket: each sub-task to every one of the next later date.
    Two with the same date have no order. Both dates are the ticket's own, so the link is confirmed."""
    out = []
    for nodes in by_parent.values():
        days = {}
        for node in nodes:
            days.setdefault(node["due"], []).append(node)
        ordered = [days[day] for day in sorted(days)]
        for earlier, later in zip(ordered, ordered[1:], strict=False):
            out += [
                _link("DUE_BEFORE", gw.record_id(a), gw.record_id(b), today)
                for a in sorted(earlier, key=gw.record_id)
                for b in sorted(later, key=gw.record_id)
            ]
    return out
