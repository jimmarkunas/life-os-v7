"""Deterministic, independent replay of the retained eligible records into separate personal and build test namespaces.

The loader entry point (`tools/graph_index_sync.py`) is driven with injected records and in-memory Aura and checkpoint fakes, one pair per run, so
nothing is shared between runs and nothing touches production. The same records, in any order, give the same stored graph, counts, checksums and
published checkpoints; suppression survives a replay; and the routine ticket, pull request, proof and requirement records an earlier decision
excluded are never written back, whatever the source still offers."""

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
import importlib.util
import io
import json
from pathlib import Path
import random
import unittest

from lifeos.platform.graph import graph_index as gi
from tests.platform.test_graph_ontology import edges as all_edges, nodes as all_nodes

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("graph_index_sync", ROOT / "tools" / "graph_index_sync.py")
sync = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sync)
NOW = datetime(2026, 12, 4, 12, 0, 0)


SHORT = {gi.NS_PROD: "prod", gi.NS_BUILD: "build"}


def run(ns, nodes, edges, client, store, times=2):
    out = io.StringIO()
    with redirect_stdout(out):
        code = sync.main(
            ["--source", "real", "--ns", SHORT.get(ns, ns), "--apply", "--times", str(times)],
            client=client,
            store=store,
            now=lambda: NOW,
            records=lambda: (list(nodes), list(edges), {}),
            environ={},
        )
    lines = [json.loads(line) for line in out.getvalue().splitlines() if line.startswith("{")]
    lines = [line for line in lines if "checksum16" in line]
    return code, lines


def stored(client, ns):
    nodes, edges, foreign = client.read_namespace(ns)
    return nodes, edges, foreign


def fingerprint(client, store, ns):
    nodes, edges, _ = stored(client, ns)
    row = store.latest(ns)
    return {
        "counts": gi.counts(nodes, edges),
        "checksum": gi.checksum(nodes, edges),
        "membership": gi.membership_digest(nodes, edges),
        "checkpoint": {
            k: row[k]
            for k in ("generation", "status", "nodes", "edges", "checksum", "membership_digest", "published_at")
        },
    }


