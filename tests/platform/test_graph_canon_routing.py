"""Routing and source precedence tests for canonical search."""

from datetime import datetime, timezone
import unittest

from lifeos.platform.graph import graph_index as gi, graph_tools as gt
from tests.platform.mcp_access_fixture import build

NOW = datetime(2026, 12, 26, tzinfo=timezone.utc)


class Search:
    def __init__(self, facts):
        self.facts = facts
        self.calls = []

    def search(self, question):
        self.calls.append(question)
        return {"facts": self.facts, "freshness": "fresh", "revision": {"source": "notion"}}


def ask(search, honcho=None, access=None):
    state = {
        "client": None,
        "store": gi.MemoryStore(),
        "now": lambda: NOW,
        "access": access or build(),
        "canon_search": search,
        "honcho": honcho or (lambda _query: {"items": []}),
    }
    return gt.run("ask_sources", {"question": "sample request alpha", "_client": "mac-claude-code"}, state)


class CanonRouting(unittest.TestCase):
    def test_untargeted_question_uses_canonical_source_and_cites_revision(self):
        search = Search([{"subject": "Fixture A", "value": "Synthetic content."}])
        result = ask(search)
        self.assertEqual(len(search.calls), 1)
        self.assertIn("notion", result["used"])
        self.assertEqual(result["facts"][0]["cite"]["source"], "notion")

    def test_canon_suppresses_conflicting_memory_and_empty_canon_returns_unknown(self):
        search = Search([{"subject": "Fixture A", "value": "Records must not be retained."}])
        memory = lambda _query: {"items": [{"id": "fixture", "text": "records may be retained"}]}
        result = ask(search, memory)
        self.assertEqual([fact["source"] for fact in result["facts"]], ["notion"])
        self.assertEqual(result["conflicts"][0]["canonical_source"], "notion")
        result = ask(Search([]))
        self.assertEqual((result["status"], result["facts"]), ("UNKNOWN", []))

    def test_search_is_not_called_without_a_live_source_read_grant(self):
        search = Search([])
        access = build(
            grants=lambda rows: [
                row for row in rows if not (row["principal"] == "mac-claude-code" and row["tool"] == "source_read")
            ]
        )
        result = ask(search, access=access)
        self.assertEqual(search.calls, [])
        self.assertEqual(result["skipped"].get("notion"), "denied")

    def test_loading_canon_pages_are_not_reported_as_unknown(self):
        class LoadingSearch(Search):
            def search(self, question):
                self.calls.append(question)
                return {"facts": [], "freshness": "loading", "loading": True}

        result = ask(LoadingSearch([]))
        self.assertEqual(result["status"], "PARTIAL")
        self.assertEqual(result["skipped"].get("notion"), "loading")
        self.assertIn("still loading", result["notice"])

    def test_partial_canon_no_match_is_not_reported_as_unknown(self):
        class PartialSearch(Search):
            def search(self, question):
                self.calls.append(question)
                return {"facts": [], "freshness": "fresh", "partial": True, "revision": {"source": "notion"}}

        result = ask(PartialSearch([]))
        self.assertEqual(result["status"], "PARTIAL")
        self.assertEqual(result["skipped"].get("notion"), "could_not_be_read")
        self.assertIn("inconclusive", result["notice"])


if __name__ == "__main__":
    unittest.main()
