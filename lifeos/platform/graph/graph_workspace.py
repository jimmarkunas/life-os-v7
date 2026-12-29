"""The workspace graph model (gate G1): 22 kinds, 26 links, and the workspace in every id. No gateway
tool uses it yet.

It lives beside the served graph (`graph_index.py`), in areas of its own, and changes nothing there. A record is
`<workspace>/<Kind>:<key>`, so the same person in two workspaces is two records, and a link never joins two workspaces.
Two areas: the test area takes made-up records only (source `fixture:`); the real area takes only the Personal and
Bytalos sources on the approved list below (gate G2), never TGP. A load merges and hides; it never deletes. Every error
is a fixed code, never a value."""

import re

from lifeos.platform.graph import graph_index as gi

NS_TEST = "gi4-fixture-v1"
NS_REAL = "gi4-real-v1"  # the real area, next to the test area; a load never names a served area
TOTAL_NODES, TOTAL_LINKS = 45000, 90000  # the whole database, all areas together; each area also keeps gi's own cap
LIFE = ("Personal", "Bytalos", "TGP")
BUILD = ("Build",)
WORKSPACES = LIFE + BUILD
UNKNOWN = "unknown"

# kind -> the workspaces a record of it may belong to
KINDS = {
    **{k: ("Personal",) for k in ("Goal", "Skill", "Role", "Experience")},
    **{k: LIFE for k in ("Industry", "Company", "Person", "Meeting")},
    **{k: LIFE for k in ("Concept", "Evidence", "Outcome", "Commitment", "Asset", "Place")},
    **{k: WORKSPACES for k in ("Project", "Decision", "Task", "Page")},
    **{k: BUILD for k in ("Agent", "Tool", "Host", "Repository")},
}
NAMED = frozenset(gi.OPTIONAL)  # kinds whose optional names are validated by graph_index
_DAY = gi._PATTERN["due"]
_TITLE = "title"
TITLE_KINDS = frozenset(("Experience", "Evidence", "Outcome", "Asset", "Project", "Decision"))
# the fields of the other kinds: name -> the values it takes. A field ending in `!` is required.
_FIELDS = {
    "Concept": {
        "type!": ("idea", "theme", "problem", "solution", "risk", "assumption", "requirement"),
    },
    **{kind: {"name": _TITLE} for kind in ("Experience", "Evidence", "Outcome", "Asset")},
    "Project": {"name": _TITLE, "status": re.compile(r"^.{1,40}$"), "due": _DAY},
    "Commitment": {
        "status!": ("open", "closed", UNKNOWN),
        "due": _DAY,
        "owed": ("by_jim", "to_jim", UNKNOWN),  # who owes whom
        "due_basis": ("source", "guess"),  # a date nobody wrote down is a guess
    },
    "Decision": {"decided": _DAY},
    # What the target-company list says about a company (its Visa Route, Search Tier and Markets columns), as short text.
    "Company": {"visa_route": _TITLE, "search_tier": _TITLE, "markets": _TITLE},
}
COMPANY_TARGET_FIELDS = ("visa_route", "search_tier", "markets")
_KEY = {"Agent": gi._PATTERN["slug"], "Tool": gi._PATTERN["slug"], "Host": gi._PATTERN["slug"]}
_KEY["Repository"] = gi._PATTERN["repo"]
_KEY["Project"] = gi._PATTERN["slug"]
_KEY["Decision"] = re.compile(r"^(?:DEC-[A-Za-z0-9][A-Za-z0-9._-]{0,60}|[0-9a-f]{16})$")
_HASH = re.compile(r"^[0-9a-f]{16}$")
_SOURCE = re.compile(
    r"^(fixture|repo|jira|notion|calendar|granola|contacts|gmail|drive|memory|todoist|followup)"
    r":[A-Za-z0-9][A-Za-z0-9._/#-]{0,119}$"
)
_VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:+-]{0,63}$")
_COMMON = ("kind", "ws", "key", "source", "source_version", "suppressed")


