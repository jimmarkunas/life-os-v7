#!/usr/bin/env python3
"""Read-only Notion and Jira tools for Hermes main (Jim, Dec 14 2026 8:23 PM CT: "B, copy the tokens into Hermes").

One stdio MCP server, two modes: `direct_read.py notion` and `direct_read.py jira`. It reuses the gateway's existing Notion
token and Jira credential, handed in through the environment of its own `mcp_servers` entry (never printed, never logged).
It can only read: every Jira call is a GET, and the one Notion POST is the search endpoint. Standard library only.
"""

import base64
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

NOTION_VERSION = "2022-06-28"
TIMEOUT = 20
MAX_TEXT = 12000
KEY = re.compile(r"^[A-Z][A-Z0-9]{1,9}-[0-9]{1,7}$")
PAGE = re.compile(r"^[0-9a-fA-F]{32}$|^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


class Refused(ValueError):
    pass


def call(method, url, headers, body=None):
    """The only network call. GET always; POST only to Notion's search endpoint."""
    if method == "POST" and not url.endswith("/v1/search"):
        raise Refused("write_refused")
    if method not in ("GET", "POST"):
        raise Refused("write_refused")
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as reply:
            return json.loads(reply.read().decode())
    except urllib.error.HTTPError as error:
        raise Refused("http_%d" % error.code) from None
    except (urllib.error.URLError, ValueError, OSError):
        raise Refused("unreachable") from None


def adf_text(node):
    """Atlassian document format -> plain text."""
    if isinstance(node, str):
        return node
    if not isinstance(node, dict):
        return ""
    kind = node.get("type")
    if kind == "text":
        return node.get("text", "")
    if kind in ("hardBreak", "rule"):
        return "\n"
    if kind == "mention":
        return (node.get("attrs") or {}).get("text", "")
    inner = "".join(adf_text(child) for child in node.get("content", []) or [])
    return inner + ("\n" if kind in ("paragraph", "heading", "listItem", "codeBlock", "blockquote", "tableRow") else "")


def clip(text):
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + "\n[cut at %d characters]" % MAX_TEXT


def notion_headers():
    token = os.environ.get("NOTION_TOKEN", "")
    if not token:
        raise Refused("not_configured")
    return {"Authorization": "Bearer " + token, "Notion-Version": NOTION_VERSION, "Content-Type": "application/json"}


def rich(items):
    return "".join(item.get("plain_text", "") for item in items or [])


def title_of(obj):
    for value in (obj.get("properties") or {}).values():
        if value.get("type") == "title":
            return rich(value.get("title"))
    return rich(obj.get("title")) if isinstance(obj.get("title"), list) else ""


def notion_search(args):
    query = str(args.get("query", ""))[:200]
    limit = min(max(int(args.get("limit", 10) or 10), 1), 20)
    out = call("POST", "https://api.notion.com/v1/search", notion_headers(), {"query": query, "page_size": limit, "sort": {"direction": "descending", "timestamp": "last_edited_time"}})
    return [
        {"id": r.get("id"), "kind": r.get("object"), "title": title_of(r), "last_edited_time": r.get("last_edited_time"), "url": r.get("url")}
        for r in out.get("results", [])
    ]


def notion_read_page(args):
    page = str(args.get("page_id", ""))
    if not PAGE.match(page):
        raise Refused("invalid_argument")
    headers = notion_headers()
    meta = call("GET", "https://api.notion.com/v1/pages/" + page, headers)
    lines, cursor = [], None
    for _ in range(10):
        url = "https://api.notion.com/v1/blocks/%s/children?page_size=100" % page + ("&start_cursor=" + urllib.parse.quote(cursor) if cursor else "")
        out = call("GET", url, headers)
        for block in out.get("results", []):
            kind = block.get("type", "")
            lines.append(rich((block.get(kind) or {}).get("rich_text")) if isinstance(block.get(kind), dict) else "")
        cursor = out.get("next_cursor")
        if not out.get("has_more") or not cursor:
            break
    return {"id": meta.get("id"), "title": title_of(meta), "last_edited_time": meta.get("last_edited_time"), "text": clip("\n".join(lines))}


def jira_headers():
    base, email, token = (os.environ.get(n, "") for n in ("JIRA_BASE_URL", "JIRA_EMAIL", "JIRA_API_TOKEN"))
    if not (base.startswith("https://") and email and token):
        raise Refused("not_configured")
    auth = base64.b64encode((email + ":" + token).encode()).decode()
    return base.rstrip("/"), {"Authorization": "Basic " + auth, "Accept": "application/json"}


def jira_issue(args):
    key = str(args.get("key", "")).upper()
    if not KEY.match(key):
        raise Refused("invalid_argument")
    base, headers = jira_headers()
    issue = call("GET", base + "/rest/api/3/issue/%s?fields=summary,status,description,priority,assignee,updated,parent" % key, headers)
    fields = issue.get("fields") or {}
    comments = call("GET", base + "/rest/api/3/issue/%s/comment?maxResults=100&orderBy=-created" % key, headers)
    return {
        "key": issue.get("key"),
        "summary": fields.get("summary"),
        "status": (fields.get("status") or {}).get("name"),
        "updated": fields.get("updated"),
        "description": clip(adf_text(fields.get("description")).strip()),
        "comments": [
            {"id": c.get("id"), "author": (c.get("author") or {}).get("displayName"), "created": c.get("created"), "text": clip(adf_text(c.get("body")).strip())}
            for c in (comments.get("comments") or [])[:20]
        ],
        "comment_total": comments.get("total"),
    }


def jira_search(args):
    jql = str(args.get("jql", ""))[:500]
    limit = min(max(int(args.get("limit", 10) or 10), 1), 25)
    base, headers = jira_headers()
    out = call("GET", base + "/rest/api/3/search/jql?" + urllib.parse.urlencode({"jql": jql, "maxResults": limit, "fields": "summary,status,updated"}), headers)
    return [{"key": i.get("key"), "summary": (i.get("fields") or {}).get("summary"), "status": ((i.get("fields") or {}).get("status") or {}).get("name"), "updated": (i.get("fields") or {}).get("updated")} for i in out.get("issues", [])]


TOOLS = {
    "notion": {
        "notion_search": ("Search Notion pages and databases by title words (read only). Returns id, kind, title, last edited time, url; at most 20.", {"query": {"type": "string"}, "limit": {"type": "integer"}}, ["query"], notion_search),
        "notion_read_page": ("Read one Notion page's text by page id (read only; child pages are not entered; cut at 12,000 characters).", {"page_id": {"type": "string"}}, ["page_id"], notion_read_page),
    },
    "jira": {
        "jira_issue": ("Read one Jira issue by key (e.g. LIFE-1331): summary, status, description and up to 20 newest comments, as plain text (read only).", {"key": {"type": "string"}}, ["key"], jira_issue),
        "jira_search": ("Search Jira with JQL (read only): key, summary, status, updated; at most 25.", {"jql": {"type": "string"}, "limit": {"type": "integer"}}, ["jql"], jira_search),
    },
}


def handle(mode, message):
    """One JSON-RPC message -> reply dict, or None for a notification."""
    method, ident = message.get("method"), message.get("id")
    tools = TOOLS[mode]
    if ident is None:
        return None
    if method == "initialize":
        result = {"protocolVersion": (message.get("params") or {}).get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {}}, "serverInfo": {"name": "lifeos-direct-" + mode, "version": "1"}}
    elif method == "tools/list":
        result = {"tools": [{"name": n, "description": d, "inputSchema": {"type": "object", "properties": p, "required": r, "additionalProperties": False}, "annotations": {"readOnlyHint": True}} for n, (d, p, r, _) in tools.items()]}
    elif method == "tools/call":
        params = message.get("params") or {}
        entry = tools.get(params.get("name"))
        try:
            if entry is None:
                raise Refused("unknown_tool")
            body = {"ok": True, "data": entry[3](params.get("arguments") or {})}
            result = {"content": [{"type": "text", "text": json.dumps(body, ensure_ascii=False)}]}
        except Refused as error:
            result = {"content": [{"type": "text", "text": json.dumps({"ok": False, "error": str(error)})}], "isError": True}
        except (ValueError, TypeError):
            result = {"content": [{"type": "text", "text": json.dumps({"ok": False, "error": "invalid_argument"})}], "isError": True}
    elif method == "ping":
        result = {}
    else:
        return {"jsonrpc": "2.0", "id": ident, "error": {"code": -32601, "message": "method not found"}}
    return {"jsonrpc": "2.0", "id": ident, "result": result}


def main(argv):
    if len(argv) != 2 or argv[1] not in TOOLS:
        sys.exit("usage: direct_read.py notion|jira")
    for line in sys.stdin:
        try:
            reply = handle(argv[1], json.loads(line))
        except ValueError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        if reply is not None:
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main(sys.argv)
