"""The bounded cleanup removes exactly the suppressed routine rows and the relationships that touch them, and nothing else. Fabricated records only."""

from datetime import datetime, timedelta
import importlib.util
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import os
import tempfile
import unittest

from lifeos.platform.graph import graph_aura, graph_cleanup as gc, graph_index as gi

_spec = importlib.util.spec_from_file_location(
    "graph_index_clean", Path(__file__).resolve().parents[2] / "tools" / "graph_index_clean.py"
)
clean = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(clean)

T0 = datetime(2026, 12, 4, 12, 0, 0)
PROV = {"ws": "Personal", "evidence_at": "2026-12-01", "basis": "confirmed", "ref": "repo:docs/x.md"}


class Spaces:
    """A memory client with one namespace per name, so a test can see that one namespace never touches another."""

    def __init__(self):
        self.ns = {}

    def space(self, ns):
        return self.ns.setdefault(ns, gi.MemoryClient())

    def read_namespace(self, ns):
        return self.space(ns).read_namespace(ns)

    def write(self, ns, nodes, edges):
        self.space(ns).write(ns, nodes, edges)

    def delete(self, ns, nodes, edges):
        self.space(ns).delete(ns, nodes, edges)


def prove(spaces, store, at=T0):
    """What a loader does at the end of a run: publish the checkpoint that proves each namespace as it is."""
    for ns in list(spaces.ns):
        generation = store.begin(ns, at)
        nodes, edges, _ = spaces.read_namespace(ns)
        store.publish(
            ns, generation, len(nodes), len(edges), gi.checksum(nodes, edges), gi.membership_digest(nodes, edges), at
        )


KEEP = lambda snapshot: None  # noqa: E731  a backup that stores nothing, for tests that are not about the backup


def node(kind, ident, sup=False, **more):
    key = {
        "Ticket": "key",
        "Requirement": "id",
        "Agent": "slug",
        "Tool": "slug",
        "Decision": "dec",
        "Company": "co",
        "Workspace": "slug",
    }[kind]
    extra = {"Ticket": {"status": "Done"}, "Requirement": {"status": "approved"}}.get(kind, {})
    return {"kind": kind, key: ident, **extra, **more, "suppressed": sup}


def edge(etype, src, dst, sup=False):
    extra = PROV if etype in gi.PROVENANCE_TYPES else {}
    return {"type": etype, "src": src, "dst": dst, **extra, "suppressed": sup}


def put(spaces, ns, nodes, edges):
    spaces.write(ns, {gi.node_id(n): n for n in nodes}, {gi.edge_key(e): e for e in edges})


def personal(spaces):
    """gi3-prod-v1 after the Nov 30 clearing: active personal records, suppressed build records, an edge from a retained decision to a suppressed requirement."""
    put(
        spaces,
        gi.NS_PROD,
        [
            node("Company", "a" * 16),
            node("Decision", "DEC-1"),
            node("Workspace", "personal"),
            node("Ticket", "LIFE-1", True),
            node("Ticket", "LIFE-2", True),
            node("Requirement", "REQ-1", True),
            node("Agent", "agent-a", True),
        ],
        [
            edge("BLOCKS", "Ticket:LIFE-2", "Ticket:LIFE-1", True),
            edge("IMPLEMENTS", "Ticket:LIFE-1", "Requirement:REQ-1", True),
            edge("AFFECTS", "Decision:DEC-1", "Requirement:REQ-1", True),  # the other end is retained
            edge("OWNS", "Workspace:personal", "Decision:DEC-1"),
            edge("OWNS", "Workspace:personal", "Agent:agent-a", True),
        ],
    )


def build(spaces):
    put(
        spaces,
        gi.NS_BUILD,
        [node("Agent", "agent-a"), node("Tool", "tool-a"), node("Ticket", "LIFE-9", True)],
        [edge("USES", "Agent:agent-a", "Tool:tool-a")],
    )


