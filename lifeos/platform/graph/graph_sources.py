"""The real sources of the graph index, reduced to ids: Jira tickets and their links, GitHub pull requests, requirement numbers.

Only identifiers, a status word and the typed links leave this module. Every Jira summary and description is read once to
find `REQ-n` numbers and is then dropped, never kept, printed or sent anywhere. A record that is outside the two LIFE OS Jira projects,
has an id that does not fit its pattern, or has an unusable shape stops the whole read with a fixed code, so nothing is
loaded from incomplete or cross-workspace input; a link that points outside the project is left out and only counted."""

import json
import os
import re

from lifeos.platform import clock
from lifeos.platform.graph import graph_index as gi

PROJECTS, REPO = "project in (LIFE, LOS8)", "jimmarkunas/life-os-v7"
REPOS = (REPO, "jimmarkunas/life-os-v8")
FIELDS = "summary,status,issuelinks,parent,description"
_KEY = re.compile(r"^(?:LIFE|LOS8)-[0-9]{1,6}$")
_REQ = re.compile(r"\bREQ-[0-9]{1,6}\b")
_PR_TITLE = re.compile(r"^\[?((?:LIFE|LOS8)-[0-9]{1,6})[\]:]")  # the key in brackets, or the key and a colon
_KEY_IN_TEXT = re.compile(r"\b(?:LIFE|LOS8)-[0-9]{1,6}\b")
GITHUB_PAGE, GITHUB_PAGES = 100, 40
NOTION_PAGES = 40
REQ_STATUS = {
    "Draft": "draft",
    "Researching": "draft",
    "Proposed": "draft",
    "Approved": "approved",
    "Superseded": "retired",
}
JIRA_PAGE, JIRA_PAGES = 100, 30


class SourceError(Exception):
    """Fixed codes: SOURCE_WORKSPACE, SOURCE_SHAPE, SOURCE_INCOMPLETE."""


GATEWAY_RETRY_WAITS = (5, 30, 60)  # seconds; a gateway restart or one Google fault must not refuse a whole load


def retry_read(read, operation, arguments, waits=GATEWAY_RETRY_WAITS):
    """-> the gateway reply. A failed call (SourceError: the gateway restarting, a dropped connection) or a `google_unavailable` reply is tried
    again after each wait in `waits`; after the last wait the final SourceError or reply stands, so a source that stays down still stops the load.
    """
    import time

    for wait in (*waits, None):
        try:
            reply = read(operation, arguments)
        except SourceError:
            if wait is None:
                raise
            time.sleep(wait)
            continue
        if wait is None or not (
            isinstance(reply, dict) and reply.get("ok") is False and reply.get("error") == "google_unavailable"
        ):
            return reply
        time.sleep(wait)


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


def _evidence(basis, ref):
    """The evidence an IMPLEMENTS edge carries: read from the requirement database is `confirmed`, a ticket that only names the number is `inferred`."""
    return {"ws": "Personal", "evidence_at": clock.today_ct().isoformat(), "basis": basis, "ref": ref}


def jira_records(jira, excluded=None):
    """-> (nodes, edges) for every ticket of the project; `excluded` (a dict) receives counts only."""
    excluded = {} if excluded is None else excluded
    excluded.update(links_outside_project=0, status_other=0)
    issues = search(jira, f"{PROJECTS} ORDER BY key ASC", FIELDS)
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
            edges[("IMPLEMENTS", f"Ticket:{key}", f"Requirement:{number}")] = _evidence("inferred", f"jira:{key}")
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
    return nodes, [{"type": t, "src": s, "dst": d, **(edges[(t, s, d)] or {})} for (t, s, d) in sorted(edges)]


def github_records(pages, ticket_keys, excluded=None, repo=REPO):
    """-> (nodes, edges) for pull requests whose title starts with a ticket key of the projects. `pages(n)` returns the nth page
    of the repository's pull requests (a list of dicts) or [] after the last."""
    excluded = {} if excluded is None else excluded
    excluded.setdefault("pull_requests_without_ticket", 0)
    nodes, edges, proofs = {}, {}, {}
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
            node = {"kind": "PullRequest", "repo": repo, "number": number, "state": state}
            nodes[number] = node
            edges[(found.group(1), number)] = {
                "type": "DELIVERED_BY",
                "src": f"Ticket:{found.group(1)}",
                "dst": gi.node_id(node),
            }
            if (
                state == "merged"
            ):  # a merged pull request is the proof that the code for its ticket landed; the link is read from the title, so `inferred`
                proof = {"kind": "Proof", "proof": f"{repo}#{number}"}
                proofs[number] = (
                    proof,
                    {
                        "type": "VERIFIES",
                        "src": gi.node_id(proof),
                        "dst": f"Ticket:{found.group(1)}",
                        "ws": "Personal",
                        "evidence_at": str(pr["merged_at"])[:10],
                        "basis": "inferred",
                        "ref": f"jira:{found.group(1)}",
                    },
                )
    else:
        raise SourceError("SOURCE_INCOMPLETE")  # the last page was still full: more pages than the bound allows
    return (
        list(nodes.values()) + [p for p, _ in proofs.values()],
        [edges[k] for k in sorted(edges)] + [e for _, e in sorted(proofs.values(), key=lambda pair: pair[0]["proof"])],
    )


