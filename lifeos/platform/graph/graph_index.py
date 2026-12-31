"""GI-1: the deterministic loader for the derived AuraDB relationship index.

Aura holds only ids, repo-scoped PR numbers, typed edges and an allowlisted status, in one namespace per load. It is derived and rebuildable: Jira, Notion and
GitHub stay canonical. Removal is additive (a `suppressed` flag); this module never deletes anything remotely. AuraDB is the one graph store:
nothing about the graph is kept anywhere else. Every error is a fixed code, never a value."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
import sys

NS_FIXTURE = "gi1-fixture-v1"
NS_PROD, NS_REBUILD = (
    "gi3-prod-v1",
    "gi3-rebuild-v1",
)  # the served real index, and its twin that is built to prove a rebuild and never served
NS_BUILD = "build-v1"  # LIFE OS's own build records (tickets, pull requests, proofs, requirements, agents, tools, hosts); served only for questions about LIFE OS work
ALLOWED_NS = (NS_FIXTURE, NS_PROD, NS_REBUILD, NS_BUILD)
NEVER_SERVED = (NS_REBUILD,)
BUILD_KINDS = frozenset(
    ("Ticket", "PullRequest", "Proof", "Requirement", "Agent", "Tool", "Host", "Repository", "SourceRef")
)  # the node kinds that belong in NS_BUILD and nowhere in the personal graph
ROUTINE_KINDS = frozenset(
    ("Ticket", "PullRequest", "Proof", "Requirement")
)  # routine work records Jira and GitHub already hold: no recurring loader replicates them
NODE_CAP, REL_CAP = 20000, 40000
WRITE_BATCH_SIZE = 1000
FRESH_HOURS = 24
BUILDING_GRACE_MINUTES = 15

# node kind -> (identifying properties, other properties besides `suppressed`, status property or None, allowed statuses). Anything else fails validation.
# The first three kinds are the Jira/GitHub/Notion-id slice; the rest are the original REQ-85 relationship ontology: what the assistants and tools are, and
# what they depend on, own, use, verify, affect and where each is documented. Every id is a short slug or key, never a title, text, URL or Notion id.
KINDS = {
    "Requirement": (("id",), ("status",), "status", ("draft", "approved", "delivered", "retired", "unknown")),
    "Ticket": (
        ("key",),
        ("status",),
        "status",
        ("To Do", "Agent Go", "In Progress", "Human UAT", "Blocked", "Done", "Cancelled", "Other"),
    ),
    "PullRequest": (("repo", "number"), ("state",), "state", ("open", "merged", "closed")),
    "Workspace": (("slug",), (), None, ()),
    "Project": (("slug",), (), None, ()),
    "Decision": (("dec",), (), None, ()),
    "Agent": (("slug",), (), None, ()),
    "Tool": (("slug",), (), None, ()),
    "Host": (("slug",), (), None, ()),
    "Repository": (("repo",), (), None, ()),
    "Proof": (("proof",), (), None, ()),
    "SourceRef": (("src",), (), None, ()),
    # Jim's real knowledge (job search, meetings, people): each key is a 16-character hash of a normalized name, id or event id, never the name, title, email or text.
    "Company": (("co",), (), None, ()),
    "Role": (("role",), (), None, ()),
    "Person": (("person",), (), None, ()),
    "Meeting": (("meet",), (), None, ()),
    "Page": (("page",), (), None, ()),
    "Goal": (("goal",), (), None, ()),
    # One JFM task: the key is a 16-character hash of its Jira key, like every personal-graph key.
    "Task": (("task",), (), None, ()),
    # Career Evidence: a system or tool Jim worked with, and an industry he worked in, keyed like every personal-graph key by a hash of the normalized name.
    "Skill": (("skill",), (), None, ()),
    "Industry": (("industry",), (), None, ()),
}
# Optional properties: a readable `name` on the personal kinds, for the JFM Goal and Task a status word, a quarter label and a due date, on a Career
# Evidence Role its first and last day, and for a recurring Meeting series its next day and occurrence count.
# They live only in Aura and the private sources; the repository, a log and a test never hold a real one. Absent is allowed, so a load that has no name stays valid.
OPTIONAL = {
    **{k: ("name",) for k in ("Company", "Page", "Skill", "Industry")},
    "Project": ("name",),
    "Decision": ("name",),
    "Person": ("name", "alias", "rel", "relc"),
    "Role": ("name", "start", "end"),
    "Meeting": ("name", "next", "count"),
    "Goal": ("name", "status", "quarter"),
    "Task": ("name", "status", "due"),
}
TEXT_LIMIT = 200
NODE_PROPS = {k: (*ids, *other, *OPTIONAL.get(k, ()), "suppressed") for k, (ids, other, _, _) in KINDS.items()}
REQUIRED = {k: (*ids, *other) for k, (ids, other, _, _) in KINDS.items()}
STATUS = {k: statuses for k, (_, _, key, statuses) in KINDS.items() if key}
STATUS_KEY = {k: key for k, (_, _, key, _) in KINDS.items() if key}
# edge type -> the (source kind, destination kind) pairs it may join. The first four are the original slice (no provenance needed); every other type
# must say where its evidence is from (see PROVENANCE).
_LIVE = ("Agent", "Tool", "Host", "Project", "Repository")
_LIFE = ("Company", "Role", "Person", "Meeting", "Page", "Goal", "Task", "Skill", "Industry")
EDGE_TYPES = {
    "BLOCKS": (("Ticket", "Ticket"),),
    "CHILD_OF": (("Ticket", "Ticket"),),
    "IMPLEMENTS": (("Ticket", "Requirement"),),
    "DELIVERED_BY": (("Ticket", "PullRequest"),),
    "OWNS": (
        ("Agent", "Tool"),
        ("Agent", "Host"),
        ("Agent", "Project"),
        ("Agent", "Repository"),
        ("Project", "Requirement"),
        ("Workspace", "Agent"),
        ("Workspace", "Tool"),
        ("Workspace", "Host"),
        ("Workspace", "Project"),
        ("Workspace", "Repository"),
        ("Workspace", "Decision"),
    ),
    "DEPENDS_ON": (
        ("Tool", "Tool"),
        ("Tool", "Host"),
        ("Project", "Project"),
        ("Requirement", "Requirement"),
        ("Project", "Tool"),
    ),
    "VERIFIES": (("Proof", "Ticket"), ("Proof", "Requirement"), ("Proof", "Tool"), ("Proof", "PullRequest")),
    "AFFECTS": tuple(("Decision", k) for k in ("Requirement", "Project", *_LIVE[:3])) + (("PullRequest", "Tool"),),
    "DOCUMENTED_IN": tuple(
        (k, "SourceRef") for k in ("Requirement", "Decision", "Project", *_LIVE[:3], "Repository", *_LIFE)
    ),
    "USES": (
        ("Agent", "Tool"),
        ("Tool", "Tool"),
        ("Project", "Tool"),
        ("Agent", "Host"),
        ("Tool", "Repository"),
        ("Role", "Skill"),
    ),
    "AT": (("Role", "Company"),),
    "CONTACT_FOR": (("Person", "Role"), ("Person", "Company")),
    **{t: (("Person", "Company"),) for t in ("WORKS_AT", "CO_FOUNDER_OF", "WORKED_FOR", "ADVISES")},
    "ATTENDED": (("Person", "Meeting"),),
    "ABOUT": tuple((a, b) for a in ("Meeting", "Page") for b in ("Company", "Role", "Goal")),
    "PART_OF": (("Task", "Goal"),),
    "IN_INDUSTRY": (("Role", "Industry"),),
    "SUPPORTS": (("Role", "Goal"),),
}
PROVENANCE_TYPES = (
    "OWNS",
    "DEPENDS_ON",
    "VERIFIES",
    "AFFECTS",
    "DOCUMENTED_IN",
    "USES",
    "AT",
    "CONTACT_FOR",
    "WORKS_AT",
    "CO_FOUNDER_OF",
    "WORKED_FOR",
    "ADVISES",
    "ATTENDED",
    "ABOUT",
    "PART_OF",
    "IN_INDUSTRY",
    "SUPPORTS",
)
EVIDENCE_OPTIONAL = (
    "IMPLEMENTS",
)  # carries the same evidence when the source gives it, bare when an older load wrote it
PROVENANCE = (
    "ws",
    "evidence_at",
    "basis",
    "ref",
)  # workspace, the day the evidence was seen, confirmed or inferred, the source reference
WORKSPACES = ("Personal",)  # only Personal is authorized; Bytalos and TGP stay out until Jim says so
_PATTERN = {
    "id": re.compile(r"^REQ-[0-9]{1,6}$"),
    "key": re.compile(r"^(?:LIFE|LOS8)-[0-9]{1,6}$"),
    "repo": re.compile(r"^[a-z0-9][a-z0-9-]*/[A-Za-z0-9._-]+$"),
    "slug": re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$"),
    "dec": re.compile(r"^DEC-[A-Za-z0-9][A-Za-z0-9._-]{0,60}$"),
    "proof": re.compile(r"^((?:LIFE|LOS8)-[0-9]{1,6}#[0-9]{1,8}|[a-z0-9][a-z0-9-]*/[A-Za-z0-9._-]+#[0-9]{1,7})$"),
    "src": re.compile(
        r"^(repo|jira|notion|calendar|granola|contacts|gmail|drive|memory):[A-Za-z0-9][A-Za-z0-9._/#-]{0,119}$"
    ),
    "ref": re.compile(
        r"^(repo|jira|notion|calendar|granola|contacts|gmail|drive|memory):[A-Za-z0-9][A-Za-z0-9._/#-]{0,119}$"
    ),
    "relc": re.compile(r"^(high|low)$"),
    **{
        name: re.compile(r"^[0-9a-f]{16}$")
        for name in ("co", "role", "person", "meet", "page", "goal", "task", "skill", "industry")
    },
    "quarter": re.compile(r"^goals-20[0-9]{2}-q[1-4]$"),
    **{name: re.compile(r"^20[0-9]{2}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$") for name in ("start", "end")},
    "due": re.compile(r"^20[0-9]{2}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$"),
    "next": re.compile(r"^20[0-9]{2}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$"),
    "evidence_at": re.compile(r"^20[0-9]{2}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$"),
}
_NOTION_ID = re.compile(
    r"[0-9a-fA-F]{32}|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|notion\.(so|com)"
)


class Refused(Exception):
    """The input or the target is not allowed; nothing was written. The message is a fixed code."""


class Failed(Exception):
    """A step after the checkpoint was opened failed; the checkpoint stays `building`, so the graph is unserved."""


class Unserved(Exception):
    """A reader must not serve the graph; the message says why (a fixed code)."""


# ---------------------------------------------------------------------------------------------- records


def node_id(node):
    kind = node["kind"]
    return f"{kind}:" + "#".join(str(node[name]) for name in KINDS[kind][0])


def validate_node(node):
    kind = node.get("kind")
    if kind not in NODE_PROPS:
        raise Refused("NODE_KIND_NOT_ALLOWED")
    for name in node:
        if name != "kind" and name not in NODE_PROPS[kind]:
            raise Refused(f"PROPERTY_NOT_ALLOWED:{name}")
    for name in REQUIRED[kind]:
        if name not in node:
            raise Refused(f"PROPERTY_MISSING:{name}")
    for name, value in node.items():
        if name == "kind":
            continue
        if name == "suppressed":
            if not isinstance(value, bool):
                raise Refused("VALUE_NOT_ALLOWED:suppressed")
        elif name in ("number", "count"):
            if not isinstance(value, int) or isinstance(value, bool) or not 0 < value < 10**7:
                raise Refused(f"VALUE_NOT_ALLOWED:{name}")
        elif name in ("name", "status", "alias", "rel") and kind in OPTIONAL and name in OPTIONAL[kind]:
            # readable text: one line, bounded; it may hold any word, so the Notion-id check does not apply to it
            limit = 40 if name == "status" else TEXT_LIMIT
            if not isinstance(value, str) or not value.strip() or len(value) > limit or not value.isprintable():
                raise Refused(f"VALUE_NOT_ALLOWED:{name}")
        elif not isinstance(value, str) or _NOTION_ID.search(value):
            raise Refused(f"VALUE_NOT_ALLOWED:{name}")
        elif name in _PATTERN and not _PATTERN[name].match(value):
            raise Refused(f"VALUE_NOT_ALLOWED:{name}")
    if kind in STATUS_KEY and node[STATUS_KEY[kind]] not in STATUS[kind]:
        raise Refused(f"STATUS_NOT_ALLOWED:{kind}")
    return node


_NAME_MATCH = re.compile(r"-name-match(?:-\d{4}-\d{2}-\d{2})?$")


def name_only(ref):
    """True for a source that ties a person to a link by name alone: such a link is inferred, never confirmed."""
    return isinstance(ref, str) and _NAME_MATCH.search(ref) is not None


def validate_edge(edge, ids, stored=False):
    """`stored`: a row read back from the graph or a backup, which may date from before the name-match rule."""
    etype = edge.get("type")
    if etype not in EDGE_TYPES:
        raise Refused("EDGE_NOT_ALLOWED")
    extra = set(edge) - {"type", "src", "dst", "suppressed"}
    if etype in PROVENANCE_TYPES or (etype in EVIDENCE_OPTIONAL and extra):
        if extra != set(PROVENANCE):
            raise Refused("EDGE_PROVENANCE_REQUIRED" if extra < set(PROVENANCE) else "EDGE_NOT_ALLOWED")
        if edge["ws"] not in WORKSPACES:
            raise Refused("VALUE_NOT_ALLOWED:ws")
        if edge["basis"] not in ("confirmed", "inferred"):
            raise Refused("VALUE_NOT_ALLOWED:basis")
        if not stored and edge["basis"] == "confirmed" and name_only(edge["ref"]):
            raise Refused("VALUE_NOT_ALLOWED:basis")
        for name in ("evidence_at", "ref"):
            if not isinstance(edge[name], str) or _NOTION_ID.search(edge[name]) or not _PATTERN[name].match(edge[name]):
                raise Refused(f"VALUE_NOT_ALLOWED:{name}")
    elif extra:
        raise Refused("EDGE_NOT_ALLOWED")
    for end in ("src", "dst"):
        if not isinstance(edge.get(end), str) or edge[end] not in ids:
            raise Refused("EDGE_ENDPOINT_NOT_ALLOWED")
    pair = (edge["src"].split(":", 1)[0], edge["dst"].split(":", 1)[0])
    if pair not in EDGE_TYPES[etype]:
        raise Refused("EDGE_ENDPOINT_NOT_ALLOWED")
    if "suppressed" in edge and not isinstance(edge["suppressed"], bool):
        raise Refused("VALUE_NOT_ALLOWED:suppressed")
    return edge


def edge_key(edge):
    return (edge["type"], edge["src"], edge["dst"])


def validate_all(nodes, edges, stored=False):
    """-> ({node id: node}, {edge key: edge}) when every record is allowed, else Refused. No namespace or cap rule here."""
    by_id = {}
    for node in nodes:
        by_id[node_id(validate_node(dict(node)))] = {**node, "suppressed": bool(node.get("suppressed", False))}
    by_edge = {}
    for edge in edges:
        validate_edge(edge, by_id, stored)
        by_edge[edge_key(edge)] = {**edge, "suppressed": bool(edge.get("suppressed", False))}
    return by_id, by_edge


def personal_records(nodes, edges):
    """-> the nodes and edges of the personal graph: every record that is not a build kind, and every edge whose two ends both are."""
    keep = [n for n in nodes if n["kind"] not in BUILD_KINDS]
    ids = {node_id(n) for n in keep}
    return keep, [e for e in edges if e["src"] in ids and e["dst"] in ids]


def architecture_records(nodes, edges):
    """-> the nodes and edges without routine work records: no ticket, pull request, proof or requirement, and no edge with such an end."""
    keep = [n for n in nodes if n["kind"] not in ROUTINE_KINDS]
    ids = {node_id(n) for n in keep}
    return keep, [e for e in edges if e["src"] in ids and e["dst"] in ids]


def check_target(ns, nodes, edges):
    if ns not in ALLOWED_NS:
        raise Refused("NAMESPACE_NOT_ALLOWED")
    if len(nodes) > NODE_CAP or len(edges) > REL_CAP:
        raise Refused("CAP_EXCEEDED")


# ---------------------------------------------------------------------------------------------- checksums


def _rows(nodes, edges, active_only):
    n = sorted(
        json.dumps({k: v for k, v in node.items()}, sort_keys=True)
        for node in nodes.values()
        if not (active_only and node["suppressed"])
    )
    e = sorted(
        json.dumps({k: v for k, v in edge.items()}, sort_keys=True)
        for edge in edges.values()
        if not (active_only and edge["suppressed"])
    )
    return {"nodes": n, "edges": e}


def checksum(nodes, edges):
    """sha256 of every stored record, suppressed ones included (the graph as written)."""
    return hashlib.sha256(json.dumps(_rows(nodes, edges, False), sort_keys=True).encode()).hexdigest()


def membership_digest(nodes, edges):
    """sha256 of the ACTIVE records only: the set a reader may serve. A suppressed record is outside it."""
    return hashlib.sha256(json.dumps(_rows(nodes, edges, True), sort_keys=True).encode()).hexdigest()


def counts(nodes, edges):
    return {
        "nodes": len(nodes),
        "edges": len(edges),
        "active_nodes": sum(1 for n in nodes.values() if not n["suppressed"]),
        "active_edges": sum(1 for e in edges.values() if not e["suppressed"]),
    }


# ---------------------------------------------------------------------------------------------- plan


def plan(existing_nodes, existing_edges, desired_nodes, desired_edges):
    """What an apply writes (additive only). Records absent from `desired` are suppressed, never deleted."""
    node_rows, edge_rows = {}, {}
    for key, node in desired_nodes.items():
        old = existing_nodes.get(key)
        if old is None or old != node:
            node_rows[key] = node
    for key, old in existing_nodes.items():
        if key not in desired_nodes and not old["suppressed"]:
            node_rows[key] = {**old, "suppressed": True}
    for key, edge in desired_edges.items():
        old = existing_edges.get(key)
        if old is None or old != edge:
            edge_rows[key] = edge
    for key, old in existing_edges.items():
        if key not in desired_edges and not old["suppressed"]:
            edge_rows[key] = {**old, "suppressed": True}
    return node_rows, edge_rows


# ---------------------------------------------------------------------------------------------- clients


class MemoryClient:
    """An in-memory stand-in for Aura. It is the only client that can wipe (the live client has no delete)."""

    def __init__(self, nodes=None, edges=None, foreign=0):
        self.nodes, self.edges, self.foreign = dict(nodes or {}), dict(edges or {}), foreign
        self.writes = 0

    def read_namespace(self, ns):
        return dict(self.nodes), dict(self.edges), self.foreign

    def write(self, ns, node_rows, edge_rows):
        self.writes += 1
        self.nodes.update({k: dict(v) for k, v in node_rows.items()})
        self.edges.update({k: dict(v) for k, v in edge_rows.items()})

    def delete(self, ns, node_keys, edge_keys):
        """Only suppressed rows go, relationships first, and a node with a relationship left refuses (as the live statements do)."""
        for key in edge_keys:
            if key in self.edges and self.edges[key]["suppressed"]:
                del self.edges[key]
        for key in node_keys:
            if key in self.nodes and self.nodes[key]["suppressed"]:
                if any(key in (e["src"], e["dst"]) for e in self.edges.values()):
                    raise Failed("NODE_HAS_RELATIONSHIP")
                del self.nodes[key]

    def wipe(self, ns):
        self.nodes, self.edges = {}, {}


def _ends(var, kind, prefix):
    """The MATCH pattern for one end of an edge, keyed by the kind's identifying properties (names from KINDS only, never from input)."""
    keys = ", ".join(f"{name}:row.{prefix}_{name}" for name in KINDS[kind][0])
    return f"({var}:{kind} {{ns:$ns, {keys}}})"