class Selection(unittest.TestCase):
    def test_it_selects_suppressed_build_kinds_and_every_relationship_that_touches_them_and_keeps_the_rest(self):
        spaces = Spaces()
        personal(spaces)
        plan = gc.select(spaces, gi.NS_PROD)
        self.assertEqual(
            sorted(plan["nodes"]), ["Agent:agent-a", "Requirement:REQ-1", "Ticket:LIFE-1", "Ticket:LIFE-2"]
        )
        self.assertEqual(len(plan["edges"]), 4)  # includes the one whose other end, the decision, stays
        self.assertIn(("AFFECTS", "Decision:DEC-1", "Requirement:REQ-1"), plan["edges"])
        self.assertEqual(
            (plan["keep_nodes"], plan["keep_edges"], plan["keep_active_nodes"], plan["keep_active_edges"]), (3, 1, 3, 1)
        )

    def test_an_active_relationship_to_a_selected_node_stops_the_plan(self):
        spaces = Spaces()
        personal(spaces)
        put(spaces, gi.NS_PROD, [], [edge("OWNS", "Workspace:personal", "Agent:agent-a")])  # active again
        with self.assertRaisesRegex(gi.Refused, "ACTIVE_INCIDENT_RELATIONSHIP"):
            gc.select(spaces, gi.NS_PROD)

    def test_an_active_node_of_a_build_kind_is_never_selected(self):
        spaces = Spaces()
        personal(spaces)
        put(spaces, gi.NS_PROD, [node("Ticket", "LIFE-3", False)], [])
        self.assertNotIn("Ticket:LIFE-3", gc.select(spaces, gi.NS_PROD)["nodes"])

    def test_the_fixture_the_pilot_and_unlisted_namespaces_are_refused_and_foreign_content_stops_it(self):
        spaces = Spaces()
        for ns in (gi.NS_FIXTURE, *gi.PILOT_NAMESPACES, "other-v1"):
            with self.assertRaisesRegex(gi.Refused, "CLEANUP_NAMESPACE_NOT_ALLOWED"):
                gc.select(spaces, ns)

        class Foreign(Spaces):
            def read_namespace(self, ns):
                return {}, {}, 1

        with self.assertRaisesRegex(gi.Refused, "NAMESPACE_OCCUPIED"):
            gc.select(Foreign(), gi.NS_PROD)

    def test_the_report_holds_counts_and_digests_only(self):
        spaces = Spaces()
        personal(spaces)
        text = str(gc.report(gc.select(spaces, gi.NS_PROD)))
        self.assertNotIn("LIFE-", text)
        self.assertNotIn("REQ-", text)


class Apply(unittest.TestCase):
    def run_apply(self, spaces, store, ns=gi.NS_PROD, at=T0):
        plan = gc.current(spaces, store, ns)
        return gc.apply(spaces, store, ns, plan["digest16"], at, KEEP)

    def test_the_cleanup_removes_exactly_the_plan_keeps_active_membership_and_republishes_a_serving_checkpoint(self):
        spaces, store = Spaces(), gi.MemoryStore()
        personal(spaces)
        build(spaces)
        nodes, edges, _ = spaces.read_namespace(gi.NS_PROD)
        active_before = gi.membership_digest(nodes, edges)
        build_before = gi.checksum(*spaces.read_namespace(gi.NS_BUILD)[:2])
        prove(spaces, store)
        result, snapshot = self.run_apply(spaces, store)
        after_nodes, after_edges, foreign = spaces.read_namespace(gi.NS_PROD)
        self.assertEqual((result["delete_nodes"], result["delete_edges"], foreign), (4, 4, 0))
        self.assertEqual(sorted(after_nodes), ["Company:" + "a" * 16, "Decision:DEC-1", "Workspace:personal"])
        self.assertEqual(gi.membership_digest(after_nodes, after_edges), active_before)  # nothing a reader serves moved
        self.assertEqual(
            gi.checksum(*spaces.read_namespace(gi.NS_BUILD)[:2]), build_before
        )  # the other namespace is untouched
        served, _ = gi.serve(
            spaces, store, gi.NS_PROD, T0 + timedelta(hours=1)
        )  # the new checkpoint matches what is stored
        self.assertEqual(len(served), 3)
        self.assertEqual(set(snapshot), {"ns", "nodes", "edges", "proof"})

    def test_an_apply_for_a_plan_that_has_since_changed_is_refused_and_writes_nothing(self):
        spaces, store = Spaces(), gi.MemoryStore()
        personal(spaces)
        prove(spaces, store)
        plan = gc.current(spaces, store, gi.NS_PROD)
        put(spaces, gi.NS_PROD, [node("Ticket", "LIFE-7", True)], [])  # a loader moved the namespace after approval
        prove(spaces, store, T0 + timedelta(minutes=1))
        with self.assertRaisesRegex(gi.Refused, "PLAN_CHANGED"):
            gc.apply(spaces, store, gi.NS_PROD, plan["digest16"], T0 + timedelta(minutes=2), KEEP)
        self.assertIn("Ticket:LIFE-7", spaces.read_namespace(gi.NS_PROD)[0])
        self.assertEqual(
            len(gi.serve(spaces, store, gi.NS_PROD, T0 + timedelta(minutes=3))[0]), 3
        )  # the loader's own proof still serves

    def test_a_wrong_digest_is_refused(self):
        spaces, store = Spaces(), gi.MemoryStore()
        personal(spaces)
        prove(spaces, store)
        with self.assertRaisesRegex(gi.Refused, "PLAN_CHANGED"):
            gc.apply(spaces, store, gi.NS_PROD, "0" * 16, T0, KEEP)

    def test_a_build_namespace_cleanup_removes_only_its_suppressed_routine_rows(self):
        spaces, store = Spaces(), gi.MemoryStore()
        personal(spaces)
        build(spaces)
        prove(spaces, store)
        result, _ = self.run_apply(spaces, store, gi.NS_BUILD)
        self.assertEqual((result["delete_nodes"], result["delete_edges"]), (1, 0))
        self.assertEqual(sorted(spaces.read_namespace(gi.NS_BUILD)[0]), ["Agent:agent-a", "Tool:tool-a"])
        self.assertEqual(len(spaces.read_namespace(gi.NS_PROD)[0]), 7)  # the personal namespace is untouched

    def test_retiring_the_twin_empties_only_the_twin(self):
        spaces, store = Spaces(), gi.MemoryStore()
        personal(spaces)
        build(spaces)
        put(
            spaces,
            gi.NS_REBUILD,
            [node("Agent", "agent-a"), node("Tool", "tool-a")],
            [edge("USES", "Agent:agent-a", "Tool:tool-a")],
        )
        before = (
            gi.checksum(*spaces.read_namespace(gi.NS_BUILD)[:2]),
            gi.checksum(*spaces.read_namespace(gi.NS_PROD)[:2]),
        )
        prove(spaces, store)
        result, snapshot = self.run_apply(spaces, store, gi.NS_REBUILD)
        self.assertEqual((result["delete_nodes"], result["delete_edges"], result["keep_nodes"]), (2, 1, 0))
        self.assertEqual(spaces.read_namespace(gi.NS_REBUILD)[:2], ({}, {}))
        self.assertEqual(
            (gi.checksum(*spaces.read_namespace(gi.NS_BUILD)[:2]), gi.checksum(*spaces.read_namespace(gi.NS_PROD)[:2])),
            before,
        )
        gc.restore(spaces, store, snapshot, T0 + timedelta(hours=1))  # the twin's rows come back, suppressed
        restored = spaces.read_namespace(gi.NS_REBUILD)[0]
        self.assertEqual((len(restored), all(n["suppressed"] for n in restored.values())), (2, True))


