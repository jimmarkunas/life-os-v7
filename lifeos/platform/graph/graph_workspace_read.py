"""Reads of the workspace graph: which workspaces a reader may see is settled before every single read.

A `Reader` holds who is signed in, never a list of workspaces. Each step works the list out again from that identity's live
grants, so an unknown reader, or one whose grant ended, is refused with nothing read. A request may name workspaces only
to see fewer. Build is a view of its own and is never mixed with the other three. No gateway tool uses this yet."""

from datetime import datetime, timezone

from lifeos.platform.gate import authorization_gate, mcp_access
from lifeos.platform.graph import graph_aura, graph_index as gi, graph_workspace as gw

TENANT = {"personal": "Personal", "bytalos": "Bytalos", "tgp": "TGP"}
TOOL = "ask_sources"  # the read grant of the graph today; nobody gains access through this module
MAX_ROWS, MAX_STEPS, MAX_HELD = 500, 6, 256

_RECORD = "{v}.ns = $ns AND {v}.ws IN $ws AND {v}.suppressed = false"
SEARCH = (
    f"MATCH (n:WsRecord) WHERE {_RECORD.format(v='n')} AND n.kind = $kind "
    "AND ($word = '' OR toLower(coalesce(n.name, '')) CONTAINS $word) RETURN properties(n) AS p ORDER BY n.id LIMIT $limit"
)
COUNT = (
    f"MATCH (n:WsRecord) WHERE {_RECORD.format(v='n')} AND n.kind = $kind RETURN n.ws AS ws, count(n) AS c ORDER BY ws"
)
# A link that only may be true (MAY_RELATE_TO) is never a step of a path.
STEP = (
    "MATCH (a:WsRecord)-[r]-(b:WsRecord) WHERE a.id IN $ids AND "
    + " AND ".join(_RECORD.format(v=v) for v in "abr")
    + " AND a.ws = r.ws AND b.ws = r.ws AND type(r) <> 'MAY_RELATE_TO' "
    "RETURN a.id AS at, r.id AS link, r.ws AS ws, b.id AS to ORDER BY link, at LIMIT $limit"
)
# The links of some records with where each comes from; the same walls as STEP, and a link that only may be true is left out.
LINKS = (
    "MATCH (a:WsRecord)-[r]-(b:WsRecord) WHERE a.id IN $ids AND "
    + " AND ".join(_RECORD.format(v=v) for v in "abr")
    + " AND a.ws = r.ws AND b.ws = r.ws AND type(r) <> 'MAY_RELATE_TO' "
    "RETURN type(r) AS type, startNode(r) = a AS out, r.id AS link, r.ws AS ws, r.source AS source, r.seen_on AS seen_on, "
    "r.true_from AS true_from, r.basis AS basis, r.confidence AS confidence, b.id AS to, b.kind AS kind, b.name AS name "
    "ORDER BY link LIMIT $limit"
)
LOAD = "MATCH (m:WsLoad {ns:$ns}) RETURN m.load AS load"
# What the briefing signals (graph_proactive) work on. A person or a meeting comes only through a link that is read here.
SIGNAL_KINDS = ("Commitment", "Task", "Project", "Goal")
TARGETS = ("notion:target-companies", "drive:target-companies")  # the source labels that make a company a target
_TIE = " AND ".join(_RECORD.format(v=v) for v in "arb") + " AND a.ws = r.ws AND b.ws = r.ws"
SIGNAL_LINKS = (
    f"MATCH (a:WsRecord)-[r]->(b:WsRecord) WHERE {_TIE} AND (type(r) IN ['PART_OF', 'SUPPORTS', 'OWES'] "
    "OR (type(r) = 'WORKS_AT' AND b.source IN $targets) OR (type(r) = 'ATTENDED' AND EXISTS { "
    f"MATCH (a)-[w:WORKS_AT]->(c:WsRecord) WHERE {_RECORD.format(v='w')} AND {_RECORD.format(v='c')} "
    "AND w.ws = a.ws AND c.ws = a.ws AND c.source IN $targets })) "
    "RETURN type(r) AS type, a.id AS src, b.id AS dst, r.ws AS ws, r.source AS source, r.source_version AS source_version, "
    "r.seen_on AS seen_on, r.true_until AS true_until, r.basis AS basis ORDER BY r.id LIMIT $limit"
)
SIGNAL_RECORDS = (
    f"MATCH (n:WsRecord) WHERE {_RECORD.format(v='n')} "
    "AND (n.kind IN $kinds OR n.id IN $ids OR (n.kind = 'Company' AND n.source IN $targets)) "
    "RETURN n.id AS id, n.kind AS kind, n.ws AS ws, n.key AS key, n.source AS source, n.source_version AS source_version, "
    "n.name AS name, n.status AS status, n.due AS due, n.due_basis AS due_basis, n.owed AS owed, n.quarter AS quarter "
    "ORDER BY n.id LIMIT $limit"
)
MAX_SIGNAL_ROWS = 5000
STATEMENTS = frozenset({SEARCH, COUNT, STEP, LINKS, LOAD, SIGNAL_LINKS, SIGNAL_RECORDS})


