"""The graph's relationship ontology: agents, tools, hosts, projects, decisions, repositories, proofs and source references, joined by typed edges that each
say where their evidence is from. Ids and source references only, never a title, text, URL or Notion id (fabricated records, fake clients)."""

import unittest

from lifeos.platform.graph import graph_index as gi
from tests.platform.test_graph_index import T0, FakeDriver

NS = gi.NS_PROD  # the fixture namespace refuses a different second load; the served namespace is additive

PROV = {"ws": "Personal", "evidence_at": "2026-11-30", "basis": "confirmed", "ref": "repo:docs/platform/agent-start.md"}


def nodes():
    return [
        {"kind": "Workspace", "slug": "personal"},
        {"kind": "Agent", "slug": "mc01"},
        {"kind": "Tool", "slug": "orca"},
        {"kind": "Tool", "slug": "concord"},
        {"kind": "Host", "slug": "lifeos-edge-01"},
        {"kind": "Project", "slug": "life-os"},
        {"kind": "Decision", "dec": "DEC-REQ-83-Q15"},
        {"kind": "Repository", "repo": "jimmarkunas/life-os-v7"},
        {"kind": "Proof", "proof": "LIFE-999#15073"},
        {"kind": "SourceRef", "src": "repo:docs/platform/agent-start.md"},
        {"kind": "Ticket", "key": "LIFE-999", "status": "Agent Go"},
        {"kind": "Requirement", "id": "REQ-85", "status": "approved"},
    ]


def edges():
    return [
        {"type": "USES", "src": "Agent:mc01", "dst": "Tool:orca", **PROV},
        {"type": "DEPENDS_ON", "src": "Tool:concord", "dst": "Host:lifeos-edge-01", **PROV},
        {"type": "OWNS", "src": "Agent:mc01", "dst": "Project:life-os", **PROV},
        {"type": "OWNS", "src": "Workspace:personal", "dst": "Agent:mc01", **PROV, "basis": "inferred"},
        {"type": "AFFECTS", "src": "Decision:DEC-REQ-83-Q15", "dst": "Requirement:REQ-85", **PROV, "basis": "inferred"},
        {"type": "VERIFIES", "src": "Proof:LIFE-999#15073", "dst": "Ticket:LIFE-999", **PROV},
        {"type": "DOCUMENTED_IN", "src": "Tool:orca", "dst": "SourceRef:repo:docs/platform/agent-start.md", **PROV},
    ]


