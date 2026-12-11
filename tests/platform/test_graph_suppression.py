"""A suppressed (revoked, superseded or dropped) record leaves every derived answer, transitively, across restart and replay.

The cases: a record in the middle of a chain, a record suppressed while an active relationship still names it, a retained snapshot written back,
a relationship whose end is gone, two namespaces side by side, and the cleanup that must never remove an active relationship's end.
Fabricated records and in-memory fakes only; nothing here reads or writes production."""

import copy
from datetime import datetime, timedelta
import unittest

from lifeos.platform.gate import mcp_access
from lifeos.platform.graph import graph_cleanup as cleanup, graph_index as gi, graph_tools as gt
from tests.platform.test_graph_tools import PerNamespace

T0 = datetime(2026, 12, 4, 12, 0, 0)
LATER = T0 + timedelta(hours=1)
NS = gt.NS_BUILD


def t(i):
    return f"Ticket:LIFE-90{i:02d}"


def build(nodes, edges, client=None, store=None, now=T0):
    client, store = client or gi.MemoryClient(), store or gi.MemoryStore()
    gi.apply(client, store, NS, nodes, edges, now)
    return client, store


def ask(op, args, client, store, when=LATER):
    return gt.run(op, args, {"client": client, "store": store, "now": lambda: when, "switch": lambda: True})


def without(nodes, edges, *drop):
    """The source after the records in `drop` were revoked: they and every relationship touching them are gone."""
    keep = [n for n in nodes if gi.node_id(n) not in drop]
    return keep, [e for e in edges if e["src"] not in drop and e["dst"] not in drop]


class Transitive(unittest.TestCase):
    """Ticket d blocks b blocks a; a implements the first requirement and is delivered by the first pull request; b by the second."""

    def setUp(self):
        self.nodes, self.edges = gi.fixture()
        self.client, self.store = build(self.nodes, self.edges)

    def test_before_the_revocation_the_whole_chain_and_the_risk_through_it_are_served(self):
        self.assertEqual(
            [
                (c["key"], c["depth"])
                for c in ask("graph_dependency_chain", {"ticket": "LIFE-9001"}, self.client, self.store)["chain"]
            ],
            [("LIFE-9002", 1), ("LIFE-9004", 2)],
        )
        risk = ask("graph_requirements_for_ticket", {"ticket": "LIFE-9004"}, self.client, self.store)["at_risk"]
        self.assertEqual([(r["key"], r["through"]) for r in risk], [("REQ-9001", "LIFE-9001")])

    def test_a_revoked_middle_ticket_takes_every_path_through_it_and_the_derived_risk_with_it(self):
        nodes, edges = without(self.nodes, self.edges, t(2))
        gi.apply(self.client, self.store, NS, nodes, edges, LATER)
        self.assertTrue(self.client.nodes[t(2)]["suppressed"])  # kept, flagged, not deleted
        chain = ask("graph_dependency_chain", {"ticket": "LIFE-9001"}, self.client, self.store)
        self.assertEqual(chain["chain"], [])  # 9004 is no longer reached through the revoked 9002
        self.assertEqual(ask("graph_blockers_of", {"ticket": "LIFE-9001"}, self.client, self.store)["blockers"], [])
        self.assertEqual(
            ask("graph_requirements_for_ticket", {"ticket": "LIFE-9004"}, self.client, self.store)["at_risk"], []
        )
        # the revoked record itself answers nothing from the graph
        with self.assertRaises(gt.GraphError):
            ask("graph_delivered_by", {"ticket": "LIFE-9002"}, self.client, self.store)
        # unrelated valid evidence is retained
        self.assertEqual(
            ask("graph_delivered_by", {"ticket": "LIFE-9001"}, self.client, self.store)["pull_requests"],
            [{"key": "example-owner/example-repo#9101", "state": "merged"}],
        )
        self.assertEqual(
            [
                r["key"]
                for r in ask("graph_requirements_for_ticket", {"ticket": "LIFE-9001"}, self.client, self.store)[
                    "implements"
                ]
            ],
            ["REQ-9001"],
        )

    def test_a_record_suppressed_while_an_active_relationship_still_names_it_is_not_served_through_that_relationship(
        self,
    ):
        # the dangling shape: the node is flagged, its incident edges are not
        nodes = [{**n, "suppressed": True} if gi.node_id(n) == t(2) else n for n in self.nodes]
        gi.apply(self.client, self.store, NS, nodes, self.edges, LATER)
        self.assertFalse(self.client.edges[("BLOCKS", t(2), t(1))]["suppressed"])  # the edge row is still active
        self.assertEqual(ask("graph_dependency_chain", {"ticket": "LIFE-9001"}, self.client, self.store)["chain"], [])
        self.assertEqual(
            ask("graph_requirements_for_ticket", {"ticket": "LIFE-9004"}, self.client, self.store)["at_risk"], []
        )
        served_nodes, served_edges = gi.serve(self.client, self.store, NS, LATER)
        self.assertNotIn(t(2), served_nodes)
        self.assertTrue(all(t(2) not in (e[1], e[2]) for e in served_edges))

    def test_a_revoked_requirement_or_pull_request_leaves_the_tickets_that_pointed_at_it(self):
        nodes, edges = without(
            self.nodes, self.edges, "Requirement:REQ-9001", "PullRequest:example-owner/example-repo#9101"
        )
        gi.apply(self.client, self.store, NS, nodes, edges, LATER)
        self.assertEqual(
            ask("graph_requirements_for_ticket", {"ticket": "LIFE-9001"}, self.client, self.store)["implements"], []
        )
        self.assertEqual(
            ask("graph_requirements_for_ticket", {"ticket": "LIFE-9004"}, self.client, self.store)["at_risk"], []
        )
        self.assertEqual(
            ask("graph_delivered_by", {"ticket": "LIFE-9001"}, self.client, self.store)["pull_requests"], []
        )
        self.assertEqual(
            [
                r["key"]
                for r in ask("graph_requirements_for_ticket", {"ticket": "LIFE-9003"}, self.client, self.store)[
                    "implements"
                ]
            ],
            ["REQ-9002"],
        )  # an unrelated requirement stays

    def test_a_superseded_ticket_replaced_by_a_new_one_is_served_as_the_new_one_only(self):
        nodes, edges = without(self.nodes, self.edges, t(2))
        nodes.append({"kind": "Ticket", "key": "LIFE-9010", "status": "In Progress"})
        edges += [
            {"type": "BLOCKS", "src": "Ticket:LIFE-9010", "dst": t(1)},
            {"type": "BLOCKS", "src": t(4), "dst": "Ticket:LIFE-9010"},
        ]
        gi.apply(self.client, self.store, NS, nodes, edges, LATER)
        chain = ask("graph_dependency_chain", {"ticket": "LIFE-9001"}, self.client, self.store)["chain"]
        self.assertEqual([(c["key"], c["depth"]) for c in chain], [("LIFE-9010", 1), ("LIFE-9004", 2)])
        self.assertNotIn("LIFE-9002", [c["key"] for c in chain])


