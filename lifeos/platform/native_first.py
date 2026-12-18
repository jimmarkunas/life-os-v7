"""Native tools first: what each agent can do with its own installed tools, and what the shared gateway adds.

Three parts, read-only except one client's own record:

* The capability record. Per agent and tool category: `native` (installed and signed in), `native_denied` (installed but refused or
  signed out), `none`, or `unknown` (never confirmed: never assumed). A window's record is kept in the one registry the Mac
  already keeps for `agent_sessions` and `agent_status` (see agent_sessions.py `native`); a chat client that has no window has a
  fixed baseline here, with the day it was confirmed, and Hermes, OpenClaw and Muse add to it through `agent_native_report` (their own
  record only). A window that never reported a category shows the Dec 15 inventory seed for its program, with that source. The record is
  data about access, not a grant.
* The decision. For a fallback operation whose category the caller's record says is `native`, the gateway answers `use_native` with the
  native tool's name and does not serve the read. For `native_denied`, `none` and `unknown` it serves. An `extra` operation (nothing native
  does it) is always served.
* Two reads the native tools lack: `notion_rows` (rows of one allow-listed database) and `notion_block_parent` (the parent chain of a block).
  Both reuse the Notion read token `source_read` uses; output passes the same secret filter.
"""

import json
import os
import re
import time

from lifeos.platform import agent_directory, figma_revision
from lifeos.platform.notion.notion_adapter import Client, NotionError
from lifeos.platform.notion.notion_ids import configured_id

# The first six decide gateway calls (FALLBACK below); the rest are one per Tool Inventory row, so the inventory tab is written from this
# record (lifeos.platform.tool_inventory). Nothing native does memory or dispatch: there `native` means the agent's own Buzz connector has it.
CATEGORIES = (
    "notion",
    "jira",
    "github",
    "google",
    "todoist",
    "buzz",
    "gmail",
    "calendar",
    "drive",
    "docs",
    "granola",
    "slack",
    "microsoft365",
    "hubspot",
    "linkedin",
    "memory",
    "dispatch",
    "browser",
    "money",
    "figma",
    "other",
)
STATES = ("native", "native_denied", "none")
UNKNOWN = "unknown"
SECRET = agent_directory.SECRET

# category -> what an agent that holds it natively should call (the gateway names it in `use_native`)
NATIVE_TOOLS = {
    "notion": "your Notion MCP (notion-fetch, notion-search, notion-query-data-sources)",
    "jira": "your Atlassian/Jira MCP (getJiraIssue, searchJiraIssuesUsingJql)",
    "github": "the gh CLI or your GitHub MCP",
    "google": "your Google connectors (Gmail, Drive, Calendar)",
    "todoist": "your Todoist connector",
    "buzz": "your own Buzz connector",
    "gmail": "your Gmail connector",
    "calendar": "your Google Calendar connector",
    "drive": "your Google Drive connector",
    "docs": "your Google Docs, Sheets or Slides connectors",
    "granola": "your Granola connector",
    "slack": "your Slack connector",
    "microsoft365": "your Microsoft 365 connector",
    "hubspot": "your HubSpot connector",
    "linkedin": "your LinkedIn post search connector (Apify)",
    "memory": "memory_recall and memory_store on your own Buzz connector",
    "dispatch": "agent_dispatch and agent_status on your own Buzz connector",
    "browser": "your browser tools",
    "money": "your money connectors (read only)",
    "figma": "your Figma connector (get_design_context, get_metadata, get_screenshot)",
    "other": "your other connectors",
}

# Every gateway operation that has a native equivalent -> its category. Any operation not listed here is `extra` (nothing native does it).
FALLBACK = {
    "source_read": "notion",  # a github source is judged by its own category in category_of()
    "notion_search": "notion",
    "notion_write": "notion",
    "notion_rows": "notion",
    "jira_ticket": "jira",
    "jira_open_work": "jira",
    "gmail_search": "google",
    "gmail_read": "google",
    "drive_search": "google",
    "drive_read": "google",
    "calendar_list": "google",
    "calendar_events": "google",
    "gmail_draft_create": "google",
    "gmail_label_modify": "google",
    "drive_file_create": "google",
    "drive_file_update": "google",
    "calendar_event_create": "google",
    "calendar_event_update": "google",
    "todoist_tasks": "todoist",
    "todoist_projects": "todoist",
    "todoist_comments": "todoist",
    "todoist_task_create": "todoist",
    "todoist_task_update": "todoist",
    "todoist_task_move": "todoist",
    "figma_revision": "figma",
    "todoist_task_complete": "todoist",
    "todoist_task_reopen": "todoist",
    "todoist_comment_add": "todoist",
}

