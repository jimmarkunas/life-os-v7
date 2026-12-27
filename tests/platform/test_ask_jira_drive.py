"""The question tool asks Jira by the question's words and Drive newest first; results only."""

import hashlib
import unittest
from unittest import mock

from lifeos.platform import drive_text
from lifeos.platform.gate import mcp_access
from lifeos.platform.graph import graph_tools as gt
from lifeos.platform.jira import jira_ticket
from tests.platform.test_graph_tools import loaded, state

ROWS = [
    {
        "key": "LOS8-901",
        "summary": "Pick the staging window",
        "status": "Done",
        "updated": "2026-12-20",
        "text": "[comment 2026-12-19] The staging window is Tuesday evening, agreed with the owner.",
    },
    {
        "key": "LOS8-902",
        "summary": "Staging window for TGP work",
        "status": "Done",
        "updated": "2026-12-21",
        "text": "The staging window for the client is Friday.",
    },
]


class AskJiraAndDrive(unittest.TestCase):
    def st(self, **over):
        client, store = loaded()
        base = {
            **state(client, store),
            "access": mcp_access.load(),
            "honcho": lambda _recall: {"items": []},
            "jira_read": lambda key: {"status": "Done", "summary": ""},
        }
        return {**base, **over}

    def ask(self, question, **over):
        return gt.run("ask_sources", {"question": question, "_client": "mac-claude-code"}, self.st(**over))

    def test_jira_is_asked_by_the_questions_words_and_shows_the_passage_with_key_and_day(self):
        seen = []
        out = self.ask("When is the staging window?", jira_text=lambda words, n: seen.append(words) or ROWS)
        fact = next(f for f in out["facts"] if f["source"] == "jira")
        self.assertEqual(fact["subject"], "Jira LOS8-901")
        self.assertIn("Tuesday evening", fact["value"])
        self.assertIn("2026-12-20", fact["value"])
        self.assertNotIn("LOS8-902", str(out["facts"]))  # client matter stays out
        self.assertTrue(seen and seen[0])

    def test_a_question_nothing_in_jira_answers_shows_no_jira_fact(self):
        out = self.ask("When is the staging window?", jira_text=lambda words, n: [])
        self.assertFalse([f for f in out["facts"] if f["source"] == "jira"])

    def test_jira_text_search_reads_only_the_projects_the_lookup_reads_and_never_writes(self):
        urls = []

        class Reply:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, n):
                return b'{"issues": [{"key": "ABC-1", "fields": {"summary": "x"}}, {"key": "LOS8-5", "fields": {"summary": "y", "description": {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "hello"}]}]}}}]}'

        def opener(request, timeout):
            urls.append((request.get_method(), request.full_url))
            return Reply()

        rows = jira_ticket.text_searcher("https://jira.example", "a@example.com", "t", opener)(["staging", "window"], 5)
        self.assertEqual([r["key"] for r in rows], ["LOS8-5"])
        self.assertIn("hello", rows[0]["text"])
        self.assertEqual(urls[0][0], "GET")
        self.assertIn("project+in+%28LIFE%2C+LOS8%29", urls[0][1])

    def test_a_blocked_name_is_blocked_with_an_extension_a_copy_suffix_or_words_around_it(self):
        name = "Zeta Orchard Ledger 2031"  # made up; the real name is only a hash in drive_text.BARRED
        squashed = "zetaorchardledger2031"
        with (
            mock.patch.object(drive_text, "BARRED", frozenset({hashlib.sha256(squashed[:15].encode()).hexdigest()})),
            mock.patch.object(drive_text, "BARRED_LENGTH", 15),
        ):
            for variant in (name, name + ".xlsx", name + " (1)", "Copy of " + name, name + " - backup"):
                self.assertTrue(drive_text.barred(variant), variant)
            self.assertFalse(drive_text.barred("Zeta Plan"))

    def test_a_client_name_late_in_a_long_ticket_keeps_the_whole_ticket_out(self):
        late = {**ROWS[0], "key": "LOS8-903", "text": ROWS[0]["text"] + " filler" * 2000 + " TGP"}
        out = self.ask("When is the staging window?", jira_text=lambda words, n: [late])
        self.assertFalse([f for f in out["facts"] if f["source"] == "jira"])

    def test_two_shared_words_do_not_make_an_answer_to_a_longer_question(self):
        out = self.ask(
            "Which vendor signed the staging window contract for the pilot region?", jira_text=lambda w, n: [ROWS[0]]
        )
        self.assertFalse([f for f in out["facts"] if f["source"] == "jira"])

    def test_five_tickets_with_all_the_words_show_the_best_and_a_short_question_needs_all_its_rare_words(self):
        rows = [{**ROWS[0], "key": f"LOS8-9{n}"} for n in range(5)]
        out = self.ask("When is the staging window?", jira_text=lambda w, n: rows)
        self.assertTrue([f for f in out["facts"] if f["source"] == "jira"])
        out = self.ask("When is the staging window pilot?", jira_text=lambda w, n: rows[:1])
        self.assertFalse([f for f in out["facts"] if f["source"] == "jira"])

    def test_three_jira_hits_leave_a_place_to_a_drive_answer_and_a_repeated_question_keeps_its_jira_answer(self):
        rows = [{**ROWS[0], "key": f"LOS8-9{n}"} for n in range(4)]
        file = {"id": "file123456", "name": "Notes", "modified": "2026-12-20T00:00:00Z", "web_view_link": "https://x"}
        st = self.st(
            jira_text=lambda w, n: rows,
            drive_search=lambda *a: {"results": [file]},
            drive_read=lambda *a: {**file, "text": "The staging window is Tuesday evening."},
        )
        for _ in range(2):
            out = gt.run(
                "ask_sources",
                {"question": "What does the staging window document say?", "_client": "mac-claude-code"},
                st,
            )
            sources = [f["source"] for f in out["facts"]]
            self.assertIn("drive", sources)
            self.assertTrue(sources.count("jira") >= 1, sources)

    def test_drive_keeps_its_order_and_the_older_copy_is_tried_when_the_newest_has_no_answer(self):
        rows = [
            {"id": "old1234567", "name": "Plan", "modified": "2026-01-01T00:00:00Z", "web_view_link": "https://old"},
            {"id": "other23456", "name": "Other", "modified": "2026-12-30T00:00:00Z", "web_view_link": "https://o"},
            {"id": "new1234567", "name": "Plan", "modified": "2026-12-01T00:00:00Z", "web_view_link": "https://new"},
        ]
        self.assertEqual([r["id"] for r in gt._newest_first(rows)], ["new1234567", "other23456", "old1234567"])
        texts = {"new1234567": "Nothing here.", "old1234567": "The staging window is Tuesday evening."}
        row = {r["id"]: r for r in rows}
        out = self.ask(
            "What does the staging window document say?",
            drive_search=lambda *a: {"results": rows},
            drive_read=lambda acct, ident, *a: {**row[ident], "text": texts.get(ident, "Nothing.")},
        )
        self.assertIn("Tuesday evening", next(f for f in out["facts"] if f["source"] == "drive")["value"])


if __name__ == "__main__":
    unittest.main()
