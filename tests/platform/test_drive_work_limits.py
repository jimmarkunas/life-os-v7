"""What Drive's work on one question may take: one file at a time, about a second for each, nothing after the answer. Every
file here is made up."""

import threading
import time
import unittest
from unittest import mock

from lifeos.platform import drive_text, google_read
from lifeos.platform.graph import graph_tools as gt
from tests.platform import test_drive_every_question as every

Drive, FILES = every.Drive, every.FILES


class OneFileAtATime(unittest.TestCase):
    ask, shown = every.EveryQuestion.ask, every.EveryQuestion.shown
    hit, counted_google, google = (
        every.EveryQuestion.hit,
        every.EveryQuestion.counted_google,
        every.EveryQuestion.google,
    )

    def test_the_work_on_one_file_ends_at_the_questions_end_and_takes_about_a_second(self):
        now = time.monotonic()
        near, far = (
            drive_text.Limit(drive_text.QUESTION_WORK, now + 0.2),
            drive_text.Limit(drive_text.QUESTION_WORK, now + 30),
        )
        self.assertLess(near.due - now, 0.25)  # it stops where the question stops
        self.assertTrue(0.9 < far.due - now < 1.1)  # and takes about a second when there is more time
        self.assertEqual(drive_text.Limit().due - now > 2.5, True)  # the old limit is for the rest, not for a question

    def test_the_second_file_is_read_only_when_the_first_gives_no_answer(self):
        drive, reads = Drive([*FILES, ("Irrigation timer log", "The irrigation schedule timer runs at six.")]), []
        question = "What does the irrigation schedule say about the timer?"

        def read(account, file_id, find, q):
            reads.append(file_id)
            if len(reads) == 1:
                return {"name": "Irrigation schedule notes", "text": None}  # best ranked, and it holds nothing to read
            return drive.read(account, file_id, find, q)

        out = self.ask(question, drive, drive_read=read)
        self.assertEqual(len(reads), 2)  # the next only because the first gave nothing
        self.assertEqual(self.shown(out), ["Drive file Irrigation timer log"])
        drive = Drive()
        self.ask(question, drive)
        self.assertEqual(len(drive.reads), 1)  # the best one answered: no other file is downloaded

    def test_a_file_found_by_its_content_only_is_opened_last_and_only_one(self):
        files = [(f"Unrelated list {n}", "The irrigation timer runs at six.") for n in range(4)]
        drive = Drive([*files, ("Timer settings", "Nothing here.")])
        self.ask("What does the irrigation schedule say about the timer?", drive)
        names = [drive.files[int(i[1:])][0] for i in drive.reads]
        self.assertEqual(names[0], "Timer settings")  # its name has a word of the question
        self.assertLessEqual(sum(n.startswith("Unrelated") for n in names), 1)

    def test_a_workbook_over_the_size_half_a_processor_parses_is_not_downloaded_unless_its_name_answers(self):
        question = "What does the irrigation schedule say about the timer?"
        google, urls = self.counted_google(drive_text.XLSX, b"PK")
        big = google_read.QUESTION_BOOK_BYTES + 1
        mark = drive_text.READ_FOR.set(
            (
                self.hit("ID123456", name="Plan", mime_type=drive_text.XLSX, size=str(big)),
                time.monotonic() + 30,
                None,
                True,
            )
        )
        try:
            out = google.drive_read("personal", "ID123456", None, question)
        finally:
            drive_text.READ_FOR.reset(mark)
        self.assertEqual((out.get("text_note"), [u for u in urls if "alt=media" in u]), ("too_large", []))
        mark = drive_text.READ_FOR.set(
            (
                self.hit("ID123456", name="Irrigation schedule", mime_type=drive_text.XLSX, size=str(big)),
                time.monotonic() + 30,
                None,
                True,
            )
        )
        try:
            google.drive_read("personal", "ID123456", None, question)
        finally:
            drive_text.READ_FOR.reset(mark)
        self.assertTrue([u for u in urls if "alt=media" in u])  # its name answers: it is opened after all

    def test_drive_burning_the_processor_does_not_cost_the_other_sources_their_answer(self):
        started = time.monotonic()
        spun = []

        def burn(account, file_id, find, question):
            end = time.monotonic() + 3.0  # a file that keeps the processor busy for longer than Jira needs
            while time.monotonic() < min(end, drive_text.READ_FOR.get()[1]):
                sum(i * i for i in range(2000))
            spun.append(time.monotonic() - started)
            return {}

        row = {
            "key": "LOS8-1",
            "summary": "Irrigation timer",
            "status": "Done",
            "updated": "2026-12-21",
            "text": "The irrigation schedule sets the timer at six every morning.",
        }
        out = self.ask(
            "What does the irrigation schedule say about the timer?",
            Drive(),
            jira_text=lambda words, n: [row],
            jira_read=lambda key: {"status": "Done", "summary": ""},
            drive_read=lambda a, f, find, q: burn(a, f, find, q),
        )
        self.assertIn("jira", [f["source"] for f in out["facts"]])  # Jira's answer arrived
        self.assertNotIn("jira", out["skipped"])
        self.assertLess(time.monotonic() - started, 4.7)
        self.assertTrue(all(t < 4.7 for t in spun))  # the burning stopped inside the answer's time

    def test_a_question_that_names_a_file_reads_a_big_workbook_as_before(self):
        google, urls = self.counted_google(drive_text.XLSX, b"PK")
        big = google_read.QUESTION_BOOK_BYTES + 1
        hit = self.hit("ID123456", name="Plan", mime_type=drive_text.XLSX, size=str(big))
        mark = drive_text.READ_FOR.set((hit, time.monotonic() + 30, None, False))  # not an ordinary question
        try:
            google.drive_read("personal", "ID123456", "S-1", "What does the irrigation schedule say about S-1?")
        finally:
            drive_text.READ_FOR.reset(mark)
        self.assertTrue([u for u in urls if "alt=media" in u])
        self.assertEqual(drive_text.Limit().due - time.monotonic() > 2.5, True)  # and the old time for the work stays

    def test_a_question_that_is_over_parses_nothing_and_stops_work_that_began(self):
        google, _ = self.counted_google(drive_text.XLSX, b"PK")
        parsed = []
        hit = self.hit("ID123456", mime_type=drive_text.XLSX)
        mark = drive_text.READ_FOR.set((hit, time.monotonic() + 30, lambda: True, True))  # over before the parse
        try:
            with mock.patch.object(drive_text, "workbook", lambda *a, **k: parsed.append(1)):
                with self.assertRaises(google_read.GoogleError) as seen:
                    google.drive_read("personal", "ID123456", None, "What does the irrigation schedule say?")
        finally:
            drive_text.READ_FOR.reset(mark)
        self.assertEqual((parsed, seen.exception.why), ([], "out_of_time"))
        over = []
        limit = drive_text.Limit(30, None, lambda: bool(over))  # over while it works: every time of it is past at once
        self.assertGreater(limit.due - time.monotonic(), 20)
        over.append(1)
        self.assertLess(limit.due, time.monotonic())
        self.assertLess(limit.parse_by, time.monotonic())

    def test_a_file_the_question_stopped_waiting_for_is_told_to_stop_working(self):
        told, drive = threading.Event(), Drive()
        rows = [
            {"id": "f00000000", "name": FILES[0][0], "web_view_link": "https://x", "modified": "2026-12-22"},
            {"id": "f00000001", "name": FILES[0][0] + " copy", "web_view_link": "https://x", "modified": "2026-12-21"},
        ]

        def read(account, file_id, find, question):
            if file_id == "f00000000":
                over = drive_text.READ_FOR.get()[2]
                while not over():  # a read that works until it is told to stop, at most ten seconds
                    time.sleep(0.01)
                    if time.monotonic() > began + 10:
                        break
                told.set()
                return {}
            return {**drive.read(account, "f00000000", find, question), "name": rows[1]["name"]}

        began = time.monotonic()
        out = self.ask(
            "What does the irrigation schedule say about the timer?",
            drive,
            drive_search=lambda *_a: {"results": rows},
            drive_read=read,
        )
        answered = time.monotonic()
        self.assertEqual(self.shown(out), [f"Drive file {rows[1]['name']}"])
        self.assertTrue(told.wait(2))  # it was told when the question stopped waiting for it
        self.assertLess(answered - began, 4.7)

    def test_an_id_that_no_file_name_holds_keeps_the_three_tries(self):
        rows = [{"id": f"f0000000{n}", "name": f"Unrelated list {n}"} for n in range(5)]
        self.assertEqual(len(gt._by_name(rows, "What does the plan say about SAMPLE-42?")), 1)  # content only: one
        self.assertEqual(
            [r["id"] for r in gt._by_name(rows, "What does the plan say about SAMPLE-42?", "SAMPLE-42")],
            [r["id"] for r in rows[:3]],
        )
        named = [{"id": "f00000009", "name": "Notes on SAMPLE-42"}, *rows]
        self.assertEqual(
            gt._by_name(named, "What does the plan say about SAMPLE-42?", "SAMPLE-42")[0]["id"], "f00000009"
        )
        self.assertEqual(len(gt._by_name(named, "What does the plan say about SAMPLE-42?", "SAMPLE-42")), 2)


if __name__ == "__main__":
    unittest.main()