class Recovery(unittest.TestCase):
    def test_a_restore_never_puts_a_build_record_into_the_personal_namespace(self):
        spaces, store = Spaces(), gi.MemoryStore()
        personal(spaces)
        prove(spaces, store)
        _, snapshot = gc.apply(spaces, store, gi.NS_PROD, gc.current(spaces, store, gi.NS_PROD)["digest16"], T0, KEEP)
        with self.assertRaisesRegex(gi.Refused, "RESTORE_WOULD_CONTAMINATE"):
            gc.restore(spaces, store, snapshot, T0 + timedelta(hours=1))
        self.assertEqual(len(spaces.read_namespace(gi.NS_PROD)[0]), 3)

    def test_a_snapshot_cannot_be_restored_into_a_protected_namespace_or_carry_personal_kinds_into_build(self):
        spaces, store = Spaces(), gi.MemoryStore()
        with self.assertRaisesRegex(gi.Refused, "CLEANUP_NAMESPACE_NOT_ALLOWED"):
            prove(spaces, store)
            gc.restore(spaces, store, {"ns": gi.NS_FIXTURE, "nodes": {}, "edges": {}}, T0)
        company = node("Company", "b" * 16)
        with self.assertRaisesRegex(gi.Refused, "RESTORE_WOULD_CONTAMINATE"):
            gc.restore(spaces, store, {"ns": gi.NS_BUILD, "nodes": {gi.node_id(company): company}, "edges": {}}, T0)

    def test_a_build_snapshot_restores_into_build_still_suppressed(self):
        spaces, store = Spaces(), gi.MemoryStore()
        build(spaces)
        prove(spaces, store)
        _, snapshot = gc.apply(spaces, store, gi.NS_BUILD, gc.current(spaces, store, gi.NS_BUILD)["digest16"], T0, KEEP)
        gc.restore(spaces, store, snapshot, T0 + timedelta(hours=1))
        self.assertTrue(spaces.read_namespace(gi.NS_BUILD)[0]["Ticket:LIFE-9"]["suppressed"])