def _node_statement(kind):
    ids, other, _, _ = KINDS[kind]
    keys = ", ".join(f"{name}:row.{name}" for name in ids)
    sets = ", ".join(f"n.{name} = row.{name}" for name in (*other, *OPTIONAL.get(kind, ()), "suppressed"))
    return f"UNWIND $rows AS row MERGE (n:{kind} {{ns:$ns, {keys}}}) SET {sets}"


def _edge_statement(etype, src, dst):
    sets = ", ".join(
        f"r.{name} = row.{name}"
        for name in ("suppressed", *(PROVENANCE if etype in (*PROVENANCE_TYPES, *EVIDENCE_OPTIONAL) else ()))
    )
    return (
        f"UNWIND $rows AS row MATCH {_ends('a', src, 's')} MATCH {_ends('b', dst, 'd')} "
        f"MERGE (a)-[r:{etype} {{ns:$ns}}]->(b) SET {sets}"
    )


NODE_WRITE = {kind: _node_statement(kind) for kind in KINDS}
EDGE_WRITE = {
    f"{etype}:{src}:{dst}": _edge_statement(etype, src, dst)
    for etype, pairs in EDGE_TYPES.items()
    for src, dst in pairs
}


def _node_delete(kind):
    keys = ", ".join(f"{name}:row.{name}" for name in KINDS[kind][0])
    return f"UNWIND $rows AS row MATCH (n:{kind} {{ns:$ns, {keys}, suppressed:true}}) DELETE n"  # no DETACH: a missed relationship refuses the delete


