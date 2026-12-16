"""Bounded relationship lookup over the checkpoint-verified AuraDB graph."""

from datetime import datetime, timedelta, timezone
import re
import threading

from lifeos.platform import ct_stamp
from lifeos.platform.graph import graph_index, graph_life_key, graph_tools

_WORKSPACE = {"workspace": ("str", False)}
_TARGET_PART = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#-]{0,119}$")
MAX_RELATED = 25
MAX_CANDIDATES = 3
LATEST_MEETINGS = 3
MAX_OFFSET = 100000
OPS = {
    "auradb_related": (
        "Find related AuraDB nodes by exact name or typed node id, including people, companies and meetings (Person:<name> or the key a link returns). Returns relationship type, source, evidence day, read time and the namespace that answered; an ambiguous name returns up to 3 named candidates with companies, links to Jim and sources. Identity links (works at, founded, worked for and every other non-meeting link) come first, then meetings newest first; `meetings` gives the meeting count and the 3 newest. Read-only, maximum 25 results a page: pass the answer's next_cursor as cursor for the next page.",
        {"node": ("str", True), "limit": ("int", False), "cursor": ("str", False), **_WORKSPACE},
    ),
}


class AuraRelatedError(ValueError):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def _target(raw):
    if not isinstance(raw, str):
        raise AuraRelatedError("invalid_argument")
    value = raw.strip()
    if not value or len(value) > 200 or any(ord(char) < 32 for char in value):
        raise AuraRelatedError("invalid_argument")

    kind, separator, key = value.partition(":")
    if separator and kind in graph_tools.LIFE_KEY:
        if not graph_tools.LIFE_ENTITY.match(value):
            raise AuraRelatedError("invalid_argument")
        return (
            "life",
            value,
            [],
        )  # Person:<name> or Person:<key>; resolved like graph_related once the namespace is read
    if separator and kind in graph_index.KINDS:
        identity = graph_index.KINDS[kind][0]
        parts = key.split("#") if len(identity) > 1 else [key]
        if (
            len(parts) != len(identity)
            or any(not _TARGET_PART.fullmatch(part) for part in parts)
            or ("number" in identity and not parts[identity.index("number")].isdigit())
        ):
            raise AuraRelatedError("invalid_argument")
        return "id", kind, parts
    return "name", value, []


def _now(state):
    value = state.get("now")() if state.get("now") else datetime.now(timezone.utc)
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


# One Aura read at a time, and one held copy per namespace while its checkpoint stays the same. Each read of the people graph held ~115 MB
# (the unit allows 256 MB), so a burst of parallel person questions ran the gateway out of memory and answered source_unavailable
# (Dec 15 2026, 7:24 PM CT). The checkpoint row is read every time and the copy is reused only while the row is the very
# one the copy was verified against and is still fresh, so a new refresh or an expired checkpoint is never served from the copy.
_LOCK = threading.Lock()
_HELD = {}


def _read(client, store, namespace, now):
    try:
        with _LOCK:
            row = store.latest(namespace)
            mark = row and (
                row.get("generation"),
                row.get("status"),
                row.get("published_at"),
                row.get("checksum"),
                row.get("membership_digest"),
            )
            held = _HELD.get(namespace)
            fresh = (
                row
                and row.get("published_at")
                and now.replace(tzinfo=None) - row["published_at"] <= timedelta(hours=graph_index.FRESH_HOURS)
            )
            if held and mark and held[0] == mark and row.get("status") == "published" and fresh:
                return held[1], held[2]
            nodes, edges = graph_index.serve(client, store, namespace, now.replace(tzinfo=None))
            _HELD[namespace] = (mark, nodes, edges)
            return nodes, edges
    except graph_index.Unserved as error:
        if str(error) == "CHECKPOINT_STALE":
            raise AuraRelatedError("stale_source") from None
        raise AuraRelatedError("source_unavailable") from None
    except Exception:  # noqa: BLE001  Aura, checkpoint, and provider details stay private
        raise AuraRelatedError("source_unavailable") from None


def key_people(state, limit):
    """-> (rows, published_at): people with a stated relationship (high confidence first, then by name) from the served checkpoint."""
    now = _now(state)
    nodes, _ = _read(state["client"], state["store"], graph_index.NS_PROD, now)
    rows = sorted(
        (
            {"name": n["name"], "relationship": n["rel"], "confidence": n.get("relc") or "low"}
            for n in nodes.values()
            if n.get("kind") == "Person"
            and isinstance(n.get("name"), str)
            and isinstance(n.get("rel"), str)
            and n["rel"]
        ),
        key=lambda row: (row["confidence"] != "high", row["name"].casefold()),
    )
    return rows[:limit], state["store"].latest(graph_index.NS_PROD)["published_at"]


def _related(start, nodes, edges, limit, offset):
    """One page of links: identity links first, then meetings newest first, with a meeting summary and a cursor."""
    links, meetings = [], []
    for edge in edges.values():
        if edge["src"] == start:
            direction, other_id = "out", edge["dst"]
        elif edge["dst"] == start:
            direction, other_id = "in", edge["src"]
        else:
            continue
        other = nodes.get(other_id)
        source = edge.get("ref")
        if other is None or not isinstance(source, str) or not source:
            continue
        row = {
            "node_id": other_id,
            **({"name": other["name"]} if isinstance(other.get("name"), str) else {}),
            "relationship_type": edge["type"],
            "direction": direction,
            "source": source,
            "basis": edge.get("basis"),
            "evidence_day": edge.get("evidence_at"),
        }
        (meetings if other.get("kind") == "Meeting" else links).append(row)
    links.sort(key=lambda row: (row["relationship_type"], row["direction"], row["node_id"]))
    meetings.sort(key=lambda row: (str(row["evidence_day"] or ""), row["node_id"]), reverse=True)
    ordered = links + meetings
    end = offset + limit
    summary = {"count": len(meetings), "latest": meetings[:LATEST_MEETINGS]}
    return ordered[offset:end], summary, (str(end) if end < len(ordered) else None)


