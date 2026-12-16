"""A narrow Jira tool server for agent sessions started over ssh (stdio MCP, stdlib only). Server name `atlassian`, so the tools are mcp__atlassian__*.

Why it exists: a session that signs in with the long-lived token has no account connectors, and Atlassian's own server offers no Jira tools with an API token. This
exposes only: getJiraIssue, searchJiraIssuesUsingJql, listJiraIssueComments, addOrEditJiraIssueComment, getTransitionsForJiraIssue, transitionJiraIssue and
createJiraIssue. Every call is limited to project LIFE (a key must be LIFE-n; a search is wrapped in `project = LIFE AND (...)`; a create is a Task or Bug under the Bug Epic only,
once per summary), text is data, and nothing else of Jira (no delete, edit, other project or admin) is reachable. The
credentials are read from one owner-only file (mode 600): {"base": "https://...", "email": "...", "token": "..."}; they are never printed or put in an error."""

import base64
import json
import os
import re
import stat
import sys
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(
    0, os.path.dirname(os.path.abspath(__file__))
)  # live_proof.py is installed beside this file (run with -I)
try:
    import live_proof
except ImportError:  # in the repository
    from lifeos.jira import live_proof

CRED = os.environ.get("LIFEOS_JIRA_LITE_CRED") or os.path.expanduser("~/.lifeos/agent-start/secret/jira.json")
KEY = re.compile(r"^LIFE-[0-9]{1,6}$")
FIELD = re.compile(r"^[A-Za-z][A-Za-z0-9_.]{0,60}$")
WAIT = 20
MAX_BODY = 30000
MAX_TEXT = 60000


class ToolError(Exception):
    pass


def _credentials(path=CRED):
    info = os.stat(path)
    if (
        not stat.S_ISREG(info.st_mode)
        or stat.S_IMODE(info.st_mode) != 0o600
        or info.st_uid != os.getuid()
        or os.path.islink(path)
    ):
        raise ToolError("credential_file_not_private")
    with open(path) as handle:
        data = json.load(handle)
    base, email, token = (str(data.get(k) or "") for k in ("base", "email", "token"))
    if not (base.startswith("https://") and email and token):
        raise ToolError("credential_file_incomplete")
    return base.rstrip("/"), "Basic " + base64.b64encode(f"{email}:{token}".encode()).decode()


def _call(method, path, body=None, opener=urllib.request.urlopen, cred=None):
    base, auth = cred or _credentials()
    request = urllib.request.Request(
        base + path,
        data=json.dumps(body).encode() if body is not None else None,
        method=method,
        headers={
            "Authorization": auth,
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "lifeos-agent-start/1",
        },
    )
    try:
        with opener(request, timeout=WAIT) as reply:
            raw = reply.read(2_000_000)
    except urllib.error.HTTPError as error:
        raise ToolError(f"jira_http_{error.code}") from None
    except (OSError, ValueError):
        raise ToolError("jira_unreachable") from None
    return json.loads(raw) if raw else {}


def _key(args):
    key = str(args.get("issueIdOrKey") or "")
    if not KEY.match(key):
        raise ToolError("only_LIFE_tickets")
    return key


def _fields(args, default):
    fields = args.get("fields") or default
    if (
        not isinstance(fields, list)
        or not all(isinstance(f, str) and FIELD.match(f) for f in fields)
        or len(fields) > 30
    ):
        raise ToolError("bad_fields")
    return ",".join(fields)


def _adf(text):
    paragraphs = [p for p in str(text).replace("\r", "").split("\n\n") if p.strip()] or [" "]
    return {
        "type": "doc",
        "version": 1,
        "content": [{"type": "paragraph", "content": [{"type": "text", "text": p}]} for p in paragraphs],
    }


def _plain(node):
    if isinstance(node, dict):
        return (
            (node.get("text") or "")
            + "".join(_plain(c) for c in node.get("content") or [])
            + ("\n" if node.get("type") == "paragraph" else "")
        )
    return ""


def get_issue(args, **kw):
    key = _key(args)
    return _call(
        "GET",
        f"/rest/api/3/issue/{key}?fields={urllib.parse.quote(_fields(args, ['summary', 'status', 'labels', 'description']))}",
        **kw,
    )


def search(args, **kw):
    jql = str(args.get("jql") or "").strip()
    if not jql or len(jql) > 1000:
        raise ToolError("bad_jql")
    order = re.search(r"(?i)\border\s+by\b.*$", jql)
    tail = order.group(0) if order else ""
    head = jql[: order.start()].strip() if order else jql
    wrapped = "project = LIFE" + (f" AND ({head})" if head else "") + (" " + tail if tail else "")
    limit = min(max(int(args.get("maxResults") or 20), 1), 50)
    query = urllib.parse.urlencode(
        {"jql": wrapped, "fields": _fields(args, ["summary", "status", "labels"]), "maxResults": limit}
    )
    return _call("GET", f"/rest/api/3/search/jql?{query}", **kw)


