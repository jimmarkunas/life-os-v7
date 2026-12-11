"""The bounded Aura cleanup on the refresh schedule: runs after both loads, for `build` and then `prod`, one namespace at a time.

  python tools/graph_index_clean_scheduled.py --state-dir /var/lib/lifeos-graph-refresh

It reads the plan (the existing selection in graph_cleanup: only SUPPRESSED records of the kinds that do not belong in that namespace, and the relationships that touch
them), prints it as counts and a digest, and then:
  - not armed (no `cleanup-armed` file in the state dir): stops there. That is the first run, a dry run whose counts are posted on the ticket;
  - armed and GI3_CLEANUP_APPROVED=1 in the environment: writes the exact rows to <state-dir>/backups/<ns>-<time>.json (mode 0600, read back and equal), then applies the SAME
    digest it just planned, and keeps the last 14 backups per namespace.
Any refusal (an active selected relationship, foreign content, an unproven or stale checkpoint, a changed plan) stops that namespace's cleanup and is printed as a fixed code;
it never fails the load, and the exit code is always 0. Output is counts and 16-character digests: never a credential, host, id or text."""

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


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


KEEP = 14
ORDER = (("build", gi.NS_BUILD), ("prod", gi.NS_PROD))


def emit(**kv):
    print(json.dumps(kv, sort_keys=True))


def prune(folder, ns, keep=KEEP):
    """Keep the newest `keep` backups of one namespace (the names sort by time)."""
    mine = sorted(p for p in pathlib.Path(folder).glob(f"{ns}-*.json"))
    for old in mine[:-keep]:
        old.unlink()


def clean_namespace(label, ns, client, store, state_dir, armed, writer, now):
    plan = graph_cleanup.current(client, store, ns)
    emit(area=label, mode="dry-run", **graph_cleanup.report(plan))
    if not armed:
        return
    if not (plan["delete_nodes"] or plan["delete_edges"]):
        emit(area=label, mode="nothing-to-clean")
        return
    folder = pathlib.Path(state_dir) / "backups"
    folder.mkdir(mode=0o700, exist_ok=True)
    path = folder / f"{ns}-{now.strftime('%Y%m%dT%H%M%S')}.json"
    result, _ = graph_cleanup.apply(client, store, ns, plan["digest16"], now, lambda snap: writer(path, snap))
    emit(area=label, mode="applied", backup_written=path.is_file(), **result)
    prune(folder, ns)


def main(argv=None, client=None, store=None, now=None, environ=None):
    environ = os.environ if environ is None else environ
    now = now or (lambda: datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0))
    ap = argparse.ArgumentParser(prog="graph_index_clean_scheduled")
    ap.add_argument("--state-dir", required=True)
    args = ap.parse_args(argv)
    armed = (pathlib.Path(args.state_dir) / "cleanup-armed").is_file()
    if armed and environ.get("GI3_CLEANUP_APPROVED") != "1":
        emit(refused="CLEANUP_NOT_APPROVED")
        return 0
    try:
        if client is None:
            client, store = _load("graph_index_sync").live_parts(read_only=not armed, allow_delete=armed)
        writer = _load("graph_index_clean").write_backup
    except (SystemExit, Exception) as error:  # a source that cannot be reached stops the cleanup, never the load
        emit(failed=str(error) if isinstance(error, SystemExit) else type(error).__name__)
        return 0
    for label, ns in ORDER:
        try:
            clean_namespace(label, ns, client, store, args.state_dir, armed, writer, now())
        except gi.Refused as error:
            emit(area=label, refused=str(error))
        except (gi.Failed, graph_aura.AuraHttpError, OSError) as error:
            emit(area=label, failed=str(error) or type(error).__name__)
    return 0


if __name__ == "__main__":
    sys.exit(main())
