"""Full Aura graph backup and restore (LIFE-1257): every namespace in one owner-only file, and a restore that is a dry run unless told otherwise.

  python tools/graph_index_backup.py --backup <file>     read-only: write every namespace (and the pilot data) to a new file (mode 0600), flush, read it back, print counts and sha256
  python tools/graph_index_backup.py --restore <file>    dry run: what a restore would write back (rows the namespace lacks now), nothing is written
  python tools/graph_index_backup.py --restore <file> --apply   write back only the rows the namespace lacks, with their original suppressed flag; needs GI3_CLEANUP_APPROVED=1

A restore never overwrites a row that exists now and never writes into a pilot namespace (their own tool owns them). After an applied restore the next graph refresh run
publishes a new checkpoint. Output is counts and 16-character digests; never a credential, host, id or text. Exit codes: 0 done, 2 refused, 1 failed."""

import argparse
import hashlib
import json
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from lifeos.platform.graph import graph_aura, graph_index as gi  # noqa: E402

SERVED = (gi.NS_FIXTURE, gi.NS_PROD, gi.NS_REBUILD, gi.NS_BUILD)


def emit(**kv):
    print(json.dumps(kv, sort_keys=True))


def read_pilot(client, ns):
    """The pilot's rows as the pilot tool reads them (its own labels), kept only so a backup holds them; restore never writes them."""
    return (
        client._run(gi.PILOT_NODES, "READ", ns=ns),
        client._run(gi.PILOT_EDGES, "READ", ns=ns),
    )


def snapshot_all(client):
    """-> {"namespaces": {ns: {nodes, edges, foreign}}, "pilots": {ns: {nodes, edges}}, "totals": {nodes, edges}}; read-only."""
    spaces = {}
    for ns in SERVED:
        nodes, edges, foreign = client.read_namespace(ns)
        spaces[ns] = {
            "nodes": [nodes[k] for k in sorted(nodes)],
            "edges": [edges[k] for k in sorted(edges)],
            "foreign": foreign,
        }
    pilots = {}
    for ns in gi.PILOT_NAMESPACES:
        nodes, edges = read_pilot(client, ns)
        pilots[ns] = {"nodes": nodes, "edges": edges}
    totals = {
        "nodes": client._run(gi.READ_TOTAL_NODES, "READ")[0]["c"],
        "edges": client._run(gi.READ_TOTAL_RELS, "READ")[0]["c"],
    }
    return {"namespaces": spaces, "pilots": pilots, "totals": totals}


def counts(snapshot):
    out = {ns: [len(v["nodes"]), len(v["edges"])] for ns, v in snapshot["namespaces"].items()}
    out.update({ns: [len(v["nodes"]), len(v["edges"])] for ns, v in snapshot["pilots"].items()})
    return out


def write_backup(path, snapshot):
    """A new file (never overwrites), mode 0600, flushed to disk and read back equal. -> sha256 of the file."""
    data = json.dumps(snapshot, sort_keys=True).encode()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    raw = pathlib.Path(path).read_bytes()
    if raw != data or json.loads(raw) != json.loads(data):
        raise ValueError("backup does not equal the snapshot")
    return hashlib.sha256(raw).hexdigest()


def plan_restore(client, snapshot):
    """-> {ns: (nodes_to_write, edges_to_write, conflicts)} for the served namespaces: rows the namespace lacks, and rows that differ from the file (left alone)."""
    plan = {}
    for ns, saved in snapshot["namespaces"].items():
        if ns not in SERVED:
            raise gi.Refused("RESTORE_NAMESPACE_NOT_ALLOWED")
        held, held_edges, foreign = client.read_namespace(ns)
        if foreign:
            raise gi.Refused("NAMESPACE_OCCUPIED")
        nodes, edges = gi.validate_all(saved["nodes"], saved["edges"], stored=True)
        missing_nodes = {k: v for k, v in nodes.items() if k not in held}
        missing_edges = {k: v for k, v in edges.items() if k not in held_edges}
        conflicts = sum(1 for k in set(nodes) & set(held) if held[k] != nodes[k]) + sum(
            1 for k in set(edges) & set(held_edges) if held_edges[k] != edges[k]
        )
        plan[ns] = (missing_nodes, missing_edges, conflicts)
    return plan


def apply_restore(client, plan):
    """Write each namespace's missing rows with their original flags, then read back that every one is present."""
    for ns, (nodes, edges, _) in plan.items():
        if nodes or edges:
            client.write(ns, nodes, edges)
        after_nodes, after_edges, foreign = client.read_namespace(ns)
        if foreign or not (set(nodes) <= set(after_nodes) and set(edges) <= set(after_edges)):
            raise gi.Failed("RESTORE_READBACK_MISMATCH")


def main(argv=None, client=None, environ=None):
    environ = os.environ if environ is None else environ
    ap = argparse.ArgumentParser(prog="graph_index_backup")
    ap.add_argument("--backup")
    ap.add_argument("--restore")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    refused = None
    if bool(args.backup) == bool(args.restore) or (args.apply and not args.restore):
        refused = "ONE_OF_BACKUP_OR_RESTORE"
    elif args.apply and environ.get("GI3_CLEANUP_APPROVED") != "1":
        refused = "RESTORE_NOT_APPROVED"
    if refused:
        emit(refused=refused)
        return 2
    try:
        if client is None:
            import importlib.util

            spec = importlib.util.spec_from_file_location("graph_index_sync", ROOT / "tools" / "graph_index_sync.py")
            sync = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(sync)
            client, _ = sync.live_parts(read_only=not args.apply)
        if args.backup:
            snap = snapshot_all(client)
            digest = write_backup(args.backup, snap)
            emit(mode="backup", counts=counts(snap), totals=snap["totals"], sha256=digest)
            return 0
        snap = json.loads(pathlib.Path(args.restore).read_text())
        plan = plan_restore(client, snap)
        summary = {ns: {"write_nodes": len(n), "write_edges": len(e), "conflicts": c} for ns, (n, e, c) in plan.items()}
        if args.apply:
            apply_restore(client, plan)
            emit(mode="restored", namespaces=summary)
        else:
            emit(mode="restore-dry-run", namespaces=summary)
        return 0
    except gi.Refused as error:
        emit(refused=str(error))
        return 2
    except (gi.Failed, graph_aura.AuraHttpError, ValueError) as error:
        emit(failed=str(error) or type(error).__name__)
        return 1


if __name__ == "__main__":
    sys.exit(main())
