"""The graph's Notion source: the agent directory and software registry reduced to ids (fabricated rows in the Notion API shape)."""

import unittest

from lifeos.platform.graph import graph_index as gi, graph_notion_sources as ns
from lifeos.platform.graph.graph_sources import SourceError

TODAY = "2026-11-30"


def rich(text):
    return {"rich_text": [{"plain_text": text}]}


def title(text):
    return {"title": [{"plain_text": text}]}


def select(name):
    return {"select": {"name": name}}


def multi(*names):
    return {"multi_select": [{"name": n} for n in names]}


def agent(
    agent_id="hermes",
    spaces=("Personal",),
    state="Identified",
    host="Oracle",
    evidence="Repo Config",
    checked="2026-11-25",
):
    return {
        "properties": {
            "Agent ID": rich(agent_id),
            "Space": multi(*spaces),
            "Discovery State": select(state),
            "Host": select(host),
            "Evidence": select(evidence),
            "Last Checked": {"date": {"start": checked}},
            "Agent": title("A Display Name That Must Never Leave"),
            "Notes": rich("private note that must never leave"),
        }
    }


def software(
    name="Honcho", workspace=("Personal",), decision="Approved", state="Documented operational", reviewed="2026-11-20"
):
    return {
        "properties": {
            "Software": title(name),
            "Workspace": multi(*workspace),
            "Decision": select(decision),
            "Operational State": select(state),
            "Last Reviewed": {"date": {"start": reviewed}},
            "Purpose": rich("a purpose text that must never leave"),
        }
    }


class Directory(unittest.TestCase):
    def read(self, directory=(), registry=()):
        excluded = {}
        nodes, edges = ns.notion_records(list(directory), list(registry), TODAY, excluded)
        return nodes, edges, excluded

    def test_a_personal_agent_becomes_an_agent_a_host_edge_and_a_dated_source_reference(self):
        nodes, edges, _ = self.read([agent()])
        self.assertEqual(
            {gi.node_id(n) for n in nodes}, {"Agent:hermes", "Host:oracle-edge", "SourceRef:notion:agent-directory"}
        )
        used = next(e for e in edges if e["type"] == "USES")
        self.assertEqual(
            (used["evidence_at"], used["basis"], used["ref"], used["ws"]),
            ("2026-11-25", "confirmed", "notion:agent-directory", "Personal"),
        )

    def test_other_workspaces_retired_and_nameless_rows_are_left_out_and_counted(self):
        nodes, _, excluded = self.read(
            [
                agent("a", ("Bytalos",)),
                agent("b", ("Personal", "TGP")),
                agent("c", state="Retired"),
                agent("!!!"),
                agent("hermes"),
            ]
        )
        self.assertEqual(
            (excluded["directory_other_workspace"], excluded["directory_retired"], excluded["directory_no_id"]),
            (2, 1, 1),
        )
        self.assertEqual({n["slug"] for n in nodes if n["kind"] == "Agent"}, {"hermes"})

    def test_unverified_evidence_is_inferred_and_no_title_or_note_ever_leaves(self):
        nodes, edges, _ = self.read([agent(evidence="Unverified")])
        self.assertEqual({e["basis"] for e in edges}, {"inferred"})
        text = repr((nodes, edges))
        self.assertNotIn("Display Name", text)
        self.assertNotIn("private note", text)


class Registry(unittest.TestCase):
    def read(self, rows):
        excluded = {}
        return (*ns.notion_records([], rows, TODAY, excluded), excluded)

    def test_approved_personal_software_becomes_a_tool_documented_in_the_registry(self):
        nodes, edges, _ = self.read(
            [
                software(),
                software("Neo4j AuraDB", decision="Proposed"),
                software("Hostinger", workspace=("Bytalos",)),
                software("Untagged", workspace=()),
                software("Checked", workspace=("Unverified",)),
            ]
        )
        self.assertEqual(
            {gi.node_id(n) for n in nodes},
            {"Tool:honcho", "Tool:untagged", "Tool:checked", "SourceRef:notion:software-registry"},
        )
        self.assertEqual(
            sorted({(e["type"], e["basis"], e["evidence_at"]) for e in edges}),
            [("DOCUMENTED_IN", "confirmed", "2026-11-20")],
        )

    def test_approval_that_is_unverified_or_not_in_operation_is_only_inferred(self):
        _, edges, _ = self.read(
            [software(decision="Existing - approval unverified"), software("Other", state="Planned")]
        )
        self.assertEqual({e["basis"] for e in edges}, {"inferred"})

    def test_counts_and_a_row_of_the_wrong_shape(self):
        _, _, excluded = self.read([software("Neo4j AuraDB", decision="Proposed"), software("X", workspace=("TGP",))])
        self.assertEqual((excluded["registry_not_approved"], excluded["registry_other_workspace"]), (1, 1))
        with self.assertRaises(SourceError):
            ns.notion_records([], ["not a page"], TODAY)
        self.assertEqual(ns.slug_of("Neo4j AuraDB"), "neo4j-auradb")
        self.assertIsNone(ns.slug_of("???"))


if __name__ == "__main__":
    unittest.main()