class Driver(graph_aura.HttpDriver):
    """The reader's transport: its own fixed reads and the database totals, and no other, so it cannot write. The list of
    the served graph (graph_aura) is not touched, so the gateway cannot send any of these."""

    def __init__(self, uri, user, password, **kw):
        super().__init__(uri, user, password, read_only=True, **kw)
        self._allowed = STATEMENTS | {gi.READ_TOTAL_NODES, gi.READ_TOTAL_RELS}


_HELD = {}  # (area, reader, workspaces, load, question) -> answer


class Reader:
    """One signed-in reader. `run(text, mode, **params)` sends a fixed statement; `transport` and `facts` are what the gateway
    trusts about the caller (never an argument of the call); `access` gives the grants as they are now."""

    def __init__(self, run, ns, transport, facts, want=None, build=False, access=mcp_access.load, now=None):
        self._run, self._ns, self._who = run, ns, (transport, dict(facts))
        self._want, self._build, self._access = None if want is None else frozenset(want), build, access
        self._now = now or (lambda: datetime.now(timezone.utc))

    def _scope(self):
        """-> (reader id, the allowed workspaces, never empty), or Refused before anything is read."""
        try:
            access = self._access()
            client = mcp_access.identify(access, *self._who)
        except mcp_access.AccessError:
            raise gi.Refused("READER_UNKNOWN") from None
        allowed = {
            TENANT[g.tenant]
            for g in access.grants
            if g.tenant in authorization_gate.TENANTS
            and g.principal == mcp_access.principal_id(client, g.tenant)
            and (g.tool, g.revoked, g.pages) == (TOOL, False, None)
            and "read" in g.actions
            and g.expires > self._now()
        }
        if self._build:  # questions about LIFE OS itself: for whoever may read Personal, as today
            allowed = set(gw.BUILD) if "Personal" in allowed else set()
        if self._want is not None:
            allowed &= self._want
        if not allowed:
            raise gi.Refused("NOT_ALLOWED")
        return client["id"], tuple(w for w in gw.WORKSPACES if w in allowed)

    def _read(self, text, scope, workspace_of, **params):
        rows = self._run(text, "READ", ns=self._ns, ws=list(scope), **params)
        if any(workspace_of(row) not in scope for row in rows):
            raise gi.Failed("ROW_OUTSIDE_SCOPE")  # the filter in the statement already keeps these out
        return rows

    def search(self, kind, text=""):
        """At most 500 records of one kind whose short name holds `text`; each says its workspace."""
        _, scope = self._scope()
        if kind not in gw.KINDS or not isinstance(text, str):
            raise gi.Refused("NODE_KIND_NOT_ALLOWED")
        rows = self._read(SEARCH, scope, lambda r: r["p"]["ws"], kind=kind, word=text.lower(), limit=MAX_ROWS)
        return [{k: v for k, v in r["p"].items() if k not in ("ns", "suppressed")} for r in rows]

    def count(self, kind):
        """{workspace: records}, filtered first and counted after that."""
        _, scope = self._scope()
        if kind not in gw.KINDS:
            raise gi.Refused("NODE_KIND_NOT_ALLOWED")
        rows = self._read(COUNT, scope, lambda r: r["ws"], kind=kind)
        return {ws: 0 for ws in scope} | {r["ws"]: r["c"] for r in rows}

    def path(self, start, end, steps=4):
        """The ids of the links of a shortest path, or None. A hidden record or link ends the path, and None does not say so."""
        _, scope = self._scope()
        if not 1 <= steps <= MAX_STEPS:
            raise gi.Refused("VALUE_NOT_ALLOWED:steps")
        seen, edge = {start: []}, [start]
        for _ in range(steps):
            rows = self._read(STEP, scope, lambda r: r["ws"], ids=edge, limit=MAX_ROWS)
            if len(rows) == MAX_ROWS:
                raise gi.Refused("TOO_MANY_LINKS")  # part of an answer would look like "no path"
            edge = []
            for row in rows:
                if row["to"] not in seen:
                    seen[row["to"]] = [*seen[row["at"]], row["link"]]
                    edge.append(row["to"])
            if end in edge:
                return seen[end]
            if not edge:
                break
        return None

    def links_of(self, ids, only=None):
        """The links of these records, each with its source and dates. `only` names workspaces to see fewer. Too many
        links refuse the whole answer: a part of it would look like all."""
        _, scope = self._scope()
        scope = scope if only is None else tuple(w for w in scope if w in only)
        if not scope:
            raise gi.Refused("NOT_ALLOWED")
        rows = self._read(LINKS, scope, lambda r: r["ws"], ids=list(ids), limit=MAX_ROWS)
        if len(rows) == MAX_ROWS:
            raise gi.Refused("TOO_MANY_LINKS")
        return rows

    def signal_rows(self):
        """-> (records, links) the briefing signals work on, only from approved sources. Too many refuse the whole answer:
        with a part of them "no open task moves this goal" could be untrue."""
        _, scope = self._scope()
        most = {"targets": list(TARGETS), "limit": MAX_SIGNAL_ROWS}
        links = self._read(SIGNAL_LINKS, scope, lambda r: r["ws"], **most)
        ends = sorted({k[end] for k in links for end in ("src", "dst")})
        nodes = self._read(SIGNAL_RECORDS, scope, lambda r: r["ws"], kinds=list(SIGNAL_KINDS), ids=ends, **most)
        if MAX_SIGNAL_ROWS in (len(links), len(nodes)):
            raise gi.Refused("TOO_MANY_LINKS")
        return tuple([r for r in rows if gw.g2_approved(r["ws"], r["source"])] for rows in (nodes, links))

    def may(self, tool):
        """True while this reader holds a live Personal grant for `tool`."""
        access = self._access()
        who = mcp_access.principal_id(mcp_access.identify(access, *self._who), "personal")
        return any(
            (g.principal, g.tool, g.revoked) == (who, tool, False) and g.expires > self._now() for g in access.grants
        )

    def per_workspace(self, step):
        """For a vector match or an analysis: run `step(workspace)` once per allowed workspace and join the rows.
        Every row carries `ws`; one from any other workspace refuses the whole answer."""
        _, scope = self._scope()
        out = []
        for ws in scope:
            rows = list(step(ws))
            if any(row.get("ws") != ws for row in rows):
                raise gi.Failed("ROW_OUTSIDE_SCOPE")
            out += rows
        return out

    def cached(self, question, answer):
        """`answer(self)`, held for this reader, these workspaces and this load of the graph only."""
        who = self._scope()
        key = (self._ns, *who, self._load(), question)
        if key not in _HELD:
            value = answer(self)
            if (self._ns, *self._scope(), self._load(), question) != key:
                raise gi.Refused("SCOPE_CHANGED")  # the grants or the graph moved while it was made: ask again
            if len(_HELD) >= MAX_HELD:
                _HELD.clear()
            _HELD[key] = value
        return _HELD[key]

    def _load(self):
        rows = self._run(LOAD, "READ", ns=self._ns)
        if not rows:
            raise gi.Unserved("NO_LOAD")
        return rows[0]["load"]