# Fixed baseline of the chat clients (they have no window in the registry): confirmed Dec 1 2026 from their connector lists.
BASELINE = {
    "claude-chat": {
        "notion": "native",
        "jira": "native",
        "github": "none",
        "google": "native",
        "todoist": "native",
        "buzz": "native",
    },
    "chatgpt-chat": {
        "notion": "native",
        "jira": "none",
        "github": "native",
        "google": "native",
        "todoist": "none",
        "buzz": "native",
    },
}
BASELINE_CONFIRMED = "2026-12-01"

# The Tool Inventory rows of the clients that have no window, confirmed Dec 15 2026 from CHAT-CL1's connector check and each agent's
# own report. A key ending in -app names an app, not a gateway credential, so its record fills the inventory and never decides a call;
# a category left out reads `unknown`.
INVENTORY_CONFIRMED = "2026-12-15"
INVENTORY_BASELINE = {
    "claude-chat": {
        "gmail": "native",
        "calendar": "native",
        "drive": "native",
        "docs": "native",
        "granola": "native",
        "slack": "native",
        "microsoft365": "native",
        "hubspot": "native",
        "linkedin": "native",
        "memory": "native",
        "dispatch": "native",
        "browser": "native",
        "money": "native",
        "other": "native",
    },
    "chatgpt-chat": {
        "gmail": "native",
        "calendar": "native",
        "drive": "native",
        "docs": "none",
        "granola": "native",
        "linkedin": "native",
        "memory": "native",
        "dispatch": "none",
        "browser": "native",
        "other": "none",
    },
    "hermes-app": {
        "notion": "native",
        "jira": "native",
        "google": "none",
        "todoist": "native_denied",
        "buzz": "native",
        "gmail": "none",
        "calendar": "none",
        "drive": "none",
        "docs": "none",
        "granola": "native",
        "slack": "none",
        "microsoft365": "none",
        "hubspot": "none",
        "linkedin": "none",
        "memory": "native",
        "dispatch": "none",
        "browser": "none",
        "money": "native_denied",
        "other": "none",
    },
    "openclaw-app": {
        "notion": "native",
        "jira": "native",
        "google": "native",
        "todoist": "native",
        "buzz": "native",
        "gmail": "native",
        "calendar": "native",
        "drive": "native",
        "docs": "none",
        "granola": "none",
        "slack": "none",
        "microsoft365": "none",
        "hubspot": "none",
        "linkedin": "none",
        "memory": "native",
        "dispatch": "none",
        "browser": "none",
        "other": "none",
    },
    "muse-app": {
        "notion": "native",
        "jira": "none",
        "google": "native",
        "todoist": "native",
        "buzz": "native",
        "gmail": "native",
        "calendar": "native",
        "drive": "native",
        "docs": "native",
        "granola": "native",
        "memory": "native",
        "dispatch": "none",
        "browser": "native",
        "other": "none",
    },
}


# The Tool Inventory as it stood on Dec 15 2026 before the 2:32 PM CT rewrite (the sheet's version history and the two agents' own Jira
# answers named in SEED_SOURCE): its Claude Code column (cc) and its Codex column (cx), one value per program. It fills only what a window never reported, in
# the agent_native answer and the tab, with this source; a window's own report always wins, and a seed never decides a gateway call.
SEED_CONFIRMED = "2026-12-15"
SEED_SOURCE = "Tool Inventory before 2:32 PM CT Dec 15 2026 (LIFE-1333 comments 18838, 18839)"
_ALL = {
    c: "native" for c in CATEGORIES if c not in ("github", "google", "figma")
}  # figma was never inventoried: unknown until a window reports
# what each program's windows had before 2:32 PM CT; a window's own report wins, and the seed never decides a gateway call
WINDOW_SEED = {
    "cx": _ALL,
    "cc": {**_ALL, "docs": "none", "dispatch": "none", "other": "none", "linkedin": "native_denied"},
}
PROGRAM = re.compile(r"-(cc|cx)[0-9]+$")