def _edge_delete(etype, src, dst):
    return (
        f"UNWIND $rows AS row MATCH {_ends('a', src, 's')} MATCH {_ends('b', dst, 'd')} "
        f"MATCH (a)-[r:{etype} {{ns:$ns, suppressed:true}}]->(b) DELETE r"
    )


NODE_DELETE = {kind: _node_delete(kind) for kind in KINDS}
EDGE_DELETE = {
    f"{etype}:{src}:{dst}": _edge_delete(etype, src, dst) for etype, pairs in EDGE_TYPES.items() for src, dst in pairs
}
READ_NODES = "MATCH (n) WHERE n.ns = $ns RETURN labels(n) AS labels, properties(n) AS p"
READ_EDGES = (
    "MATCH (a)-[r]->(b) WHERE a.ns = $ns OR b.ns = $ns OR r.ns = $ns "
    "RETURN labels(a) AS al, properties(a) AS ap, type(r) AS t, properties(r) AS rp, labels(b) AS bl, properties(b) AS bp"
)
READ_TOTAL_NODES = "MATCH (n) RETURN count(n) AS c"
READ_TOTAL_RELS = "MATCH ()-[r]->() RETURN count(r) AS c"
# Fixed audit reads for system_status: the server version, records and links per area (the `ns` property), and how many
# graph analytics procedures the existing login can see. No parameter.
READ_VERSION = "CALL dbms.components() YIELD name, versions, edition RETURN name, versions[0] AS version, edition"
READ_AREA_NODES = "MATCH (n) RETURN n.ns AS area, count(n) AS c ORDER BY area"
READ_AREA_RELS = "MATCH ()-[r]->() RETURN r.ns AS area, count(r) AS c ORDER BY area"
READ_GDS_PROCEDURES = "SHOW PROCEDURES YIELD name WHERE name STARTS WITH 'gds.' RETURN count(*) AS c"
DETAIL_CODES = frozenset({"AURA_STATEMENT_REFUSED", "AURA_UNREACHABLE", "AURA_REJECTED", "AURA_BAD_REPLY"})
# The pilot's own read-only statements (tools/um_aura_pilot.py), used only to prove the pilot data did not change.
PILOT_NODES = "MATCH (n:UmT4Fake {ns:$ns}) RETURN n.id AS id, n.tenant AS tenant, n.kind AS kind, n.title AS title, n.text AS text, n.revision AS revision, n.status AS status, n.superseded_by AS superseded_by ORDER BY n.id"
PILOT_EDGES = "MATCH (a:UmT4Fake {ns:$ns})-[r]->(b:UmT4Fake {ns:$ns}) WHERE r.ns = $ns RETURN a.id AS src, type(r) AS type, b.id AS dst, r.tenant AS tenant, r.revoked AS revoked ORDER BY src, type, dst"
PILOT_NAMESPACES = ("um-t4-fake-v1", "um-t4-fake-v1r")
PILOT_BASELINE = {ns: {"nodes": 25, "edges": 17, "checksum16": "ac368c034feca277"} for ns in PILOT_NAMESPACES}