class Safety(unittest.TestCase):
    def test_the_approval_binds_the_exact_rows_so_the_same_keys_with_changed_evidence_is_a_different_plan(self):
        spaces = Spaces()
        personal(spaces)
        before = gc.select(spaces, gi.NS_PROD)["digest16"]
        changed = edge("IMPLEMENTS", "Ticket:LIFE-1", "Requirement:REQ-1", True)
        changed["evidence_at"] = "2026-12-03"
        put(spaces, gi.NS_PROD, [], [changed])
        self.assertNotEqual(gc.select(spaces, gi.NS_PROD)["digest16"], before)

    def test_the_cleanup_holds_the_writer_gate_so_a_loader_cannot_start_and_a_running_loader_stops_it(self):
        spaces, store = Spaces(), gi.MemoryStore()
        personal(spaces)
        seen = []

        def backup(snapshot):
            try:
                store.begin(gi.NS_PROD, T0)  # what a loader does first
            except gi.Failed as error:
                seen.append(str(error))

        prove(spaces, store)
        gc.apply(spaces, store, gi.NS_PROD, gc.current(spaces, store, gi.NS_PROD)["digest16"], T0, backup)
        self.assertEqual(seen, ["CHECKPOINT_BUSY"])
        digest = gc.current(spaces, store, gi.NS_PROD)["digest16"]
        store.begin(gi.NS_PROD, T0 + timedelta(hours=1))  # a loader is mid-run
        with self.assertRaisesRegex(gi.Failed, "CHECKPOINT_BUSY"):
            gc.apply(spaces, store, gi.NS_PROD, digest, T0 + timedelta(hours=1, minutes=1), KEEP)

    def test_a_backup_that_cannot_be_made_stops_the_cleanup_before_any_delete_and_the_graph_still_serves(self):
        spaces, store = Spaces(), gi.MemoryStore()
        personal(spaces)
        gi.apply(spaces, store, gi.NS_BUILD, [], [], T0)  # a served namespace to compare with
        prove(spaces, store)
        digest = gc.current(spaces, store, gi.NS_PROD)["digest16"]

        def broken(snapshot):
            raise OSError("disk full")

        with self.assertRaisesRegex(gi.Failed, "BACKUP_NOT_DURABLE"):
            gc.apply(spaces, store, gi.NS_PROD, digest, T0, broken)
        self.assertEqual(len(spaces.read_namespace(gi.NS_PROD)[0]), 7)
        self.assertEqual(len(gi.serve(spaces, store, gi.NS_PROD, T0 + timedelta(minutes=1))[0]), 3)

    def test_a_failure_part_way_leaves_the_graph_unserved_and_the_backup_restores_exactly_the_deleted_rows(self):
        spaces, store = Spaces(), gi.MemoryStore()
        build(spaces)
        put(spaces, gi.NS_BUILD, [node("Ticket", "LIFE-8", True), node("Requirement", "REQ-8", True)], [])
        space, saved = spaces.space(gi.NS_BUILD), {}
        before_nodes, before_edges, _ = spaces.read_namespace(gi.NS_BUILD)
        real_delete = space.delete

        def half(ns, nodes, edges):
            real_delete(ns, {k: v for k, v in list(nodes.items())[:1]}, {})
            raise gi.Failed("AURA_UNREACHABLE")

        space.delete = half
        prove(spaces, store)
        digest = gc.current(spaces, store, gi.NS_BUILD)["digest16"]
        with self.assertRaises(gi.Failed):
            gc.apply(spaces, store, gi.NS_BUILD, digest, T0, lambda snapshot: saved.update(snapshot))
        with self.assertRaisesRegex(gi.Unserved, "CHECKPOINT_BUILDING"):
            gi.serve(spaces, store, gi.NS_BUILD, T0 + timedelta(minutes=1))
        space.delete = real_delete
        gc.restore(spaces, store, saved, T0 + timedelta(minutes=20))  # after the gate's grace
        after_nodes, after_edges, _ = spaces.read_namespace(gi.NS_BUILD)
        self.assertEqual(set(after_nodes), set(before_nodes))
        self.assertEqual(set(after_edges), set(before_edges))

    def test_a_restore_never_overwrites_a_row_that_exists_now(self):
        spaces, store = Spaces(), gi.MemoryStore()
        build(spaces)
        saved = {}
        prove(spaces, store)
        gc.apply(
            spaces,
            store,
            gi.NS_BUILD,
            gc.current(spaces, store, gi.NS_BUILD)["digest16"],
            T0,
            lambda s: saved.update(s),
        )
        put(spaces, gi.NS_BUILD, [node("Ticket", "LIFE-9")], [])  # the same key, now an active current row
        with self.assertRaisesRegex(gi.Refused, "RESTORE_WOULD_OVERWRITE"):
            gc.restore(spaces, store, saved, T0 + timedelta(hours=1))
        self.assertFalse(spaces.read_namespace(gi.NS_BUILD)[0]["Ticket:LIFE-9"]["suppressed"])
        self.assertEqual(store.latest(gi.NS_BUILD)["status"], "building")  # the state no loader proved is not certified

    def test_a_read_only_driver_can_never_be_given_the_delete(self):
        with self.assertRaisesRegex(graph_aura.AuraHttpError, "AURA_REJECTED"):
            graph_aura.HttpDriver(LiveStatements.URI, "u", "p", read_only=True, allow_delete=True)