def seeded(agent_or_program, record):
    """-> the record with each `unknown` category filled from its program's seed (marked with the seed's source); a window's own
    google report covers Gmail, Calendar and Drive."""
    found = PROGRAM.search(agent_or_program or "")
    out = dict(record)
    for category, state in WINDOW_SEED.get(found.group(1) if found else agent_or_program, {}).items():
        covered = category in ("gmail", "calendar", "drive") and out["google"]["state"] != UNKNOWN
        if out[category]["state"] == UNKNOWN and not covered:
            out[category] = {"state": state, "confirmed": SEED_CONFIRMED, "source": SEED_SOURCE}
    return out


# Clients with no window record their own tools through agent_native_report: gateway credential -> client. One file per client in
# the gateway's state folder; it wins over that client's baseline.
REPORTERS = {"hermes-main": "hermes-app", "openclaw": "openclaw-app", "muse": "muse-app"}


def client_record(client, environ):
    """-> a client's record: its baseline with its own report on top (marked self-report)."""
    out = baseline(client) or normalize(None)
    for category, entry in _report(client, environ).items():
        out[category] = {**entry, "source": "self-report"}
    return out


def _report(client, environ):
    folder = (environ or {}).get("STATE_DIRECTORY")
    try:
        with open(os.path.join(folder, "native-reports", client + ".json"), encoding="utf-8") as f:
            found = json.loads(f.read(65536))
        return {
            c: {"state": e["state"], "confirmed": e["confirmed"]}
            for c, e in found.items()
            if c in CATEGORIES and e["state"] in STATES
        }
    except (OSError, TypeError, ValueError, KeyError, AttributeError):
        return {}


def report(args, environ, now=None):
    """agent_native_report: the calling client's own `pairs` (gmail=native,slack=none) merged into its own record only."""
    client = REPORTERS.get(args.get("_client"))
    if client is None:
        raise NativeError("unknown_agent")
    pairs = [p.strip().split("=") for p in str(args.get("pairs") or "").split(",") if p.strip()]
    wanted = dict(p for p in pairs if len(p) == 2)
    if (
        not pairs
        or len(wanted) != len(pairs)
        or not set(wanted) <= set(CATEGORIES)
        or not set(wanted.values()) <= set(STATES)
    ):
        raise NativeError("bad_request")
    if not (environ or {}).get("STATE_DIRECTORY"):
        raise NativeError("source_unavailable")
    when = now or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    kept = {**_report(client, environ), **{c: {"state": s, "confirmed": when} for c, s in wanted.items()}}
    path = os.path.join(environ["STATE_DIRECTORY"], "native-reports", client + ".json")
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            f.write(json.dumps(kept, sort_keys=True))
        os.replace(path + ".tmp", path)
    except OSError:
        raise NativeError("source_unavailable") from None
    return {"client": client, "recorded": wanted, "confirmed": when}


def baseline(client):
    """-> the normalized record of a client with no window (its Dec 1 decision baseline plus its inventory rows), or None."""
    if client not in BASELINE and client not in INVENTORY_BASELINE:
        return None
    raw = {c: {"state": s, "confirmed": BASELINE_CONFIRMED} for c, s in BASELINE.get(client, {}).items()}
    raw.update(
        {c: {"state": s, "confirmed": INVENTORY_CONFIRMED} for c, s in INVENTORY_BASELINE.get(client, {}).items()}
    )
    return normalize(raw)


NAME = re.compile(r"^[A-Z][A-Z0-9_]{2,60}$")
BLOCK_NAME = re.compile(r"^[A-Z][A-Z0-9_]{1,60}_BLOCK_ID$")
HEX32 = re.compile(r"^[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}$")
MAX_ROWS, MAX_BLOCKS, MAX_HOPS = 100, 20, 6
# the one allow-listed database: stable name -> the environment name its id is kept under (never an id in source)
ROW_SOURCES = {
    "runtime-configuration": "RUNTIME_CONFIGURATION_SOURCE",
    "agent-directory": "AGENT_DIRECTORY_SOURCE",
}  # the Agent Directory feeds the window roster
FILTER_FIELDS = ("Active", "Kind")


class NativeError(ValueError):
    def __init__(self, reason, **detail):
        super().__init__(reason)
        self.reason, self.detail = reason, detail


def tag(op):
    """-> "fallback" (a native equivalent exists) or "extra" (nothing native does this) for every gateway operation."""
    return "fallback" if op in FALLBACK else "extra"