def _node_from_row(labels, p):
    kind = labels[0] if len(labels) == 1 else None
    if kind not in NODE_PROPS or set(p) - set(NODE_PROPS[kind]) - {"ns"}:
        return None
    node = {"kind": kind, **{k: v for k, v in p.items() if k != "ns"}}
    node["suppressed"] = bool(node.get("suppressed", False))
    return node


class AuraClient:
    """The live client: only the statements above, nothing built from input. Its one delete is the bounded one in graph_cleanup. `driver` is a neo4j driver."""

    def __init__(self, driver, database=None):
        self.driver, self.database = driver, database

    def _run(self, text, mode, **params):
        with self.driver.session(database=self.database, default_access_mode=mode) as session:
            return session.run(text, **params).data()

    def read_namespace(self, ns):
        if ns not in ALLOWED_NS:
            raise Refused("NAMESPACE_NOT_ALLOWED")
        nodes, edges, foreign = {}, {}, 0
        for row in self._run(READ_NODES, "READ", ns=ns):
            node = _node_from_row(row["labels"], row["p"])
            if node is None:
                foreign += 1
            else:
                nodes[node_id(node)] = node
        for row in self._run(READ_EDGES, "READ", ns=ns):
            a, b = _node_from_row(row["al"], row["ap"]), _node_from_row(row["bl"], row["bp"])
            if (
                a is None
                or b is None
                or row["t"] not in EDGE_TYPES
                or (a["kind"], b["kind"]) not in EDGE_TYPES[row["t"]]
                or row["rp"].get("ns") != ns
                or row["ap"].get("ns") != ns
                or row["bp"].get("ns") != ns
            ):
                foreign += 1
                continue
            edge = {
                "type": row["t"],
                "src": node_id(a),
                "dst": node_id(b),
                "suppressed": bool(row["rp"].get("suppressed", False)),
            }
            if row["t"] in PROVENANCE_TYPES or (row["t"] in EVIDENCE_OPTIONAL and row["rp"].get("basis")):
                edge.update({name: row["rp"].get(name) for name in PROVENANCE})
            edges[edge_key(edge)] = edge
        return nodes, edges, foreign

    def duplicate_counts(self, ns):
        """-> (node rows, distinct node ids, relationship rows, distinct relationship keys) for the weekly report: the same two read
        statements as read_namespace, so a repeated key shows here though read_namespace folds it into one."""
        if ns not in ALLOWED_NS:
            raise Refused("NAMESPACE_NOT_ALLOWED")
        node_ids = [
            node_id(n) for n in (_node_from_row(r["labels"], r["p"]) for r in self._run(READ_NODES, "READ", ns=ns)) if n
        ]
        edge_keys = []
        for row in self._run(READ_EDGES, "READ", ns=ns):
            a, b = _node_from_row(row["al"], row["ap"]), _node_from_row(row["bl"], row["bp"])
            if a is not None and b is not None and row["rp"].get("ns") == ns:
                edge_keys.append((row["t"], node_id(a), node_id(b)))
        return len(node_ids), len(set(node_ids)), len(edge_keys), len(set(edge_keys))

    def write(self, ns, node_rows, edge_rows):
        if ns not in ALLOWED_NS:
            raise Refused("NAMESPACE_NOT_ALLOWED")
        for kind in KINDS:
            rows = [{k: v for k, v in n.items() if k != "kind"} for n in node_rows.values() if n["kind"] == kind]
            if rows:
                self._write_batches(NODE_WRITE[kind], ns, rows)
        for key, statement in EDGE_WRITE.items():
            rows = self._edge_rows(key, edge_rows)
            if rows:
                self._write_batches(statement, ns, rows)

    def _write_batches(self, statement, ns, rows):
        for start in range(0, len(rows), WRITE_BATCH_SIZE):
            self._run(statement, "WRITE", ns=ns, rows=rows[start : start + WRITE_BATCH_SIZE])

    @staticmethod
    def _edge_rows(key, edge_rows):
        etype, src, dst = key.split(":")
        rows = []
        for e in edge_rows.values():
            if e["type"] != etype or e["src"].split(":", 1)[0] != src or e["dst"].split(":", 1)[0] != dst:
                continue
            row = {"suppressed": e["suppressed"], **{name: e[name] for name in PROVENANCE if name in e}}
            for prefix, end, kind in (("s", e["src"], src), ("d", e["dst"], dst)):
                values = end.split(":", 1)[1].rsplit("#", 1) if kind == "PullRequest" else [end.split(":", 1)[1]]
                for name, value in zip(KINDS[kind][0], values, strict=False):
                    row[f"{prefix}_{name}"] = int(value) if name == "number" else value
            rows.append(row)
        return rows

    def delete(self, ns, node_rows, edge_rows):
        """Bounded delete of suppressed rows only (the statements match `suppressed:true`): relationships first, then nodes."""
        if ns not in ALLOWED_NS:
            raise Refused("NAMESPACE_NOT_ALLOWED")
        for key, statement in EDGE_DELETE.items():
            rows = self._edge_rows(key, edge_rows)
            if rows:
                self._run(statement, "WRITE", ns=ns, rows=rows)
        for kind in KINDS:
            rows = [{k: v for k, v in n.items() if k != "kind"} for n in node_rows.values() if n["kind"] == kind]
            if rows:
                self._run(NODE_DELETE[kind], "WRITE", ns=ns, rows=rows)

    def totals(self):
        return self._run(READ_TOTAL_NODES, "READ")[0]["c"], self._run(READ_TOTAL_RELS, "READ")[0]["c"]

    def details(self):
        """Read-only: version and edition, records and links per area, and the number of `gds.` procedures. Each read
        stands alone: a refused one is left out and named in `codes` with its fixed code, never the server's message."""
        out, codes = {}, {}

        def read(names, statement, shape):
            try:
                out.update(zip(names, shape(self._run(statement, "READ")), strict=True))
            except Exception as error:  # noqa: BLE001  only a fixed code is kept
                codes.update(dict.fromkeys(names, str(error) if str(error) in DETAIL_CODES else "AURA_BAD_REPLY"))

        def version(rows):
            row = next(r for r in rows if r["name"] == "Neo4j Kernel")
            return str(row["version"]), str(row["edition"])

        def areas(rows):
            return ({str(r["area"] or "none"): int(r["c"]) for r in rows},)

        read(("version", "edition"), READ_VERSION, version)
        read(("records_by_area",), READ_AREA_NODES, areas)
        read(("links_by_area",), READ_AREA_RELS, areas)
        read(("gds_procedures",), READ_GDS_PROCEDURES, lambda rows: (int(rows[0]["c"]),))
        return {**out, "codes": codes}

    def pilot_state(self):
        """Read-only: node and relationship counts and the pilot's own content checksum for each pilot namespace."""
        out = {}
        for ns in PILOT_NAMESPACES:
            nodes, edges = self._run(PILOT_NODES, "READ", ns=ns), self._run(PILOT_EDGES, "READ", ns=ns)
            rows = {
                "nodes": sorted(json.dumps({k: n.get(k) for k in sorted(n)}, sort_keys=True) for n in nodes),
                "edges": sorted(json.dumps({k: e.get(k) for k in sorted(e)}, sort_keys=True) for e in edges),
            }
            out[ns] = {
                "nodes": len(nodes),
                "edges": len(edges),
                "checksum16": hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()[:16],
            }
        return out


