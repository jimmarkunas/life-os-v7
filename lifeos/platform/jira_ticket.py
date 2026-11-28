"""One read-only Jira lookup for the governed MCP: the ids of a ticket's status, blocking links and parent, never any text.

It sends one GET with a fixed path and a fixed list of fields to the Jira site the service already reads for dispatch checks,
and returns only the key, the status word, the keys it blocks and is blocked by, and the parent key, with provenance. A key
that is not a plain LIFE-n, a ticket that does not exist, or an unreadable site is a fixed refusal. It is the canonical source
the graph answers fall back to, behind its own grant."""

import base64
from datetime import datetime, timezone
import json
import re
import urllib.error
import urllib.parse
import urllib.request

from lifeos.platform import ct_stamp

TICKET = re.compile(r"^LIFE-[0-9]{1,6}$")
LINKED = re.compile(r"^[A-Z][A-Z0-9]{1,9}-[0-9]{1,7}$")
TENANT = {"Personal": "personal"}
FIELDS = "status,issuelinks,parent"
TIMEOUT = 10
OPS = {
    "jira_ticket": (
        "The canonical Jira record of one ticket as ids only: its key, status word, the tickets it blocks, the tickets that block it and its parent key; never any text. Read only, with provenance.",
        {"ticket": ("str", True), "workspace": ("str", False)},
    ),
}


class TicketError(ValueError):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def route(op, args, tenant):
    """-> (tenant, action, account, service) for the gate: Personal only, read only."""
    return TENANT.get(args.get("workspace", "Personal"), "unknown"), "read", "buzz", "buzz"


def reader(base, email, token, opener=urllib.request.urlopen):
    """-> fetch(key): the ids-only record, or raises TicketError (not_found, source_unavailable)."""
    auth = "Basic " + base64.b64encode(f"{email}:{token}".encode()).decode()

    def fetch(key):
        url = f"{base.rstrip('/')}/rest/api/3/issue/{urllib.parse.quote(key, safe='')}?fields={FIELDS}"
        request = urllib.request.Request(
            url, headers={"Authorization": auth, "Accept": "application/json"}, method="GET"
        )
        try:
            with opener(request, timeout=TIMEOUT) as reply:
                data = json.loads(reply.read(1_000_000))
        except urllib.error.HTTPError as error:
            raise TicketError("not_found" if error.code == 404 else "source_unavailable") from None
        except (OSError, ValueError):
            raise TicketError("source_unavailable") from None
        fields = data.get("fields") if isinstance(data, dict) else None
        status = ((fields or {}).get("status") or {}).get("name") if isinstance(fields, dict) else None
        if not isinstance(status, str) or not status or data.get("key") != key:
            raise TicketError("source_unavailable")
        blocks, blocked_by = set(), set()
        for link in fields.get("issuelinks") or []:
            if (link.get("type") or {}).get("name") != "Blocks":
                continue
            out, inward = (link.get("outwardIssue") or {}).get("key"), (link.get("inwardIssue") or {}).get("key")
            if isinstance(out, str) and LINKED.match(out):
                blocks.add(out)
            if isinstance(inward, str) and LINKED.match(inward):
                blocked_by.add(inward)
        parent = (fields.get("parent") or {}).get("key")
        return {
            "key": key,
            "status": status,
            "blocks": sorted(blocks),
            "blocked_by": sorted(blocked_by),
            "parent": parent if isinstance(parent, str) and LINKED.match(parent) else None,
        }

    return fetch


def run(op, args, state):
    """-> the record with its provenance, or raises TicketError(reason)."""
    if op not in OPS:
        raise TicketError("unknown_operation")
    if args.get("workspace", "Personal") not in TENANT:
        raise TicketError("invalid_argument")
    key = args.get("ticket")
    if not isinstance(key, str) or not TICKET.match(key):
        raise TicketError("invalid_argument")
    read = state.get("read")
    if read is None:
        raise TicketError("source_unavailable")
    now = state["now"]() if state.get("now") else datetime.now(timezone.utc)
    record = read(key)
    return {**record, "provenance": {"source": "jira", "key": key, "fetched_at": ct_stamp.stamp(now)}}


def wire(environ, state):
    """Fill the state from JIRA_BASE_URL (https), JIRA_EMAIL and JIRA_API_TOKEN; any missing leaves it unset."""
    base = (environ.get("JIRA_BASE_URL") or "").strip()
    email = (environ.get("JIRA_EMAIL") or "").strip()
    token = (environ.get("JIRA_API_TOKEN") or "").strip()
    if base.startswith("https://") and email and token and "\n" not in base + email + token:
        state["read"] = reader(base, email, token)