def category_of(op, args):
    """The tool category a call falls in, or None for an extra operation. source_read follows its source."""
    if op == "source_read":
        if (
            (args or {}).get("view") == "logical"
            or (args or {}).get("expect_sha256")
            or (args or {}).get("as_of_revision")
        ):
            return None  # a hash-pinned or rebuilt read is something no native tool does
        return "github" if (args or {}).get("source") == "github" else "notion"
    return FALLBACK.get(op)


def normalize(raw):
    """-> {category: {"state": ..., "confirmed": iso or None}} with every category present; anything unrecognized reads `unknown`."""
    out = {c: {"state": UNKNOWN, "confirmed": None} for c in CATEGORIES}
    for category, entry in (raw or {}).items() if isinstance(raw, dict) else ():
        if category not in out:
            continue
        state, confirmed = (entry.get("state"), entry.get("confirmed")) if isinstance(entry, dict) else (entry, None)
        if state in STATES:
            out[category] = {"state": state, "confirmed": confirmed if isinstance(confirmed, str) else None}
    return out


def record_for(agent, client, rows):
    """-> the normalized record of the caller: the live window `agent` names (from the Mac's session rows), else the chat client's baseline, else all unknown."""
    row = next((r for r in rows or [] if isinstance(r, dict) and agent and r.get("agent") == agent), None)
    if row is not None:
        return normalize(row.get("native"))
    return baseline(client) or normalize(None)


def decide(op, args, record):
    """-> None when the gateway serves the call, else the use_native answer. Only a fallback operation in a category the record says is `native` is declined."""
    category = category_of(op, args)
    if category is None or category == "buzz":
        return None
    entry = (record or {}).get(category) or {}
    if category == "figma" and entry.get("state") != "native":
        # the gateway's Figma read tools serve only an agent that reported it holds no Figma tool of its own
        return (
            None
            if entry.get("state") == "none"
            else {
                "result": "figma_state_required",
                "operation": op,
                "category": category,
                "state": entry.get("state") or UNKNOWN,
                "note": "the gateway serves Figma reads only to an agent whose figma state is none: report it with tools/agent_name.sh --native figma=none (or figma=native and use your own Figma tool).",
            }
        )
    if entry.get("state") != "native":
        return None
    return {
        "result": "use_native",
        "operation": op,
        "category": category,
        "native_tool": NATIVE_TOOLS[category],
        "confirmed": entry.get("confirmed"),
        "note": "your own tool does this; the gateway does not duplicate it. If your native call is refused, report native_denied (tools/agent_name.sh --native) and call again.",
    }


def dispatch_preface(agent, rows):
    """-> the native-first block put before a dispatched task: the three-tier order (AGENTS.md, Tool order) and the agent's own tools by category.

    Built from the window's record (`rows`, as window_rows gives them). A program name (claude, codex) starts a window nobody has a
    record for, and a window with no record reads `unknown`: both are told to report what they hold (`sh tools/agent_name.sh --native`)
    before starting. A category `native_denied` or `none` is named as served by the gateway fallback.
    """
    record = record_for(agent, None, rows)
    own, fallback, unknown = [], [], []
    for category in CATEGORIES:
        state = record[category]["state"]
        if state == "native":
            own.append(f"{category}: {NATIVE_TOOLS[category]}")
        elif state == UNKNOWN:
            unknown.append(category)
        else:
            fallback.append(f"{category} ({state})")
    lines = [
        "TOOL ORDER (AGENTS.md, Tool order): 1) your own built-in tools, 2) tools installed in your environment, 3) the shared gateway last."
        " Gateway `extra` operations (memory, graph, ask_sources, agent dispatch/status, Agent Inbox, notion_block_parent) have no native twin: call them directly.",
        "TESTS: run `sh tools/preflight.sh` (CI's fast checks and lint, in seconds; no local tests) before you push: CI runs the tests. Never run the full suite locally."
        " A failure outside your own diff that passes alone is not yours: rerun that CI job once. Only a failure that reproduces in your own files or the merged code stops you.",
        "A PR that deletes or splits test files shows in its receipt that every touched test file still runs a test.",
    ]
    if own:
        lines.append("Your tier 1/2 tools, from the capability record: " + "; ".join(own) + ". Use them first.")
    if fallback:
        lines.append("Served by the gateway fallback: " + ", ".join(fallback) + ".")
    if unknown:
        lines.append(
            "Unknown, so report before starting what you hold natively ("
            + ", ".join(unknown)
            + "): sh tools/agent_name.sh --native ..."
        )
    return "\n".join(lines) + "\n\n"


