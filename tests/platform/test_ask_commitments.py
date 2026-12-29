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

    def st(self, rows=ROWS, access=None, memory=()):
        def followup():
            self.reads.append(1)
            if rows is None:
                raise OSError("store down")
            return {"threads": rows}

        return {
            **state(Counting(), gi.MemoryStore()),
            "access": access or mcp_access.load(),
            "honcho": lambda recall: {"items": [{"id": f"m{n}", "text": t} for n, t in enumerate(memory)]},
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
            "What do I owe people, and what am I waiting on from others?",
            "What does Matt owe me from our last meeting?",
            "What did I promise Amanda?",
            "What did Dana promise me?",
        ):
            self.assertTrue(gt.owed_question(question), question)

    def test_the_same_word_in_another_sense_is_not_pulled_in(self):
        for question in (
            "What is the promise of retrieval augmented generation?",
            "Why is the deploy job waiting on the runner?",
            "What did Acme promise in the 2019 vendor contract?",
            "What is the amount owed by the tenant in the lease?",
            "What does the Fed owe me in tax?",
            "Our open commitments to the board in the Q3 deck",
            "How do I handle open commitments in Kubernetes?",
        ):
            self.assertFalse(gt.owed_question(question), question)
            out = self.ask(question)
            self.assertNotIn("followup", out["used"])
            self.assertEqual(self.reads, [])  # the list is not even read

    def test_a_whole_name_filters_the_rows_due_ones_first_each_with_person_dates_and_link(self):
        out = self.ask("What do I owe Dana Lee?")
        mine = [f for f in out["facts"] if f["source"] == "followup" and "link" in f]
        self.assertEqual(out["facts"][: len(mine)], mine)  # the list answers first
        self.assertEqual([f["link"] for f in mine], ["https://example.test/b", "https://example.test/a"])
        self.assertEqual([f["due"] for f in mine], ["2027-01-04", "unknown"])  # a plain day, not a timestamp
        self.assertIn("due 2027-01-04;", mine[0]["value"])
        self.assertEqual(
            (mine[0]["subject"], mine[0]["person"], mine[0]["seen"]), ("Jim owes Dana Lee", "Dana Lee", "2026-12-20")
        )
        self.assertIn("send the deck to Dana Lee", mine[0]["value"])
        self.assertEqual(out["commitments"], {"matched": 2, "shown": 2, "other_people": 4})  # said, never hidden
        self.assertEqual(out["used"][0], "followup")

    def test_a_first_name_one_person_alone_carries_filters_and_one_two_share_is_ambiguous(self):
        out = self.ask("What does Sam owe me?")
        self.assertEqual([f["person"] for f in out["facts"] if f["source"] == "followup" and "link" in f], ["Sam Park"])
        out = self.ask("What did I promise Robin?")
        self.assertEqual(out["commitments"]["candidates"], [{"person": "Robin Hale"}, {"person": "Robin Kay"}])
        self.assertEqual((out["commitments"]["matched"], out["facts"][0]["subject"]), (0, "commitments"))
        self.assertIn("2 people", out["facts"][0]["value"])

    def test_a_whole_name_finds_a_row_holding_only_its_first_name_unless_another_person_carries_it(self):
        rows = [*ROWS, row("g", "Pat", "Send resume to Pat"), row("h", "Pat Sample", "Email Pat Sample: plan detail")]
        out = self.ask("What did I promise Pat Sample?", rows=rows)
        mine = [f for f in out["facts"] if f["source"] == "followup" and "link" in f]
        self.assertEqual([f["link"] for f in mine], ["https://example.test/h", "https://example.test/g"])
        self.assertEqual([f.get("matched") for f in mine], [None, "first name only"])
        self.assertIn("matched by first name only", mine[1]["value"])
        other = [
            *rows,
            row("i", "Pat Kay", "the notes to Pat Kay"),
        ]  # a second Pat: the first name alone settles nothing
        out = self.ask("What did I promise Pat Sample?", rows=other)
        self.assertEqual(
            [f["link"] for f in out["facts"] if f["source"] == "followup" and "link" in f], ["https://example.test/h"]
        )
        out = self.ask("What did I promise Pat?", rows=other)
        self.assertEqual(out["commitments"]["candidates"], [{"person": "Pat Kay"}, {"person": "Pat Sample"}])
        out = self.ask("What did I promise Pat Sample?", rows=[*ROWS, row("g", "Pat", "Send resume to Pat")])
        self.assertEqual(
            [f.get("matched") for f in out["facts"] if f["source"] == "followup" and "link" in f], ["first name only"]
        )

    def test_no_such_row_says_so_first_and_keeps_what_the_other_sources_found(self):
        remembered = "Alex Moss asked for the draft agenda before the offsite."
        out = self.ask("What do I owe Alex Moss?", memory=[remembered])
        self.assertEqual(out["facts"][0], {**out["facts"][0], "subject": "commitments", "value": gt.OWED_NONE})
        self.assertIn(remembered, json.dumps(out["facts"][1:]))  # the other answer is kept, after the notice
        self.assertEqual(out["commitments"], {"matched": 0, "shown": 0, "notice": gt.OWED_NONE})
        self.assertEqual(out["used"][0], "followup")
        self.assertNotIn("revised budget", json.dumps(out))
        out = self.ask("What are my open commitments?", rows=[])
        self.assertEqual((out["commitments"]["matched"], out["facts"][0]["value"]), (0, gt.OWED_NONE))

    def test_a_list_that_cannot_be_read_is_named_unlike_no_grant_or_the_switch_off(self):
        out = self.ask("What do I owe Dana Lee?", rows=None)
        self.assertEqual(out["skipped"].get("followup"), "unreadable")
        self.assertNotIn("followup", out["used"])
        self.assertNotIn("commitments", out)

    def test_direction_orders_and_the_row_limit(self):
        mixed = [
            row("a", "Dana Lee", "Dana Lee: the budget"),
            row("b", "Sam Park", "Sam Park: the form", direction="owed_to_jim"),
            row("c", "Jim", "book the venue"),
            row("d", None, "a loose promise"),
            row("e", "Robin Hale", "unclear thing", direction="ambiguous"),
            row("f", "Pat Sample", "the notes to Pat Sample", due="2027-01-04T18:00:00Z"),
        ]

        def shown(question, rows=mixed):
            out = self.ask(question, rows=rows)
            return out, [f["link"][-1] for f in out["facts"] if f["source"] == "followup" and "link" in f]

        out, links = shown("What do I owe people?")  # only what Jim owes; the unclear row stays, marked
        self.assertEqual(
            links, ["f", "a", "e", "c", "d"]
        )  # due first, then another person, then Jim's own, then the rest
        self.assertNotIn("b", links)
        self.assertEqual(out["commitments"], {"matched": 5, "shown": 5, "other_way": 1})
        self.assertIn("1 owed the other way are not shown", out["facts"][len(links)]["value"])
        self.assertIn("unclear who owes, Robin Hale", [f["subject"] for f in out["facts"]])
        self.assertEqual(shown("What am I waiting on?")[1], ["b", "e"])  # only what others owe him
        self.assertEqual(shown("Who is waiting on me?")[1], ["f", "a", "e", "c", "d"])
        self.assertEqual(shown("What did Sam Park promise me?")[1], ["b"])
        both = "What do I owe people, and what am I waiting on from others?"
        self.assertEqual(shown(both)[1], ["f", "a", "b", "e", "c", "d"])  # both at once
        out, links = shown("What are my open commitments?")  # only says commitments
        self.assertEqual(len(links), 6)
        self.assertNotIn("commitments not shown", [f["subject"] for f in out["facts"]])

    def test_a_promise_to_a_named_person_is_shown_and_more_than_twelve_rows_say_how_many_are_left_out(self):
        rows = [row("a", "Dana Lee", "the revised budget"), row("b", "Dana Lee", "owed back", direction="owed_to_jim")]
        out = self.ask("What did I promise Dana Lee?", rows=rows)
        self.assertEqual([f["link"][-1] for f in out["facts"] if "link" in f], ["a"])
        many = [row(chr(97 + n), f"Person{n}", f"promise {n}") for n in range(15)]
        out = self.ask("What do I owe people?", rows=many)
        self.assertEqual(sum(1 for f in out["facts"] if f["source"] == "followup" and "link" in f), 12)
        self.assertEqual(out["commitments"], {"matched": 15, "shown": 12, "left_out": 3})
        note = next(f for f in out["facts"] if f["subject"] == "commitments not shown")
        self.assertEqual(note["value"], "3 more commitments are not shown (showing 12 of 15)")
        self.assertLess(len(json.dumps(out)), 40000)  # far below the response limit

    def test_a_question_naming_another_person_and_asking_what_jim_owes_goes_both_ways(self):
        rows = [
            row("a", "Sam Park", "the form from Sam Park", direction="owed_to_jim"),
            row("b", "Sam Park", "the deck for Sam Park"),
            row("c", "Pat Sample", "plan from Pat Sample", direction="owed_to_jim"),
            row("d", "Pat Sample", "notes for Pat Sample"),
        ]
        for question, wanted in (
            ("What did Sam Park promise, and what did I promise?", ["a", "b", "d"]),  # all Jim promised, plus Sam
            ("What did I promise, and what did Sam Park promise?", ["a", "b", "d"]),
            ("What did Pat promise, and what did I promise?", ["b", "c", "d"]),
            ("What do I owe, and what does Pat owe?", ["b", "c", "d"]),
            ("What does Pat owe, and what do I owe?", ["b", "c", "d"]),
        ):
            out = self.ask(question, rows=rows)
            self.assertEqual(sorted(f["link"][-1] for f in out["facts"] if "link" in f), wanted, question)
            self.assertNotIn("other_way", out["commitments"], question)
            self.assertEqual(out["commitments"]["other_people"], 1, question)  # the other person's owed-to-Jim row
            note = next(f for f in out["facts"] if f["subject"] == "commitments not shown")
            self.assertEqual(note["value"], "1 row for another person is not shown", question)
        self.assertEqual(gt._owed_direction("What does Pat owe?"), "owed_to_jim")
        self.assertEqual(gt._owed_direction("What do we still owe Pat?"), "owed_by_jim")

    def test_when_nothing_goes_the_way_asked_it_says_so_and_shows_the_rows_that_go_the_other_way(self):
        rows = [row("a", "Matt Reed", "the signed form", direction="owed_to_jim")]
        out = self.ask("What do I owe Matt?", rows=rows)
        self.assertEqual(out["facts"][0]["subject"], "commitments")
        self.assertEqual(
            out["facts"][0]["value"],
            "Jim owes Matt nothing on the list for this question; these rows are what Matt owes him",
        )
        shown = [f for f in out["facts"] if "link" in f]
        self.assertEqual([f["subject"] for f in shown], ["owed to Jim by Matt Reed"])
        self.assertNotIn(gt.OWED_NONE, json.dumps(out["facts"][:2]))
        out = self.ask("What do I owe?", rows=[*rows, row("b", "Dana Lee", "the budget", direction="owed_to_jim")])
        self.assertEqual(
            out["facts"][0]["value"],
            "Jim owes nothing on the list for this question; these rows are what is owed to him",
        )
        self.assertEqual(out["commitments"]["shown"], 2)
        out = self.ask("What am I waiting on?", rows=[row("c", "Sam Park", "the deck")])  # the other way round
        self.assertIn("what Jim owes", out["facts"][0]["value"])
        self.assertEqual([f["subject"] for f in out["facts"] if "link" in f], ["Jim owes Sam Park"])

    def test_every_name_the_question_holds_is_answered_each_row_once_and_a_name_with_no_row_is_said(self):
        rows = [
            row("a", "Matt Reed", "the form for Matt Reed"),
            row("b", "Dana Lee", "the budget for Dana Lee", due="2027-01-04T18:00:00Z"),
            row("c", "Dana Lee", "notes back from Dana Lee", direction="owed_to_jim"),
            row("d", "Sam Park", "the deck for Sam Park"),
        ]

        def links(out):
            return [f["link"][-1] for f in out["facts"] if "link" in f]

        out = self.ask("What do I owe Matt and Dana?", rows=rows)
        self.assertEqual(links(out), ["b", "a"])  # due first, then the other; Dana's owed-to-Jim row is not asked for
        self.assertEqual(out["commitments"]["matched"], 2)
        out = self.ask("What did Matt and Dana promise me, and what do I owe Dana?", rows=rows)
        self.assertEqual(sorted(links(out)), ["a", "b", "c"])  # both ways, each row once
        out = self.ask("What do I owe Matt and Zed?", rows=rows)
        self.assertEqual(links(out), ["a"])
        self.assertIn("No commitment on the list matches Zed", out["facts"][0]["value"])
        out = self.ask("What do I owe Matt and Sam?", rows=[*rows, row("e", "Sam Fox", "the notes to Sam Fox")])
        self.assertEqual(
            out["commitments"]["candidates"], [{"person": "Sam Fox"}, {"person": "Sam Park"}]
        )  # still asks which
        out = self.ask("What do I owe Zed?", rows=rows)
        self.assertEqual(out["facts"][0]["value"], gt.OWED_NONE)

    def test_a_first_half_about_everyone_shows_all_jim_owes_plus_what_the_named_person_owes_him(self):
        rows = [
            row("a", "Dana Lee", "the budget for Dana Lee"),
            row("b", "Ted Ross", "the report from Ted Ross", direction="owed_to_jim"),
            row("c", "Sam Park", "the form from Sam Park", direction="owed_to_jim"),
            row("d", "Ted Ross", "the slides for Ted Ross"),
            row("e", "Jim", "book the venue"),
        ]
        for question in ("What do I owe, and what does Ted owe?", "What does Ted owe, and what do I owe?"):
            out = self.ask(question, rows=rows)
            self.assertEqual(sorted(f["link"][-1] for f in out["facts"] if "link" in f), ["a", "b", "d", "e"], question)
            self.assertNotIn("other_way", out["commitments"])
            self.assertIn("1 row for another person is not shown", json.dumps(out["facts"]))  # Sam's, said in words
        out = self.ask("What do I owe Dana, and what does Ted owe?", rows=rows)  # a name is attached: Dana only
        self.assertEqual(sorted(f["link"][-1] for f in out["facts"] if "link" in f), ["a", "b", "d"])
        out = self.ask("What do I owe, and what does Zed owe?", rows=rows)
        self.assertEqual(sorted(f["link"][-1] for f in out["facts"] if "link" in f), ["a", "d", "e"])
        self.assertIn("No commitment on the list matches Zed", out["facts"][0]["value"])

    def test_a_review_row_is_shown_as_not_confirmed_by_jim(self):
        out = self.ask("What are my open commitments?")
        review = next(f for f in out["facts"] if f.get("link") == "https://example.test/d")
        self.assertEqual(review["confirmed"], "not confirmed by Jim")
        self.assertIn("not confirmed by Jim", review["value"])
        self.assertEqual((review["person"], review["subject"]), ("Jim", "Jim owes himself"))
        self.assertNotIn("Jim owes Jim", json.dumps(out))

    def test_a_caller_without_the_followup_threads_grant_gets_todays_answer_and_no_rows(self):
        doc = json.loads((ROOT / "lifeos/platform/mcp_access.json").read_text())
        doc["grants"] = [
            g for g in doc["grants"] if not (g["principal"] == "mac-claude-code" and g["tool"] == "followup_threads")
        ]
        catalog = (ROOT / "lifeos/platform/capability_catalog.json").read_text()
        out = self.ask("What do I owe Dana Lee?", access=mcp_access.load(json.dumps(doc), catalog))
        self.assertNotIn("followup", out["used"])
        self.assertNotIn("followup", out["skipped"])
        self.assertNotIn("revised budget", json.dumps(out))

    def test_with_the_switch_off_the_rows_carry_no_words_and_the_answer_is_todays(self):
        off = [
            {k: v for k, v in r.items() if k not in ("person", "person_basis", "words", "seen", "due")} for r in ROWS
        ]
        out = self.ask("What do I owe Dana Lee?", rows=off)
        self.assertNotIn("followup", out["used"])
        self.assertNotIn("followup", out["skipped"])


if __name__ == "__main__":
    unittest.main()
