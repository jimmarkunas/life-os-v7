"""Read-only: the five legacy graph questions (dependency chain, blockers, tickets for a requirement, requirements for a ticket, delivering pull requests) and the related-links question, asked of every active node of build-v1 and of the never-served twin gi3-rebuild-v1, answers compared. Prints counts only; writes nothing.

python tools/graph_index_queries.py --live          Oracle, as the host user (the same read-only Aura reach as graph_index_sync.py --readback)
"""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from lifeos.platform.graph import graph_index as gi, graph_tools  # noqa: E402

OPS = (
    "graph_dependency_chain",
    "graph_blockers_of",
    "graph_tickets_for_requirement",
    "graph_requirements_for_ticket",
    "graph_delivered_by",
    "graph_related",
)


def active(client, ns):
    """The active records of one namespace, as a reader would be given them."""
    nodes, edges, foreign = client.read_namespace(ns)
    keep = {k: v for k, v in nodes.items() if not v["suppressed"]}
    live = {k: v for k, v in edges.items() if not v["suppressed"] and v["src"] in keep and v["dst"] in keep}
    return keep, live, foreign


def ask(op, start, nodes, edges):
    try:
        return graph_tools.answer(op, start, nodes, edges)
    except graph_tools.GraphError as why:
        return {"error": str(why)}


def compare(client, left=gi.NS_BUILD, right=gi.NS_REBUILD):
    """-> counts: records per namespace and, per question, how many nodes were asked and how many answers differ."""
    (n1, e1, f1), (n2, e2, f2) = active(client, left), active(client, right)
    out = {"nodes": [len(n1), len(n2)], "edges": [len(e1), len(e2)], "foreign": [f1, f2], "asked": {}, "differ": {}}
    for op in OPS:
        starts = sorted(set(n1) | set(n2))
        out["asked"][op] = len(starts)
        out["differ"][op] = sum(ask(op, s, n1, e1) != ask(op, s, n2, e2) for s in starts)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(prog="graph_index_queries")
    ap.add_argument("--live", action="store_true")
    args = ap.parse_args(argv)
    if not args.live:
        raise SystemExit("--live is the only mode")
    import graph_index_sync  # noqa: PLC0415

    client, _store = graph_index_sync.live_parts(read_only=True)
    print(json.dumps(compare(client), sort_keys=True))


if __name__ == "__main__":
    main()
