"""See the graph (step 61) over made-up records: a goal followed step by step to its evidence, and the walls."""

import unittest

from lifeos.platform.graph import (
    graph_index as gi,
    graph_view as gv,
    graph_workspace as gw,
    graph_workspace_read as gwr,
)
from tools.graph_vectors import made_up_access


class Area:
    """The two fixed reads of the view over the made-up fixture; `sent` records every statement."""

    def __init__(self):
        nodes, links = gw.fixture()
        self.nodes = {gw.record_id(n): n for n in nodes}
        self.links = [{**e, "id": gw.link_id(e)} for e in links]
        self.sent = []

    def __call__(self, text, mode, **q):
        self.sent.append(text)
        seen = {i: n for i, n in self.nodes.items() if n["ws"] in q["ws"]}
        if text == gwr.SEARCH:
            return [{"p": n} for n in seen.values() if n["kind"] == q["kind"]]
        assert text == gwr.LINKS
        rows = []
        for e in self.links:
            for a, b in ((e["src"], e["dst"]), (e["dst"], e["src"])):
                if a in q["ids"] and {a, b} <= set(seen) and e["type"] != "MAY_RELATE_TO" and e["ws"] in q["ws"]:
                    rows.append(
                        {
                            **e,
                            "out": a == e["src"],
                            "link": e["id"],
                            "to": b,
                            "kind": seen[b]["kind"],
                            "name": seen[b].get("name"),
                        }
                    )
        return rows


class SeeTheGraph(unittest.TestCase):
    def setUp(self):
        self.area, self.access = Area(), made_up_access(owner=("personal", "bytalos", "tgp"), partner=("bytalos",))

    def reader(self, name):
        return gwr.Reader(self.area, gw.NS_TEST, "http", {"credential": name}, access=lambda: self.access)

    def test_a_goal_is_followed_step_by_step_to_its_evidence_with_source_and_date(self):
        jim = self.reader("owner")
        (goal,) = gv.goals(jim)
        step = gv.see(jim, goal["id"])
        project = step["links"][0]
        self.assertEqual(
            (step["more"], project["link"], project["kind"], project["direction"]), (0, "SUPPORTS", "Project", "in")
        )
        step = gv.see(jim, project["to"])
        self.assertEqual((len(step["links"]), step["more"]), (3, 1))  # at most a few, and it says there are more
        work = next(i for i in gv.see(jim, project["to"], few=10)["links"] if i["kind"] == "Experience")
        step = gv.see(jim, work["to"])
        self.assertEqual(step["links"][0]["kind"], "Evidence")  # the evidence comes first
        for item in step["links"]:
            self.assertTrue(item["source"].startswith("fixture:") and item["seen_on"] == "2026-12-25")
            self.assertEqual((item["ws"], item["basis"]), ("Personal", "confirmed"))
        self.assertNotIn("MAY_RELATE_TO", {i["link"] for s in (step,) for i in s["links"]})

    def test_a_reader_sees_only_its_workspaces_and_an_unknown_one_reads_nothing(self):
        goal = gv.goals(self.reader("owner"))[0]["id"]
        self.assertEqual(gv.goals(self.reader("partner")), [])  # the goal is Personal
        self.assertEqual(gv.see(self.reader("partner"), goal)["links"], [])
        jim = self.reader("owner")
        self.assertEqual(gv.see(jim, goal, only=["Bytalos"])["links"], [])  # Personal not wanted: nothing of it
        with self.assertRaises(gi.Refused):
            gv.see(jim, goal, only=["Build"])  # no allowed workspace left: refused
        project = gv.see(jim, goal)["links"][0]["to"]
        seen = {i["ws"] for i in gv.see(jim, project, only=["Personal"])["links"]}
        self.assertEqual(seen, {"Personal"})
        self.area.sent.clear()
        with self.assertRaises(gi.Refused):
            gv.see(self.reader("nobody"), goal)
        self.assertEqual(self.area.sent, [])


if __name__ == "__main__":
    unittest.main()