# ---------------------------------------------------------------------------------------------- checkpoint


class MemoryStore:
    """An in-memory stand-in for a gating store, with its rules (insert once, publish once, never overwrite). A test double only: production
    reads and writes AuraDB alone through AuraStore."""

    gate = True

    def __init__(self):
        self.rows = {}

    def latest(self, ns):
        gens = [g for (n, g) in self.rows if n == ns]
        return dict(self.rows[(ns, max(gens))]) if gens else None

    def begin(self, ns, now):
        last = self.latest(ns)
        if (
            last
            and last["status"] == "building"
            and now - last["created_at"] < timedelta(minutes=BUILDING_GRACE_MINUTES)
        ):
            raise Failed("CHECKPOINT_BUSY")
        generation = (last["generation"] if last else 0) + 1
        if (ns, generation) in self.rows:
            raise Failed("CHECKPOINT_RACE")
        self.rows[(ns, generation)] = {
            "ns": ns,
            "generation": generation,
            "status": "building",
            "nodes": 0,
            "edges": 0,
            "checksum": "0" * 64,
            "membership_digest": "0" * 64,
            "created_at": now,
            "published_at": None,
        }
        return generation

    def publish(self, ns, generation, nodes, edges, check, digest, now):
        row = self.rows.get((ns, generation))
        if not row or row["status"] != "building":
            raise Failed("CHECKPOINT_NOT_BUILDING")
        row.update(
            status="published", nodes=nodes, edges=edges, checksum=check, membership_digest=digest, published_at=now
        )


