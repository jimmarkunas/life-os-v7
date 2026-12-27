"""Made-up rows prove the bounded, evidence-only graph analytics surface."""

import unittest

from lifeos.platform.graph import graph_analytics as ga, graph_index as gi, graph_life_key, graph_workspace as gw


class GraphAnalyticsTests(unittest.TestCase):
    def setUp(self):
        self.nodes = [
            self.node(kind, word)
            for kind, word in (
                ("Project", "project-a"),
                ("Project", "project-b"),
                ("Tool", "tool-a"),
                ("Tool", "tool-b"),
                ("Host", "host-a"),
            )
        ]
        self.by_key = {gw.record_id(node): node for node in self.nodes}

    @staticmethod
    def node(kind, word, workspace="Personal"):
        return {
            "kind": kind,
            "ws": workspace,
            "key": graph_life_key.key(kind.lower(), word),
            "source": "fixture:analytics",
            "source_version": "v1",
        }

    def edge(self, kind, src, dst, day="2026-12-01", **extra):
        return {
            "type": kind,
            "src": src,
            "dst": dst,
            "ws": "Personal",
            "source": "fixture:analytics",
            "source_version": "v1",
            "seen_on": day,
            **extra,
        }

    def test_off_by_default_and_no_evidence_means_no_finding(self):
        links = [self.edge("USES", gw.record_id(self.nodes[0]), gw.record_id(self.nodes[2]), day=gw.UNKNOWN)]
        self.assertEqual(ga.analyze(self.nodes, links, workspace="Personal"), [])
        self.assertEqual(ga.analyze(self.nodes, links, workspace="Personal", enabled=True), [])

    def test_pattern_has_each_fact_source_and_date_and_dismissal_persists(self):
        links = [
            self.edge("USES", gw.record_id(self.nodes[0]), gw.record_id(self.nodes[2])),
            self.edge("USES", gw.record_id(self.nodes[1]), gw.record_id(self.nodes[2]), day="2026-12-02"),
        ]
        found = ga.analyze(self.nodes, links, workspace="Personal", enabled=True)
        pattern = next(item for item in found if item["kind"] == "pattern")
        self.assertEqual({item["source"] for item in pattern["evidence"]}, {"fixture:analytics"})
        self.assertEqual({item["date"] for item in pattern["evidence"]}, {"2026-12-01", "2026-12-02"})
        still_visible = ga.analyze(self.nodes, links, workspace="Personal", dismissed={pattern["key"]}, enabled=True)
        self.assertNotIn(pattern["key"], {item["key"] for item in still_visible})

    def test_similar_neighbour_prediction_is_explicitly_labelled(self):
        links = [
            self.edge("USES", gw.record_id(self.nodes[0]), gw.record_id(self.nodes[2])),
            self.edge("USES", gw.record_id(self.nodes[1]), gw.record_id(self.nodes[3]), day="2026-12-02"),
            self.edge("DEPENDS_ON", gw.record_id(self.nodes[2]), gw.record_id(self.nodes[4])),
            self.edge("DEPENDS_ON", gw.record_id(self.nodes[3]), gw.record_id(self.nodes[4]), day="2026-12-03"),
        ]
        found = ga.analyze(self.nodes, links, workspace="Personal", enabled=True)
        predictions = [item for item in found if item["prediction"]]
        self.assertTrue(predictions)
        self.assertTrue(all(item["kind"] == "similarity" and len(item["evidence"]) == 2 for item in predictions))

    def test_result_set_is_ranked_and_bounded_to_twenty_findings(self):
        nodes, links = [], []
        for number in range(20):
            left = self.node("Project", f"left-{number}")
            right = self.node("Project", f"right-{number}")
            tool = self.node("Tool", f"tool-{number}")
            nodes.extend((left, right, tool))
            links.extend(
                (
                    self.edge("USES", gw.record_id(left), gw.record_id(tool)),
                    self.edge("USES", gw.record_id(right), gw.record_id(tool), day="2026-12-02"),
                )
            )
        found = ga.analyze(nodes, links, workspace="Personal", enabled=True, limit=20)
        patterns = [item for item in found if item["kind"] == "pattern"]
        self.assertEqual(len(found), 20)
        self.assertEqual(len(patterns), 20)
        self.assertTrue(all(len(item["facts"]) <= 5 and len(item["evidence"]) <= 5 for item in found))

    def test_wrong_workspace_is_refused_before_results(self):
        with self.assertRaises(gi.Refused):
            ga.analyze(self.nodes, [], workspace="TGP", enabled=True)
        with self.assertRaises(gi.Failed):
            ga.analyze(
                self.nodes + [self.node("Project", "project-c", "Bytalos")], [], workspace="Personal", enabled=True
            )


if __name__ == "__main__":
    unittest.main()
