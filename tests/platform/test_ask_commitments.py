"""(synthetic) Step 43: a question about owing, promising, waiting on or commitments is answered first from the Followup
list, under the caller's own followup_threads grant; made-up rows only."""

import json
from pathlib import Path
import unittest

from lifeos.platform.gate import mcp_access
from lifeos.platform.graph import graph_index as gi, graph_tools as gt
from tests.platform.test_graph_tools import Counting, state

ROOT = Path(__file__).resolve().parents[2]


def row(ident, person, words, due="unknown", seen="2026-12-20", direction="owed_by_jim", **over):
    return {
        "id": ident * 64,
        "direction": direction,
        "person": person,
        "person_basis": "guess" if person and person != "Jim" else "owner" if person else "unknown",
        "words": words,
        "seen": seen,
        "due": due,
        "checkpoint_due": None if due == "unknown" else due,
        "state": "needs_action",
        "source_refs": [f"https://example.test/{ident}"],
        "freshness_ct": "12/28 · 9:00 AM CT",
        **over,
    }


ROWS = [
    row("a", "Dana Lee", "Dana Lee: the revised budget"),
    row("b", "Dana Lee", "send the deck to Dana Lee", due="2027-01-04T18:00:00Z"),
    row("c", "Sam Park", "Sam Park: the signed form", direction="owed_to_jim", seen="2026-12-18"),
    row("d", "Jim", "book the venue", state="review", confirmed="not confirmed by Jim"),
    row("e", "Robin Hale", "with Robin Hale about the plan"),
    row("f", "Robin Kay", "the notes to Robin Kay"),
]


class CommitmentQuestions(unittest.TestCase):
    def setUp(self):
        self.reads = []

    def st(self, rows=ROWS, access=None):
        def followup():
            self.reads.append(1)
            return {"threads": rows}

        return {
            **state(Counting(), gi.MemoryStore()),
            "access": access or mcp_access.load(),
            "honcho": lambda recall: {"items": []},
            "followup": followup,
        }

    def ask(self, question, **over):
        return gt.run("ask_sources", {"question": question, "_client": "mac-claude-code"}, self.st(**over))

    def test_owing_promising_waiting_and_commitment_questions_are_recognised_with_or_without_a_name(self):
        for question in (
            "What do I owe Dana Lee?",
            "What does Sam owe me?",
            "What did I promise Robin Hale?",
            "Who is waiting on me?",
            "What am I waiting on?",
            "What are my open commitments?",
        ):
            self.assertTrue(gt.OWED_QUESTION.search(question), question)

    def test_the_same_word_in_another_sense_is_not_pulled_in(self):
        for question in (
            "What is the promise of retrieval augmented generation?",
            "Why is the deploy job waiting on the runner?",
        ):
            self.assertIsNone(gt.OWED_QUESTION.search(question), question)
            out = self.ask(question)
            self.assertNotIn("followup", out["used"])
            self.assertEqual(self.reads, [])  # the list is not even read

    def test_a_whole_name_filters_the_rows_due_ones_first_each_with_person_dates_and_link(self):
        out = self.ask("What do I owe Dana Lee?")
        mine = [f for f in out["facts"] if f["source"] == "followup"]
        self.assertEqual(out["facts"][: len(mine)], mine)  # the list answers first
        self.assertEqual([f["link"] for f in mine], ["https://example.test/b", "https://example.test/a"])
        self.assertEqual([f["due"] for f in mine], ["2027-01-04T18:00:00Z", "unknown"])
        self.assertEqual(
            (mine[0]["subject"], mine[0]["person"], mine[0]["seen"]), ("Jim owes Dana Lee", "Dana Lee", "2026-12-20")
        )
        self.assertIn("send the deck to Dana Lee", mine[0]["value"])
        self.assertEqual(out["commitments"], {"matched": 2, "shown": 2})
        self.assertEqual(out["used"][0], "followup")

    def test_a_first_name_one_person_alone_carries_filters_and_one_two_share_is_ambiguous(self):
        out = self.ask("What does Sam owe me?")
        self.assertEqual([f["person"] for f in out["facts"] if f["source"] == "followup"], ["Sam Park"])
        out = self.ask("What did I promise Robin?")
        self.assertEqual(out["status"], "AMBIGUOUS")
        self.assertEqual(out["candidates"], [{"person": "Robin Hale"}, {"person": "Robin Kay"}])

    def test_no_such_row_says_so_and_is_not_filled_with_other_pages(self):
        out = self.ask("What do I owe Alex Moss?")
        self.assertEqual((out["status"], out["facts"], out["used"]), ("UNKNOWN", [], ["followup"]))
        self.assertIn("no commitment", out["notice"])
        out = self.ask("What are my open commitments?", rows=[])
        self.assertEqual((out["status"], out["facts"]), ("UNKNOWN", []))

    def test_a_review_row_is_shown_as_not_confirmed_by_jim(self):
        out = self.ask("What are my open commitments?")
        review = next(f for f in out["facts"] if f.get("link") == "https://example.test/d")
        self.assertEqual(review["confirmed"], "not confirmed by Jim")
        self.assertIn("not confirmed by Jim", review["value"])
        self.assertEqual(review["person"], "Jim")

    def test_a_caller_without_the_followup_threads_grant_gets_todays_answer_and_no_rows(self):
        doc = json.loads((ROOT / "lifeos/platform/mcp_access.json").read_text())
        doc["grants"] = [
            g for g in doc["grants"] if not (g["principal"] == "mac-claude-code" and g["tool"] == "followup_threads")
        ]
        catalog = (ROOT / "lifeos/platform/capability_catalog.json").read_text()
        out = self.ask("What do I owe Dana Lee?", access=mcp_access.load(json.dumps(doc), catalog))
        self.assertNotIn("followup", out["used"])
        self.assertNotIn("revised budget", json.dumps(out))

    def test_with_the_switch_off_the_rows_carry_no_words_and_the_answer_is_todays(self):
        off = [
            {k: v for k, v in r.items() if k not in ("person", "person_basis", "words", "seen", "due")} for r in ROWS
        ]
        out = self.ask("What do I owe Dana Lee?", rows=off)
        self.assertNotIn("followup", out["used"])


if __name__ == "__main__":
    unittest.main()
