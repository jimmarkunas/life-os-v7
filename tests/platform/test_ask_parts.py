"""A question of several parts: each part gets its sources and its own Notion places; an empty read is no gap. Made-up data only."""

import time
import unittest
from datetime import datetime, timezone

from lifeos.platform import memory_router as mr
from lifeos.platform.graph import graph_index as gi, graph_tools as gt
from tests.platform.mcp_access_fixture import build

NOW = datetime(2026, 12, 26, tzinfo=timezone.utc)
CITE = {"source": "notion", "pages": [], "fetched_at": "2026-12-26"}


class Pages:
    """Kite pages: the strong word `kite` fills every list on its own; `lantern` has one place."""

    def __init__(self):
        self.asked = []

    def ask(self, question, note):
        self.asked.append(question)
        values = ["kite rule one", "kite rule two", "kite rule three"]
        if "lantern" in question:
            values = ["lantern rule one", *values[:2]]
        return {"facts": [{"subject": f"Page: {v}", "value": v} for v in values], "freshness": "fresh", "revision": CITE}


class Split(unittest.TestCase):
    def test_clauses_split_and_one_clause_stays_whole(self):
        self.assertEqual(
            mr.split_parts("What did we decide about kites; who owns the lantern plan?"),
            ["What did we decide about kites", "who owns the lantern plan"],
        )
        self.assertEqual(len(mr.split_parts("Who is Pat and what is blocked on the kite ticket?")), 2)
        self.assertEqual(mr.split_parts("When is the kite launch?"), ["When is the kite launch"])
        self.assertEqual(mr.split_parts("x and y"), ["x and y"])  # unsure: one part

    def test_each_part_adds_its_sources_and_a_single_part_is_unchanged(self):
        per, joined = mr.plan_parts("What did we decide about kites and who owns the lantern plan?")
        self.assertIn("notion", joined)
        self.assertIn("graph", joined)
        per, joined = mr.plan_parts("When is the kite launch?")
        self.assertEqual(joined, mr.plan("When is the kite launch?"))


class EmptyRead(unittest.TestCase):
    def read(self, result):
        return mr.reason("q", {"jira": lambda _q: result}, lambda *_: True, sources=["jira"])

    def test_a_dated_empty_read_is_no_match_not_incomplete(self):
        out = self.read({"facts": [], "freshness": "fresh", "provenance": {"fetched_at": "2026-12-26"}})
        self.assertEqual((out["skipped"], out["read_no_match"]), ({}, ["jira"]))

    def test_broken_stale_or_undated_reads_stay_gaps(self):
        self.assertEqual(self.read(None)["skipped"], {"jira": "unavailable"})
        self.assertEqual(self.read({"facts": [], "freshness": "stale", "provenance": {"fetched_at": "x"}})["skipped"], {"jira": "stale"})
        self.assertEqual(self.read({"facts": [], "freshness": "fresh"})["skipped"], {"jira": "incomplete"})


class NotionPerPart(unittest.TestCase):
    def test_the_weak_part_keeps_a_place_and_the_total_does_not_grow(self):
        pages = Pages()
        got = gt._ask_parts(pages, "What did we decide about kites; who owns the lantern plan?", {})
        values = [f["value"] for f in got["facts"]]
        self.assertEqual(len(pages.asked), 2)
        self.assertIn("lantern rule one", values)
        self.assertLessEqual(len(values), 3)
        self.assertEqual(len(values), len(set(values)))

    def test_one_part_asks_once_with_the_whole_question(self):
        pages = Pages()
        gt._ask_parts(pages, "When is the kite launch?", {})
        self.assertEqual(pages.asked, ["When is the kite launch?"])


class Answer(unittest.TestCase):
    def ask(self, question, **over):
        state = dict(
            client=None, store=gi.MemoryStore(), now=lambda: NOW, access=build(), canon_search=Pages(),
            honcho=lambda _q: {"items": []}, **over,
        )
        began = time.monotonic()
        out = gt.run("ask_sources", {"question": question, "_client": "mac-claude-code"}, state)
        return out, time.monotonic() - began

    def test_the_answer_lists_each_part_and_is_not_ok_while_one_has_no_evidence(self):
        out, _ = self.ask("What did we decide about kites; who owns the lantern plan?")
        self.assertEqual([p["part"] for p in out["parts"]], ["What did we decide about kites", "who owns the lantern plan"])
        self.assertTrue(out["parts"][0]["supported_by"])
        self.assertNotIn("parts", self.ask("When is the kite launch?")[0])


if __name__ == "__main__":
    unittest.main()
