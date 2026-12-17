"""Turn one Jira issue (REST v3 JSON) into the record `python -m lifeos.sources.devtools.readiness issue` reads.

Pure and offline except `fetch` (one read-only GET). A field that cannot be read is left out so the validator reports
it; nothing here invents a pass.
"""

import re

from lifeos.jira.release import gate, jim_first, section_reason
from lifeos.platform.jira.jira_adapter import Jira, JiraError

FIELDS = "summary,status,labels,parent,components,issuelinks,description"
ROW = re.compile(r"^\[( |x|X)\]\s*(.+)$")
PROOF = re.compile(r"\(proof:\s*(.*?)(?:;\s*status:[^)]*)?\)\s*\.?\s*(?:Done\.?)?\s*$")
GWT = re.compile(r"(?:\*{0,2}GWT-[A-Z0-9-]+\*{0,2}\s*)?Given (.+?),\s*when (.+?),\s*then (.+)$", re.I)
DONE_WHEN = re.compile(r"^[#*\s]*done when\b[:*\s]*(.*)$", re.I)
HEADING = re.compile(
    r"^(?:#|\*{2}[A-Z][^*]*:\*{2})|^(?:Outcome|Needs|Decisions|Not in scope|Protected|Build|Never|Steps|Context)\b"
)
REQ_PAGE = re.compile(
    r"\bREQ-\d+\b.*?(https://(?:www\.)?(?:app\.)?notion\.(?:com|so)/\S+)|(https://(?:www\.)?(?:app\.)?notion\.(?:com|so)/\S+).*?\bREQ-\d+\b"
)
APPROVAL = re.compile(r"^\*{0,2}Origin\s*/\s*approval:\*{0,2}\s*(.+)$", re.I)
FIGMA_CREDENTIAL = re.compile(
    r"\bfigma\b.{0,80}\b(?:token|credential|secret)\b|\b(?:token|credential|secret)\b.{0,80}\bfigma\b", re.I
)


def lines(node, out=None):
    out = [] if out is None else out
    if isinstance(node, str):  # markdown/wiki text: drop list markers and escapes so checklists parse the same as ADF
        out.extend(re.sub(r"^\s*[*-]\s+", "", x.replace("\\", "")).strip() for x in node.splitlines())
    elif isinstance(node, dict):
        kind = node.get("type")
        if kind in ("paragraph", "heading") or (
            kind == "listItem"
            and not any(isinstance(c, dict) and c.get("type") in ("paragraph",) for c in node.get("content", []))
        ):
            out.append("".join(text(node)).strip())
        elif kind == "taskItem":
            body = "".join(text(node)).strip()
            state = (node.get("attrs") or {}).get("state")
            mark = "[x] " if state == "DONE" else "[ ] "
            if not re.match(r"^\\?\[[ xX]\\?\]", body):
                body = mark + body
            out.append(body)
        else:
            for child in node.get("content", []) or []:
                lines(child, out)
    return [x for x in out if x]


def text(node):
    if isinstance(node, dict):
        if node.get("type") == "text":
            yield node.get("text", "")
        elif node.get("type") == "hardBreak":
            yield " "
        for child in node.get("content", []) or []:
            yield from text(child)


def section(rows, start):
    for i, line in enumerate(rows):
        if line.replace("*", "").startswith(start):
            rest = []
            for nxt in rows[i + 1 :]:
                if re.match(r"^\*{2}[A-Z]", nxt) or re.match(
                    r"^(Outcome|Done when|Needs|Decisions|Not in scope|Protected|Build)\b", nxt.replace("*", "")
                ):
                    break
                rest.append(nxt)
            return rows[i : i + 1] + rest
    return []


def checklist(block):
    out = []
    for line in block:
        m = ROW.match(line.strip())
        if m:
            body = m.group(2).strip()
            p = PROOF.search(body)
            out.append(
                {
                    "what": (body[: p.start()] if p else body).strip(" .:") or body,
                    "proof": (p.group(1).strip() if p else ""),
                    "status": "done" if m.group(1).lower() == "x" and p else "open",
                }
            )
    return out


def done_when(rows):
    for i, line in enumerate(rows):
        m = DONE_WHEN.match(line.replace("\\", ""))
        if not m:
            continue
        out = [m.group(1).strip(" *")]
        for nxt in rows[i + 1 :]:
            if HEADING.match(nxt.replace("\\", "")):
                break
            out.append(re.sub(r"^\[[ xX]\]\s*", "", nxt.replace("\\", "")).strip())
        return [x for x in out if x]
    return []


