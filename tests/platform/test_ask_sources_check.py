"""How the check before a release counts a right answer. Every text is made up."""

import contextlib
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

from lifeos.platform import memory_honcho
from tools import ask_sources_check as check


class Score(unittest.TestCase):
    def test_an_answer_counts_where_its_passage_stands_and_a_memory_is_no_passage(self):
        fact = lambda source, value: {"source": source, "title": "Kites", "heading": "", "value": value}
        facts = [
            fact("honcho", "blue tail"),
            *(fact("notion", f"line {n}") for n in range(4)),
            fact("notion", "Blue\ntail"),
        ]
        self.assertEqual((check.place(facts, "blue.tail"), check.place(facts, "green")), (5, None))
        ticket = {"source": "jira", "subject": "Jira LIFE-9", "ref": "LIFE-9", "title": None, "heading": None}
        shown = [{**ticket, "value": "Done, last changed 2026-01-02\nthe backup ran"}]
        self.assertEqual(
            (check.place(shown, "backup"), check.place(shown, "LIFE-9|Done|2026")), (1, None)
        )  # words only
        rows = [{"set": "old", "place": p} for p in (3, 5, None)]
        self.assertEqual(check.score(rows), {"old": {"questions": 3, "at_3": 1, "at_10": 2}})

    def test_a_page_that_quotes_a_question_is_not_asked(self):
        with tempfile.TemporaryDirectory() as folder:
            path, copy = os.path.join(folder, "a.db"), os.path.join(folder, "b.db")
            with contextlib.closing(sqlite3.connect(path)) as db:
                db.executescript(
                    "CREATE TABLE passage (id INTEGER PRIMARY KEY, page TEXT); CREATE TABLE words (text TEXT);"
                )
                for n, text in enumerate(("Which tail? | blue", "Score: right", "Tails are blue."), 1):
                    db.execute("INSERT INTO passage VALUES (?, ?)", (n, "rule" if n == 3 else "test"))
                    db.execute("INSERT INTO words (rowid, text) VALUES (?, ?)", (n, text))
                db.commit()
            self.assertEqual(check.without_the_test(path, copy, ["which tail?"]), (1, 0))
            with contextlib.closing(sqlite3.connect(copy)) as db:
                self.assertEqual(db.execute("SELECT text FROM words").fetchall(), [("Tails are blue.",)])

    def test_the_tickets_are_read_into_the_index_and_one_that_quotes_a_question_is_not_asked(self):
        from functools import partial

        from tests.platform.test_graph_jira_index import TICKETS, Lister, Model

        with tempfile.TemporaryDirectory() as folder:
            path, copy = os.path.join(folder, "notion-search.db"), os.path.join(folder, "asked.db")
            made = partial(check.canon.CanonSearch, embed=Model())
            with mock.patch.object(check.canon, "CanonSearch", made):
                out = check.fill_tickets(None, path, Lister(TICKETS))
                self.assertEqual((out["tickets"], out["unmeasured"]), (4, 0))
                check.without_the_test(path, copy, ["No ticket says this?"])
                index = check.graph_jira_index.JiraIndex(made(None, copy), None)
                found = index.ask("Did we tidy the paperwork?")
                self.assertEqual(found[0]["key"], "LOS8-1")
                self.assertEqual(check.without_the_test(path, copy, [found[0]["title"]]), (0, 1))
                index = check.graph_jira_index.JiraIndex(made(None, copy), None)
                self.assertNotIn("LOS8-1", [r["key"] for r in index.ask("Did we tidy the paperwork?")])

    def test_a_ticket_found_live_that_quotes_a_question_is_not_shown(self):
        rows = [
            {"summary": "Kites", "text": "Asked: Which Tail? Blue."},
            {"summary": "Kites", "text": "Tails are blue."},
        ]
        search = check.tickets_without_the_test(lambda words, limit: rows, ["which tail?"])
        self.assertEqual(search(["tail"], 5), rows[1:])

    def test_the_service_mode_can_read_every_source_and_write_none(self):
        with tempfile.TemporaryDirectory() as folder:
            names = ("GOOGLE_READ_CLIENT_ID", "GOOGLE_READ_CLIENT_SECRET", "GOOGLE_READ_PERSONAL_DRIVE_REFRESH")
            made = dict.fromkeys((*names, "GOOGLE_RW_PERSONAL_REFRESH", "HONCHO_MEMORY_TOKEN", "NOTION_API_TOKEN"), "x")
            env, state = check.service_state({**made, "STATE_DIRECTORY": folder})
            self.assertEqual(os.listdir(folder), [])  # no index is opened, no loader starts
        self.assertIsNone(state["inbox_client"])
        self.assertFalse([k for k in env if "GOOGLE_RW_" in k])
        self.assertTrue(callable(state["drive_search"]) and callable(state["jim_context"]) and state["honcho"])
        ask = {"text": "Jim likes kites", "category": "preference", "workspace": "personal", "source": "chat"}
        with self.assertRaises((AttributeError, memory_honcho.MemoryError_)):
            memory_honcho.run("memory_store", {**ask, "_client": "mac-claude-code"}, {"client": state["honcho_client"]})
        for write in ("create", "delete", "ensure_peer", "call"):
            self.assertFalse(hasattr(state["honcho_client"], write))


if __name__ == "__main__":
    unittest.main()
