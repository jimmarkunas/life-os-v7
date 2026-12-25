"""Says whether a LOS8 ticket may be made or handed out: `check` is pure, the rest reads Jira for it (GET only).

Jim, Dec 25 2026: reuse first, at most three open epics, one owner per task, his quoted approval. An answer holds a fixed
code, one fixed sentence and ticket keys, never ticket text."""

from datetime import datetime, timezone
import re

from lifeos.platform.jira.jira import Jira, JiraError

# The release time: tickets made before it are never checked.
CUTOFF = datetime(2026, 12, 25, 19, 0, tzinfo=timezone.utc)  # 1 PM in Chicago
FIELDS = "summary,description,status,issuetype,parent,components,fixVersions,created"
PAGES, TIMEOUT = 20, 8
REASONS = ("independent result", "production bug", "safety boundary", "separate owner at the same time")
SINGLE_PURPOSE = re.compile(r"^(?:re-?)?(?:review|test|verify|retest|uat|schedule)\b", re.I)
APPROVAL = re.compile(r'^Approval:\s*Jim\b.*["\u201c][^"\u201d]+["\u201d]', re.M)
BECAUSE = re.compile(
    rf"^New ticket because:\s*({'|'.join(REASONS)})\b[\s.:;,\u2014-]*(?!Approval:)([^\n]*)", re.M | re.I
)
EVIDENCE = re.compile(r"^Evidence:\s*\S", re.M | re.I)
AGENT = re.compile(r"\b(?:APP|VSC|ORCA|CHAT)-C[CLX][0-9]{1,2}\b")


def _steps(title):
    """The roadmap step numbers a title names: "Step 63", "(steps 51, 52, 63)", "steps 16 to 20"."""
    found = set()
    for run in re.findall(r"\bsteps?\s+([0-9]+(?:\s*(?:,|&|-|and|to)\s*[0-9]+)*)", title, re.I):
        last, ranging = None, False
        for token in re.findall(r"[0-9]+|to|-", run):
            if token in ("to", "-"):
                ranging = True
                continue
            number = int(token)
            found.update(range(last, min(number, last + 100) + 1) if ranging else (number,))
            last, ranging = number, False
    return found


def _words(title):
    return re.findall(r"[a-z0-9]+", str(title).lower())


def _number(key):
    return int(str(key).rsplit("-", 1)[-1])


def check(proposed, inventory):
    """proposed: {type, summary, description, parent, components, fix_versions, and key when it already exists}.
    inventory: {"complete": bool, "tickets": [rows shaped like proposed, plus key, status, category]}.
    -> {"allow", "code", "say", "reuse", "similar"}."""
    similar = []

    def answer(code, say, reuse=None):
        return {"allow": code == "ticket_ok", "code": code, "say": say, "reuse": reuse, "similar": similar}

    if not isinstance(inventory, dict) or inventory.get("complete") is not True:
        return answer("ticket_no_inventory", "Jira could not be read in full, so no ticket may be made now.")
    kind, title = proposed.get("type"), str(proposed.get("summary") or "").strip()
    if kind not in ("Epic", "Task", "Sub-task", "Bug") or not _words(title):
        return answer("ticket_bad_proposal", "Give a type (Epic, Task, Sub-task or Bug) and a title.")
    everything = {t["key"]: t for t in inventory.get("tickets") or []}
    own, parent_key = proposed.get("key"), proposed.get("parent")
    others = [
        t for t in everything.values()
        if t.get("status") != "Cancelled" and (not own or _number(t["key"]) < _number(own))
    ]  # fmt: skip
    mine, steps = set(_words(title)), _steps(title)
    for row in others:
        theirs = set(_words(row.get("summary")))
        if theirs and len(mine & theirs) * 2 >= len(mine | theirs):
            similar.append(row["key"])
    for row in others:
        same_row = kind not in ("Bug", "Epic") and row["key"] != parent_key and steps & _steps(row.get("summary") or "")
        if _words(row.get("summary")) == _words(title) or same_row:
            return answer("ticket_duplicate", f"This is already {row['key']}: use that ticket.", row["key"])
    if kind == "Epic":
        if sum(t.get("type") == "Epic" and t.get("category") != "done" for t in others) >= 3:
            return answer("ticket_epic_limit", "Three epics are already open: put this under one of them.")
        return answer("ticket_ok", "Allowed.")
    parent = everything.get(parent_key)
    closed = parent and parent.get("category") == "done" and proposed.get("category") != "done"
    if not parent or closed or (parent.get("type") == "Epic") == (kind == "Sub-task"):
        need = "task" if kind == "Sub-task" else "epic"
        return answer("ticket_no_parent", f"It needs an open LOS8 {need} as its parent.")
    text = "\n".join(
        line.replace("**", "").strip().lstrip("*_>\u2022- ")
        for line in str(proposed.get("description") or "").split("\n")
    )
    because = BECAUSE.search(text)
    reason = because.group(1).lower() if because and len(because.group(2).split()) >= 3 else None
    if kind == "Sub-task":
        if reason != REASONS[3] or len(set(AGENT.findall(text))) < 2:
            return answer(
                "ticket_one_owner",
                f'A sub-task needs two named agents and "New ticket because: {REASONS[3]}" with one sentence.',
            )
        return answer("ticket_ok", "Allowed.")
    if len(proposed.get("components") or []) != 1:
        return answer("ticket_component", "It needs exactly one component.")
    if len(proposed.get("fix_versions") or []) != 1:
        return answer("ticket_version", "It needs exactly one fix version.")
    if kind == "Bug":
        if not EVIDENCE.search(text):
            return answer("ticket_no_evidence", 'A bug needs an "Evidence:" line showing what broke.')
        return answer("ticket_ok", "Allowed.")
    if not APPROVAL.search(text):
        return answer("ticket_no_approval", 'It needs a line "Approval: Jim, ..." with his words in quotes.')
    if not reason:
        return answer("ticket_no_reason", f'It needs "New ticket because:" ({", ".join(REASONS)}) and one sentence.')
    if (len(steps) == 1 or SINGLE_PURPOSE.match(title)) and reason not in REASONS[2:]:
        return answer(
            "ticket_one_step", "One step, review, test or schedule belongs on the ticket that owns the result."
        )
    return answer("ticket_ok", "Allowed.")