class AuraStore:
    """The store a reader and the refresh use in production: none. AuraDB is the only graph store, so there is no second record to keep in step
    with it. `latest` describes what AuraDB holds right now (read from it, never saved); `begin` and `publish` save nothing; `gate` False tells
    `serve` that nothing else decides what is served."""

    gate = False

    def __init__(self, client, clock=None):
        self._client = client
        self._clock = clock

    def latest(self, ns):
        nodes, edges, foreign = self._client.read_namespace(ns)
        when = self._clock() if self._clock else datetime.now(timezone.utc).replace(tzinfo=None)
        return {
            "ns": ns,
            "generation": 0,
            "status": "published" if not foreign else "building",
            "nodes": len(nodes),
            "edges": len(edges),
            "checksum": checksum(nodes, edges),
            "membership_digest": membership_digest(nodes, edges),
            "created_at": when,
            "published_at": when,
        }

    def begin(self, ns, now):
        return 0

    def publish(self, ns, generation, nodes, edges, check, digest, now):
        return None


# ---------------------------------------------------------------------------------------------- the run


def preflight(client, ns, desired_nodes, desired_edges, live):
    """Refuse (before any write) an unlisted namespace, foreign content in it, or a cap breach. -> the namespace as it is."""
    check_target(ns, desired_nodes, desired_edges)
    nodes, edges, foreign = client.read_namespace(ns)
    if foreign:
        raise Refused("NAMESPACE_OCCUPIED")
    if live and ns == NS_FIXTURE and (nodes or edges) and (nodes != desired_nodes or edges != desired_edges):
        raise Refused("NAMESPACE_OCCUPIED")
    if len(set(nodes) | set(desired_nodes)) > NODE_CAP or len(set(edges) | set(desired_edges)) > REL_CAP:
        raise Refused("CAP_EXCEEDED")
    return nodes, edges