# Gate G2, opened in code for the real area only. Jim, Dec 25 2026, 2:08 PM CT, in the CHAT-CL1 chat: "Yes to 1, 2 and 3".
# Number 1 was: load the Personal and Bytalos sources on the G2 list. Out: TGP, health, money amounts, email text,
# confidential client records, anything doubtful, and any new login. The list's items, each with the source labels a
# present reader writes for it. An item with no label is on the list but has no reader yet: the reviewed change that
# adds its reader names the label here. A source that is not named here is refused.
G2_APPROVAL = 'Jim, Dec 25 2026, 2:08 PM CT: "Yes to 1, 2 and 3"'


def people_labels(prefix):
    """The people table's labels for one source: a plain match and a match by name only."""
    return (f"{prefix}:people2", f"{prefix}:people2-name-match")


G2_LIST = {
    "Personal": {
        "goals and quarter pages": ("notion:vision-master",),
        "move pages": ("notion:move-pages",),
        "career evidence": ("notion:career-evidence",),
        "skills and tools": ("notion:skills-and-tools",),
        "target companies": ("notion:target-companies",),
        "target companies workbook": ("drive:target-companies",),  # its own state: when it fails, the rows still load
        "LinkedIn export": people_labels("drive"),
        "Jira work and move tickets": ("jira:jfm",),
        "calendar": people_labels("calendar"),
        "contacts": people_labels("contacts"),
        "mail headers only": people_labels("gmail"),
        "tasks": ("todoist:personal-tasks",),
        "meeting notes": people_labels("granola"),
        "follow-ups": ("followup:personal",),
    },
    "Bytalos": {
        "business plan": ("notion:business-plan",),
        "buyer research": ("notion:buyer-research",),
        "market research": ("notion:market-research",),
        "work calendar matches": ("calendar:work",),
        "team meeting notes": ("notion:team-meeting-notes",),
        "tasks": ("todoist:bytalos-tasks",),
        "follow-ups": ("followup:bytalos",),
    },
}


def g2_approved(ws, source):
    """True only for a source label on the G2 list for that workspace. TGP has no entry, so nothing of it passes."""
    return any(source in labels for labels in G2_LIST.get(ws, {}).values())


def g2_workspaces(source):
    """-> the workspaces whose G2 list holds a source label. A row is clear only when this is its own one workspace."""
    return {ws for ws in G2_LIST if g2_approved(ws, source)}


def _pairs(sources, targets):
    return tuple((a, b) for a in sources.split() for b in targets.split())


# link -> the (from, to) kinds it may join
LINKS = {
    "OWNS": _pairs("Agent", "Tool Host Project Repository"),
    "DEPENDS_ON": _pairs("Tool", "Tool Host") + _pairs("Project", "Project Tool"),
    "USES": _pairs("Agent Project", "Tool") + _pairs("Agent", "Host") + _pairs("Role", "Skill"),
    "AFFECTS": _pairs("Decision", "Project Tool Place Task"),
    "AT": _pairs("Role Experience", "Company") + _pairs("Company Meeting Task", "Place"),
    "CONTACT_FOR": _pairs("Person", "Role Company"),
    "WORKS_AT": _pairs("Person", "Company"),
    "WORKED_FOR": _pairs("Person", "Company"),
    "CO_FOUNDER_OF": _pairs("Person", "Company"),
    "ATTENDED": _pairs("Person", "Meeting"),
    "ABOUT": _pairs("Meeting Page Asset", "Company Role Goal Project Concept"),
    "PART_OF": _pairs("Task", "Goal Task Project Commitment")
    + _pairs("Commitment Experience", "Project")
    + _pairs("Place", "Place"),
    "IN_INDUSTRY": _pairs("Role Company", "Industry"),
    "SUPPORTS": _pairs("Role Task Project", "Goal"),
    "BLOCKS": _pairs("Task", "Task"),
    "DOCUMENTED_IN": _pairs("Decision Project Tool Concept Outcome Asset", "Page"),
    "DEMONSTRATES": _pairs("Experience", "Skill"),
    "KNOWS": _pairs("Person", "Person"),
    "OWES": _pairs("Person", "Commitment") + _pairs("Commitment", "Person"),
    "REQUIRES": _pairs("Role Goal Task", "Skill Concept Evidence"),
    "SUPPORTED_BY": _pairs("Experience Outcome Concept Skill", "Evidence"),
    "LED_TO": _pairs("Decision Project Experience Concept", "Outcome Asset Decision"),
    "REPLACES": _pairs("Decision", "Decision") + _pairs("Page", "Page") + _pairs("Concept", "Concept"),
    "HELPS_WITH": _pairs("Person", "Project Concept") + _pairs("Concept", "Concept"),
    "DUE_BEFORE": _pairs("Task Commitment", "Task Commitment"),
    # a candidate to check, never a fact. A person and a goal are never joined, in either direction (Jim, Dec 25 2026).
    "MAY_RELATE_TO": tuple((a, b) for a in KINDS for b in KINDS if {a, b} != {"Person", "Goal"}),
}
# link -> the workspaces it may be used in; a link not listed here belongs to Personal, Bytalos and TGP
LINK_WORKSPACES = {
    **{t: BUILD for t in ("OWNS", "DEPENDS_ON")},
    **{t: ("Personal",) for t in ("CONTACT_FOR", "KNOWS", "REQUIRES", "DEMONSTRATES", "SUPPORTS")},
    **{t: WORKSPACES for t in ("AFFECTS", "BLOCKS", "DOCUMENTED_IN", "REPLACES", "MAY_RELATE_TO")},
    "USES": ("Personal", "Build"),
}
LINK_FIELDS = (
    "ws",
    "true_from",
    "true_until",
    "seen_on",
    "source",
    "source_version",
    "basis",
    "confidence",
    "suppressed",
)