def normalize(raw):
    """The validator record for one REST v3 issue; raises ValueError("INCOMPLETE:<field>") when a field is missing."""
    if not isinstance(raw, dict) or not isinstance(raw.get("fields"), dict) or not raw.get("key"):
        raise ValueError("INCOMPLETE:issue")
    f, key = raw["fields"], raw["key"]
    rows = lines(f.get("description"))
    if not rows:
        raise ValueError("INCOMPLETE:description")
    record = {"key": key, "labels": list(f.get("labels") or []), "acceptance": [], "blockers": [], "permissions": []}
    for line in rows:
        m = GWT.search(line.replace("\\", ""))
        if m:
            record["acceptance"].append({"given": m.group(1), "when": m.group(2), "then": m.group(3)})
    record["acceptance"] += [{"done_when": x} for x in done_when(rows) if not GWT.search(x)]
    record["description_chars"] = (
        len(f["description"]) if isinstance(f.get("description"), str) else len("\n".join(rows))
    )
    approval_lines = [m.group(1) for line in rows if (m := APPROVAL.match(line))]
    if len(approval_lines) == 1:
        approval = approval_lines[0]
        lead = approval.split(",", 1)[0].strip(" *")
        found = re.search(r"\b(?:owner|approved by|by|from)\s*[:=]?\s*([A-Z][\w.'-]*(?:\s+[A-Z][\w.'-]*)*)", approval)
        who = (
            found.group(1).strip()
            if found
            else (lead if re.fullmatch(r"[A-Z][\w.'-]*(?: [A-Z][\w.'-]*)*", lead) else "")
        )
        parent = (f.get("parent") or {}).get("key")
        record["origin"] = {"parent": parent, "approved": bool(who)} if parent else {"approved": False}
        record["authorization"] = {
            "approved_by": who,
            "provenance": "issue description, Origin / approval line" if who else "",
        }
    elif approval_lines:
        record["origin"] = {"parent": (f.get("parent") or {}).get("key"), "approved": False}
        record["authorization"] = {"approved_by": "", "provenance": ""}
    record.setdefault("origin", {"approved": False})
    record.setdefault("authorization", {"approved_by": "", "provenance": ""})
    # Keep the existing authorization record, while attaching the scoped access item and its
    # Jira approval references. The ticket text is source material only; this code never reads
    # credential values or acts on the prerequisite.
    from lifeos.jira import live_proof  # noqa: PLC0415

    access = live_proof.section("\n".join(rows), live_proof.ACCESS_HEAD)
    access_lines = [] if access is None else access[1:]
    if access:
        inline = live_proof.ACCESS_HEAD.sub("", access[0], count=1).strip(" :*_")
        if inline:
            access_lines.insert(0, inline)
    access_items = []
    for line in access_lines:
        item = line.strip(" *_>•-")
        if item and not live_proof.NONE_LINE.match(item):
            access_items.append(item)
    approval_refs = sorted(
        {
            match.group(1) or match.group(2)
            for match in live_proof.COMMENT_ID.finditer("\n".join(access_items))
            if match.group(1) or match.group(2)
        }
    )
    record["authorization"]["scope"] = access_items
    record["authorization"]["approval_refs"] = approval_refs
    pages = sorted(
        {
            (m.group(1) or m.group(2)).rstrip(".,;)*")
            for m in map(REQ_PAGE.search, (r.replace("\\", "") for r in rows))
            if m
        }
    )
    record["requirement"] = {"pages": pages}
    build = " ".join(section(rows, "Build"))
    for needle, perm in (("PR", "repo:write"), ("Notion", "notion:write"), ("Jira", "jira:write")):
        if needle in build:
            record["permissions"].append(perm)
    for link in f.get("issuelinks") or []:
        if (link.get("type") or {}).get("name") == "Blocks" and link.get("inwardIssue"):
            inward = link["inwardIssue"]
            record["blockers"].append(
                {"key": inward.get("key"), "status": ((inward.get("fields") or {}).get("status") or {}).get("name")}
            )
    record["needs"] = checklist(section(rows, "Needs before development"))
    record["gate"] = gate(f) or section_reason(f.get("description")) or ""
    present, open_items = jim_first(f.get("description"))
    from lifeos.jira.promote import protected_steps  # noqa: PLC0415

    from lifeos.jira.promote import scanned_lines  # noqa: PLC0415

    protected_text = "\n".join(scanned_lines(f.get("description")))
    credential_needed = "credential" in protected_steps(f.get("description")) or bool(
        FIGMA_CREDENTIAL.search(protected_text)
    )
    owner_steps = (
        [
            {
                "owner": "Jim",
                "step": "Complete the credential prerequisite before release.",
                "scope": "credential",
                "provenance": "ticket description",
                "status": "open",
            }
        ]
        if credential_needed
        else []
    )
    if (
        access_items
        and (
            not record["authorization"].get("approved_by")
            or not record["authorization"].get("provenance")
            or not approval_refs
        )
        or record["gate"].startswith("access_not_approved:")
    ) and not owner_steps:
        owner_steps.append(
            {
                "owner": "Jim",
                "step": "Resolve the missing or ambiguous approval before release.",
                "scope": access_items[0] if access_items else record["gate"].split(":", 1)[-1],
                "provenance": "ticket description",
                "status": "open",
            }
        )
    record["owner_steps"] = owner_steps
    record["jim_first"] = {
        "present": present or bool(owner_steps),
        "open": len(open_items) + len(owner_steps),
        "items": [*open_items, *(step["step"] for step in owner_steps)],
    }
    if access_items and (
        not record["authorization"].get("approved_by")
        or not record["authorization"].get("provenance")
        or not approval_refs
    ):
        record["gate"] = "access_not_approved:" + access_items[0][:60]
    record["decisions"] = checklist(section(rows, "Decisions"))
    if f.get("components") is not None:
        record["components"] = [c.get("name") for c in f["components"] if isinstance(c, dict) and c.get("name")]
    return record


