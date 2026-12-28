import unittest

from lifeos.platform.graph import graph_tools


def item(source, text, near=None):
    fact = {"source": source, "subject": f"{source} made-up", "value": text}
    if near is not None:
        fact["_near"] = near
    return {"subject": f"{source} made-up = {text}", "fact": fact}


class MemoryRoom(unittest.TestCase):
    question = "blue widget launch plan"

    def select(self, rows):
        return graph_tools._keep_memory(graph_tools._own_places(rows, 3, self.question), 3, self.question)

    def test_fitting_memory_keeps_a_place_with_jira_and_drive(self):
        rows = [
            item("graph", "blue widget", near=0.30),
            item("jira", "blue widget launch plan details"),
            item("jira", "blue widget launch notes"),
            item("drive", "widget launch summary"),
            item("honcho", "blue widget launch decision", near=0.72),
        ]

        kept = self.select(rows)

        self.assertEqual(len(kept), 3)
        self.assertEqual({row["fact"]["source"] for row in kept}, {"honcho", "jira", "drive"})

    def test_memory_that_does_not_fit_gets_no_place(self):
        rows = [
            item("jira", "blue widget launch plan details"),
            item("jira", "blue widget launch notes"),
            item("drive", "widget launch summary"),
            item("honcho", "blue widget launch rumor", near=0.22),
        ]

        kept = self.select(rows)

        self.assertEqual({row["fact"]["source"] for row in kept}, {"jira", "drive"})
        self.assertNotIn("honcho", {row["fact"]["source"] for row in kept})

    def test_no_memory_leaves_the_other_sources_unchanged(self):
        rows = [
            item("graph", "blue widget launch", near=0.65),
            item("jira", "blue widget launch plan details"),
            item("drive", "widget launch summary"),
        ]

        kept = self.select(rows)

        self.assertEqual(kept, rows)

    def test_memory_does_not_take_a_notion_passages_place(self):
        rows = [
            item("graph", "blue widget", near=0.30),
            item("notion", "blue widget launch history"),
            item("jira", "blue widget launch plan details"),
            item("honcho", "blue widget launch decision", near=0.72),
        ]

        kept = self.select(rows)

        self.assertIn("notion", {row["fact"]["source"] for row in kept})
        self.assertIn("honcho", {row["fact"]["source"] for row in kept})


if __name__ == "__main__":
    unittest.main()
