"""The bounded Aura cleanup (LIFE-1150): a dry run by default, one namespace at a time. Nothing here runs on a schedule.

  python tools/graph_index_clean.py --ns prod                     read-only: what would go (counts, kinds, digest16) and what stays
  python tools/graph_index_clean.py --ns prod --apply --expect <digest16> --backup <file>
                                                                  delete exactly the plan with that digest, after writing the rows it deletes to <file> (mode 0600);
                                                                  needs GI3_CLEANUP_APPROVED=1 in this run's environment (the value alone authorizes nothing: Jim's approval is on the ticket)
  python tools/graph_index_clean.py --ns prod --meeting-copies   read-only: only the old per-day Meeting copies of a recurring series; add
                                                                  --apply --expect <digest16> --backup <file> to delete them, under the same rules
  python tools/graph_index_clean.py --restore <file>              write a backup's rows back into the namespace they came from, suppressed; refuses to put a build record in the personal graph

--ns is prod (suppressed build kinds), build (suppressed routine kinds) or rebuild (the never-served twin). The fixture and the pilot are refused.
Output is counts and 16-character digests; never a credential, host, id or text. Exit codes: 0 done, 2 refused before any write, 1 failed."""

import argparse
from datetime import datetime, timezone
import importlib.util
import json
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from lifeos.platform.graph import graph_aura, graph_cleanup, graph_index as gi  # noqa: E402

_spec = importlib.util.spec_from_file_location("graph_index_sync", ROOT / "tools" / "graph_index_sync.py")
sync = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sync)

NAMESPACES = {"prod": gi.NS_PROD, "build": gi.NS_BUILD, "rebuild": gi.NS_REBUILD}


def emit(**kv):
    print(json.dumps(kv, sort_keys=True))


def write_backup(path, snapshot):
    """The exact selection to a new file (mode 0600), flushed to disk and read back; raises unless the file holds precisely these rows."""
    flat = {
        "ns": snapshot["ns"],
        "nodes": list(snapshot["nodes"].values()),
        "edges": list(snapshot["edges"].values()),
        "proof": snapshot["proof"],
    }
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as handle:
        json.dump(flat, handle, sort_keys=True)
        handle.flush()
        os.fsync(handle.fileno())
    if read_backup(path) != snapshot:
        raise ValueError("backup does not equal the selection")


def read_backup(path):
    flat = json.loads(pathlib.Path(path).read_text())
    nodes, edges = {gi.node_id(n): n for n in flat["nodes"]}, {gi.edge_key(e): e for e in flat["edges"]}
    return {"ns": flat["ns"], "nodes": nodes, "edges": edges, "proof": flat.get("proof")}


def main(argv=None, client=None, store=None, now=None, environ=None):
    environ = os.environ if environ is None else environ
    now = now or (lambda: datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0))
    ap = argparse.ArgumentParser(prog="graph_index_clean")
    ap.add_argument("--ns", choices=tuple(NAMESPACES))
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--expect")
    ap.add_argument("--backup")
    ap.add_argument("--restore")
    ap.add_argument("--meeting-copies", action="store_true")
    args = ap.parse_args(argv)
    writing = args.apply or args.restore
    refused = None
    if bool(args.restore) == bool(args.ns) or (args.restore and args.apply):
        refused = "ONE_OF_NS_OR_RESTORE"
    elif args.apply and not (args.expect and args.backup):
        refused = "APPLY_NEEDS_EXPECT_AND_BACKUP"
    elif writing and environ.get("GI3_CLEANUP_APPROVED") != "1":
        refused = "CLEANUP_NOT_APPROVED"
    elif args.backup and not args.apply:
        refused = "BACKUP_IS_FOR_APPLY"
    elif args.meeting_copies and args.ns != "prod":
        refused = "MEETING_COPIES_ARE_PERSONAL"
    if refused:
        emit(refused=refused)
        return 2
    try:
        if client is None:
            client, store = sync.live_parts(read_only=not writing, allow_delete=bool(args.apply))
        if args.restore:
            emit(**graph_cleanup.restore(client, store, read_backup(args.restore), now()))
            return 0
        ns, target = NAMESPACES[args.ns], graph_cleanup.MEETING_COPIES if args.meeting_copies else None
        if not args.apply:
            emit(mode="dry-run", **graph_cleanup.report(graph_cleanup.current(client, store, ns, target)))
            return 0
        result, _ = graph_cleanup.apply(
            client, store, ns, args.expect, now(), lambda snapshot: write_backup(args.backup, snapshot), target
        )
        emit(mode="applied", **result)
        return 0
    except gi.Refused as error:
        emit(refused=str(error))
        return 2
    except (gi.Failed, graph_aura.AuraHttpError) as error:
        emit(failed=str(error) or type(error).__name__)
        return 1


if __name__ == "__main__":
    sys.exit(main())