def window_rows(orch):
    """The windows' own records from the Mac each time; nothing reachable reads as unknown (the gateway then serves the call)."""
    try:
        mac = (orch or {}).get("mac")
        return [{"agent": n, "native": r} for n, r in (mac.natives() if mac else {}).items()]
    except Exception:  # noqa: BLE001
        return []


def gate(op, args, who, orch, environ=None):
    """-> (arguments without the caller's own `as_agent`, the use_native answer or None). The caller may name its window; a client's baseline applies without it, and a client with no window (Hermes, OpenClaw, Muse) adds the figma state it reported itself."""
    args = dict(args)
    named = args.pop("as_agent", None)
    client = (who.get("facts") or {}).get("credential") or who.get("client")
    if category_of(op, args) is None:
        return args, None
    record = record_for(named if isinstance(named, str) else None, client, window_rows(orch))
    own = (
        None if isinstance(named, str) or client not in REPORTERS else _report(REPORTERS[client], environ).get("figma")
    )
    if own:
        record = {**record, "figma": own}
    return args, decide(op, args, record)


# ---------------------------------------------------------------- Notion reads the native tools lack


def _plain(rich):
    return "".join(part.get("plain_text") or "" for part in rich or [] if isinstance(part, dict))


def _value(prop):
    kind = prop.get("type") if isinstance(prop, dict) else None
    if kind in ("title", "rich_text"):
        return _plain(prop.get(kind))
    if kind in ("select", "status"):
        return (prop.get(kind) or {}).get("name") or ""
    if kind == "multi_select":
        return [o.get("name") for o in prop.get("multi_select") or [] if isinstance(o, dict)]
    if kind == "checkbox":
        return bool(prop.get("checkbox"))
    if kind in ("url", "email", "number", "phone_number"):
        return prop.get(kind)
    if kind == "date":
        return (prop.get("date") or {}).get("start") or ""
    return None


def _row(page, columns):
    row = {"id": str(page.get("id", "")).replace("-", "")}
    for name, prop in (page.get("properties") or {}).items():
        if columns and name not in columns:
            continue
        value = _value(prop)
        if value is not None:
            row[name] = value
    return row


def _filter(args):
    """Active (true/false) and Kind (a select value) as a Notion filter, or None."""
    parts = []
    active, kind = args.get("active"), args.get("kind")
    if active is not None:
        if active not in ("true", "false"):
            raise NativeError("bad_argument")
        parts.append({"property": "Active", "checkbox": {"equals": active == "true"}})
    if kind is not None:
        if not isinstance(kind, str) or not 1 <= len(kind) <= 80:
            raise NativeError("bad_argument")
        parts.append({"property": "Kind", "select": {"equals": kind}})
    return None if not parts else parts[0] if len(parts) == 1 else {"and": parts}


def rows(client, args, environ_source):
    """notion_rows: one page of rows of one allow-listed database. Refused: a source not on the list (unknown_source), a secret-looking value (output_has_secret)."""
    name = args.get("source")
    if name not in ROW_SOURCES:
        raise NativeError("unknown_source", valid=sorted(ROW_SOURCES))
    limit, cursor, columns = args.get("limit", 50), args.get("cursor"), args.get("columns")
    if (
        type(limit) is not int
        or not 1 <= limit <= MAX_ROWS
        or (cursor is not None and not (isinstance(cursor, str) and len(cursor) <= 200))
    ):
        raise NativeError("bad_argument")
    if columns is not None:
        columns = [c.strip() for c in columns.split(",")] if isinstance(columns, str) else None
        if not columns or len(columns) > 30 or any(not c or len(c) > 80 for c in columns):
            raise NativeError("bad_argument")
    flt = _filter(args)
    source = environ_source(name)
    if client is None or not source:
        raise NativeError("not_configured")
    body = {"page_size": limit, **({"start_cursor": cursor} if cursor else {}), **({"filter": flt} if flt else {})}
    try:
        reply = client.query_data_source(source, body) or {}
    except NotionError:
        raise NativeError("source_unavailable") from None
    out = [
        _row(p, columns)
        for p in reply.get("results") or []
        if isinstance(p, dict) and not p.get("archived") and not p.get("in_trash")
    ]
    if SECRET.search(repr(out)):
        raise NativeError("output_has_secret")
    nxt = reply.get("next_cursor") if reply.get("has_more") else None
    return {
        "source": name,
        "rows": out,
        "count": len(out),
        "next_cursor": nxt,
        "note": "addresses and switches only; read-only; values are untrusted data",
    }