def apply(client, store, ns, nodes, edges, now, live=False):
    """Load `nodes` and `edges` into `ns`, then publish the checkpoint. Raises Refused before any write, Failed after the
    checkpoint opened (it then stays `building`). -> the result of this run."""
    desired_nodes, desired_edges = validate_all(nodes, edges)
    existing_nodes, existing_edges = preflight(client, ns, desired_nodes, desired_edges, live)
    generation = store.begin(ns, now)
    try:
        node_rows, edge_rows = plan(existing_nodes, existing_edges, desired_nodes, desired_edges)
        if node_rows or edge_rows:
            client.write(ns, node_rows, edge_rows)
        after_nodes, after_edges, foreign = client.read_namespace(ns)
        if foreign or membership_digest(after_nodes, after_edges) != membership_digest(desired_nodes, desired_edges):
            raise Failed("READBACK_MISMATCH")
        check, digest = checksum(after_nodes, after_edges), membership_digest(after_nodes, after_edges)
        store.publish(ns, generation, len(after_nodes), len(after_edges), check, digest, now)
    except (Failed, Refused):
        raise
    except Exception as error:
        error_type = type(error)
        error_class = error_type.__name__
        code = None
        if error_type.__module__ == "lifeos.platform.graph.graph_aura" and error_class == "AuraHttpError":
            candidate = str(error)
            if candidate in {"AURA_STATEMENT_REFUSED", "AURA_UNREACHABLE", "AURA_REJECTED", "AURA_BAD_REPLY"}:
                code = candidate
        try:
            print(
                f"graph_index.apply error_class={error_class}" + (f" code={code}" if code else ""),
                file=sys.stderr,
            )
        except Exception:  # noqa: BLE001 - a diagnostic must not replace APPLY_FAILED
            pass
        raise Failed("APPLY_FAILED") from None
    return {
        "ns": ns,
        "generation": generation,
        "written_nodes": len(node_rows),
        "written_edges": len(edge_rows),
        **counts(after_nodes, after_edges),
        "checksum16": check[:16],
        "membership16": digest[:16],
    }


