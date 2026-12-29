"""The link to the V8 brain (life-os-v8, `brain/`): its four read-only tools run inside this gateway, with the logins it has.

V8 decides nothing about access. `Host.scope` works out the caller's workspaces from the live grants on every call: a grant
of `brain_find` in a tenant is the right to read that workspace. The code comes in the release under vendor/, at the commit
and hashes pinned in deploy/buzz-mcp/v8-release.txt; without it the tools say unavailable and the gateway starts."""

import base64
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from lifeos.platform import drive_text, google_read, memory_honcho
from lifeos.platform.clock import CT
from lifeos.platform.gate import authorization_gate, mcp_access
from lifeos.platform.graph import graph_aura, graph_connected, graph_workspace as gw
from lifeos.platform.notion.notion_adapter import Client

TENANT = {"personal": "Personal", "bytalos": "Bytalos", "tgp": "TGP"}
GRANT = "brain_find"
STATE = {}
QUERY = re.compile(r"/data_sources/[0-9a-f-]{32,36}/query")
NOT_A_READ = re.compile(
    r"\b(?:CREATE|MERGE|SET|DELETE|DETACH|REMOVE|DROP|FOREACH|INSERT)\b|\bCALL\s*[\w{(]|\bLOAD\s+CSV\b", re.IGNORECASE
)
MAX_FILE = 200_000  # characters of one file
OPS = {
    row["name"]: (row["summary"], {k: (v["type"], v["required"]) for k, v in row["parameters"].items()})
    for row in json.loads((Path(__file__).parents[1] / "buzz" / "gateway_ops.json").read_text())["operations"]
    if row["name"].startswith("brain_")
}


class BrainError(ValueError):
    def __init__(self, reason, **detail):
        super().__init__(reason)
        self.reason, self.detail = reason, detail


def plain_reads(statements):
    """V8's fixed graph statements, each one a plain read; one that is not stops the brain, whatever V8 says it is."""
    if any(not s.startswith("MATCH ") or NOT_A_READ.search(s) for s in statements):
        raise BrainError("access_denied")
    return frozenset(statements)


def v8():
    """The `brain` package of the release, or ImportError."""
    vendor = str(Path(__file__).resolve().parents[2] / "vendor")
    if vendor not in sys.path and Path(vendor).is_dir():
        sys.path.append(vendor)
    import brain.server

    return brain


def scope(caller, access=mcp_access.load, now=None):
    """-> the workspaces of this caller by its live grants; empty for an unknown one."""
    now = now or datetime.now(timezone.utc)
    held = access()
    for facts in ({"credential": caller}, {"oauth_client": caller}):
        try:
            client = mcp_access.identify(held, "http", facts)
        except mcp_access.AccessError:
            continue
        return frozenset(
            TENANT[g.tenant]
            for g in held.grants
            if g.tenant in authorization_gate.TENANTS
            and g.principal == mcp_access.principal_id(client, g.tenant)
            and (g.tool, g.revoked, g.pages) == (GRANT, False, None)
            and "read" in g.actions
            and g.expires > now
        )
    return frozenset()


def local(stamp):
    """Google's time as Chicago "YYYY-MM-DD 09:00 AM"; the date of a whole day stays a date."""
    if not stamp or len(stamp) == 10:
        return stamp or ""
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(CT).strftime("%Y-%m-%d %I:%M %p")


def whole_file(google, account, file_id):
    """One Drive file as text, with the reader's own screening: barred files stay closed, private lines are left out."""
    if not isinstance(file_id, str) or not google_read.ID.match(file_id):
        raise google_read.GoogleError("bad_id")
    quoted = urllib.parse.quote(file_id)
    meta = google._get(account, "drive", f"{google_read.DRIVE}/{quoted}?fields=id,name,mimeType,modifiedTime,size")
    if drive_text.barred(meta.get("name")):
        raise google_read.GoogleError("not_found")
    text = google._drive_text(account, quoted, meta.get("mimeType", ""), google_read.FIND_BYTES)[0]
    return {
        "title": drive_text.safe(meta.get("name")),
        "edited": meta.get("modifiedTime"),
        "text": (text or "")[:MAX_FILE],
    }