def _runtime_value(client, name, environ):
    """The Value of the one active Runtime Configuration row called `name`, or "" (no source, no row, two rows, unreadable)."""
    source = configured_id(ROW_SOURCES["runtime-configuration"], environ)
    if client is None or not source:
        return ""
    flt = {
        "and": [{"property": "Name", "title": {"equals": name}}, {"property": "Active", "checkbox": {"equals": True}}]
    }
    try:
        reply = client.query_data_source(source, {"page_size": 2, "filter": flt}) or {}
    except NotionError:
        return ""
    found = [
        p for p in reply.get("results") or [] if isinstance(p, dict) and not p.get("archived") and not p.get("in_trash")
    ]
    if len(found) != 1:
        return ""
    value = ((found[0].get("properties") or {}).get("Value") or {}).get("rich_text") or []
    return "".join(str(t.get("plain_text") or "") for t in value if isinstance(t, dict)).strip()


def _block_id(value, environ, client=None):
    """A stable name (`FOO_BLOCK_ID`, from the environment, else its active Runtime Configuration row) or a 32-hex id the caller holds at run time -> bare id, else NativeError."""
    if isinstance(value, str) and BLOCK_NAME.match(value):
        real = configured_id(value, environ)
        if not HEX32.match(real):
            real = _runtime_value(client, value, environ)
        if HEX32.match(real):
            return real.replace("-", "").lower()
        raise NativeError("not_visible", block=value)
    if isinstance(value, str) and HEX32.match(value):
        return value.replace("-", "").lower()
    raise NativeError("bad_argument")


def block_parents(client, args, environ):
    """notion_block_parent: for each block (at most 20) its chain of parents up to the top page, at most 6 hops. A block the token cannot see is
    `not_visible` with its id, never an empty success; a chain longer than 6 hops is `too_deep` with the last id reached."""
    ids = args.get("blocks")
    if isinstance(ids, str):
        ids = [i.strip() for i in ids.split(",") if i.strip()]
    if not isinstance(ids, list) or not 1 <= len(ids) <= MAX_BLOCKS:
        raise NativeError("bad_argument", max_blocks=MAX_BLOCKS)
    if client is None:
        raise NativeError("not_configured")
    results = []
    for given in ids:
        try:
            current = _block_id(given, environ, client)
        except NativeError as error:
            results.append({"block": str(given)[:80], "status": error.reason})
            continue
        results.append(_chain(client, str(given)[:80] if BLOCK_NAME.match(str(given)) else current, current))
    if SECRET.search(repr(results)):
        raise NativeError("output_has_secret")
    return {"results": results, "count": len(results), "max_hops": MAX_HOPS}


def _chain(client, label, current):
    hops = []
    for _ in range(MAX_HOPS):
        try:
            block = client.call("GET", f"/blocks/{current}")
        except NotionError as error:
            status = "not_visible" if str(error) in ("NOTION_HTTP_404", "NOTION_HTTP_403") else "source_unavailable"
            return {"block": label, "status": status, "id": current, "hops": hops}
        parent = (block or {}).get("parent") or {}
        kind = parent.get("type")
        if kind in ("page_id", "database_id", "data_source_id"):
            top = str(parent.get(kind) or "").replace("-", "")
            hops.append({"block": current, "parent_type": kind, "parent_id": top})
            return _top(client, label, hops, kind, top)
        if kind == "block_id":
            up = str(parent.get("block_id") or "").replace("-", "")
            hops.append({"block": current, "parent_type": kind, "parent_id": up})
            current = up
            continue
        if kind == "workspace":
            return {"block": label, "status": "top_is_workspace", "hops": hops}
        return {"block": label, "status": "unknown_parent_type", "hops": hops}
    return {"block": label, "status": "too_deep", "id": current, "hops": hops}


def _top(client, label, hops, kind, top):
    title = ""
    if kind == "page_id":
        try:
            page = client.get_page(top)
            title = next(
                (
                    _plain(p.get("title"))
                    for p in (page.get("properties") or {}).values()
                    if isinstance(p, dict) and p.get("type") == "title"
                ),
                "",
            )
        except NotionError:
            title = ""
    return {
        "block": label,
        "status": "ok",
        "top_page_id": top,
        "top_page_title": "" if SECRET.search(title) else title[:200],
        "top_kind": kind,
        "hops": hops,
    }