class NoFalseProof(unittest.TestCase):
    """A refused cleanup, or a recovery, never leaves a graph certified fresh that its loader did not prove."""

    def setUp(self):
        self.spaces, self.store = Spaces(), gi.MemoryStore()
        personal(self.spaces)
        prove(self.spaces, self.store)
        self.digest = gc.current(self.spaces, self.store, gi.NS_PROD)["digest16"]

    def served(self, at):
        return gi.serve(self.spaces, self.store, gi.NS_PROD, at)

    def test_a_refusal_keeps_the_previous_proof_and_its_own_publish_time(self):
        before = self.store.latest(gi.NS_PROD)
        with self.assertRaisesRegex(gi.Refused, "PLAN_CHANGED"):
            gc.apply(self.spaces, self.store, gi.NS_PROD, "0" * 16, T0 + timedelta(hours=1), KEEP)
        after = self.store.latest(gi.NS_PROD)
        self.assertEqual(
            (after["status"], after["checksum"], after["published_at"]),
            ("published", before["checksum"], before["published_at"]),
        )
        self.assertEqual(len(self.served(T0 + timedelta(hours=2))[0]), 3)
        with self.assertRaisesRegex(gi.Unserved, "CHECKPOINT_STALE"):
            self.served(T0 + timedelta(hours=30))  # the refusal did not make an old proof fresh

    def test_a_stale_proof_is_neither_built_on_nor_refreshed(self):
        later = T0 + timedelta(hours=30)
        with self.assertRaisesRegex(gi.Refused, "CHECKPOINT_NOT_VERIFIED"):
            gc.apply(self.spaces, self.store, gi.NS_PROD, self.digest, later, KEEP)
        with self.assertRaisesRegex(gi.Unserved, "CHECKPOINT_STALE"):
            self.served(later + timedelta(minutes=1))
        self.assertEqual(len(self.spaces.read_namespace(gi.NS_PROD)[0]), 7)

    def test_a_namespace_that_differs_from_its_proof_is_refused_and_stays_unserved(self):
        put(self.spaces, gi.NS_PROD, [node("Ticket", "LIFE-5", True)], [])  # changed without a loader
        with self.assertRaisesRegex(gi.Refused, "CHECKPOINT_NOT_VERIFIED"):
            gc.apply(self.spaces, self.store, gi.NS_PROD, self.digest, T0 + timedelta(hours=1), KEEP)
        with self.assertRaisesRegex(gi.Unserved, "CHECKPOINT_BUILDING"):
            self.served(T0 + timedelta(hours=1, minutes=1))
        self.assertEqual(len(self.spaces.read_namespace(gi.NS_PROD)[0]), 8)

    def test_a_building_proof_and_foreign_content_are_never_certified(self):
        self.store.begin(gi.NS_PROD, T0 + timedelta(hours=1))  # a loader that did not finish
        with self.assertRaisesRegex(gi.Failed, "CHECKPOINT_BUSY"):
            gc.apply(self.spaces, self.store, gi.NS_PROD, self.digest, T0 + timedelta(hours=1, minutes=1), KEEP)
        stale_building = T0 + timedelta(hours=1, minutes=30)
        with self.assertRaisesRegex(gi.Refused, "CHECKPOINT_NOT_VERIFIED"):
            gc.apply(self.spaces, self.store, gi.NS_PROD, self.digest, stale_building, KEEP)
        self.assertNotEqual(self.store.latest(gi.NS_PROD)["status"], "published")

        class Foreign(Spaces):
            def read_namespace(self, ns):
                nodes, edges, _ = super().read_namespace(ns)
                return nodes, edges, 1

        foreign = Foreign()
        foreign.ns = self.spaces.ns
        fresh_store = gi.MemoryStore()
        prove(self.spaces, fresh_store)
        with self.assertRaisesRegex(gi.Refused, "CHECKPOINT_NOT_VERIFIED"):
            gc.apply(foreign, fresh_store, gi.NS_PROD, self.digest, T0 + timedelta(minutes=5), KEEP)

    def test_a_failed_cleanup_recovers_only_to_the_state_its_loader_proved(self):
        space = self.spaces.space(gi.NS_PROD)
        real = space.delete

        def half(ns, nodes, edges):
            real(ns, dict(list(nodes.items())[:1]), {})
            raise gi.Failed("AURA_UNREACHABLE")

        space.delete = half
        saved = {}
        with self.assertRaises(gi.Failed):
            gc.apply(
                self.spaces, self.store, gi.NS_PROD, self.digest, T0 + timedelta(hours=1), lambda s: saved.update(s)
            )
        with self.assertRaisesRegex(gi.Unserved, "CHECKPOINT_BUILDING"):
            self.served(T0 + timedelta(hours=1, minutes=1))
        # the personal namespace never takes a build row back; its loader's next run proves the state that is left
        with self.assertRaisesRegex(gi.Refused, "RESTORE_WOULD_CONTAMINATE"):
            gc.restore(self.spaces, self.store, saved, T0 + timedelta(hours=2))
        space.delete = real
        desired = [n for n in self.spaces.read_namespace(gi.NS_PROD)[0].values() if n["kind"] not in gi.BUILD_KINDS]
        edges = [e for e in self.spaces.read_namespace(gi.NS_PROD)[1].values() if not e["suppressed"]]
        gi.apply(self.spaces, self.store, gi.NS_PROD, desired, edges, T0 + timedelta(hours=3))
        self.assertEqual(len(self.served(T0 + timedelta(hours=3, minutes=1))[0]), 3)

    def test_a_restore_is_certified_only_when_it_reaches_the_proven_state(self):
        spaces, store = Spaces(), gi.MemoryStore()
        build(spaces)
        prove(spaces, store)
        saved = {}
        gc.apply(
            spaces,
            store,
            gi.NS_BUILD,
            gc.current(spaces, store, gi.NS_BUILD)["digest16"],
            T0,
            lambda s: saved.update(s),
        )
        exact = gc.restore(spaces, store, saved, T0 + timedelta(hours=1))
        self.assertTrue(exact["certified"])
        self.assertEqual(len(gi.serve(spaces, store, gi.NS_BUILD, T0 + timedelta(hours=1, minutes=1))[0]), 2)
        gc.apply(
            spaces,
            store,
            gi.NS_BUILD,
            gc.current(spaces, store, gi.NS_BUILD)["digest16"],
            T0 + timedelta(hours=2),
            KEEP,
        )
        put(spaces, gi.NS_BUILD, [node("Agent", "agent-b")], [])  # something else changed meanwhile
        other = gc.restore(spaces, store, saved, T0 + timedelta(hours=3))
        self.assertFalse(other["certified"])
        with self.assertRaisesRegex(gi.Unserved, "CHECKPOINT_BUILDING"):
            gi.serve(spaces, store, gi.NS_BUILD, T0 + timedelta(hours=3, minutes=1))


