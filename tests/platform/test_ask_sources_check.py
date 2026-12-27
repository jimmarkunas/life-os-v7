"""How the check before a release counts a right answer. Every text is made up."""

import contextlib
import os
import sqlite3
import tempfile
import unittest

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
            self.assertEqual(check.without_the_test(path, copy, ["which tail?"]), 1)
            with contextlib.closing(sqlite3.connect(copy)) as db:
                self.assertEqual(db.execute("SELECT text FROM words").fetchall(), [("Tails are blue.",)])


if __name__ == "__main__":
    unittest.main()