class Readers:
    """The reads both the gateway and the refresh job give the brain. Every one is a read; nothing else is let through."""

    def __init__(self, notion_token, google, jira, opener=urllib.request.urlopen):
        self._notion = Client(
            {"NOTION_READONLY_TOKEN": notion_token}, token_name="NOTION_READONLY_TOKEN", allow_missing_source=True
        )
        self._google, self._jira, self._opener = {"creds": google}, jira, opener

    def notion(self, path, body=None):
        path = "/" + path.removeprefix("/v1").lstrip("/")
        if body is not None and path != "/search" and not QUERY.fullmatch(path):
            raise BrainError("access_denied")
        return self._notion.call("GET" if body is None else "POST", path, body)

    def drive(self, file_id):
        for account in ("personal", "bytalos"):
            try:
                found = whole_file(self._client(), account, file_id)
            except google_read.GoogleError:
                continue
            if found["text"]:
                return found
        raise BrainError("source_unavailable")

    def _client(self):
        return google_read.Google(self._google["creds"], kept=self._google.setdefault("kept", {}))

    def jira(self, path, params):
        base, login = self._jira
        if not path.startswith("/rest/api/3/") or ".." in path or not base.startswith("https://"):
            raise BrainError("access_denied")
        request = urllib.request.Request(
            f"{base.rstrip('/')}{path}?{urllib.parse.urlencode(params)}",
            headers={"Authorization": login, "Accept": "application/json"},
            method="GET",
        )
        with self._opener(request, timeout=20) as reply:
            return json.loads(reply.read(8_000_000))

    def today(self):
        return datetime.now(CT).date().isoformat()


class Host(Readers):
    """What V8's contract asks of the gateway (brain/contract.py, Host)."""

    def __init__(self, environ, statements, refused, **kw):
        login = [
            (environ.get("NEO4J_AURA_FREE_URI") or "").strip(),
            (environ.get("NEO4J_AURA_FREE_USERNAME") or "").strip(),
            (environ.get("NEO4J_AURA_FREE_PASSWORD") or "").strip(),
        ]
        super().__init__(
            (environ.get("NOTION_READONLY_TOKEN") or "").strip(),
            google_read.creds_from_env(environ),
            jira_login(environ.get("JIRA_BASE_URL"), environ.get("JIRA_EMAIL"), environ.get("JIRA_API_TOKEN")),
            **kw,
        )
        driver = graph_aura.HttpDriver(*login, read_only=True, timeout=20)
        driver._allowed = plain_reads(statements)
        self._run, self._refused = gw.AuraArea(driver).run, refused
        self._embed, self._folder = graph_connected.Embedder(), (environ.get("STATE_DIRECTORY") or "").split(":")[0]
        self._honcho = memory_honcho.client_from_env(environ)

    def scope(self, caller):
        found = scope(caller)
        if not found:
            raise self._refused("NOT_ALLOWED")
        return found

    def aura(self, statement, **params):
        return self._run(statement, "READ", **params)

    def embed(self, text, query):
        return self._embed(text, query)

    def sections(self):
        return os.path.join(self._folder, "notion-search.db")

    def state_dir(self):
        path = os.path.join(self._folder, "brain")
        os.makedirs(path, mode=0o700, exist_ok=True)
        return path

    def calendar(self, start, end):
        """The events of whole Chicago days, `end` included, of both accounts; who else is in them by name only."""
        low = datetime.fromisoformat(start).replace(tzinfo=CT)
        high = datetime.fromisoformat(end).replace(tzinfo=CT) + timedelta(days=1)
        out = []
        for account in ("personal", "bytalos"):
            google, page = self._client(), None
            while True:
                got = google.calendar_events(
                    account, low.isoformat(), high.isoformat(), page_token=page, include_attendees="with_words"
                )
                out += [
                    {
                        "title": e["summary"] or "",
                        "start": local(e["start"]),
                        "end": local(e["end"]),
                        "where": e["location"] or "",
                        "people": [a["name"] for a in e.get("attendees") or [] if a.get("name")],
                        "ws": TENANT[account],
                    }
                    for e in got["results"]
                    if e["status"] != "cancelled"
                ]
                page = got["next_page_token"]
                if not page:
                    break
        return out

    def memory(self, caller, what):
        if "Personal" not in self.scope(caller) or self._honcho is None:
            return []
        return [
            {"text": m["text"], "source": "memory", "day": m["stored_at_ct"], "id": m["id"]}
            for m in memory_honcho.live_texts(self._honcho, what)
        ]


def jira_login(base, email, token):
    pair = f"{(email or '').strip()}:{(token or '').strip()}"
    return (base or "").strip(), "Basic " + base64.b64encode(pair.encode()).decode()


def route(op, args, tenant):
    return "personal", "read", "buzz", "buzz"


def wire(environ, state=STATE):
    """Start the brain when the release holds it and its tools are the ones registered here. Off with BRAIN=off."""
    state.pop("server", None)
    if (environ.get("BRAIN") or "").strip().lower() == "off":
        return
    try:
        brain = v8()
        if {k: v[1] for k, v in brain.contract.TOOLS.items()} != {k: v[1] for k, v in OPS.items()}:
            return
        brain.server.wire(Host(environ, brain.contract.STATEMENTS, brain.contract.Refused))
        state["server"] = brain.server
    except Exception:  # noqa: BLE001  the gateway starts without it and the tools say unavailable
        return


def run(op, args, state):
    server = state.get("server")
    if server is None:
        raise BrainError("source_unavailable")
    return server.run(op, args)
