"""The full graph backup and its restore: a file that holds every namespace, a dry run that writes nothing, and a restore that only fills what is missing. Fabricated records only."""

import importlib.util
import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
import stat
import tempfile
import unittest

from lifeos.platform.graph import graph_index as gi

_spec = importlib.util.spec_from_file_location(
    "graph_index_backup", Path(__file__).resolve().parents[2] / "tools" / "graph_index_backup.py"
)
backup = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(backup)


def ticket(n, sup=False):
    return {"kind": "Ticket", "key": f"LIFE-{n}", "status": "Done", "suppressed": sup}


class Client:
    """One memory namespace per name, plus the pilot and total reads the backup makes."""

    def __init__(self):
        self.spaces = {}

    def space(self, ns):
        return self.spaces.setdefault(ns, gi.MemoryClient())

    def read_namespace(self, ns):
        return self.space(ns).read_namespace(ns)

    def write(self, ns, nodes, edges):
        self.space(ns).write(ns, nodes, edges)

    def _run(self, text, mode, **params):
        if text in (gi.PILOT_NODES, gi.PILOT_EDGES):
            return []
        total = sum(len(s.nodes) for s in self.spaces.values())
        return [{"c": total if text == gi.READ_TOTAL_NODES else 0}]


def seeded():
    client = Client()
    client.write(gi.NS_BUILD, {gi.node_id(n): n for n in (ticket(1), ticket(2, True), ticket(3, True))}, {})
    client.write(gi.NS_PROD, {gi.node_id(n): n for n in (ticket(9),)}, {})
    return client


def run(argv, client, environ=None):
    out = io.StringIO()
    with redirect_stdout(out):
        code = backup.main(argv, client=client, environ=environ or {})
    return code, json.loads(out.getvalue())


class Backup(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "full.json")

    def tearDown(self):
        self.dir.cleanup()

    def test_the_file_holds_every_namespace_is_owner_only_and_is_never_overwritten(self):
        client = seeded()
        code, got = run(["--backup", self.path], client)
        self.assertEqual(code, 0)
        self.assertEqual(got["counts"][gi.NS_BUILD], [3, 0])
        self.assertEqual(got["counts"][gi.NS_PROD], [1, 0])
        self.assertEqual(got["totals"]["nodes"], 4)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        self.assertEqual(len(got["sha256"]), 64)
        with self.assertRaises(FileExistsError):
            backup.write_backup(self.path, backup.snapshot_all(client))

    def test_a_restore_is_a_dry_run_that_writes_nothing_unless_applied_and_approved(self):
        client = seeded()
        run(["--backup", self.path], client)
        for key in (gi.node_id(ticket(2, True)), gi.node_id(ticket(3, True))):
            del client.space(gi.NS_BUILD).nodes[key]
        code, got = run(["--restore", self.path], client)
        self.assertEqual((code, got["mode"], got["namespaces"][gi.NS_BUILD]["write_nodes"]), (0, "restore-dry-run", 2))
        self.assertEqual(len(client.space(gi.NS_BUILD).nodes), 1)  # nothing written
        self.assertEqual(run(["--restore", self.path, "--apply"], client)[0], 2)  # not approved
        code, got = run(["--restore", self.path, "--apply"], client, {"GI3_CLEANUP_APPROVED": "1"})
        self.assertEqual((code, got["mode"]), (0, "restored"))
        nodes = client.space(gi.NS_BUILD).nodes
        self.assertEqual(len(nodes), 3)
        self.assertTrue(nodes[gi.node_id(ticket(2))]["suppressed"])  # the original flag, not forced
        self.assertEqual(run(["--restore", self.path], client)[1]["namespaces"][gi.NS_BUILD]["write_nodes"], 0)

    def test_a_row_that_exists_now_is_never_overwritten(self):
        client = seeded()
        run(["--backup", self.path], client)
        client.space(gi.NS_BUILD).nodes[gi.node_id(ticket(1))]["status"] = "In Progress"
        code, got = run(["--restore", self.path, "--apply"], client, {"GI3_CLEANUP_APPROVED": "1"})
        self.assertEqual((code, got["namespaces"][gi.NS_BUILD]["conflicts"]), (0, 1))
        self.assertEqual(client.space(gi.NS_BUILD).nodes[gi.node_id(ticket(1))]["status"], "In Progress")

    def test_exactly_one_of_backup_or_restore(self):
        self.assertEqual(run([], Client())[0], 2)
        self.assertEqual(run(["--backup", self.path, "--restore", self.path], Client())[0], 2)


if __name__ == "__main__":
    unittest.main()
