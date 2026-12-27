"""What an answer says when the rule pages and memory are both asked. Every text is made up."""

import unittest
from datetime import datetime, timezone

from lifeos.platform.graph import graph_index as gi, graph_tools as gt
from tests.platform.mcp_access_fixture import build

NOW = datetime(2026, 12, 26, tzinfo=timezone.utc)
CITE = {"source": "notion", "pages": []}


class Pages:
    def __init__(self, *values, gap=None):
        self.values, self.gap, self.calls = values, gap, 0

    def ask(self, _question, note):
        self.calls += 1
        if self.gap:
            note["canon"] = self.gap
        facts = [{"subject": f"Kites: {v}", "value": v} for v in self.values]
        return {"facts": facts, "freshness": "fresh", "revision": CITE}


def ask(pages, memory=(), access=None, state=None):
    state = state if state is not None else {}
    state.update(client=None, store=gi.MemoryStore(), now=lambda: NOW, access=access or build(), canon_search=pages)
    state["honcho"] = lambda _q: {"items": [{"id": f"m{n}", "text": t} for n, t in enumerate(memory)]}
    return gt.run("ask_sources", {"question": "sample request alpha", "_client": "mac-claude-code"}, state)


class RulePagesInAnAnswer(unittest.TestCase):
    def test_the_page_comes_first_and_the_memory_stays_with_the_conflict_named(self):
        out = ask(Pages("Tail color: blue", "Two people launch."), ["Tail color: red"])
        self.assertEqual([f["source"] for f in out["facts"]], ["notion", "notion", "honcho"])
        self.assertEqual(out["facts"][0]["cite"], CITE)
        self.assertEqual([c["subject"] for c in out["conflicts"]], ["tail color"])
        self.assertEqual(ask(Pages("Two people launch."), ["Tail color: red"])["conflicts"], [])

    def test_a_repeated_question_gets_its_passage_again(self):
        state, pages = {}, Pages("Two people launch.")
        first, second = ask(pages, state=state), ask(pages, state=state)
        self.assertEqual([f["value"] for f in second["facts"]], ["Two people launch."])
        self.assertEqual(first["facts"], second["facts"])

    def test_a_client_without_the_read_right_gets_nothing(self):
        pages = Pages("Two people launch.")
        denied = lambda rows: [
            r for r in rows if not (r["principal"] == "mac-claude-code" and r["tool"] == "source_read")
        ]
        out = ask(pages, access=build(grants=denied))
        self.assertEqual((pages.calls, out["facts"], out["skipped"]["notion"]), (0, [], "denied"))

    def test_loading_is_said_and_nothing_related_is_no_gap(self):
        out = ask(Pages(gap="loading"), ["Tail color: red"])
        self.assertEqual((out["status"], out["skipped"]["notion"]), ("PARTIAL", "loading"))
        self.assertEqual((out["notice"], len(out["facts"])), ("rule pages still loading", 1))
        out = ask(Pages())
        self.assertEqual((out["status"], out["facts"]), ("UNKNOWN", []))
        self.assertNotIn("notion", out["skipped"])


if __name__ == "__main__":
    unittest.main()