class RestartAndReplay(unittest.TestCase):
    def setUp(self):
        self.nodes, self.edges = gi.fixture()
        self.client, self.store = build(self.nodes, self.edges)
        self.pre = copy.deepcopy(
            (self.client.nodes, self.client.edges)
        )  # the retained snapshot, taken before the revocation
        nodes, edges = without(self.nodes, self.edges, t(2))
        gi.apply(self.client, self.store, NS, nodes, edges, LATER)
        self.after = (nodes, edges)

    def test_a_restart_serves_the_same_answer_from_the_stored_graph_and_checkpoint(self):
        restarted = gi.MemoryClient(copy.deepcopy(self.client.nodes), copy.deepcopy(self.client.edges))
        self.assertEqual(ask("graph_dependency_chain", {"ticket": "LIFE-9001"}, restarted, self.store)["chain"], [])

    def test_replaying_the_same_source_changes_nothing_and_keeps_the_record_suppressed(self):
        before = copy.deepcopy(self.client.nodes), copy.deepcopy(self.client.edges)
        again = gi.apply(self.client, self.store, NS, *self.after, LATER + timedelta(hours=1))
        self.assertEqual((again["written_nodes"], again["written_edges"]), (0, 0))
        self.assertEqual((self.client.nodes, self.client.edges), before)
        self.assertTrue(self.client.nodes[t(2)]["suppressed"])

    def test_a_retained_snapshot_written_back_is_not_served(self):
        # someone restores the older rows (a retained backup): the checkpoint no longer matches, so nothing is served
        stale = gi.MemoryClient(copy.deepcopy(self.pre[0]), copy.deepcopy(self.pre[1]))
        with self.assertRaises(gt.GraphError):
            ask("graph_dependency_chain", {"ticket": "LIFE-9001"}, stale, self.store)
        with self.assertRaises(gi.Unserved):
            gi.serve(stale, self.store, NS, LATER)

    def test_a_relationship_whose_end_is_gone_cannot_be_served_or_written(self):
        broken = gi.MemoryClient(copy.deepcopy(self.client.nodes), copy.deepcopy(self.client.edges))
        del broken.nodes[t(1)]
        with self.assertRaises(gi.Unserved):
            gi.serve(broken, self.store, NS, LATER)
        nodes, edges = self.after
        with self.assertRaises(gi.Refused):  # a source that keeps an edge but drops its end is refused before any write
            gi.apply(gi.MemoryClient(), gi.MemoryStore(), NS, [n for n in nodes if gi.node_id(n) != t(1)], edges, T0)

    def test_nothing_is_physically_deleted_by_a_refresh_and_a_cleanup_refuses_an_active_relationship(self):
        self.assertIn(t(2), self.client.nodes)
        self.assertTrue(all(e["suppressed"] for k, e in self.client.edges.items() if t(2) in (k[1], k[2])))
        # a node flagged while a relationship to it is still active is never selected for deletion
        flagged = [{**n, "suppressed": True} if gi.node_id(n) == t(2) else n for n in self.nodes]
        client, store = build(flagged, self.edges, gi.MemoryClient(), gi.MemoryStore())
        with self.assertRaises(gi.Refused) as caught:
            cleanup.select(client, gt.NS_BUILD, store.latest(NS)["generation"])
        self.assertIn("ACTIVE_INCIDENT_RELATIONSHIP", str(caught.exception))