class Replay(unittest.TestCase):
    def fresh(self, ns, nodes, edges, shuffle=None):
        nodes, edges = list(nodes), list(edges)
        if shuffle is not None:
            random.Random(shuffle).shuffle(nodes)
            random.Random(shuffle).shuffle(edges)
        client, store = gi.MemoryClient(), gi.MemoryStore()
        code, lines = run(ns, nodes, edges, client, store)
        self.assertEqual(code, 0, lines)
        return client, store, lines

    def test_two_independent_replays_in_any_order_give_the_same_graph_counts_checksums_and_checkpoints(self):
        for ns in (gi.NS_PROD, gi.NS_BUILD):
            a = self.fresh(ns, all_nodes(), all_edges())
            b = self.fresh(ns, all_nodes(), all_edges(), shuffle=7)
            c = self.fresh(ns, all_nodes(), all_edges(), shuffle=99)
            self.assertIsNot(a[0], b[0])
            self.assertIsNot(a[1], b[1])
            self.assertEqual(stored(a[0], ns), stored(b[0], ns), ns)
            self.assertEqual(fingerprint(a[0], a[1], ns), fingerprint(b[0], b[1], ns), ns)
            self.assertEqual(fingerprint(b[0], b[1], ns), fingerprint(c[0], c[1], ns), ns)
            self.assertEqual(fingerprint(a[0], a[1], ns)["checkpoint"]["status"], "published")
            first, second = a[2]
            self.assertEqual((first["written_nodes"], first["written_edges"]), (second["nodes"], second["edges"]))
            self.assertEqual(
                (second["written_nodes"], second["written_edges"]), (0, 0)
            )  # the second pass writes nothing
            self.assertEqual(first["checksum16"], second["checksum16"])

    def test_the_personal_and_build_namespaces_are_separate_and_hold_only_their_own_kinds(self):
        prod = self.fresh(gi.NS_PROD, all_nodes(), all_edges())
        build = self.fresh(gi.NS_BUILD, all_nodes(), all_edges())
        prod_kinds = {n["kind"] for n in stored(prod[0], gi.NS_PROD)[0].values()}
        build_kinds = {n["kind"] for n in stored(build[0], gi.NS_BUILD)[0].values()}
        self.assertEqual(prod_kinds & gi.BUILD_KINDS, set())
        self.assertEqual(build_kinds & gi.ROUTINE_KINDS, set())
        self.assertEqual(prod_kinds, {"Workspace", "Project", "Decision"})
        # the two replays share no checkpoint, so each is published on its own
        self.assertEqual({k[0] for k in prod[1].rows}, {gi.NS_PROD})
        self.assertEqual({k[0] for k in build[1].rows}, {gi.NS_BUILD})

    def test_excluded_routine_records_are_never_written_back_by_any_replay(self):
        client, store = gi.MemoryClient(), gi.MemoryStore()
        for _ in range(3):  # each run offers the routine records again
            run(gi.NS_BUILD, all_nodes(), all_edges(), client, store, times=1)
        nodes, edges, _ = stored(client, gi.NS_BUILD)
        self.assertEqual({n["kind"] for n in nodes.values()} & gi.ROUTINE_KINDS, set())
        for edge in edges.values():  # no relationship names a routine record, active or suppressed
            self.assertTrue(
                all(end.split(":", 1)[0] not in gi.ROUTINE_KINDS for end in (edge["src"], edge["dst"])), edge
            )

    def test_a_suppressed_record_stays_suppressed_and_stable_across_replays_and_is_never_reimported_as_active(self):
        client, store = gi.MemoryClient(), gi.MemoryStore()
        run(gi.NS_BUILD, all_nodes(), all_edges(), client, store, times=1)
        kept_nodes = [n for n in all_nodes() if n.get("slug") != "mc01"]  # Agent:mc01 is revoked at the source
        kept_edges = [e for e in all_edges() if "Agent:mc01" not in (e["src"], e["dst"])]
        run(gi.NS_BUILD, kept_nodes, kept_edges, client, store, times=1)
        snapshot = fingerprint(client, store, gi.NS_BUILD)
        self.assertTrue(client.nodes["Agent:mc01"]["suppressed"])
        for _ in range(2):
            run(gi.NS_BUILD, kept_nodes, kept_edges, client, store, times=2)
            again = fingerprint(client, store, gi.NS_BUILD)
            self.assertEqual(
                {k: v for k, v in again.items() if k != "checkpoint"},
                {k: v for k, v in snapshot.items() if k != "checkpoint"},
            )
            self.assertTrue(client.nodes["Agent:mc01"]["suppressed"])
        active_nodes, active_edges = gi.serve(client, store, gi.NS_BUILD, NOW)
        self.assertNotIn("Agent:mc01", active_nodes)
        self.assertTrue(all("Agent:mc01" not in (k[1], k[2]) for k in active_edges))
        self.assertIn("Tool:orca", active_nodes)  # unrelated valid evidence stays
        # an independent replay of the same retained, still-eligible records reaches the same active set
        other_client, other_store = gi.MemoryClient(), gi.MemoryStore()
        run(gi.NS_BUILD, kept_nodes, kept_edges, other_client, other_store, times=2)
        self.assertEqual(gi.membership_digest(*stored(other_client, gi.NS_BUILD)[:2]), snapshot["membership"])

    def test_a_replay_into_a_namespace_the_loader_does_not_know_stops_before_any_write(self):
        client, store = gi.MemoryClient(), gi.MemoryStore()
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stop:
            run("not-a-namespace", all_nodes(), all_edges(), client, store)
        self.assertEqual(stop.exception.code, 2)
        self.assertEqual((client.writes, store.rows), (0, {}))


if __name__ == "__main__":
    unittest.main()