class LiveStatements(unittest.TestCase):
    URI = "neo4j+s://abc123.databases.neo4j.io"

    def driver(self, **kw):
        sent = []

        def opener(request, timeout):

            sent.append(json.loads(request.data)["statement"])
            return io.BytesIO(json.dumps({"data": {"fields": [], "values": []}}).encode())

        return graph_aura.HttpDriver(self.URI, "u", "p", opener=opener, **kw), sent

    def test_every_delete_statement_matches_suppressed_rows_in_one_namespace_and_never_detaches(self):
        for text in (*gi.NODE_DELETE.values(), *gi.EDGE_DELETE.values()):
            self.assertIn("suppressed:true", text)
            self.assertIn("ns:$ns", text)
            self.assertNotIn("DETACH", text)
            self.assertTrue(text.rstrip().endswith(("DELETE n", "DELETE r")))

    def test_only_a_driver_built_for_the_cleanup_may_send_a_delete(self):
        text = gi.NODE_DELETE["Ticket"]
        for kw in ({"read_only": True}, {"read_only": False}):
            driver, sent = self.driver(**kw)
            with self.assertRaisesRegex(graph_aura.AuraHttpError, "AURA_STATEMENT_REFUSED"):
                driver.session().run(text, ns="x", rows=[])
            self.assertEqual(sent, [])
        driver, sent = self.driver(read_only=False, allow_delete=True)
        driver.session().run(text, ns="x", rows=[])
        self.assertEqual(sent, [text])

    def test_the_live_client_deletes_relationships_before_nodes_in_the_named_namespace(self):
        calls = []

        class Driver:
            def session(self, database=None, default_access_mode=None):
                class S:
                    def __enter__(s):
                        return s

                    def __exit__(s, *a):
                        return False

                    def run(s, text, **params):
                        calls.append((text, params["ns"]))
                        return type("R", (), {"data": staticmethod(lambda: [])})()

                return S()

        nodes = {
            k: n
            for k, n in (
                (gi.node_id(x), x) for x in (node("Ticket", "LIFE-1", True), node("Requirement", "REQ-1", True))
            )
        }
        edges = {
            ("IMPLEMENTS", "Ticket:LIFE-1", "Requirement:REQ-1"): edge(
                "IMPLEMENTS", "Ticket:LIFE-1", "Requirement:REQ-1", True
            )
        }
        gi.AuraClient(Driver()).delete(gi.NS_PROD, nodes, edges)
        kinds = ["edge" if "-[r:" in text else "node" for text, _ in calls]
        self.assertEqual((kinds[0], set(kinds[1:]), {ns for _, ns in calls}), ("edge", {"node"}, {gi.NS_PROD}))
        with self.assertRaisesRegex(gi.Refused, "NAMESPACE_NOT_ALLOWED"):
            gi.AuraClient(Driver()).delete("other-v1", nodes, edges)


def run_cli(argv, client, store, environ=None):
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        code = clean.main(argv, client=client, store=store, now=lambda: T0, environ=environ or {})
    return code, [json.loads(line) for line in buffer.getvalue().splitlines() if line]


