"""How the check before a release counts a right answer. Every text is made up."""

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


if __name__ == "__main__":
    unittest.main()
