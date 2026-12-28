import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from lifeos.platform.drive_text import asked_words, fit_words, holds_named
from lifeos.platform.graph import graph_tools


class DriveFit(unittest.TestCase):
    def test_second_search_drops_only_framing_and_matches_number_words(self):
        question = "Going by my garden tracker, which one is already showing three-week seedlings?"
        asked = fit_words(question, asked_words(question))

        self.assertTrue("3" in asked)
        self.assertTrue("garden" not in asked)
        self.assertTrue("tracker" not in asked)
        self.assertTrue("already" not in asked)
        self.assertTrue(holds_named("3-Week Seedling Tracker: seedlings are growing", question))

    def test_second_search_keeps_negation_names_and_current_values(self):
        question = "According to my notes, is Nova not new at 4:30, based on the old log?"
        asked = fit_words(question, asked_words(question))

        self.assertTrue({"old", "new", "nova", "4:30"} <= asked)
        self.assertTrue(holds_named("Nova is not new; the old update is current at 4:30", question))
        self.assertFalse(holds_named("Nova is new; the old update is current at 4:30", question))

    def test_second_search_rejects_wrong_number_old_copy_and_opposite_statement(self):
        question = "According to my garden tracker, is the new three-week status not ready?"

        self.assertFalse(
            graph_tools._drive_fits("4-Week Tracker", "new 4-week status is not ready", question, retried=True)
        )
        self.assertFalse(
            graph_tools._drive_fits("Old Tracker", "old 3-week status is not ready", question, retried=True)
        )
        self.assertFalse(graph_tools._drive_fits("New Tracker", "new 3-week status is ready", question, retried=True))

    def test_id_lookup_skips_same_id_without_the_asked_time_and_keeps_newest_order(self):
        question = "What is the status of Z-7 at 2:00?"
        self.assertFalse(graph_tools._drive_fits("Plan V2", "Z-7 is open at 3:00", question, ident="Z-7"))
        self.assertTrue(graph_tools._drive_fits("Plan", "Z-7 is open at 2:00", question, ident="Z-7"))

        rows = [{"name": "Plan V2", "id": "old"}, {"name": "Plan", "id": "new"}]
        self.assertTrue([row["id"] for row in graph_tools._by_name(rows, question, "Z-7")] == ["old", "new"])

    def test_second_search_runs_after_first_results_do_not_fit(self):
        searched = []

        def search(account, query, limit):
            searched.append(query)
            if len(searched) == 1:
                return {"results": [{"id": "miss", "name": "Old tracker"}]}
            return {"results": [{"id": "fit", "name": "3-Week Seedling Tracker"}]}

        def read(account, file_id, ident, question):
            text = "unrelated shelf record" if file_id == "miss" else "after three weeks, 12 seedlings"
            return {
                "name": "Old tracker" if file_id == "miss" else "3-Week Seedling Tracker",
                "text": text,
                "web_view_link": "https://example.test/file",
                "modified": "2026-12-28T00:00:00Z",
            }

        args = {
            "question": "Going by my garden tracker, how many seedlings after three weeks?",
            "_quiet": True,
            "_client": "synthetic",
        }
        state = {"drive_search": search, "drive_read": read, "access": {}}
        with patch.object(graph_tools, "_drive_allowed", return_value=True):
            answer = graph_tools._asked("drive", args, state, datetime(2026, 12, 28, tzinfo=timezone.utc))

        self.assertTrue(len(searched) == 2)
        self.assertTrue("garden" not in searched[1].casefold())
        self.assertTrue("3" in searched[1])
        self.assertTrue(answer["facts"])

    def test_what_an_attribution_names_is_never_dropped(self):
        question = "According to Pat's August 2025 report, who owns the zorblat feeder?"
        self.assertTrue(holds_named("August 2025 report: Pat owns the zorblat feeder", question))
        for text in (
            "August 2024 report: Pat owns the zorblat feeder",
            "June 2025 report: Pat owns the zorblat feeder",
            "August 2025 report: Lee owns the zorblat feeder",
        ):
            self.assertFalse(holds_named(text, question), text)
        asked = fit_words(question, asked_words(question))
        self.assertTrue({"2025", "august", "pat"} <= asked)

    def test_a_question_with_not_is_shown_only_for_a_file_that_says_not(self):
        question = "Which zorblat crates should not get a label?"
        self.assertTrue(
            graph_tools._drive_fits(
                "Crates", "Zorblat crates that should not get a label: red.", question, retried=True
            )
        )
        self.assertFalse(
            graph_tools._drive_fits("Crates", "Zorblat crates that should get a label: red.", question, retried=True)
        )

    def test_a_question_that_starts_with_a_capital_word_does_not_ask_the_file_for_it(self):
        question = "When does the Zorblat feeder happen to refill?"
        self.assertNotIn("when", fit_words(question, asked_words(question)))
        self.assertTrue(
            graph_tools._drive_fits("Notes", "The zorblat feeder gets a refill on Tuesday.", question, retried=True)
        )

    def test_the_two_searches_together_open_three_files_and_no_file_twice(self):
        searched, opened = [], []

        def search(account, query, limit):
            searched.append(query)
            names = ("a", "b") if len(searched) == 1 else ("b", "c", "d", "e")
            return {
                "results": [
                    {"id": n, "name": f"Tracker {n}", "modified": "2026-12-%02dT00:00:00Z" % (10 + ord(n) - 96)}
                    for n in names
                ]
            }

        def read(account, file_id, ident, question):
            opened.append(file_id)
            return {
                "name": f"Tracker {file_id}",
                "text": "unrelated shelf record",
                "web_view_link": "https://example.test/f",
                "modified": "2026-12-28T00:00:00Z",
            }

        args = {
            "question": "Going by my garden tracker, how many seedlings after three weeks?",
            "_quiet": True,
            "_client": "synthetic",
        }
        state = {"drive_search": search, "drive_read": read, "access": {}}
        with patch.object(graph_tools, "_drive_allowed", return_value=True):
            graph_tools._asked("drive", args, state, datetime(2026, 12, 28, tzinfo=timezone.utc))
        self.assertLessEqual(len(opened), 3)
        self.assertEqual(len(opened), len(set(opened)))