# ---------------------------------------------------------------------------------------------- records


def record_id(node):
    return f"{node['ws']}/{node['kind']}:{node['key']}"


def link_id(link):
    """The workspace, start day and source are part of it, so two periods or two sources of one link are both kept."""
    return f"{link['ws']}/{link['type']}|{link['src']}|{link['dst']}|{link['true_from']}|{link['source']}"


def kind_of(rid):
    return rid.split("/", 1)[1].split(":", 1)[0]


def title_name(kind, row):
    """A title-only projection. Call after exclusions have checked the complete raw row."""
    if kind not in TITLE_KINDS:
        return None
    value = row.get("name") or row.get("title")
    if kind == "Decision" and not value:
        value = row.get("statement") or row.get("text")
        if isinstance(value, str):
            value = re.split(r"(?<=[.!?])\s+", value.strip(), maxsplit=1)[0]
    return value[: gi.TEXT_LIMIT] if isinstance(value, str) and value else None


def _refuse(code, name=""):
    raise gi.Refused(f"{code}:{name}" if name else code)


def _text(value, pattern, name):
    if not isinstance(value, str) or not pattern.match(value) or gi._NOTION_ID.search(value):
        _refuse("VALUE_NOT_ALLOWED", name)


def _origin(row):
    _text(row.get("source"), _SOURCE, "source")
    _text(row.get("source_version"), _VERSION, "source_version")
    if not isinstance(row.get("suppressed", False), bool):
        _refuse("VALUE_NOT_ALLOWED", "suppressed")


def validate_node(node):
    kind = node.get("kind")
    if kind not in KINDS:
        _refuse("NODE_KIND_NOT_ALLOWED")
    if node.get("ws") not in KINDS[kind]:
        _refuse("WORKSPACE_NOT_ALLOWED")
    _origin(node)
    _text(node.get("key"), _KEY.get(kind, _HASH), "key")
    extra = {k: v for k, v in node.items() if k not in _COMMON}
    if kind in NAMED:  # the same fields and checks as in the served graph
        identity = node["key"]
        if kind == "Decision" and _HASH.fullmatch(identity):
            identity = "DEC-" + identity
        gi.validate_node(
            {"kind": kind, gi.KINDS[kind][0][0]: identity, **{k: v for k, v in extra.items() if k in gi.OPTIONAL[kind]}}
        )
        extra = {k: v for k, v in extra.items() if k not in gi.OPTIONAL[kind]}
    fields = _FIELDS.get(kind, {})
    known = {f.rstrip("!"): allowed for f, allowed in fields.items()}
    for name in extra:
        if name not in known:
            _refuse("PROPERTY_NOT_ALLOWED", name)
    for name, allowed in known.items():
        if name not in extra:
            if name + "!" in fields:
                _refuse("PROPERTY_MISSING", name)
        elif isinstance(allowed, tuple):
            if extra[name] not in allowed:
                _refuse("VALUE_NOT_ALLOWED", name)
        elif allowed == _TITLE:
            value = extra[name]
            if not isinstance(value, str) or not value.strip() or len(value) > gi.TEXT_LIMIT or not value.isprintable():
                _refuse("VALUE_NOT_ALLOWED", name)
        else:
            _text(extra[name], allowed, name)
    return node