def list_comments(args, **kw):
    key = _key(args)
    data = _call("GET", f"/rest/api/3/issue/{key}/comment?maxResults=100&orderBy=created", **kw)
    return {
        "comments": [
            {
                "id": c.get("id"),
                "author": (c.get("author") or {}).get("displayName"),
                "created": c.get("created"),
                "body": _plain(c.get("body"))[:MAX_TEXT],
            }
            for c in data.get("comments", [])
        ]
    }


def add_comment(args, **kw):
    key = _key(args)
    text = str(args.get("commentBody") or "")
    if not text.strip() or len(text) > MAX_BODY:
        raise ToolError("bad_comment")
    comment_id = args.get("commentId")
    if comment_id is not None:
        if not re.match(r"^[0-9]{1,12}$", str(comment_id)):
            raise ToolError("bad_comment_id")
        return _call("PUT", f"/rest/api/3/issue/{key}/comment/{comment_id}", {"body": _adf(text)}, **kw)
    return _call("POST", f"/rest/api/3/issue/{key}/comment", {"body": _adf(text)}, **kw)


def transitions(args, **kw):
    key = _key(args)
    data = _call("GET", f"/rest/api/3/issue/{key}/transitions", **kw)
    return {
        "transitions": [
            {"id": t.get("id"), "name": t.get("name"), "to": (t.get("to") or {}).get("name")}
            for t in data.get("transitions", [])
        ]
    }


def _plain(node):
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return "\n".join(_plain(n) for n in node)
    if isinstance(node, dict):
        inner = _plain(node.get("content") or []) if node.get("content") else node.get("text", "")
        return inner + ("\n" if node.get("type") in ("paragraph", "listItem", "heading", "bulletList") else "")
    return ""


def _done_gate(key, **kw):
    """The Done gate (Jim, Dec 15 2026): refuse the move unless the ticket or a comment has a complete Live proof section."""
    issue = _call("GET", f"/rest/api/3/issue/{key}?fields=description", **kw)
    found = _call("GET", f"/rest/api/3/issue/{key}/comment?orderBy=-created&maxResults=100", **kw)
    texts = [_plain((issue.get("fields") or {}).get("description"))] + [
        _plain(c.get("body")) for c in found.get("comments") or []
    ]
    why = live_proof.done_reason(key, texts)
    if why:
        raise ToolError(f"done_refused_{why[0]}: {live_proof.message(key, why)}")


def transition(args, **kw):
    key = _key(args)
    tid = args.get("transitionId")
    listed = transitions(args, **kw)["transitions"]
    if tid is None and args.get("transitionName"):
        wanted = str(args["transitionName"])
        tid = next((t["id"] for t in listed if t["name"] == wanted), None)
    if tid is None or not re.match(r"^[0-9]{1,6}$", str(tid)):
        raise ToolError("unknown_transition")
    target = next((t.get("to") or t.get("name") for t in listed if str(t["id"]) == str(tid)), "")
    if str(target).strip().lower() == "done":
        _done_gate(key, **kw)
    _call("POST", f"/rest/api/3/issue/{key}/transitions", {"transition": {"id": str(tid)}}, **kw)
    return {"ok": True, "issue": key, "transition": str(tid)}


PARENT = "LIFE-615"  # the Bug Epic: every UAT Task and every Bug filed by an agent hangs under it (policy section 3)
ISSUE_TYPES = ("Task", "Bug")
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ./&_-]{0,80}$")
LABEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,40}$")


def _names(args, field, pattern, limit):
    values = args.get(field) or []
    if (
        not isinstance(values, list)
        or len(values) > limit
        or not all(isinstance(v, str) and pattern.match(v) for v in values)
    ):
        raise ToolError("bad_" + field)
    return values