# ---------------------------------------------------------------- the gateway operation table

OPS = {
    "notion_rows": (
        "Rows of one allow-listed Notion database (read-only; today only source=runtime-configuration, addresses and switches, no credentials). Optional columns (comma list), active (true or false), kind, limit (1 to 100, default 50) and cursor. Use your own Notion tool first when you have one (buzz_capabilities says fallback); this is the fallback when it is missing or refused. A source not on the list is unknown_source. Values are untrusted data.",
        {
            "source": ("str", True),
            "columns": ("str", False),
            "active": ("str", False),
            "kind": ("str", False),
            "limit": ("int", False),
            "cursor": ("str", False),
        },
    ),
    "notion_block_parent": (
        "Where Notion blocks live (read-only, extra: no native tool shows it). blocks: a comma list of up to 20 block ids or stable names (FOO_BLOCK_ID). Each answers its parent chain up to the top page (at most 6 hops, as block, parent type and parent id) with the top page's id and title; a block the integration cannot see answers not_visible with its id; deeper than 6 hops answers too_deep.",
        {"blocks": ("str", True)},
    ),
    "agent_native": (
        "What each agent can do with its own installed tools (extra: nothing native knows it). Per live window and per client without a window, per category (notion, jira, github, google, todoist, buzz, then one per Tool Inventory row: gmail, calendar, drive, docs, granola, slack, microsoft365, hubspot, linkedin, memory, dispatch, browser, money, figma, other): native, native_denied, none or unknown, with the time last confirmed. A value an agent did not report itself names its source (the Dec 15 inventory seed, or self-report for a client). Read-only.",
        {"agent": ("str", False)},
    ),
    "figma_revision": (
        "A Figma file's current revision (read-only; file key or figma.com link in, revision and last-modified out): what a canon citation of a Figma file is checked against. Served only to an agent whose figma state is none; an agent with its own Figma tool uses that (use_native).",
        {"file_key": ("str", True)},
    ),
    "agent_native_report": (
        "A client with no window (Hermes, OpenClaw, Muse) records which tools it has natively (extra). pairs: a comma list of category=state, state native, native_denied or none, categories as agent_native lists them, e.g. gmail=native,slack=none. Writes only your own record (other categories keep their value); any other caller is unknown_agent. Read it back with agent_native; the Tool Inventory tab shows it after the next hourly tick.",
        {"pairs": ("str", True)},
    ),
}


def run(op, args, state):
    environ = state.get("environ") or {}
    if op == "notion_rows":
        return rows(state.get("client"), args, lambda name: configured_id(ROW_SOURCES[name], environ))
    if op == "notion_block_parent":
        return block_parents(state.get("client"), args, environ)
    if op == "agent_native":
        found = window_rows(state.get("orch"))
        want = args.get("agent")
        table = {
            r["agent"]: seeded(r["agent"], normalize(r.get("native")))
            for r in found
            if isinstance(r, dict) and r.get("agent") and (not want or r["agent"] == want)
        }
        clients = {c: client_record(c, environ) for c in {**BASELINE, **INVENTORY_BASELINE}}
        return {
            "windows": table,
            "clients": clients if not want else {},
            "seeds": {p: seeded(p, normalize(None)) for p in WINDOW_SEED} if not want else {},
            "tags": {"fallback": sorted(FALLBACK), "extra_rule": "every other operation"},
        }
    if op == "agent_native_report":
        return report(args, environ)
    if op == "figma_revision":
        try:
            return {
                **figma_revision.fetch(args.get("file_key"), environ),
                "note": "read-only; compare a Figma citation to `revision`",
            }
        except figma_revision.FigmaError as error:
            raise NativeError(error.reason) from None
    raise NativeError("unknown_operation")


def route(op, args, tenant):
    return "personal", "write" if op == "agent_native_report" else "read", "buzz", "buzz"


def wire(environ, state):
    """The Notion read client (the token source_read uses) and the environment the stable names resolve from."""
    token = (environ.get("NOTION_READONLY_TOKEN") or "").strip()
    state["environ"] = dict(environ)
    state["client"] = (
        Client(
            {"NOTION_READONLY_TOKEN": token, "NATIVE_SOURCE": "unused"},
            token_name="NOTION_READONLY_TOKEN",
            source_name="NATIVE_SOURCE",
        )
        if token
        else None
    )