def validate_link(link, ids, stored=False):
    """`stored`: a row the area already holds, which may date from before the name-match rule. The next load rewrites it."""
    kind = link.get("type")
    if kind not in LINKS:
        _refuse("EDGE_NOT_ALLOWED")
    if set(link) - {"suppressed"} != {"type", "src", "dst", *LINK_FIELDS} - {"suppressed"}:
        _refuse("EDGE_FIELDS_REQUIRED")
    _origin(link)
    if link["src"] not in ids or link["dst"] not in ids:
        _refuse("EDGE_ENDPOINT_NOT_ALLOWED")
    if {link["ws"]} != {link["src"].split("/", 1)[0], link["dst"].split("/", 1)[0]}:
        _refuse("EDGE_CROSSES_WORKSPACES")
    if link["ws"] not in LINK_WORKSPACES.get(kind, LIFE):
        _refuse("WORKSPACE_NOT_ALLOWED")
    if (kind_of(link["src"]), kind_of(link["dst"])) not in LINKS[kind]:
        _refuse("EDGE_ENDPOINT_NOT_ALLOWED")
    for name in ("true_from", "true_until", "seen_on"):
        if link[name] != UNKNOWN:
            _text(link[name], _DAY, name)
    if link["basis"] not in ("confirmed", "inferred") or (kind == "MAY_RELATE_TO" and link["basis"] != "inferred"):
        _refuse("VALUE_NOT_ALLOWED", "basis")
    if not stored and link["basis"] == "confirmed" and gi.name_only(link["source"]):
        _refuse("VALUE_NOT_ALLOWED", "basis")
    if link["confidence"] not in ("high", "medium", "low"):
        _refuse("VALUE_NOT_ALLOWED", "confidence")
    return link


def validate_all(nodes, links):
    """-> ({record id: record}, {link id: link}) when everything is allowed, else Refused."""
    by_id = {record_id(validate_node(n)): {**n, "suppressed": n.get("suppressed", False)} for n in nodes}
    by_link = {}
    for link in links:
        validate_link(link, by_id)
        by_link[link_id(link)] = {**link, "suppressed": link.get("suppressed", False)}
    proven = {e["src"] for e in by_link.values() if e["type"] == "SUPPORTED_BY" and not e["suppressed"]}
    if any(
        e["type"] == "DEMONSTRATES" and e["basis"] == "confirmed" and e["src"] not in proven for e in by_link.values()
    ):
        _refuse("SKILL_WITHOUT_EVIDENCE")  # work shows a skill for certain only when evidence supports the work
    return by_id, by_link


# ---------------------------------------------------------------------------------------------- statements

CONSTRAINT = "CREATE CONSTRAINT ws_record_id IF NOT EXISTS FOR (n:WsRecord) REQUIRE (n.ns, n.id) IS UNIQUE"
NODE_WRITE = {
    kind: "UNWIND $rows AS row MERGE (n:WsRecord {ns:$ns, id:row.id}) "
    f"SET n = row.p, n.ns = $ns, n.id = row.id, n:{kind}"
    for kind in KINDS
}
LINK_WRITE = {
    kind: "UNWIND $rows AS row MATCH (a:WsRecord {ns:$ns, id:row.src}) MATCH (b:WsRecord {ns:$ns, id:row.dst}) "
    "WHERE a.ws = row.p.ws AND b.ws = row.p.ws "
    f"MERGE (a)-[r:{kind} {{ns:$ns, id:row.id}}]->(b) SET r = row.p, r.ns = $ns, r.id = row.id"
    for kind in LINKS
}
# The number of the load, raised before and after each one, so that a copy a reader holds is never used past a load.
LOAD_BUMP = "MERGE (m:WsLoad {ns:$ns}) SET m.load = coalesce(m.load, 0) + 1"
# The loader's own reads have no workspace filter: they are for the load and its read-back, never for a reader.
READ_AREA_NODES = "MATCH (n) WHERE n.ns = $ns AND NOT n:WsLoad RETURN labels(n) AS labels, properties(n) AS p"
READ_AREA_LINKS = (
    "MATCH (a)-[r]->(b) WHERE a.ns = $ns OR b.ns = $ns OR r.ns = $ns "
    "RETURN type(r) AS t, properties(r) AS p, a.ns AS ans, a.id AS src, b.ns AS bns, b.id AS dst"
)
LOADER = frozenset(
    {CONSTRAINT, LOAD_BUMP, READ_AREA_NODES, READ_AREA_LINKS, *NODE_WRITE.values(), *LINK_WRITE.values()}
)


