"""The adapter that puts authorization_gate.execute in front of every LIFE OS MCP tool call.

Identity comes from a trusted fact only: the OAuth client a verified token names, or the OS user of the stdio server
process. `clients` in mcp_access.json map one fact to one client id; no match or two matches refuses. Every failure is
a fixed code and refuses."""

import hashlib
import hmac
import functools
import json
import os
import re
import pwd
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from lifeos.platform import capability_catalog
from lifeos.platform.gate import access_policy, authorization_gate as G

FILE = Path(__file__).parents[1].joinpath("mcp_access.json")
CATALOG = Path(__file__).parents[1].joinpath("capability_catalog.json")


WRITERS = {
    "muse": (True, False),
    "openclaw": (True, False),
    "mac-claude-code": (True, False),
    "oracle-claude-code": (True, False),
    "codex": (True, False),
    "claude-code-web": (True, False),
}
CRED_ID = re.compile(r"^[a-z][a-z0-9-]{2,31}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
CRED_SECRET = re.compile(r"^[A-Za-z0-9_-]{43,86}$")
_DUMMY = hashlib.sha256(b"no-such-credential").hexdigest()


class AccessError(ValueError):
    """A fixed code only: governance_unavailable, identity_unknown, identity_ambiguous, unknown_tool,
    unknown_tenant."""


PAGE_HASH = re.compile(
    r"^[0-9a-f]{64}$"
)  # sha256 of a Notion page id (32 hex, no dashes): the public repo holds no page id


def _pages(value):
    """A grant's optional page scope: absent -> None (no limit); else a non-empty list of sha256 digests of Notion page ids."""
    if value is None:
        return None
    if not isinstance(value, list) or not value or not all(isinstance(v, str) and PAGE_HASH.match(v) for v in value):
        raise ValueError("bad_pages")
    return tuple(value)


def page_allowed(access, principal, tool, arguments):
    """False when every live grant of this principal for `tool` is page-scoped and the call does not name one of those
    pages (a Notion `page_id`, dashes ignored, plain read). A principal with any unscoped grant is not limited."""
    mine = [g for g in access.grants if g.principal == principal and g.tool == tool and not g.revoked]
    if not mine or any(g.pages is None for g in mine):
        return True
    args = arguments if isinstance(arguments, dict) else {}
    page = args.get("page_id")
    key = page.replace("-", "").lower() if isinstance(page, str) else None
    return (
        args.get("source") == "notion"
        and args.get("view") in (None, "")
        and key is not None
        and any(hashlib.sha256(key.encode()).hexdigest() in g.pages for g in mine)
    )


def _grant(row):
    return G.Grant(
        id=row["id"],
        principal=row["principal"],
        tenant=row["tenant"],
        account=row["account"],
        tool=row["tool"],
        purpose=row["purpose"],
        actions=tuple(row["actions"]),
        credential_ref=row["credential_ref"],
        expires=datetime.fromisoformat(row["expires"] if "T" in row["expires"] else row["expires"] + "T23:59:59+00:00"),
        revoked=row["revoked"] is True,
        pages=_pages(row.get("pages")),
    )


def load(text=None, catalog_text=None):
    """-> the clients, grants, access policy, catalog, tool purposes and community tenants. Both files are read at every
    call, so a change counts at once; the same two texts are checked and parsed once, which took most of the time of a
    question that asks for ten rights."""
    try:
        texts = (
            FILE.read_text() if text is None else text,
            CATALOG.read_text() if catalog_text is None else catalog_text,
        )
    except Exception:  # noqa: BLE001  a fixed code only
        raise AccessError("governance_unavailable") from None
    return SimpleNamespace(from_file=text is None and catalog_text is None, **vars(_parsed(*texts)))


@functools.lru_cache(maxsize=2)
def _parsed(text, catalog_text):
    try:
        doc = json.loads(text)
        catalog = capability_catalog.load(catalog_text)
        policy = access_policy.load(json.dumps(doc["policy"]))
        if G.SECRET.search(json.dumps({k: v for k, v in doc.items() if k != "note"})):
            raise ValueError("secret_in_data")
        if doc["version"] != 1 or any(
            not isinstance(c["facts"], dict)
            or not c["facts"]
            or not all(isinstance(v, str) and v for v in c["facts"].values())
            for c in doc["clients"]
        ):
            raise ValueError("bad_shape")
        creds = tuple(doc.get("credentials", ()))
        if any(
            not CRED_ID.match(c["id"])
            or not HEX64.match(c["sha256"])
            or c.get("revoked") not in (True, False)
            or datetime.fromisoformat(c["expires"]) is None
            or not isinstance(c["communities"], list)
            or c["buzz_identity"] not in (None, "claude", "chatgpt", "muse", "openclaw", "claude-code", "codex")
            or c.get("write", False) not in WRITERS.get(c["id"], (False,))
            for c in creds
        ) or len({c["id"] for c in creds}) != len(creds):
            raise ValueError("bad_credentials")
        return SimpleNamespace(
            credentials=creds,
            clients=tuple(doc["clients"]),
            grants=tuple(_grant(g) for g in doc["grants"]),
            policy=policy,
            catalog=catalog,
            purpose=dict(doc["tool_purpose"]),
            communities=dict(doc["communities"]),
        )
    except Exception:  # noqa: BLE001  a fixed code only
        raise AccessError("governance_unavailable") from None


def verify_credential(access, header, now=None):
    """A scoped `lm1.<id>.<secret>` bearer credential -> its credential row."""
    parts = header[len("Bearer ") :].split(".") if isinstance(header, str) and header.startswith("Bearer lm1.") else []
    ok = len(parts) == 3 and parts[0] == "lm1" and bool(CRED_ID.match(parts[1])) and bool(CRED_SECRET.match(parts[2]))
    row = next((c for c in access.credentials if ok and c["id"] == parts[1]), None)
    digest = hashlib.sha256(parts[2].encode()).hexdigest() if ok else _DUMMY
    match = hmac.compare_digest(digest, row["sha256"] if row else _DUMMY)
    live = (
        row is not None
        and row["revoked"] is False
        and datetime.fromisoformat(row["expires"] + "T23:59:59+00:00") > (now or datetime.now(timezone.utc))
    )
    if not (ok and match and live and row is not None):
        raise AccessError("invalid_credential")
    return row


# A tool with no grant of its own -> the grant it needs instead, and the only clients that may have it. For anyone else,
# and while it is in OFF (its switch, set by the tool's own wire), it is not listed and a call is refused.
BORROWED = {"graph_see": ("ask_sources", ("claude-chat", "chatgpt-chat"))}
OFF = set()


def _borrows(tool, client):
    return tool not in OFF and client["id"] in BORROWED[tool][1]


def granted_tools(access, client, now=None):
    """The gate tool names this client holds a live grant for in any tenant (what its tools/list may show)."""
    now = now or datetime.now(timezone.utc)
    principals = {principal_id(client, t) for t in G.TENANTS}
    held = {g.tool for g in access.grants if g.principal in principals and not g.revoked and g.expires > now}
    return held | {tool for tool, (grant, _) in BORROWED.items() if grant in held and _borrows(tool, client)}


def valid_operations(who, tool, read, routes, publish, disabled, access=None):
    """The operations of the Buzz tool `tool` this caller may use, for an unknown_operation answer; any problem
    lists nothing."""
    try:
        allowed = granted_tools(
            access or load(),
            identify(access or load(), "http", who.get("facts") or {"oauth_client": who.get("client")}),
        )
        if tool == "buzz_publish":
            return sorted(op for op in publish if "buzz_publish" in allowed and op not in disabled)
        return sorted(op for op in read if (op in allowed if op in routes else "buzz_read" in allowed))
    except Exception:  # noqa: BLE001  a fixed answer only
        return []


def brief(text, limit=64):
    """The capability summary: the first sentence, at most `limit` characters."""
    first = text.split(". ", 1)[0].rstrip(".")
    if len(text) <= limit:
        return text
    return first if len(first) <= limit else first[: limit - 1].rsplit(" ", 1)[0].rstrip(",;:") + "\u2026"


def capabilities_for_client(reply, who, access, limited, response_max):
    """Grant-aware availability, without modifying the permanent MCP tool schema."""
    try:
        a = access or load()
        client = identify(a, "http", who.get("facts") or {"oauth_client": who.get("client")})
        granted = granted_tools(a, client)
    except Exception:  # noqa:
        granted = set()
    payload = json.loads(reply["result"]["content"][0]["text"])
    read = payload.get("data", {}).get("read", {})
    for operation in limited:
        entry = read.get(operation)
        if operation in BORROWED and operation not in granted:
            read.pop(operation, None)
        elif isinstance(entry, str) and operation not in granted and " | unavailable: " not in entry:
            read[operation] = entry + " | unavailable: no_grant"
    result = json.dumps(payload, separators=(",", ":"))
    if len(result) > response_max:
        return {
            **reply,
            "result": {"content": [{"type": "text", "text": '{"error":"response_too_large"}'}], "isError": True},
        }
    return {**reply, "result": {**reply["result"], "content": [{"type": "text", "text": result}]}}


def stdio_facts():
    """The one trusted fact of a stdio server: the OS user it runs as, from the kernel."""
    return {"os_user": pwd.getpwuid(os.getuid()).pw_name}


def identify(access, transport, facts):
    """-> the one client row whose transport and every fact match; AccessError identity_unknown or identity_ambiguous
    otherwise."""
    rows = [
        c
        for c in access.clients
        if c["transport"] == transport and all(facts.get(k) == v for k, v in c["facts"].items())
    ]
    if not rows:
        raise AccessError("identity_unknown")
    if len(rows) > 1:
        raise AccessError("identity_ambiguous")
    return rows[0]


def principal_id(client, tenant):
    """The catalog principal of one client in one tenant: the client id for personal, `<id>-<tenant>` otherwise."""
    if tenant not in G.TENANTS:
        raise AccessError("unknown_tenant")
    return client["id"] if tenant == "personal" else f'{client["id"]}-{tenant}'


PREGRANT = (
    "gmail_search",
    "gmail_read",
    "gmail_headers",
    "drive_search",
    "drive_read",
    "calendar_list",
    "calendar_events",
    "gmail_draft_create",
    "gmail_label_modify",
    "drive_file_create",
    "drive_file_update",
    "calendar_event_create",
    "calendar_event_update",
    "notion_write",
    "notion_search",
    "chatgpt_trigger",
)


def call(access, client, tenant, tool, action, account, service, effect, audit, now=None, arguments=None):
    if tool in BORROWED:
        if not _borrows(tool, client):
            raise AccessError("unknown_tool")
        tool = BORROWED[tool][0]
    purpose = access.purpose.get(tool)
    if purpose is None:
        raise AccessError("unknown_tool")
    session = G.Session(principal_id(client, tenant), client["policy_key"], tenant, True)
    request = G.Request(tool, action, account, purpose, service, uuid.uuid4().hex[:16])
    if not page_allowed(access, session.principal, tool, arguments):
        audit(G._receipt(session, request, "deny", "page_not_granted", now or datetime.now(timezone.utc)))
        return G.Outcome("deny", "page_not_granted")
    out = G.execute(
        session,
        request,
        access.catalog,
        access.policy,
        access.grants,
        (),
        frozenset(),
        effect,
        audit,
        now or datetime.now(timezone.utc),
        pregrant_tools=PREGRANT,
    )
    if not (out.executed and action == "read"):
        return out
    # Output-time recheck: the same complete gate again just before output, on a fresh read of the access file when it
    # came from the file and a fresh clock, so a grant revoked or expired while the source answered gives no output.
    # The effect is not run again; only a refusal is receipted (the allow was already written).
    fresh = load() if getattr(access, "from_file", False) else access
    again = G.execute(
        session,
        request,
        fresh.catalog,
        fresh.policy,
        fresh.grants,
        (),
        frozenset(),
        lambda: None,
        lambda receipt: audit(receipt) if receipt.get("outcome") == "deny" else None,
        datetime.now(timezone.utc) if now is None else now,
        pregrant_tools=PREGRANT,
    )
    return out if again.executed else G.Outcome("deny", again.reason)


def operation_arguments(args):
    """The `arguments` of a buzz_read or buzz_publish call. Some clients send that object as a JSON string instead of an
    object (the schema says object); a string that parses to exactly one JSON object is taken as that object. Anything
    else is returned unchanged, so the argument check still refuses it."""
    value = args.get("arguments", {})
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            return value
        return parsed if isinstance(parsed, dict) else value
    return value


def arguments_shape(args):
    """A fixed word for what a call's `arguments` looked like (never its content), for a refused call's reply."""
    value = args.get("arguments")
    if value is None:
        return "missing"
    if isinstance(value, dict):
        return "object" if isinstance(value.get("workspace"), str) else "object_without_workspace"
    return "string" if isinstance(value, str) else "other"


def lift_flat(args, memory_ops):
    """A memory call, normalized: `community` is dropped (a memory call's tenant is its workspace, never a Buzz
    community), and when its operation fields arrive flat beside `operation` (no `arguments` object; some clients do
    this) they become its `arguments`. Any other call is returned unchanged."""
    if not isinstance(args, dict) or args.get("operation") not in memory_ops:
        return args
    if "arguments" in args:
        return {k: v for k, v in args.items() if k != "community"}
    extras = {k: v for k, v in args.items() if k not in ("operation", "community")}
    return {"operation": args["operation"], "arguments": extras} if extras else {"operation": args["operation"]}
