"""Drive citations and refusal behavior through the shared source question path."""

import unittest

from lifeos.platform.graph import graph_tools as gt
from tests.platform.test_graph_tools import loaded, state
from lifeos.platform.gate import mcp_access


class DriveQuestions(unittest.TestCase):
    def setUp(self):
        self.client, self.store = loaded()

    def st(self, **over):
        base = {
            **state(self.client, self.store),
            "access": mcp_access.load(),
            "honcho": lambda _recall: {"items": []},
        }
        return {**base, **over}

    def test_a_document_question_cites_an_authorized_drive_file_with_its_link_and_last_change(self):
        searched, read = [], []

        def drive_search(account, query, limit):
            searched.append((account, query, limit))
            return {
                "results": [
                    {
                        "id": "file123456",
                        "name": "Rollout notes",
                        "web_view_link": "https://drive.example/file",
                        "modified": "2026-12-20T12:00:00Z",
                    }
                ]
            }

        def drive_read(account, file_id):
            read.append((account, file_id))
            return {
                "id": file_id,
                "name": "Rollout notes",
                "web_view_link": "https://drive.example/file",
                "modified": "2026-12-20T12:00:00Z",
                "text": "The rollout uses a staged release.",
            }

        out = gt.run(
            "ask_sources",
            {"question": "What does the rollout document say?", "_client": "mac-claude-code"},
            self.st(drive_search=drive_search, drive_read=drive_read),
        )

        self.assertIn("drive", out["plan"])
        self.assertEqual(searched[0][0], "personal")
        self.assertEqual(read, [("personal", "file123456")])
        fact = next(f for f in out["facts"] if f["source"] == "drive")
        self.assertEqual(fact["subject"], "Drive file Rollout notes")
        self.assertIn("https://drive.example/file", fact["value"])
        self.assertIn("2026-12-20T12:00:00Z", fact["value"])
        self.assertIn("The rollout uses a staged release.", fact["value"])
        self.assertTrue(out["untrusted_text"])

    def test_a_caller_without_drive_grants_never_searches_or_reads_drive(self):
        calls = []
        out = gt.run(
            "ask_sources",
            {"question": "What does the rollout document say?", "_client": "council-auditor"},
            self.st(drive_search=lambda *a: calls.append(a), drive_read=lambda *a: calls.append(a)),
        )
        self.assertEqual(calls, [])
        self.assertEqual(out["skipped"].get("drive"), "could_not_be_read")

    def test_a_failed_drive_read_is_reported_as_unreadable_not_as_no_file(self):
        def unavailable(*_args):
            raise OSError("source unavailable")

        out = gt.run(
            "ask_sources",
            {"question": "What does the rollout document say?", "_client": "mac-claude-code"},
            self.st(drive_search=unavailable, drive_read=unavailable),
        )

        self.assertEqual(out["facts"], [])
        self.assertEqual(out["skipped"].get("drive"), "could_not_be_read")
