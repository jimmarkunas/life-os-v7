"""Governed graph retrieval for the Oracle MCP: five fixed, read-only relationship questions over the derived graph index.

Ships OFF. A question is answered only when the switch file says enabled, the caller holds a live grant for the operation
(the gate decides, before and after this module runs), the input is a plain LIFE-n or REQ-n key, and the newest checkpoint
is published, fresh and equal to what is stored (`graph_index.serve`). There is no client Cypher: the module asks for the
active records and walks them in Python; anything else, an unreadable or stale checkpoint included, is a fixed refusal, and
the router then answers from the canonical source. Fixed codes only; a refusal never carries a value."""

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys

from lifeos.platform import ct_stamp, graph_aura, graph_index, jira_ticket, memory_router

SWITCH = Path(__file__).with_name("graph_switch.json")
NS = graph_index.NS_PROD  # the one served namespace; the rebuild twin is never served
TENANT = {"Personal": "personal"}
TICKET, REQUIREMENT = re.compile(r"^LIFE-[0-9]{1,6}$"), re.compile(r"^REQ-[0-9]{1,6}$")
ENTITY = re.compile(r"^(Agent|Tool|Host|Decision|Project|Repository|Workspace):[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
RELATED_MAX = 200
_WORKSPACE = {"workspace": ("str", False)}
OPS = {
    "graph_dependency_chain": (
        "Every ticket that must finish before one ticket, with its depth (1 = directly blocks it), from the derived graph index; read only, with provenance.",
        {"ticket": ("str", True), **_WORKSPACE},
    ),
    "graph_blockers_of": (
        "The tickets that directly block one ticket, from the derived graph index; read only, with provenance.",
        {"ticket": ("str", True), **_WORKSPACE},
    ),
    "graph_tickets_for_requirement": (
        "The tickets that implement one requirement, each with its status and pull requests, from the derived graph index; read only, with provenance.",
        {"requirement": ("str", True), **_WORKSPACE},
    ),
    "graph_requirements_for_ticket": (
        "The requirements one ticket implements, and the requirements put at risk if it slips (those implemented by tickets it blocks); read only, with provenance.",
        {"ticket": ("str", True), **_WORKSPACE},
    ),
    "graph_related": (
        "Everything the derived graph index relates to one agent, tool, host, decision, project, repository, ticket or requirement (who uses, owns, depends on, affects or documents it), each link with its evidence day, confirmed or inferred, and source reference; read only, with provenance.",
        {"entity": ("str", True), **_WORKSPACE},
    ),
    "graph_delivered_by": (
        "The pull requests that deliver one ticket, with their state, from the derived graph index; read only, with provenance.",
        {"ticket": ("str", True), **_WORKSPACE},
    ),
}


class GraphError(ValueError):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def enabled(path=SWITCH):
    """True only when the switch file says `{"enabled": true}`; a missing or unreadable file is off."""
    try:
        return json.loads(path.read_text()).get("enabled") is True
    except Exception:  # noqa: BLE001
        return False


def route(op, args, tenant):
    """-> (tenant, action, account, service) for the gate: Personal only, read only."""
    return TENANT.get(args.get("workspace", "Personal"), "unknown"), "read", "buzz", "buzz"


def _start(op, args):
    if op == "graph_related":
        entity = args.get("entity")
        if not isinstance(entity, str):
            raise GraphError("invalid_argument")
        if TICKET.match(entity):
            return "Ticket:" + entity
        if REQUIREMENT.match(entity):
            return "Requirement:" + entity
        if not ENTITY.match(entity):
            raise GraphError("invalid_argument")
        return entity
    key = args.get("requirement" if op == "graph_tickets_for_requirement" else "ticket")
    pattern = REQUIREMENT if op == "graph_tickets_for_requirement" else TICKET
    if not isinstance(key, str) or not pattern.match(key):
        raise GraphError("invalid_argument")
    return ("Requirement:" if pattern is REQUIREMENT else "Ticket:") + key


def _walk(edges, start, forward):
    """Breadth first over BLOCKS: forward follows what `start` blocks, backward what blocks `start`. -> [(node id, depth)]."""
    seen, order, level = {start}, [], [start]
    depth = 0
    while level:
        depth += 1
        nxt = []
        for here in level:
            for (kind, src, dst), _edge in sorted(edges.items()):
                if kind == "BLOCKS" and (src if forward else dst) == here:
                    there = dst if forward else src
                    if there not in seen:
                        seen.add(there)
                        nxt.append(there)
                        order.append((there, depth))
        level = nxt
    return order


def _key(node_id):
    return node_id.split(":", 1)[1]


def _targets(edges, ticket, kind):
    return sorted(dst for (k, src, dst) in edges if k == kind and src == ticket)


def answer(op, start, nodes, edges):
    """The data of one question over the served (active) records."""
    if start not in nodes:
        raise GraphError("not_found")
    if op == "graph_related":
        links = []
        for (kind, src, dst), edge in sorted(edges.items()):
            if start in (src, dst) and kind in graph_index.PROVENANCE_TYPES:
                links.append(
                    {
                        "type": kind,
                        "direction": "out" if src == start else "in",
                        "node": dst if src == start else src,
                        **{name: edge.get(name) for name in ("basis", "evidence_at", "ref")},
                    }
                )
        return {"related": links[:RELATED_MAX], "truncated": len(links) > RELATED_MAX}
    if op == "graph_blockers_of":
        return {"blockers": [{"key": _key(n)} for n, depth in _walk(edges, start, False) if depth == 1]}
    if op == "graph_dependency_chain":
        return {"chain": [{"key": _key(n), "depth": d} for n, d in _walk(edges, start, False)]}
    if op == "graph_delivered_by":
        return {
            "pull_requests": [
                {"key": _key(p), "state": nodes[p]["state"]} for p in _targets(edges, start, "DELIVERED_BY")
            ]
        }
    if op == "graph_tickets_for_requirement":
        tickets = sorted(src for (k, src, dst) in edges if k == "IMPLEMENTS" and dst == start)
        return {
            "tickets": [
                {
                    "key": _key(t),
                    "status": nodes[t]["status"],
                    "pull_requests": [_key(p) for p in _targets(edges, t, "DELIVERED_BY")],
                }
                for t in tickets
            ]
        }
    direct = _targets(edges, start, "IMPLEMENTS")
    risk = {}
    for blocked, depth in _walk(edges, start, True):
        for requirement in _targets(edges, blocked, "IMPLEMENTS"):
            if requirement not in direct and requirement not in risk:
                risk[requirement] = {"key": _key(requirement), "through": _key(blocked), "depth": depth}
    return {
        "implements": [{"key": _key(r), "status": nodes[r]["status"]} for r in direct],
        "at_risk": sorted(risk.values(), key=lambda r: (r["depth"], r["key"])),
    }


def run(op, args, state):
    """-> the answer with its provenance, or raises GraphError(reason). Zero reads of the graph while the switch is off,
    the input is not a plain key, or the checkpoint cannot be served."""
    if op not in OPS:
        raise GraphError("unknown_operation")
    if not (state.get("switch") or enabled)():
        raise GraphError("operation_disabled")
    if args.get("workspace", "Personal") not in TENANT:
        raise GraphError("invalid_argument")
    start = _start(op, args)
    why = {}

    def graph(_question):
        try:
            return _served(op, start, state)
        except GraphError as error:
            why["reason"] = error.reason
            return None

    def authorize(store, phase):
        """The gate already authorized the graph operation. The canonical fallback is allowed only while the same caller
        also holds a live grant for the Jira lookup, checked again on every call."""
        return store == memory_router.GRAPH or _canonical_allowed(args, state)

    providers = {"graph": graph, "honcho": lambda _q: None, "canonical": _canonical(op, start, state)}
    out = memory_router.answer("", providers, authorize, chosen=memory_router.GRAPH)
    if out["ok"]:
        if "fallback" not in out:
            return out["result"]
        return {
            **out["result"]["data"],
            "provenance": out["result"]["provenance"],
            "fallback": True,
            "reason": out["reason"],
        }
    if why.get("reason") in ("invalid_argument", "not_found"):
        raise GraphError(why["reason"])
    raise GraphError(why.get("reason", "source_unavailable"))


CANONICAL_READS = 40  # a dependency chain longer than this is not rebuilt from Jira; the answer is then DEGRADED


def _canonical(op, start, state):
    """The Jira provider for the two dependency questions, or a provider that answers nothing."""
    read = state.get("jira_read")
    key = start.split(":", 1)[1]
    if read is None or op not in ("graph_blockers_of", "graph_dependency_chain"):
        return lambda _q: None

    def provider(_question):
        try:
            seen, order, level, reads = {key}, [], [key], 0
            depth = 0
            while level and (op == "graph_dependency_chain" or depth < 1):
                depth += 1
                nxt = []
                for here in level:
                    reads += 1
                    if reads > CANONICAL_READS:
                        return None
                    for blocker in read(here)["blocked_by"]:
                        if blocker not in seen:
                            seen.add(blocker)
                            nxt.append(blocker)
                            order.append((blocker, depth))
                level = nxt
        except jira_ticket.TicketError:
            return None
        now = datetime.now(timezone.utc)
        data = (
            {"blockers": [{"key": k} for k, _ in order]}
            if op == "graph_blockers_of"
            else {"chain": [{"key": k, "depth": d} for k, d in sorted(order, key=lambda x: (x[1], x[0]))]}
        )
        return {
            "data": data,
            "freshness": "fresh",
            "provenance": {"source": "jira", "key": key, "fetched_at": ct_stamp.stamp(now)},
        }

    return provider


def _canonical_allowed(args, state):
    """True when the verified caller holds a live Personal read grant for `jira_ticket` right now."""
    client_id = args.get("_client")
    if not isinstance(client_id, str) or state.get("jira_read") is None:
        return False
    try:
        from lifeos.platform import mcp_access

        access = state.get("access") or mcp_access.load()
        client = None
        for facts in ({"credential": client_id}, {"oauth_client": client_id}):
            try:
                client = mcp_access.identify(access, "http", facts)
                break
            except Exception:  # noqa: BLE001
                continue
        if client is None:
            return False
        out = mcp_access.call(
            access, client, "personal", "jira_ticket", "read", "buzz", "buzz", lambda: True, lambda _r: None
        )
        return bool(out.executed)
    except Exception:  # noqa: BLE001  an unreadable grant file is a no
        return False


def _served(op, start, state):
    """The graph answer from the served records, or GraphError(reason)."""
    client, store = state.get("client"), state.get("store")
    if client is None or store is None:
        raise GraphError("source_unavailable")
    now = state["now"]() if state.get("now") else datetime.now(timezone.utc).replace(tzinfo=None)
    try:
        nodes, edges = graph_index.serve(client, store, NS, now)
        row = store.latest(NS)
    except graph_index.Unserved as unserved:
        raise GraphError("stale_source" if str(unserved) == "CHECKPOINT_STALE" else "source_unavailable") from None
    except Exception:  # noqa: BLE001  an unreadable checkpoint or graph is never answered from
        raise GraphError("source_unavailable") from None
    data = answer(op, start, nodes, edges)
    return {
        **data,
        "provenance": {
            "source": "graph_index",
            "ns": NS,
            "key": start.split(":", 1)[1],
            "generation": row["generation"],
            "published_at": ct_stamp.stamp(row["published_at"].replace(tzinfo=timezone.utc)),
            "fetched_at": ct_stamp.stamp(now.replace(tzinfo=timezone.utc)),
        },
    }


def wire(environ, state):
    """Fill the state from the environment: the checkpoint store when all four CKPT_DB names are present, and a read-only Aura
    client (a standard-library HTTPS reader that can send only the fixed read statements) when the three Aura names are.
    Either one missing leaves the graph unavailable."""
    config = {
        "host": (environ.get("CKPT_DB_HOST") or "").strip(),
        "name": (environ.get("CKPT_DB_NAME") or "").strip(),
        "user": (environ.get("CKPT_DB_USER") or "").strip(),
        "password": (environ.get("CKPT_DB_PASSWORD") or "").strip(),
    }
    if all(config.values()):
        state["store"] = graph_index.CheckpointStore(_connect(config))
    aura = [
        (environ.get("NEO4J_AURA_FREE_URI") or "").strip(),
        (environ.get("NEO4J_AURA_FREE_USERNAME") or "").strip(),
        (environ.get("NEO4J_AURA_FREE_PASSWORD") or "").strip(),
    ]
    jira = {}
    jira_ticket.wire(environ, jira)
    state["jira_read"] = jira.get("read")
    if all(aura):
        try:
            state["client"] = graph_index.AuraClient(graph_aura.HttpDriver(*aura, read_only=True))
        except graph_aura.AuraHttpError:
            state["client"] = None


def _connect(config):
    def connect():
        vendor = str(Path(__file__).resolve().parents[2] / "vendor")
        if vendor not in sys.path and Path(vendor).is_dir():
            sys.path.append(vendor)
        return graph_index.connect_checkpoint(config)()

    return connect