class Records(unittest.TestCase):
    def test_every_new_kind_and_edge_type_validates_with_its_evidence(self):
        by_id, by_edge = gi.validate_all(nodes(), edges())
        self.assertEqual((len(by_id), len(by_edge)), (12, 7))
        self.assertIn("Proof:LIFE-999#15073", by_id)
        self.assertIn(
            "PullRequest:a/b#1",
            gi.validate_all([{"kind": "PullRequest", "repo": "a/b", "number": 1, "state": "open"}], [])[0],
        )

    def test_a_title_text_url_or_notion_id_is_never_an_id(self):
        for kind, name, bad in (
            ("Agent", "slug", "Jim's Agent"),
            ("Tool", "slug", "https://example.test/x"),
            ("Decision", "dec", "Use Honcho for memory"),
            ("Proof", "proof", "a free text receipt"),
            ("SourceRef", "src", "notion:" + "ab" * 16),
            ("SourceRef", "src", "https://www.notion.so/page"),
            ("Host", "slug", "A" * 80),
        ):
            with self.assertRaises(gi.Refused, msg=bad):
                gi.validate_all([{"kind": kind, name: bad}], [])
        with self.assertRaisesRegex(gi.Refused, "PROPERTY_NOT_ALLOWED"):
            gi.validate_all([{"kind": "Agent", "slug": "oc", "title": "Oracle Claude"}], [])

    def test_implements_carries_the_same_evidence_when_given_and_a_bare_older_edge_still_loads(self):
        two = [
            {"kind": "Ticket", "key": "LIFE-999", "status": "Done"},
            {"kind": "Requirement", "id": "REQ-85", "status": "approved"},
        ]
        edge = {"type": "IMPLEMENTS", "src": "Ticket:LIFE-999", "dst": "Requirement:REQ-85"}
        gi.validate_all(two, [edge])
        gi.validate_all(two, [{**edge, **PROV, "ref": "notion:REQ-85"}])
        with self.assertRaisesRegex(gi.Refused, "EDGE_PROVENANCE_REQUIRED"):
            gi.validate_all(two, [{**edge, "ws": "Personal"}])
        with self.assertRaisesRegex(gi.Refused, "VALUE_NOT_ALLOWED:basis"):
            gi.validate_all(two, [{**edge, **PROV, "basis": "guessed"}])
        with self.assertRaisesRegex(gi.Refused, "EDGE_NOT_ALLOWED"):
            gi.validate_all(two, [{**edge, "title": "x"}])
        for legacy in ("BLOCKS", "CHILD_OF", "DELIVERED_BY"):
            with self.assertRaisesRegex(gi.Refused, "EDGE_NOT_ALLOWED"):
                gi.validate_all(two, [{"type": legacy, "src": "Ticket:LIFE-999", "dst": "Ticket:LIFE-999", **PROV}])

    def test_a_new_edge_without_evidence_or_with_bad_evidence_is_refused(self):
        base = {"type": "USES", "src": "Agent:mc01", "dst": "Tool:orca"}
        with self.assertRaisesRegex(gi.Refused, "EDGE_PROVENANCE_REQUIRED"):
            gi.validate_all(nodes(), [base])
        for bad in (
            {"ws": "Bytalos"},
            {"ws": "TGP"},
            {"basis": "guessed"},
            {"evidence_at": "yesterday"},
            {"ref": "https://example.test"},
            {"ref": "notion:" + "cd" * 16},
        ):
            with self.assertRaises(gi.Refused, msg=bad):
                gi.validate_all(nodes(), [{**base, **PROV, **bad}])

    def test_an_edge_joins_only_the_kinds_its_type_allows_and_the_original_edges_carry_no_evidence(self):
        for src, dst in (
            ("Tool:orca", "Agent:mc01"),
            ("Host:lifeos-edge-01", "Tool:orca"),
            ("Agent:mc01", "SourceRef:repo:docs/platform/agent-start.md"),
        ):
            with self.assertRaisesRegex(gi.Refused, "EDGE_ENDPOINT_NOT_ALLOWED"):
                gi.validate_all(nodes(), [{"type": "USES", "src": src, "dst": dst, **PROV}])
        with self.assertRaisesRegex(gi.Refused, "EDGE_NOT_ALLOWED"):
            gi.validate_all(nodes(), [{"type": "BLOCKS", "src": "Ticket:LIFE-999", "dst": "Ticket:LIFE-999", **PROV}])


class Live(unittest.TestCase):
    def test_the_live_client_writes_and_reads_back_the_new_records_with_their_evidence(self):
        client = gi.AuraClient(FakeDriver())
        result = gi.apply(client, gi.MemoryStore(), NS, nodes(), edges(), T0)
        self.assertEqual((result["nodes"], result["edges"]), (12, 7))
        read_nodes, read_edges, foreign = client.read_namespace(NS)
        self.assertEqual((len(read_nodes), len(read_edges), foreign), (12, 7, 0))
        used = read_edges[("USES", "Agent:mc01", "Tool:orca")]
        self.assertEqual({k: used[k] for k in gi.PROVENANCE}, PROV)
        again = gi.apply(client, gi.MemoryStore(), NS, nodes(), edges(), T0, live=True)
        self.assertEqual(
            (again["written_nodes"], again["written_edges"]), (0, 0)
        )  # nothing changed: nothing is rewritten

    def test_an_edge_that_leaves_the_source_is_suppressed_never_deleted(self):
        client = gi.AuraClient(FakeDriver())
        gi.apply(client, gi.MemoryStore(), NS, nodes(), edges(), T0)
        gi.apply(client, gi.MemoryStore(), NS, nodes(), edges()[1:], T0, live=True)
        _, read_edges, _ = client.read_namespace(NS)
        self.assertTrue(read_edges[("USES", "Agent:mc01", "Tool:orca")]["suppressed"])
        self.assertEqual(len(read_edges), 7)

    def test_the_statements_are_fixed_text_built_from_the_tables_and_none_deletes(self):
        statements = list(gi.NODE_WRITE.values()) + list(gi.EDGE_WRITE.values())
        self.assertEqual(len(gi.NODE_WRITE), len(gi.KINDS))
        self.assertEqual(len(gi.EDGE_WRITE), sum(len(pairs) for pairs in gi.EDGE_TYPES.values()))
        for text in statements:
            self.assertNotRegex(text.upper(), r"DELETE|REMOVE|DROP|DETACH|CALL |LOAD CSV|\$[a-z_]*\+")
            self.assertTrue(text.startswith("UNWIND $rows AS row "))
            self.assertIn("{ns:$ns", text)
        self.assertEqual(len(set(statements)), len(statements))


if __name__ == "__main__":
    unittest.main()