PR_FIELDS = ("number", "title", "state", "merged_at", "updated_at")


def _before(stamp, floor):
    """True when the ISO stamp is more than one hour older than `floor` (both `YYYY-MM-DDTHH:MM:SSZ`, so they compare as text after the shift)."""
    if not (isinstance(stamp, str) and isinstance(floor, str) and len(stamp) == len(floor) == 20):
        return False
    from datetime import datetime, timedelta

    try:
        return datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ") < datetime.strptime(
            floor, "%Y-%m-%dT%H:%M:%SZ"
        ) - timedelta(hours=1)
    except ValueError:
        return False


def github_pages(fetch, cache_path=None, repo=REPO, cache=None):
    """-> `pages(n)` for `github_records`. GitHub's unauthenticated limit is 60 calls an hour and the repository has about twenty pages of pull requests,
    so a full read each time cannot fit twice in an hour (a 304 answer is still counted without a token). The pull requests are therefore read newest
    update first and only until a page is older than the last sync (with one hour of margin); the rest come from a private cache file of the four
    fields a record needs plus the update time (the first run, or an unreadable cache, reads everything). A caller that stays running passes `cache`
    (a dict of `synced` and `prs`) instead of a file; a whole read updates it. `fetch(url, headers)` -> (status, etag, rows)."""
    held, cache = cache, dict(cache) if cache is not None else {"synced": None, "prs": {}}
    if cache_path:
        try:
            with open(cache_path, encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict) and isinstance(loaded.get("prs"), dict):
                cache = {"synced": loaded.get("synced"), "prs": loaded["prs"]}
        except (OSError, ValueError):
            pass
    floor, newest = cache["synced"], None
    prs = dict(cache["prs"])
    for n in range(1, GITHUB_PAGES + 1):
        url = f"https://api.github.com/repos/{repo}/pulls?state=all&sort=updated&direction=desc&per_page={GITHUB_PAGE}&page={n}"
        _status, _etag, rows = fetch(
            url, {"Accept": "application/vnd.github+json", "User-Agent": "life-os-graph-index"}
        )
        if not isinstance(rows, list):
            raise SourceError("SOURCE_INCOMPLETE")
        if not rows:
            break
        for pr in rows:
            if isinstance(pr, dict) and isinstance(pr.get("number"), int):
                prs[str(pr["number"])] = {k: pr.get(k) for k in PR_FIELDS}
                if newest is None or str(pr.get("updated_at") or "") > newest:
                    newest = str(pr.get("updated_at") or "")
            else:
                raise SourceError("SOURCE_SHAPE")
        if floor and _before(rows[-1].get("updated_at"), floor):
            break
        if len(rows) < GITHUB_PAGE:
            break
    else:
        raise SourceError("SOURCE_INCOMPLETE")  # the last page was still full: more pages than the bound allows
    if cache_path and newest:
        tmp = cache_path + ".tmp"
        try:
            with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
                json.dump({"synced": max(newest, floor or ""), "prs": prs}, f)
            os.replace(tmp, cache_path)
        except OSError:
            pass  # a cache that cannot be written only costs quota next time
    if held is not None:
        held.update(synced=max(newest or "", floor or "") or None, prs=prs)
    ordered = [prs[k] for k in sorted(prs, key=int)]

    def pages(n):
        return ordered[(n - 1) * GITHUB_PAGE : n * GITHUB_PAGE]

    return pages


def requirement_rows(query, source_id):
    """Every page of the requirements database (token paging, bounded). `query(source_id, body)` is the Notion client's
    data-source query. A page of the wrong shape, or more pages than the bound, is SOURCE_INCOMPLETE."""
    out, cursor = [], None
    for _ in range(NOTION_PAGES):
        reply = query(source_id, {"page_size": 100, **({"start_cursor": cursor} if cursor else {})})
        results = reply.get("results") if isinstance(reply, dict) else None
        if not isinstance(results, list):
            raise SourceError("SOURCE_INCOMPLETE")
        out.extend(results)
        cursor = reply.get("next_cursor")
        if not (reply.get("has_more") and cursor):
            return out
    raise SourceError("SOURCE_INCOMPLETE")


def _plain(prop):
    return "".join(
        part.get("plain_text") or "" for part in (prop or {}).get("rich_text") or [] if isinstance(part, dict)
    )