def fetch(key, client=None):
    """One read-only GET. Any failure is a fixed code; the caller reports QUEUE_NOT_READY."""
    client = client or Jira.from_env()
    return client.get(f"/rest/api/3/issue/{key}", {"fields": FIELDS})


def epic_bundle(key, client=None):
    """One Epic's status, comments and children's update times; any gap raises INCOMPLETE:<field>."""
    from lifeos.jira.search import search

    client = client or Jira.from_env()
    status = (
        ((client.get(f"/rest/api/3/issue/{key}", {"fields": "status"}) or {}).get("fields") or {}).get("status") or {}
    ).get("name")
    got = client.get(f"/rest/api/3/issue/{key}/comment", {"maxResults": 100, "orderBy": "created"}) or {}
    comments = got.get("comments")
    if not status or not isinstance(comments, list) or (got.get("total") or len(comments)) > len(comments):
        raise ValueError("INCOMPLETE:comments" if status else "INCOMPLETE:status")
    return {
        "key": key,
        "status": status,
        "comments": [{"body": c.get("body"), "created": c.get("created")} for c in comments],
        "children": [
            {"key": i.get("key"), "updated": (i.get("fields") or {}).get("updated")}
            for i in search(client, f"parent = {key}", "updated")
        ],
    }


def from_mcp(envelope, key):
    """Unwrap the Atlassian MCP getJiraIssue result (one node) into the `{key, fields}` shape `normalize` reads;
    raises ValueError INCOMPLETE:<field> or KEY_MISMATCH."""
    nodes = ((envelope or {}).get("issues") or {}).get("nodes") if isinstance(envelope, dict) else None
    if not isinstance(nodes, list) or len(nodes) != 1 or not isinstance(nodes[0], dict):
        raise ValueError("INCOMPLETE:issues")
    node = nodes[0]
    if node.get("key") != key:
        raise ValueError("KEY_MISMATCH")
    fields = node.get("fields")
    if not isinstance(fields, dict):
        raise ValueError("INCOMPLETE:fields")
    for name in FIELDS.split(","):
        if name not in fields:
            raise ValueError("INCOMPLETE:" + name)
    return {"key": node["key"], "fields": fields}


def used(raw):
    f = raw["fields"]
    blockers = [
        f"{(l.get('inwardIssue') or {}).get('key')}={(((l.get('inwardIssue') or {}).get('fields') or {}).get('status') or {}).get('name')}"
        for l in f.get("issuelinks") or []
        if (l.get("type") or {}).get("name") == "Blocks" and l.get("inwardIssue")
    ]
    return {
        "key": raw["key"],
        "status": (f.get("status") or {}).get("name") or "unknown",
        "updated": f.get("updated") or "unknown",
        "blockers": ",".join(blockers) or "none",
    }


__all__ = ["normalize", "fetch", "epic_bundle", "from_mcp", "used", "JiraError"]