class AuraArea:
    """The live client of the new area: only the statements above and gi's two database totals. `driver` is a neo4j driver."""

    def __init__(self, driver, database=None):
        self.run = gi.AuraClient(driver, database)._run

    def totals(self):
        return self.run(gi.READ_TOTAL_NODES, "READ")[0]["c"], self.run(gi.READ_TOTAL_RELS, "READ")[0]["c"]

    def read_area(self, ns):
        """-> (records, links, rows that do not belong): everything in the area, hidden rows too. For the loader only."""
        nodes, links, foreign = {}, {}, 0
        for row in self.run(READ_AREA_NODES, "READ", ns=ns):
            node = {k: v for k, v in row["p"].items() if k not in ("ns", "id")}
            try:
                if set(row["labels"]) != {"WsRecord", validate_node(node)["kind"]} or record_id(node) != row["p"]["id"]:
                    raise gi.Refused("FOREIGN")
                nodes[row["p"]["id"]] = node
            except (gi.Refused, KeyError):
                foreign += 1
        for row in self.run(READ_AREA_LINKS, "READ", ns=ns):
            link = {"type": row["t"], "src": row["src"], "dst": row["dst"]}
            link.update({k: v for k, v in row["p"].items() if k not in ("ns", "id")})
            try:
                if {row["ans"], row["bns"], row["p"].get("ns")} != {ns} or link_id(
                    validate_link(link, nodes, stored=True)
                ) != row["p"]["id"]:
                    raise gi.Refused("FOREIGN")
                links[row["p"]["id"]] = link
            except (gi.Refused, KeyError):
                foreign += 1
        return nodes, links, foreign

    def write(self, ns, node_rows, link_rows):
        self.run(CONSTRAINT, "WRITE")
        self.run(LOAD_BUMP, "WRITE", ns=ns)
        for kind, statement in NODE_WRITE.items():
            rows = [{"id": i, "p": n} for i, n in node_rows.items() if n["kind"] == kind]
            if rows:
                self.run(statement, "WRITE", ns=ns, rows=rows)
        for kind, statement in LINK_WRITE.items():
            rows = [
                {"id": i, "src": e["src"], "dst": e["dst"], "p": {k: e[k] for k in LINK_FIELDS}}
                for i, e in link_rows.items()
                if e["type"] == kind
            ]
            if rows:
                self.run(statement, "WRITE", ns=ns, rows=rows)
        self.run(LOAD_BUMP, "WRITE", ns=ns)


# ---------------------------------------------------------------------------------------------- the load


