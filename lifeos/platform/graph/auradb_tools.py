"""Bounded relationship lookup over the checkpoint-verified AuraDB graph."""

from datetime import datetime, timezone
import re

from lifeos.platform import ct_stamp
from lifeos.platform.graph import graph_index

_WORKSPACE = {"workspace": ("str", False)}
_TARGET_PART = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#-]{0,119}$")
MAX_RELATED = 25
OPS = {
    "auradb_related": (
        "Find related AuraDB nodes by exact name or typed node id. Returns relationship type, source, evidence day, and read time; read-only, maximum 25 results.",
        {"node": ("str", True), "limit": ("int", False), **_WORKSPACE},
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


def _read(client, store, namespace, now):
    try:
        nodes, edges = graph_index.serve(client, store, namespace, now.replace(tzinfo=None))
    except graph_index.Unserved as error:
        if str(error) == "CHECKPOINT_STALE":
            raise AuraRelatedError("stale_source") from None
        raise AuraRelatedError("source_unavailable") from None
    except Exception:  # noqa: BLE001  Aura, checkpoint, and provider details stay private
        raise AuraRelatedError("source_unavailable") from None
    return nodes, edges


def _related(start, nodes, edges, limit):
    rows = []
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
        rows.append(
            {
                "node_id": other_id,
                **({"name": other["name"]} if isinstance(other.get("name"), str) else {}),
                "relationship_type": edge["type"],
                "direction": direction,
                "source": source,
                "basis": edge.get("basis"),
                "evidence_day": edge.get("evidence_at"),
            }
        )
    rows.sort(key=lambda row: (row["relationship_type"], row["direction"], row["node_id"]))
    return rows[:limit]


def run(op, args, state):
    if op not in OPS:
        raise AuraRelatedError("unknown_operation")
    if not isinstance(args, dict) or set(args) - {"node", "limit", "workspace"}:
        raise AuraRelatedError("invalid_argument")
    if args.get("workspace", "Personal") != "Personal":
        raise AuraRelatedError("invalid_argument")
    limit = args.get("limit", MAX_RELATED)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_RELATED:
        raise AuraRelatedError("invalid_argument")

    mode, value, parts = _target(args.get("node"))
    client, store = state.get("client"), state.get("store")
    if client is None or store is None:
        raise AuraRelatedError("source_unavailable")

    now = _now(state)
    if mode == "id":
        kind = value
        namespace = graph_index.NS_BUILD if kind in graph_index.BUILD_KINDS else graph_index.NS_PROD
        start = f"{kind}:" + "#".join(parts)
        nodes, edges = _read(client, store, namespace, now)
        target = nodes.get(start)
    else:
        namespace = graph_index.NS_PROD
        nodes, edges = _read(client, store, namespace, now)
        matches = sorted(
            node_id
            for node_id, candidate in nodes.items()
            if isinstance(candidate.get("name"), str) and candidate["name"].casefold() == value.casefold()
        )
        if len(matches) > 1:
            raise AuraRelatedError("invalid_argument")
        start = matches[0] if matches else ""
        target = nodes.get(start)

    if target is None:
        raise AuraRelatedError("not_found")
    return {
        "target": {
            "node_id": start,
            **({"name": target["name"]} if isinstance(target.get("name"), str) else {}),
        },
        "related": _related(start, nodes, edges, limit),
        "provenance": {
            "source": "auradb",
            "namespace": namespace,
            "read_at": ct_stamp.stamp(now),
        },
    }


def route(op, args, tenant):
    return "personal", "read", "buzz", "buzz"