class Cli(unittest.TestCase):
    def test_a_dry_run_writes_nothing_and_prints_counts_and_the_digest_to_approve(self):
        spaces, store = Spaces(), gi.MemoryStore()
        personal(spaces)
        before = spaces.read_namespace(gi.NS_PROD)
        prove(spaces, store)
        code, out = run_cli(["--ns", "prod"], spaces, store)
        self.assertEqual((code, out[0]["mode"], out[0]["delete_nodes"], len(out[0]["digest16"])), (0, "dry-run", 4, 16))
        self.assertEqual(
            (spaces.read_namespace(gi.NS_PROD), len(store.rows)), (before, 1)
        )  # only the loader's own checkpoint
        self.assertNotIn("LIFE-", json.dumps(out))

    def test_an_apply_needs_the_digest_a_backup_path_and_the_run_scoped_approval(self):
        spaces, store = Spaces(), gi.MemoryStore()
        personal(spaces)
        prove(spaces, store)
        digest = gc.current(spaces, store, gi.NS_PROD)["digest16"]
        with tempfile.TemporaryDirectory() as folder:
            backup = os.path.join(folder, "b.json")
            for argv, env, why in (
                (["--ns", "prod", "--apply"], {"GI3_CLEANUP_APPROVED": "1"}, "APPLY_NEEDS_EXPECT_AND_BACKUP"),
                (["--ns", "prod", "--apply", "--expect", digest, "--backup", backup], {}, "CLEANUP_NOT_APPROVED"),
                (
                    ["--ns", "prod", "--apply", "--expect", digest, "--backup", backup],
                    {"GI3_CLEANUP_APPROVED": "yes"},
                    "CLEANUP_NOT_APPROVED",
                ),
                (
                    ["--ns", "prod", "--apply", "--expect", "0" * 16, "--backup", backup],
                    {"GI3_CLEANUP_APPROVED": "1"},
                    "PLAN_CHANGED",
                ),
            ):
                code, out = run_cli(argv, spaces, store, env)
                self.assertEqual(code, 2, argv)
                if why:
                    self.assertEqual(out, [{"refused": why}])
            self.assertEqual((len(spaces.read_namespace(gi.NS_PROD)[0]), os.path.exists(backup)), (7, False))

    def test_an_approved_apply_backs_up_then_deletes_and_a_build_namespace_backup_restores(self):
        spaces, store = Spaces(), gi.MemoryStore()
        personal(spaces)
        build(spaces)
        env = {"GI3_CLEANUP_APPROVED": "1"}
        with tempfile.TemporaryDirectory() as folder:
            backup = os.path.join(folder, "build.json")
            prove(spaces, store)
            digest = gc.current(spaces, store, gi.NS_BUILD)["digest16"]
            code, out = run_cli(
                ["--ns", "build", "--apply", "--expect", digest, "--backup", backup], spaces, store, env
            )
            self.assertEqual((code, out[0]["mode"], out[0]["delete_nodes"]), (0, "applied", 1))
            self.assertEqual(oct(os.stat(backup).st_mode & 0o777), "0o600")
            code, out = run_cli(["--restore", backup], spaces, store, env)
            self.assertEqual((code, out[0]["restored_nodes"]), (0, 1))
            self.assertEqual(run_cli(["--restore", backup, "--ns", "build"], spaces, store, env)[0], 2)
            prod_backup = os.path.join(folder, "prod.json")
            digest = gc.current(spaces, store, gi.NS_PROD)["digest16"]
            run_cli(["--ns", "prod", "--apply", "--expect", digest, "--backup", prod_backup], spaces, store, env)
            code, out = run_cli(["--restore", prod_backup], spaces, store, env)
            self.assertEqual((code, out), (2, [{"refused": "RESTORE_WOULD_CONTAMINATE"}]))


SERIES, COPY1, COPY2, ONE_OFF, GONE_ONE_OFF, GOAL_KEY = "1" * 16, "2" * 16, "3" * 16, "4" * 16, "5" * 16, "6" * 16


def meeting(ident, name, sup=False, **more):
    return {"kind": "Meeting", "meet": ident, "name": name, **more, "suppressed": sup}


def series_graph(spaces):
    """gi3-prod-v1 after the first load with series: one active series node, the two per-day copies the earlier loads made (now
    suppressed, with their suppressed edges), an active one-off, a suppressed one-off of another name and a suppressed build record."""
    goal = f"Goal:{GOAL_KEY}"
    put(
        spaces,
        gi.NS_PROD,
        [
            {"kind": "Goal", "goal": GOAL_KEY, "name": "Job search", "suppressed": False},
            meeting(SERIES, "Weekly Focus Block", count=5, next="2026-12-07"),
            meeting(COPY1, "Weekly focus block", True),
            meeting(COPY2, "Weekly Focus Block", True),
            meeting(ONE_OFF, "Acme Corp intro"),
            meeting(GONE_ONE_OFF, "Acme Corp onsite", True),
            node("Ticket", "LIFE-1", True),
        ],
        [
            edge("ABOUT", f"Meeting:{SERIES}", goal),
            edge("ABOUT", f"Meeting:{COPY1}", goal, True),
            edge("ABOUT", f"Meeting:{COPY2}", goal, True),
            edge("ABOUT", f"Meeting:{ONE_OFF}", goal),
            edge("ABOUT", f"Meeting:{GONE_ONE_OFF}", goal, True),
        ],
    )