def apply(client, ns, nodes, links):
    """Load the records into `ns`: new and changed ones are written active, those left out are hidden. Every check runs
    before the first write. -> counts only."""
    want_nodes, want_links = validate_all(nodes, links)
    rows = (*want_nodes.values(), *want_links.values())
    if ns == NS_TEST:
        if any(not row["source"].startswith("fixture:") for row in rows):
            _refuse("REAL_DATA_NOT_APPROVED")  # the test area stays made-up
    elif ns == NS_REAL:
        if any(not g2_approved(row["ws"], row["source"]) for row in rows):
            _refuse("REAL_DATA_NOT_APPROVED")  # gate G2: only the listed sources, and never a made-up row
    else:
        _refuse("NAMESPACE_NOT_ALLOWED")
    have_nodes, have_links, foreign = client.read_area(ns)
    if foreign:
        _refuse("NAMESPACE_OCCUPIED")
    new_nodes, new_links = len(want_nodes.keys() - have_nodes.keys()), len(want_links.keys() - have_links.keys())
    if len(have_nodes) + new_nodes > gi.NODE_CAP or len(have_links) + new_links > gi.REL_CAP:
        _refuse("CAP_EXCEEDED")
    node_rows, link_rows = gi.plan(have_nodes, have_links, want_nodes, want_links)
    if node_rows or link_rows:
        total_nodes, total_links = client.totals()
        if total_nodes + new_nodes + 1 > TOTAL_NODES or total_links + new_links > TOTAL_LINKS:  # 1: the load number
            _refuse("DATABASE_LIMIT")
        client.write(ns, node_rows, link_rows)
    after_nodes, after_links, foreign = client.read_area(ns)
    active = [{i: r for i, r in rows.items() if not r["suppressed"]} for rows in (after_nodes, after_links)]
    want = [{i: r for i, r in rows.items() if not r["suppressed"]} for rows in (want_nodes, want_links)]
    if foreign or active != want:
        raise gi.Failed("READBACK_MISMATCH")
    return {
        "ns": ns,
        "records": len(active[0]),
        "links": len(active[1]),
        "written_records": len(node_rows),
        "written_links": len(link_rows),
    }


def hide(client):
    """The way back: every record and link of the real area is hidden, nothing is deleted. A later load shows them again."""
    return apply(client, NS_REAL, [], [])


# ---------------------------------------------------------------------------------------------- the made-up records


def fixture():
    """Marked made-up records in Personal, Bytalos and TGP. One person and one company have the same key in all three:
    an id without the workspace would make them one record."""
    from lifeos.platform.graph.graph_life_key import key

    nodes, links = [], []

    def node(ws, kind, word, **fields):
        fields = {"name": f"Made-up {word} {ws}", **fields} if kind in NAMED | TITLE_KINDS else fields
        row = {"kind": kind, "ws": ws, "key": key(kind.lower(), f"made up {word}"), **fields}
        nodes.append({**row, "source": f"fixture:{ws.lower()}-{word}", "source_version": "1"})
        return record_id(row)

    def link(kind, src, dst, **fields):
        ws = src.split("/", 1)[0]
        row = {"type": kind, "src": src, "dst": dst, "ws": ws, "true_from": UNKNOWN, "true_until": UNKNOWN}
        row |= {"seen_on": "2026-12-25", "source": f"fixture:{ws.lower()}-links", "source_version": "1"}
        links.append({**row, "basis": "confirmed", "confidence": "high", **fields})

    for ws in LIFE:
        person, company = node(ws, "Person", "person"), node(ws, "Company", "company")
        project, page = node(ws, "Project", f"project {ws}".replace(" ", "-")), node(ws, "Page", "page")
        node(ws, "Decision", f"decision-{ws.lower()}")
        promise = node(ws, "Commitment", "promise", status="open", due="2027-01-04")
        meeting, idea = node(ws, "Meeting", "meeting"), node(ws, "Concept", "idea", type="idea")
        link("WORKS_AT", person, company, true_from="2026-01-01")
        link("OWES", promise, person)
        link("PART_OF", promise, project)
        link("ATTENDED", person, meeting)
        link("DOCUMENTED_IN", project, page)
        link("MAY_RELATE_TO", idea, project, basis="inferred", confidence="low")
        if ws != "Personal":
            continue
        goal, skill, role = node(ws, "Goal", "goal"), node(ws, "Skill", "skill"), node(ws, "Role", "role")
        work, proof = node(ws, "Experience", "work"), node(ws, "Evidence", "proof")
        result, post, city = node(ws, "Outcome", "result"), node(ws, "Asset", "post"), node(ws, "Place", "city")
        link("SUPPORTS", project, goal)
        link("REQUIRES", role, skill)
        link("DEMONSTRATES", work, skill)
        link("SUPPORTED_BY", work, proof)
        link("PART_OF", work, project)
        link("LED_TO", work, result)
        link("LED_TO", idea, post)
        link("AT", company, city)
    return nodes, links