class Separation(unittest.TestCase):
    def test_a_revocation_in_the_build_namespace_changes_nothing_in_the_personal_one(self):
        prov = {"ws": "Personal", "evidence_at": "2026-12-04", "basis": "confirmed", "ref": "repo:docs/x.md"}
        client, store = PerNamespace(), gi.MemoryStore()
        nodes, edges = gi.fixture()
        gi.apply(client, store, NS, nodes, edges, T0)
        personal = [{"kind": "Decision", "dec": "DEC-d1"}, {"kind": "Project", "slug": "p1"}]
        link = [{"type": "AFFECTS", "src": "Decision:DEC-d1", "dst": "Project:p1", **prov}]
        gi.apply(client, store, gt.NS, personal, link, T0)
        digest = gi.membership_digest(*client.read_namespace(gt.NS)[:2])
        gi.apply(client, store, NS, *without(nodes, edges, t(2)), LATER)
        self.assertEqual(gi.membership_digest(*client.read_namespace(gt.NS)[:2]), digest)
        self.assertEqual(store.latest(gt.NS)["generation"], 1)
        state = {"client": client, "store": store, "now": lambda: LATER, "switch": lambda: True}
        self.assertEqual(
            gt.run("graph_related", {"entity": "Decision:DEC-d1"}, state)["related"][0]["node"], "Project:p1"
        )
        # a build record is never answered from the personal namespace
        self.assertNotIn(t(1), client.read_namespace(gt.NS)[0])


class DenialVersusUnavailable(unittest.TestCase):
    """A revoked record is not in the graph, so the question falls to the canonical sources, and the failure says which of three things it was."""

    def setUp(self):
        nodes, edges = gi.fixture()
        self.client, self.store = build(nodes, edges)
        gi.apply(self.client, self.store, NS, *without(nodes, edges, t(2)), LATER)

    def run_as(self, who, **extra):
        state = {"client": self.client, "store": self.store, "now": lambda: LATER, "switch": lambda: True, **extra}
        return gt.run("graph_delivered_by", {"ticket": "LIFE-9002", "_client": who}, state)

    def test_a_caller_without_the_source_grants_is_denied_never_given_a_guess(self):
        with self.assertRaises(gt.GraphError) as caught:
            self.run_as("duet-chat")
        self.assertEqual(caught.exception.reason, "access_denied")

    def test_a_granted_caller_with_no_readable_source_gets_unavailable_never_an_empty_answer(self):
        with self.assertRaises(gt.GraphError) as caught:
            self.run_as("mac-claude-code", access=mcp_access.load(), jira_read=lambda key: None, canonical_records=None)
        self.assertEqual(caught.exception.reason, "source_unavailable")


if __name__ == "__main__":
    unittest.main()