def requirement_records(rows, ticket_keys, excluded=None):
    """-> (nodes, edges) for the requirement pages: the number, the status word, and the tickets named in `LIFE keys`.
    Names, bodies and every other property are never read into the result."""
    excluded = {} if excluded is None else excluded
    excluded.update(requirement_pages_skipped=0, requirement_keys_unknown=0)
    nodes, edges = {}, {}
    for page in rows:
        props = page.get("properties") if isinstance(page, dict) else None
        if not isinstance(props, dict):
            raise SourceError("SOURCE_SHAPE")
        if page.get("archived") or page.get("in_trash"):
            continue
        uid = (props.get("Requirement ID") or {}).get("unique_id") or {}
        number, prefix = uid.get("number"), uid.get("prefix")
        if not isinstance(number, int) or prefix != "REQ":
            excluded["requirement_pages_skipped"] += 1
            continue
        status = ((props.get("Status") or {}).get("status") or {}).get("name")
        if status not in REQ_STATUS:
            raise SourceError("SOURCE_SHAPE")
        number_id = f"REQ-{number}"
        nodes[number_id] = {"kind": "Requirement", "id": number_id, "status": REQ_STATUS[status]}
        for key in sorted(set(_KEY_IN_TEXT.findall(_plain(props.get("LIFE keys"))))):
            if key in ticket_keys:
                edges[("IMPLEMENTS", f"Ticket:{key}", f"Requirement:{number_id}")] = _evidence(
                    "confirmed", f"notion:{number_id}"
                )
            else:
                excluded["requirement_keys_unknown"] += 1
    return list(nodes.values()), [
        {"type": t, "src": s, "dst": d, **(edges[(t, s, d)] or {})} for (t, s, d) in sorted(edges)
    ]


def _plain_text(node):
    """The text of a Jira document body (ADF) or string, only to test how a comment begins; never kept."""
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return "".join(_plain_text(n) for n in node)
    if isinstance(node, dict):
        return node.get("text", "") + _plain_text(node.get("content") or [])
    return ""


_RECEIPT = re.compile(r"^\W*receipt\b", re.I)
_DAY = re.compile(r"^20[0-9]{2}-[01][0-9]-[0-3][0-9]$")
RECEIPT_MAX = 5000


def receipt_records(jira, ticket_keys, excluded=None):
    """-> (nodes, edges): every Jira comment whose first word is `receipt` (`[receipt]`, `Receipt,` or `Receipt:`) is a `Proof` (`LIFE-n#comment id`) that `VERIFIES` the ticket it is on.
    The link is exact (the comment is on that ticket), so it is `confirmed`, dated by the comment's day; only the id and the day are kept, never the text."""
    excluded = {} if excluded is None else excluded
    excluded.update(receipts_skipped=0)
    nodes, edges = {}, []
    for found in search(jira, f'{PROJECTS} AND comment ~ "receipt" ORDER BY key ASC', "comment"):
        key = found.get("key")
        comments = ((found.get("fields") or {}).get("comment") or {}).get("comments") or []
        if key not in ticket_keys or not isinstance(comments, list):
            excluded["receipts_skipped"] += 1
            continue
        for comment in comments:
            cid, day = str((comment or {}).get("id")), str((comment or {}).get("created") or "")[:10]
            if not _RECEIPT.match(_plain_text((comment or {}).get("body"))):
                continue
            if not (cid.isdigit() and len(cid) <= 8 and _DAY.match(day)):
                excluded["receipts_skipped"] += 1
                continue
            proof = {"kind": "Proof", "proof": f"{key}#{cid}"}
            nodes[proof["proof"]] = proof
            edges.append(
                {
                    "type": "VERIFIES",
                    "src": gi.node_id(proof),
                    "dst": f"Ticket:{key}",
                    "ws": "Personal",
                    "evidence_at": day,
                    "basis": "confirmed",
                    "ref": f"jira:{key}",
                }
            )
    if len(nodes) > RECEIPT_MAX:
        raise SourceError("SOURCE_INCOMPLETE")
    return list(nodes.values()), edges


def real_records(jira, pages, requirement_pages=None, receipts=True):
    """-> (nodes, edges, excluded counts) from Jira, GitHub and (when given) the requirements database together. `pages` reads one
    repository, or is a dict of one reader per repository. A requirement
    number that only a ticket mentions keeps status `unknown`; one the database lists takes the database's status."""
    excluded = {}
    jira_nodes, jira_edges = jira_records(jira, excluded)
    keys = {n["key"] for n in jira_nodes if n["kind"] == "Ticket"}
    pr_nodes, pr_edges = [], []
    for repo, read in (pages if isinstance(pages, dict) else {REPO: pages}).items():
        found_nodes, found_edges = github_records(read, keys, excluded, repo)
        pr_nodes, pr_edges = pr_nodes + found_nodes, pr_edges + found_edges
    receipt_nodes, receipt_edges = receipt_records(jira, keys, excluded) if receipts else ([], [])
    nodes = jira_nodes + pr_nodes + receipt_nodes
    edges = {(e["type"], e["src"], e["dst"]): e for e in jira_edges + pr_edges + receipt_edges}
    if requirement_pages is not None:
        req_nodes, req_edges = requirement_records(requirement_pages, keys, excluded)
        known = {n["id"] for n in req_nodes}
        mentioned = {n["id"] for n in nodes if n["kind"] == "Requirement"}
        excluded["requirements_only_mentioned"] = len(mentioned - known)
        nodes = [n for n in nodes if not (n["kind"] == "Requirement" and n["id"] in known)] + req_nodes
        edges.update({(e["type"], e["src"], e["dst"]): e for e in req_edges})
    return nodes, [edges[k] for k in sorted(edges)], excluded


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
