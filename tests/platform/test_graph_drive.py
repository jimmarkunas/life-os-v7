"""Drive citations and refusal behavior through the shared source question path."""

import threading
import unittest
from unittest import mock

from lifeos.platform.graph import graph_connected as gc, graph_tools as gt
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
        calls, started, release, finished = [], threading.Event(), threading.Event(), threading.Event()

        def honcho(_recall):
            if not calls:
                calls.append("late")
                started.set()
                release.wait()
                finished.set()
            else:
                calls.append("next")
            return {"items": [{"id": "m1", "text": "Made-up records are kept apart."}]}

        st = self.st(honcho=honcho)
        ask = {"question": "Are made-up records kept apart?", "_client": "mac-claude-code"}
        with mock.patch.object(gt, "READ_BUDGET", 0.01):
            gt.run("ask_sources", ask, st)
        self.assertTrue(started.is_set())
        release.set()
        self.assertTrue(finished.wait(1))
        out = gt.run("ask_sources", ask, st)
        self.assertEqual([f["subject"] for f in out["facts"]], ["memory m1"])
        self.assertEqual(calls, ["late", "next"])

    def test_a_file_the_reader_cannot_open_is_named_and_the_next_hit_is_read(self):
        doc = {"web_view_link": "https://drive.example/file", "modified": "2026-12-20"}
        files = {"sheet1234567": ("Made-up sheet", None), "note12345678": ("Made-up note", "SAMPLE-42 is parked.")}
        out = gt.run(
            "ask_sources",
            {"question": "What phrase is stated in SAMPLE-42?", "_client": "mac-claude-code"},
            self.st(
                drive_search=lambda a, q, n: {
                    "results": [{"id": i, "name": f"SAMPLE-42 {files[i][0]}"} for i in files][:n]
                },
                drive_read=lambda a, i, find, question: {**doc, "id": i, "name": files[i][0], "text": files[i][1]},
            ),
        )
        said = [f["subject"] for f in out["facts"] if f["source"] == "drive"]
        self.assertEqual((said, out.get("unreadable_files")), (["Drive file Made-up note"], 1))

    def test_a_read_that_raises_names_that_file_and_the_next_hit_is_read(self):
        doc = {"name": "Made-up note", "web_view_link": "https://drive.example/file", "modified": "2026-12-20"}
        hits = [{"id": "gone12345678", "name": "SAMPLE-42 gone file"}, {"id": "note12345678", "name": "SAMPLE-42 note"}]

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
        self.assertEqual((said, out.get("unreadable_files")), (["Drive file Made-up note"], 1))

    def test_no_file_name_is_given_after_the_drive_right_ends(self):
        allowed = [True]

        def drive_read(account, file_id, find, question):
            allowed[0] = False  # the right ends while the file is read and never comes back
            return {"name": "Made-up sheet", "text": None}

        with mock.patch.object(gt, "_drive_allowed", lambda *_a: allowed[0]):
            out = gt.run(
                "ask_sources",
                {"question": "What phrase is stated in SAMPLE-42?", "_client": "mac-claude-code"},
                self.st(
                    drive_search=lambda a, q, n: {
                        "results": [
                            {"id": "sheet1234567", "name": "SAMPLE-42 sheet"},
                            {"id": "note12345678", "name": "SAMPLE-42 note"},
                        ]
                    },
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
        for text, facts, files in ((row, 1, None), ("SAMPLE-7 | elsewhere", 0, 1)):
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

    def test_a_question_answered_from_drive_alone_is_answered_again(self):
        doc = {"name": "Kite notes", "web_view_link": "https://drive.example/file", "modified": "2026-12-20"}
        st = self.st(
            drive_search=lambda *_a: {"results": [{"id": "note12345678"}]},
            drive_read=lambda *_a: {**doc, "text": "The kites are painted blue in May."},
        )
        ask = {"question": "What does the document say about painted kites?", "_client": "mac-claude-code"}
        said = [[f["value"] for f in gt.run("ask_sources", ask, st)["facts"]] for _ in range(2)]
        self.assertIn("painted blue in May", str(said[0]))
        self.assertEqual(said[0], said[1])

    def test_a_long_memory_is_filtered_before_it_is_cut(self):
        text = "Painted kites " + "x " * 285 + "aB3dE5gH7jK9mN1pQ3sT5vW7yZ9bC1dF"
        self.assertNotIn("aB3dE5g", str(gt._memory_fact({"id": "m1", "text": text}, {"question": "Painted kites?"})))

    def test_a_memory_is_left_out_by_its_meaning_and_never_for_its_words(self):
        def ask(near):
            texts = ("Nothing may ping after ten at night.", "Made-up kites are blue.")
            return gt.run(
                "ask_sources",
                {"question": "What is my rule about evening notifications?", "_client": "mac-claude-code"},
                self.st(
                    honcho=lambda _r: {"items": [{"id": str(n), "text": t} for n, t in enumerate(texts)]}, near=near
                ),
            )

        by_meaning = lambda pairs, _s: [0.67 if "ping" in text else 0.3 for _, text in pairs]
        out = ask(by_meaning)
        self.assertEqual(([f["subject"] for f in out["facts"]], out["left_out_as_unrelated"]), (["memory 0"], 1))
        silent = gc.Near(mock.Mock(side_effect=gc.gi.Unserved("EMBEDDING_UNREACHABLE")))
        for near in (None, silent):  # Honcho's order, nothing left out
            out = ask(near)
            self.assertEqual([f["subject"] for f in out["facts"]], ["memory 0", "memory 1"])
            self.assertNotIn("left_out_as_unrelated", out)
        out = ask(lambda pairs, _s: [0.3 for _ in pairs])
        self.assertEqual((out["facts"], out["status"]), ([], "UNKNOWN"))

    def test_a_far_link_does_not_take_the_place_of_a_memory(self):
        def kept(numbers):
            rows = [
                ("honcho", "memory m", "Dark green."),
                ("jira", "status T-1", "Done"),
                ("graph", "AT Role:1 (Lead)", "x"),
            ]
            out = {"status": "OK", "facts": [{"source": s, "subject": n, "value": v} for s, n, v in rows]}
            near = lambda pairs, _s: [numbers[text] for _, text in pairs]
            gt._on_topic("Which paint does Kite Planner use?", out, {"entity": "Project:Kite Planner"}, near, 1)
            return [f["source"] for f in out["facts"]]

        job = "person, job, role or employer: Lead"
        self.assertEqual(kept({"Dark green.": 0.6, job: 0.3}), ["honcho", "jira"])
        # with no memory that answers, what the graph holds of the thing that was named is still the best there is
        self.assertEqual(kept({"Dark green.": 0.3, job: 0.3}), ["jira", "graph"])

    def test_nearness_is_measured_once_per_text_and_stops_in_time(self):
        calls, started, release, finished = [], threading.Event(), threading.Event(), threading.Event()

        def embed(text, query):
            calls.append(text)
            if text == "slow":
                started.set()
                release.wait()
                finished.set()
            return [1.0, 1.0] if text == "b" else [2.0, 0.0]

        near = gc.Near(embed)
        self.assertEqual([round(x, 2) for x in near([("q", "a"), ("q", "b"), ("q", "a")], 1)], [1.0, 0.71, 1.0])
        self.assertEqual(calls, ["q", "a", "b"])
        self.assertEqual(near([("q", "a"), ("q", "slow"), ("q", "b")], 0.05), [1.0, None, None])
        self.assertTrue(started.is_set())
        release.set()
        self.assertTrue(finished.wait(1))

    def test_an_id_question_makes_one_drive_search_for_the_id_whoever_else_holds_it(self):
        out, searched = self.ask_row(memory="SAMPLE-42 is parked.")
        self.assertEqual((searched, "drive" in out["plan"]), (["SAMPLE-42"], True))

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
            {"question": "What do the rollout files say?", "_client": "council-auditor"},
            self.st(drive_search=lambda *a: calls.append(a), drive_read=lambda *a: calls.append(a)),
        )
        self.assertEqual(calls, [])
        self.assertNotIn("drive", out["plan"])  # no trace of Drive, whatever the question says
        self.assertNotIn("drive", out["skipped"])
        self.assertNotIn("drive", out["used"])

    def test_a_file_name_is_cleaned_like_its_text(self):
        doc = {"web_view_link": "https://drive.example/file", "modified": "2026-12-20"}
        hits = [{"id": "note12345678", "name": "Kite notes password: made-up-9"}]

        def read(_account, file_id, *_a):
            return {**doc, "name": "Kite notes password: made-up-9", "text": "The kites are painted blue in May."}

        out = gt.run(
            "ask_sources",
            {"question": "What does the document say about painted kites?", "_client": "mac-claude-code"},
            self.st(drive_search=lambda *_a: {"results": hits}, drive_read=read),
        )
        self.assertEqual([f["subject"] for f in out["facts"] if f["source"] == "drive"], ["Drive file a file"])
        self.assertNotIn("made-up-9", str(out))

    def test_an_unopened_file_is_counted_in_unreadable_files_never_named(self):
        def read(_account, file_id, *_a):
            if file_id.startswith("gone"):
                raise OSError("gone")
            return {
                "name": "Kite notes",
                "web_view_link": "https://drive.example/file",
                "modified": "2026-12-20",
                "text": "The kites are painted blue in May.",
            }

        hits = [{"id": "gone12345678", "name": "Painted vault"}, {"id": "note12345678", "name": "Kite notes"}]
        out = gt.run(
            "ask_sources",
            {"question": "What does the document say about painted kites?", "_client": "mac-claude-code"},
            self.st(drive_search=lambda *_a: {"results": hits}, drive_read=read),
        )
        self.assertEqual(out.get("unreadable_files"), 1)
        self.assertNotIn("Painted vault", str(out))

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
