"""A keyless memory status line (memory refuses ticket keys) is linked to the asked ticket by its title words and flagged
against Jira, never overriding it. Fabricated records only."""

import unittest

from lifeos.platform.graph import graph_tools as gt
from tests.platform import test_graph_tools as base


class KeylessMemoryLine(unittest.TestCase):
    setUp = base._AskSources.setUp
    st = base._AskSources.st

    def keyless(self, line):
        self.args.update(question="What is the status of LIFE-9001?", ticket="LIFE-9001")
        jira = {"status": "In Progress", "summary": "Test 1: prove shared intelligence live on clients"}
        honcho = lambda recall: {"items": [{"id": "m1", "text": line}]}  # noqa: E731
        return gt.run("ask_sources", self.args, self.st(jira_read=lambda key: jira, honcho=honcho))

    def test_a_line_sharing_the_ticket_title_words_is_flagged_against_jira(self):
        out = self.keyless("the status of the shared intelligence test work is Done")
        self.assertEqual(out["conflicts"][-1]["derived_source"], "honcho")
        self.assertEqual([f["value"] for f in out["facts"] if f["subject"] == "status LIFE-9001"], ["In Progress"])

    def test_an_unrelated_line_is_not_taken_for_the_ticket(self):
        out = self.keyless("the dentist appointment status is Done")
        self.assertNotIn("honcho", [c["derived_source"] for c in out["conflicts"]])


class AskSourcesText(unittest.TestCase):
    def test_entity_text_names_the_kind_prefix(self):
        self.assertIn("Person:", gt.OPS["ask_sources"][0])


if __name__ == "__main__":
    unittest.main()
