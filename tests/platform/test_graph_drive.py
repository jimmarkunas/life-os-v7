"""Drive citations and refusal behavior through the shared source question path."""

import time
import unittest
from unittest import mock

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

        def drive_read(account, file_id, find, question):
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

    def test_an_answer_that_timed_out_does_not_count_as_shown(self):
        waits = [0.6, 0]

        def honcho(_recall):
            time.sleep(waits.pop(0))
            return {"items": [{"id": "m1", "text": "Made-up records are kept apart."}]}

        st = self.st(honcho=honcho)
        ask = {"question": "Are made-up records kept apart?", "_client": "mac-claude-code"}
        with mock.patch.object(gt, "READ_BUDGET", 0.3):
            gt.run("ask_sources", ask, st)
        time.sleep(0.8)  # the late work ends
        out = gt.run("ask_sources", ask, st)
        self.assertEqual([f["subject"] for f in out["facts"]], ["memory m1"])

    def test_a_file_the_reader_cannot_open_is_named_and_the_next_hit_is_read(self):
        doc = {"web_view_link": "https://drive.example/file", "modified": "2026-12-20"}
        files = {"sheet1234567": ("Made-up sheet", None), "note12345678": ("Made-up note", "SAMPLE-42 is parked.")}
        out = gt.run(
            "ask_sources",
            {"question": "What phrase is stated in SAMPLE-42?", "_client": "mac-claude-code"},
            self.st(
                drive_search=lambda a, q, n: {"results": [{"id": i} for i in files][:n]},
                drive_read=lambda a, i, find, question: {**doc, "id": i, "name": files[i][0], "text": files[i][1]},
            ),
        )
        said = [f["subject"] for f in out["facts"] if f["source"] == "drive"]
        self.assertEqual((said, out.get("unreadable_files")), (["Drive file Made-up note"], ["Made-up sheet"]))

    def test_a_read_that_raises_names_that_file_and_the_next_hit_is_read(self):
        doc = {"name": "Made-up note", "web_view_link": "https://drive.example/file", "modified": "2026-12-20"}
        hits = [{"id": "gone12345678", "name": "Made-up gone file"}, {"id": "note12345678"}]

        def drive_read(account, file_id, find, question):
            if file_id.startswith("gone"):
                raise OSError("404")
            return {**doc, "id": file_id, "text": "SAMPLE-42 is parked."}

        out = gt.run(
            "ask_sources",
            {"question": "What phrase is stated in SAMPLE-42?", "_client": "mac-claude-code"},
            self.st(drive_search=lambda a, q, n: {"results": hits[:n]}, drive_read=drive_read),
        )
        said = [f["subject"] for f in out["facts"] if f["source"] == "drive"]
        self.assertEqual((said, out.get("unreadable_files")), (["Drive file Made-up note"], ["Made-up gone file"]))

    def test_no_file_name_is_given_after_the_drive_right_ends(self):
        allowed = [True]

        def drive_read(account, file_id, find, question):
            allowed[0] = file_id.startswith("sheet")  # the right ends during the second read
            return {"name": "Made-up sheet", "text": None}

        with mock.patch.object(gt, "_drive_allowed", lambda *_a: allowed[0]):
            out = gt.run(
                "ask_sources",
                {"question": "What phrase is stated in SAMPLE-42?", "_client": "mac-claude-code"},
                self.st(
                    drive_search=lambda a, q, n: {"results": [{"id": "sheet1234567"}, {"id": "note12345678"}]},
                    drive_read=drive_read,
                ),
            )
        self.assertNotIn("unreadable_files", out)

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

    def test_a_long_row_gives_the_part_that_holds_the_asked_detail_and_a_tab_not_read_is_said(self):
        row = "SAMPLE-42 | " + "made-up filler " * 60 + "| At 3:07 PM the vendor said parked. | " + "more filler " * 60
        for text, facts, files in ((row, 1, None), ("SAMPLE-7 | elsewhere", 0, ["Made-up sheet"])):
            unread = ["Tab two"] if files else []
            doc = {"name": "Made-up sheet", "web_view_link": "https://drive.example/file", "modified": "2026-12-20"}
            out = gt.run(
                "ask_sources",
                {"question": "What did the vendor say at 3:07 PM in SAMPLE-42?", "_client": "mac-claude-code"},
                self.st(
                    drive_search=lambda *_a: {"results": [{"id": "sheet1234567"}]},
                    drive_read=lambda *_a, d=doc, t=text, u=unread: {**d, "text": t, "tabs_not_read": u},
                ),
            )
            said = [f["value"] for f in out["facts"] if f["source"] == "drive"]
            self.assertEqual((len(said), out.get("unreadable_files")), (facts, files))
            self.assertTrue(all("SAMPLE-42" in v and "3:07 PM the vendor said parked" in v for v in said))

    def test_the_matching_part_is_given_and_a_password_never_is_whatever_the_source(self):
        doc = {"name": "Kite notes", "web_view_link": "https://drive.example/file", "modified": "2026-12-20"}
        text = "Opening words.\n" * 100 + "The kites are painted blue in May.\npassword: made-up-1\n"
        out = gt.run(
            "ask_sources",
            {"question": "What does the document say about painted kites?", "_client": "mac-claude-code"},
            self.st(
                drive_search=lambda *_a: {"results": [{"id": "note12345678"}]},
                drive_read=lambda *_a: {**doc, "text": text, "private_lines_left_out": 1},
                honcho=lambda _r: {"items": [{"id": "m1", "text": "Painted kites: pw made-up-2"}]},
            ),
        )
        said = next(f["value"] for f in out["facts"] if f["source"] == "drive")
        self.assertIn("painted blue in May", said)
        self.assertIn("1 line(s) that look private were left out", said)
        self.assertNotIn("made-up-", str(out))

    def test_a_long_memory_is_filtered_before_it_is_cut(self):
        text = "Painted kites " + "x " * 285 + "aB3dE5gH7jK9mN1pQ3sT5vW7yZ9bC1dF"
        self.assertNotIn("aB3dE5g", str(gt._memory_fact({"id": "m1", "text": text}, {"question": "Painted kites?"})))

    def test_what_shares_no_meaning_with_the_question_does_not_fill_the_places(self):
        out = gt.run(
            "ask_sources",
            {"question": "Which vendor repairs the blue bicycles?", "_client": "mac-claude-code"},
            self.st(honcho=lambda _r: {"items": [{"id": "m1", "text": "Made-up kites are blue."}]}),
        )
        self.assertEqual((out["facts"], out["status"], out["left_out_as_unrelated"]), ([], "UNKNOWN", 1))

    def test_an_id_a_found_fact_holds_does_not_ask_drive(self):
        out, searched = self.ask_row(memory="SAMPLE-42 is parked.")
        self.assertEqual((searched, "drive" in out["plan"]), ([], False))

    def test_an_id_question_without_drive_grants_answers_as_if_there_were_no_drive_step(self):
        out, searched = self.ask_row(client="council-auditor", memory="SAMPLE rows are parked.")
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