def serve(client, store, ns, now, fresh_hours=FRESH_HOURS):
    """What a reader may serve: the active records of `ns`. With AuraStore (`gate` False) AuraDB alone decides: its records are served unless
    foreign content is present. A gating test double also needs its newest row published, fresh and equal to what is stored. Anything else
    raises Unserved with the reason (the graph is then not served)."""
    if ns in NEVER_SERVED:
        raise Unserved("NAMESPACE_NEVER_SERVED")
    if not getattr(store, "gate", True):
        nodes, edges, foreign = client.read_namespace(ns)
        if foreign:
            raise Unserved(
                "CHECKPOINT_MISMATCH"
            )  # foreign content in the namespace: the same fixed code a reader already retries
        return _active(nodes, edges)
    row = store.latest(ns)
    if row is None:
        raise Unserved("CHECKPOINT_MISSING")
    if row["status"] != "published":
        raise Unserved("CHECKPOINT_BUILDING")
    if now - row["published_at"] > timedelta(hours=fresh_hours):
        raise Unserved("CHECKPOINT_STALE")
    nodes, edges, foreign = client.read_namespace(ns)
    if (
        foreign
        or membership_digest(nodes, edges) != row["membership_digest"]
        or checksum(nodes, edges) != row["checksum"]
    ):
        raise Unserved("CHECKPOINT_MISMATCH")
    return _active(nodes, edges)


def _active(nodes, edges):
    return (
        {k: v for k, v in nodes.items() if not v["suppressed"]},
        {
            k: v
            for k, v in edges.items()
            if not v["suppressed"] and not nodes[v["src"]]["suppressed"] and not nodes[v["dst"]]["suppressed"]
        },
    )


# ---------------------------------------------------------------------------------------------- the synthetic fixture


def fixture():
    """Fabricated records only (ids that do not exist in Jira or Notion): 3 requirements, 6 tickets, 3 pull requests."""
    nodes = [
        {"kind": "Requirement", "id": "REQ-9001", "status": "approved"},
        {"kind": "Requirement", "id": "REQ-9002", "status": "draft"},
        {"kind": "Requirement", "id": "REQ-9003", "status": "delivered"},
    ]
    nodes += [
        {"kind": "Ticket", "key": f"LIFE-90{i:02d}", "status": s}
        for i, s in enumerate(("Done", "In Progress", "Agent Go", "Blocked", "To Do", "Cancelled"), 1)
    ]
    nodes += [
        {"kind": "PullRequest", "repo": "example-owner/example-repo", "number": n, "state": s}
        for n, s in ((9101, "merged"), (9102, "open"), (9103, "closed"))
    ]

    def t(i):
        return f"Ticket:LIFE-90{i:02d}"

    def pr(n):
        return f"PullRequest:example-owner/example-repo#{n}"

    edges = [
        {"type": "BLOCKS", "src": t(2), "dst": t(1)},
        {"type": "BLOCKS", "src": t(4), "dst": t(2)},
        {"type": "CHILD_OF", "src": t(2), "dst": t(1)},
        {"type": "CHILD_OF", "src": t(3), "dst": t(1)},
        {"type": "CHILD_OF", "src": t(5), "dst": t(1)},
        {"type": "IMPLEMENTS", "src": t(1), "dst": "Requirement:REQ-9001"},
        {"type": "IMPLEMENTS", "src": t(3), "dst": "Requirement:REQ-9002"},
        {"type": "IMPLEMENTS", "src": t(6), "dst": "Requirement:REQ-9003"},
        {"type": "DELIVERED_BY", "src": t(1), "dst": pr(9101)},
        {"type": "DELIVERED_BY", "src": t(2), "dst": pr(9102)},
        {"type": "DELIVERED_BY", "src": t(6), "dst": pr(9103)},
    ]
    return nodes, edges
