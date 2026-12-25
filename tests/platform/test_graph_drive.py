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

    def ask_row(self, client="mac-claude-code", memory="Unrelated made-up note.", ident="SAMPLE-42"):
        searched, text = [], "Header line. " * 200 + "| SAMPLE-42 | waiting on the made-up vendor |"
        doc = {"name": "Made-up tracker", "web_view_link": "https://drive.example/file", "modified": "2026-12-20"}

        def drive_search(account, query, limit):
            searched.append(query)
            return {"results": [{"id": "file123456", **doc}]}

        out = gt.run(
            "ask_sources",
            {"question": f"What phrase is stated in {ident}?", "_client": client},
            self.st(
                drive_search=drive_search,
                drive_read=lambda *_a: {**doc, "text": text},
                honcho=lambda _recall: {"items": [{"id": "m1", "text": memory}]},
            ),
        )
        return out, searched

    def test_an_id_no_fact_holds_is_searched_in_drive_by_itself_and_its_file_comes_first(self):
        out, searched = self.ask_row()
        self.assertEqual(searched, ["SAMPLE-42"])
        self.assertEqual(
            (out["facts"][0]["source"], out["facts"][0]["subject"].split(" = ")[0]),
            ("drive", "Drive file Made-up tracker"),
        )
        self.assertIn("drive", out["plan"])
        self.assertIn("drive", out["used"])
        self.assertNotIn("drive", out["skipped"])

    def test_the_answer_keeps_the_text_around_the_id_with_the_file_link_and_last_change(self):
        said = self.ask_row()[0]["facts"][0]["value"]
        for part in ("waiting on the made-up vendor", "https://drive.example/file", "last changed 2026-12-20"):
            self.assertIn(part, said)

    def test_an_id_a_found_fact_holds_does_not_ask_drive(self):
        out, searched = self.ask_row(memory="SAMPLE-42 is parked.")
        self.assertEqual((searched, "drive" in out["plan"]), ([], False))

    def test_an_id_question_without_drive_grants_answers_as_if_there_were_no_drive_step(self):
        out, searched = self.ask_row(client="council-auditor")
        held = self.ask_row(client="council-auditor", memory="SAMPLE-42 is parked.")[0]  # no Drive step at all
        self.assertEqual(searched, [])
        for part in ("status", "plan", "used", "skipped"):
            self.assertEqual(out.get(part), held.get(part), part)

    def test_a_jira_ticket_key_never_starts_a_drive_search(self):
        for ident in ("LIFE-42", "LOS8-42", "JFM-42", "MEJ-42", "LOS-42", "BAD-42"):
            out, searched = self.ask_row(ident=ident)
            self.assertEqual((searched, "drive" in out["plan"]), ([], False), ident)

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