def run(op, args, state):
    if op not in OPS:
        raise AuraRelatedError("unknown_operation")
    if not isinstance(args, dict) or set(args) - {"node", "limit", "cursor", "workspace"}:
        raise AuraRelatedError("invalid_argument")
    if args.get("workspace", "Personal") != "Personal":
        raise AuraRelatedError("invalid_argument")
    limit = args.get("limit", MAX_RELATED)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_RELATED:
        raise AuraRelatedError("invalid_argument")
    cursor = args.get("cursor", "0")
    if not isinstance(cursor, str) or not cursor.isdigit() or len(cursor) > 6 or int(cursor) > MAX_OFFSET:
        raise AuraRelatedError("invalid_argument")
    offset = int(cursor)

    mode, value, parts = _target(args.get("node"))
    client, store = state.get("client"), state.get("store")
    if client is None or store is None:
        raise AuraRelatedError("source_unavailable")

    now = _now(state)
    provenance = {"source": "auradb", "read_at": ct_stamp.stamp(now)}
    if mode == "id":
        kind = value
        namespace = graph_index.NS_BUILD if kind in graph_index.BUILD_KINDS else graph_index.NS_PROD
        start = f"{kind}:" + "#".join(parts)
        nodes, edges = _read(client, store, namespace, now)
    elif mode == "life":
        namespace = graph_index.NS_PROD  # the people graph the refresh writes
        nodes, edges = _read(client, store, namespace, now)
        try:
            start = graph_tools._resolve(graph_tools._start("graph_related", {"entity": value}), value, nodes, edges)
        except graph_tools.Ambiguous as many:
            found = [
                _candidate(f"{value.split(':', 1)[0]}:{candidate['key']}", nodes, edges)
                for candidate in many.candidates[:MAX_CANDIDATES]
            ]
            return _ambiguous(found, many.matches, {**provenance, "namespace": namespace})
    else:
        namespace = graph_index.NS_PROD
        nodes, edges = _read(client, store, namespace, now)
        want = graph_life_key.norm(value)

        def named(candidate):
            return (
                isinstance(candidate.get("name"), str)
                and want
                and want
                in (graph_life_key.norm(n) for n in (candidate["name"], *(candidate.get("alias") or "").split("; ")))
            )

        person_matches = sorted(
            node_id for node_id, candidate in nodes.items() if candidate.get("kind") == "Person" and named(candidate)
        )
        matches = person_matches or sorted(node_id for node_id, candidate in nodes.items() if named(candidate))
        if len(matches) > 1:
            found = [_candidate(node_id, nodes, edges) for node_id in matches[:MAX_CANDIDATES]]
            return _ambiguous(found, len(matches), {**provenance, "namespace": namespace})
        start = matches[0] if matches else ""

    target = nodes.get(start)
    if target is None:
        raise AuraRelatedError("not_found")
    page, meetings, next_cursor = _related(start, nodes, edges, limit, offset)
    return {
        "target": {
            "node_id": start,
            **({"name": target["name"]} if isinstance(target.get("name"), str) else {}),
        },
        "related": page,
        "meetings": meetings,
        "next_cursor": next_cursor,
        "provenance": {**provenance, "namespace": namespace},
    }


def _candidate(node_id, nodes, edges):
    """Describe one ambiguous person from its served nodes and source-bearing edges."""
    node = nodes.get(node_id, {})
    companies, sources, links_to_jim = set(), set(), []
    for edge in edges.values():
        if edge["src"] != node_id and edge["dst"] != node_id:
            continue
        ref = edge.get("ref")
        if isinstance(ref, str) and ref:
            sources.add(ref)
        other_id = edge["dst"] if edge["src"] == node_id else edge["src"]
        other = nodes.get(other_id, {})
        if other.get("kind") == "Company" and isinstance(other.get("name"), str):
            companies.add(other["name"])
        if edge["type"] == "DOCUMENTED_IN" and isinstance(ref, str) and ref:
            links_to_jim.append({"source": ref, "how": "recorded in Jim's source"})
    out = {
        "node_id": node_id,
        **({"name": node["name"]} if isinstance(node.get("name"), str) else {}),
        "companies": sorted(companies),
        "link_to_jim": sorted(links_to_jim, key=lambda item: item["source"]),
        "sources": sorted(sources),
    }
    if isinstance(node.get("rel"), str) and node["rel"]:
        out["relationship"] = {"description": node["rel"], "confidence": node.get("relc")}
    return out


def _ambiguous(candidates, matches, provenance):
    """Two or more nodes carry the name: no guess and no related nodes, only who to ask for by id."""
    return {
        "target": None,
        "ambiguous": {"matches": matches, "candidates": candidates},
        "related": [],
        "provenance": provenance,
    }


def route(op, args, tenant):
    return "personal", "read", "buzz", "buzz"
