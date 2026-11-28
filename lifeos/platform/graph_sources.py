"""The real sources of the graph index, reduced to ids: Jira tickets and their links, GitHub pull requests, requirement numbers.

Only identifiers, a status word and the typed links leave this module. Every Jira summary and description is read once to
find `REQ-n` numbers and is then dropped, never kept, printed or sent anywhere. A record that is outside the one Jira project,
has an id that does not fit its pattern, or has an unusable shape stops the whole read with a fixed code, so nothing is
loaded from incomplete or cross-workspace input; a link that points outside the project is left out and only counted."""

import json
import re

from lifeos.platform import graph_index as gi

PROJECT, REPO = "LIFE", "jimmarkunas/life-os-v7"
FIELDS = "summary,status,issuelinks,parent,description"
_KEY = re.compile(r"^LIFE-[0-9]{1,6}$")
_REQ = re.compile(r"\bREQ-[0-9]{1,6}\b")
_PR_TITLE = re.compile(r"^\[(LIFE-[0-9]{1,6})\]")
GITHUB_PAGE, GITHUB_PAGES = 100, 40
JIRA_PAGE, JIRA_PAGES = 100, 30


class SourceError(Exception):
    """Fixed codes: SOURCE_WORKSPACE, SOURCE_SHAPE, SOURCE_INCOMPLETE."""


def _status(name):
    return name if name in gi.STATUS["Ticket"] else "Other"


def search(jira, jql, fields):
    """Every issue a JQL matches (token paging, bounded); a page of the wrong shape or one past the bound is SOURCE_INCOMPLETE."""
    out, token = [], None
    for _ in range(JIRA_PAGES):
        params = {"jql": jql, "fields": fields, "maxResults": JIRA_PAGE, **({"nextPageToken": token} if token else {})}
        data = jira.get("/rest/api/3/search/jql", params)
        issues = data.get("issues") if isinstance(data, dict) else None
        if not isinstance(issues, list):
            raise SourceError("SOURCE_INCOMPLETE")
        out.extend(issues)
        token = data.get("nextPageToken")
        if data.get("isLast", not token) or not token:
            return out
    raise SourceError("SOURCE_INCOMPLETE")


def jira_records(jira, excluded=None):
    """-> (nodes, edges) for every ticket of the project; `excluded` (a dict) receives counts only."""
    excluded = {} if excluded is None else excluded
    excluded.update(links_outside_project=0, status_other=0)
    issues = search(jira, f"project = {PROJECT} ORDER BY key ASC", FIELDS)
    if not issues:
        raise SourceError("SOURCE_INCOMPLETE")
    nodes, edges, keys = [], {}, set()
    for issue in issues:
        key, fields = issue.get("key"), issue.get("fields")
        if not isinstance(key, str) or not isinstance(fields, dict):
            raise SourceError("SOURCE_SHAPE")
        if not _KEY.match(key):
            raise SourceError("SOURCE_WORKSPACE")
        name = (fields.get("status") or {}).get("name")
        if not isinstance(name, str) or not name:
            raise SourceError("SOURCE_SHAPE")
        if name not in gi.STATUS["Ticket"]:
            excluded["status_other"] += 1
        keys.add(key)
        nodes.append({"kind": "Ticket", "key": key, "status": _status(name)})
        issue["_text"] = json.dumps([fields.get("summary"), fields.get("description")])
    requirements = set()
    for issue in issues:
        key, fields = issue["key"], issue["fields"]
        for number in sorted(set(_REQ.findall(issue.pop("_text")))):
            requirements.add(number)
            edges[("IMPLEMENTS", f"Ticket:{key}", f"Requirement:{number}")] = None
        parent = (fields.get("parent") or {}).get("key")
        if parent is not None:
            if parent in keys:
                edges[("CHILD_OF", f"Ticket:{key}", f"Ticket:{parent}")] = None
            else:
                excluded["links_outside_project"] += 1
        for link in fields.get("issuelinks") or []:
            if (link.get("type") or {}).get("name") != "Blocks":
                continue
            for side, here_blocks in (("outwardIssue", True), ("inwardIssue", False)):
                other = (link.get(side) or {}).get("key")
                if other is None:
                    continue
                if other not in keys:
                    excluded["links_outside_project"] += 1
                    continue
                pair = (key, other) if here_blocks else (other, key)
                edges[("BLOCKS", f"Ticket:{pair[0]}", f"Ticket:{pair[1]}")] = None
    nodes += [{"kind": "Requirement", "id": number, "status": "unknown"} for number in sorted(requirements)]
    return nodes, [{"type": t, "src": s, "dst": d} for (t, s, d) in sorted(edges)]


def github_records(pages, ticket_keys, excluded=None):
    """-> (nodes, edges) for pull requests whose title starts with a ticket key of the project. `pages(n)` returns the nth page
    of the repository's pull requests (a list of dicts) or [] after the last."""
    excluded = {} if excluded is None else excluded
    excluded.update(pull_requests_without_ticket=0)
    nodes, edges = {}, {}
    for n in range(1, GITHUB_PAGES + 1):
        page = pages(n)
        if not isinstance(page, list):
            raise SourceError("SOURCE_SHAPE")
        if not page:
            break
        for pr in page:
            number, title = pr.get("number"), pr.get("title")
            if not isinstance(number, int) or not isinstance(title, str):
                raise SourceError("SOURCE_SHAPE")
            found = _PR_TITLE.match(title)
            if not found or found.group(1) not in ticket_keys:
                excluded["pull_requests_without_ticket"] += 1
                continue
            state = "merged" if pr.get("merged_at") else ("open" if pr.get("state") == "open" else "closed")
            node = {"kind": "PullRequest", "repo": REPO, "number": number, "state": state}
            nodes[number] = node
            edges[(found.group(1), number)] = {
                "type": "DELIVERED_BY",
                "src": f"Ticket:{found.group(1)}",
                "dst": gi.node_id(node),
            }
    else:
        raise SourceError("SOURCE_INCOMPLETE")  # the last page was still full: more pages than the bound allows
    return list(nodes.values()), [edges[k] for k in sorted(edges)]


def real_records(jira, pages):
    """-> (nodes, edges, excluded counts) from Jira and GitHub together."""
    excluded = {}
    jira_nodes, jira_edges = jira_records(jira, excluded)
    keys = {n["key"] for n in jira_nodes if n["kind"] == "Ticket"}
    pr_nodes, pr_edges = github_records(pages, keys, excluded)
    return jira_nodes + pr_nodes, jira_edges + pr_edges, excluded


def preview(nodes, edges, excluded):
    """Counts only: what a load would hold, and what was left out. No id, key or text."""
    kinds = {}
    for node in nodes:
        kinds[node["kind"]] = kinds.get(node["kind"], 0) + 1
    types = {}
    for edge in edges:
        types[edge["type"]] = types.get(edge["type"], 0) + 1
    return {
        "nodes": len(nodes),
        "edges": len(edges),
        "node_kinds": kinds,
        "edge_types": types,
        "excluded": dict(excluded),
        "under_caps": len(nodes) < gi.NODE_CAP and len(edges) < gi.REL_CAP,
    }