def getter(base, email, token):
    """-> get(path, params) on the Jira site: one short GET with no retry, because a caller is waiting."""
    client = Jira(base, email, token, timeout=TIMEOUT)
    return lambda path, params: client.request("GET", path, params, retry=False)


def _text(node):
    """The plain text of a Jira rich-text body, one line per paragraph."""
    if isinstance(node, list):
        return "".join(_text(n) for n in node)
    if not isinstance(node, dict):
        return node if isinstance(node, str) else ""
    end = "\n" if node.get("type") in ("paragraph", "heading", "hardBreak", "codeBlock") else ""
    return str(node.get("text") or "") + _text(node.get("content")) + end


def _row(issue):
    fields = issue.get("fields") or {}
    status = fields.get("status") or {}
    return {
        "key": issue["key"],
        "type": (fields.get("issuetype") or {}).get("name"),
        "summary": fields.get("summary") or "",
        "description": _text(fields.get("description")),
        "status": status.get("name"),
        "category": (status.get("statusCategory") or {}).get("key"),
        "parent": (fields.get("parent") or {}).get("key"),
        "components": fields.get("components") or [],
        "fix_versions": fields.get("fixVersions") or [],
        "created": fields.get("created"),
    }


def inventory(get):
    """Every LOS8 ticket; "complete" is False when Jira cannot be read to the last page."""
    tickets, token = [], None
    try:
        for _ in range(PAGES):
            params = {"jql": "project = LOS8 ORDER BY key", "fields": FIELDS, "maxResults": 100}
            data = get("/rest/api/3/search/jql", {**params, **({"nextPageToken": token} if token else {})})
            tickets += [_row(issue) for issue in data["issues"]]
            token = data.get("nextPageToken")
            if data.get("isLast", not token) or not token:
                return {"complete": True, "tickets": tickets}
    except (JiraError, KeyError, TypeError, AttributeError):
        pass
    return {"complete": False, "tickets": tickets}


def _new(row):
    try:
        return datetime.strptime(row.get("created") or "", "%Y-%m-%dT%H:%M:%S.%f%z") >= CUTOFF
    except ValueError:
        return False


def admit(get, key):
    """For the dispatch gate: the refusal for a ticket made after the cut-off, else None (also when Jira is unreadable)."""
    found = inventory(get)
    row = next((t for t in found["tickets"] if t["key"] == key), None)
    if not found["complete"] or row is None or not _new(row):
        return None
    verdict = check(row, found)
    return None if verdict["allow"] else verdict


def sweep(get):
    """{key: code} for every ticket made after the cut-off that fails, or "unavailable". Changes nothing."""
    found = inventory(get)
    if not found["complete"]:
        return "unavailable"
    verdicts = {row["key"]: check(row, found) for row in found["tickets"] if _new(row)}
    return {key: verdict["code"] for key, verdict in verdicts.items() if not verdict["allow"]}