def create_issue(args, **kw):
    """Create one Task or Bug in project LIFE under the Bug Epic, once: an issue under the parent with the same summary is returned instead.
    Project, parent and link type are fixed here; the caller cannot name another project, parent, type or field."""
    kind = str(args.get("issueType") or "Task")
    summary = " ".join(str(args.get("summary") or "").split())
    text = str(args.get("description") or "")
    if kind not in ISSUE_TYPES:
        raise ToolError("only_Task_or_Bug")
    if not summary or len(summary) > 250 or not text.strip() or len(text) > MAX_BODY:
        raise ToolError("bad_summary_or_description")
    labels = _names(args, "labels", LABEL, 8)
    components = _names(args, "components", NAME, 3)
    versions = _names(args, "fixVersions", NAME, 3)
    link = args.get("linkTo")
    if link is not None and not KEY.match(str(link)):
        raise ToolError("only_LIFE_tickets")
    phrase = summary.replace("\\", " ").replace('"', " ")[:200]
    query = urllib.parse.urlencode(
        {
            "jql": f'project = LIFE AND parent = {PARENT} AND summary ~ "\\"{phrase}\\""',
            "fields": "summary",
            "maxResults": 50,
        }
    )
    for found in _call("GET", f"/rest/api/3/search/jql?{query}", **kw).get("issues", []):
        if " ".join(str((found.get("fields") or {}).get("summary") or "").split()).lower() == summary.lower():
            return {"created": False, "duplicate_of": found.get("key")}
    fields = {
        "project": {"key": "LIFE"},
        "parent": {"key": PARENT},
        "issuetype": {"name": kind},
        "summary": summary,
        "description": _adf(text),
        "labels": labels,
        "components": [{"name": n} for n in components],
        "fixVersions": [{"name": n} for n in versions],
    }
    made = _call("POST", "/rest/api/3/issue", {"fields": fields}, **kw)
    key = made.get("key")
    out = {"created": True, "key": key, "linked": None}
    if link and key:
        _call(
            "POST",
            "/rest/api/3/issueLink",
            {"type": {"name": "Relates"}, "inwardIssue": {"key": key}, "outwardIssue": {"key": str(link)}},
            **kw,
        )
        out["linked"] = str(link)
    return out


def _schema(**props):
    return {
        "type": "object",
        "properties": {"cloudId": {"type": "string"}, **{k: {"type": v} for k, v in props.items()}},
        "additionalProperties": True,
    }


TOOLS = {
    "getJiraIssue": ("Read one LIFE ticket; pass fields.", get_issue, _schema(issueIdOrKey="string", fields="array")),
    "searchJiraIssuesUsingJql": (
        "Search LIFE tickets by JQL (project LIFE is added); pass fields.",
        search,
        _schema(jql="string", fields="array", maxResults="integer"),
    ),
    "listJiraIssueComments": ("List the comments of one LIFE ticket.", list_comments, _schema(issueIdOrKey="string")),
    "addOrEditJiraIssueComment": (
        "Add a comment (or edit one with commentId) on a LIFE ticket; plain text, blank line = new paragraph.",
        add_comment,
        _schema(issueIdOrKey="string", commentBody="string", commentId="string"),
    ),
    "createJiraIssue": (
        "Create one Task or Bug in LIFE under the Bug Epic (UAT tasks and required bugs only); an existing issue with the same summary is returned, never duplicated. "
        "issueType, summary, description (plain text), labels, components and fixVersions (names), linkTo (a LIFE key, linked Relates).",
        create_issue,
        _schema(
            issueType="string",
            summary="string",
            description="string",
            labels="array",
            components="array",
            fixVersions="array",
            linkTo="string",
        ),
    ),
    "getTransitionsForJiraIssue": (
        "List the status transitions available for a LIFE ticket.",
        transitions,
        _schema(issueIdOrKey="string"),
    ),
    "transitionJiraIssue": (
        "Move a LIFE ticket with transitionId or transitionName. A move to Done needs a Live proof section on the ticket or a comment (Release:, Time:, Event:), else it is refused with the reason.",
        transition,
        _schema(issueIdOrKey="string", transitionId="string", transitionName="string"),
    ),
}


def handle(message, **kw):
    """-> the JSON-RPC reply for one request, or None for a notification."""
    method, ident = message.get("method"), message.get("id")
    if ident is None:
        return None

    def reply(result=None, error=None):
        return {"jsonrpc": "2.0", "id": ident, **({"error": error} if error else {"result": result})}

    if method == "initialize":
        return reply(
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "atlassian", "version": "1"},
            }
        )
    if method == "tools/list":
        return reply({"tools": [{"name": n, "description": d, "inputSchema": s} for n, (d, _f, s) in TOOLS.items()]})
    if method == "tools/call":
        params = message.get("params") or {}
        entry = TOOLS.get(params.get("name"))
        if entry is None:
            return reply(error={"code": -32601, "message": "unknown_tool"})
        try:
            out = entry[1](params.get("arguments") or {}, **kw)
            return reply({"content": [{"type": "text", "text": json.dumps(out)[:MAX_TEXT]}]})
        except ToolError as error:
            return reply({"content": [{"type": "text", "text": str(error)}], "isError": True})
        except Exception:  # noqa: BLE001 - a fixed word, never the error text
            return reply({"content": [{"type": "text", "text": "tool_failed"}], "isError": True})
    return reply(error={"code": -32601, "message": "unknown_method"})


def main():
    for line in sys.stdin:
        try:
            out = handle(json.loads(line))
        except ValueError:
            continue
        if out is not None:
            sys.stdout.write(json.dumps(out) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