class MeetingCopies(unittest.TestCase):
    def test_the_dry_run_selects_only_the_old_per_day_copies_of_an_active_series_and_their_relationships(self):
        spaces = Spaces()
        series_graph(spaces)
        plan = gc.select(spaces, gi.NS_PROD, target=gc.MEETING_COPIES)
        self.assertEqual(sorted(plan["nodes"]), [f"Meeting:{COPY1}", f"Meeting:{COPY2}"])
        self.assertEqual(sorted(dst for _, src, dst in plan["edges"]), [f"Goal:{GOAL_KEY}"] * 2)
        self.assertEqual((plan["by_kind"], plan["target"], plan["keep_nodes"]), ({"Meeting": 2}, "meeting-copies", 5))
        self.assertNotEqual(plan["digest16"], gc.select(spaces, gi.NS_PROD)["digest16"])  # a target is its own plan
        self.assertNotIn("Ticket:LIFE-1", plan["nodes"])  # the build-kind cleanup is a separate plan
        self.assertNotIn("Weekly", json.dumps(gc.report(plan)))  # counts and digests only

    def test_with_no_active_series_nothing_is_selected(self):
        spaces = Spaces()
        series_graph(spaces)
        put(spaces, gi.NS_PROD, [meeting(SERIES, "Weekly Focus Block", True, count=5)], [])
        put(spaces, gi.NS_PROD, [], [edge("ABOUT", f"Meeting:{SERIES}", f"Goal:{GOAL_KEY}", True)])
        self.assertEqual(gc.select(spaces, gi.NS_PROD, target=gc.MEETING_COPIES)["delete_nodes"], 0)

    def test_the_target_is_refused_outside_the_personal_namespace(self):
        spaces = Spaces()
        for ns in (gi.NS_BUILD, gi.NS_REBUILD, gi.NS_FIXTURE):
            with self.assertRaisesRegex(gi.Refused, "CLEANUP_NAMESPACE_NOT_ALLOWED"):
                gc.select(spaces, ns, target=gc.MEETING_COPIES)
        with self.assertRaisesRegex(gi.Refused, "CLEANUP_NAMESPACE_NOT_ALLOWED"):
            gc.select(spaces, gi.NS_PROD, target="everything")

    def test_the_apply_backs_up_and_removes_the_copies_and_keeps_every_one_off_and_the_series(self):
        spaces, store = Spaces(), gi.MemoryStore()
        series_graph(spaces)
        before = gi.membership_digest(*spaces.read_namespace(gi.NS_PROD)[:2])
        prove(spaces, store)
        with tempfile.TemporaryDirectory() as folder:
            backup = os.path.join(folder, "copies.json")
            code, out = run_cli(["--ns", "prod", "--meeting-copies"], spaces, store)
            self.assertEqual(
                (code, out[0]["mode"], out[0]["delete_nodes"], out[0]["delete_edges"]), (0, "dry-run", 2, 2)
            )
            self.assertEqual(len(spaces.read_namespace(gi.NS_PROD)[0]), 7)  # a dry run writes nothing
            code, out = run_cli(
                ["--ns", "prod", "--meeting-copies", "--apply", "--expect", out[0]["digest16"], "--backup", backup],
                spaces,
                store,
                {"GI3_CLEANUP_APPROVED": "1"},
            )
            self.assertEqual((code, out[0]["mode"], out[0]["delete_nodes"]), (0, "applied", 2))
            self.assertEqual(sorted(n["meet"] for n in clean.read_backup(backup)["nodes"].values()), [COPY1, COPY2])
        nodes, edges, _ = spaces.read_namespace(gi.NS_PROD)
        self.assertEqual(
            sorted(k for k in nodes if k.startswith("Meeting:")),
            [f"Meeting:{SERIES}", f"Meeting:{ONE_OFF}", f"Meeting:{GONE_ONE_OFF}"],
        )
        self.assertIn("Ticket:LIFE-1", nodes)
        self.assertEqual(gi.membership_digest(nodes, edges), before)  # nothing a reader serves moved

    def test_the_cli_refuses_the_target_for_another_namespace(self):
        code, out = run_cli(["--ns", "build", "--meeting-copies"], Spaces(), gi.MemoryStore())
        self.assertEqual((code, out), (2, [{"refused": "MEETING_COPIES_ARE_PERSONAL"}]))


if __name__ == "__main__":
    unittest.main()
