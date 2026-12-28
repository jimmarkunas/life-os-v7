"""An ordinary question asks Drive too: by its own content words, one search and at most three reads, within the time the
answer has, and a file that does not fit shows nothing. Every file here is made up."""

import re
import threading
import time
import unittest
from unittest import mock

from lifeos.platform import drive_text, google_read
from lifeos.platform.gate import mcp_access
from lifeos.platform.graph import graph_tools as gt
from tests.platform.test_graph_tools import loaded, state

FILES = [
    ("Garden irrigation schedule", "The irrigation timer runs at six every morning except Sunday."),
    ("Kite workshop plan", "Bring blue ripstop fabric and two spools of line to the kite workshop."),
    ("Pantry inventory", "Flour, three bags. Rice, five bags. Lentils, two bags."),
    ("Road trip itinerary", "Day two of the road trip ends in Duluth, after a stop at the lighthouse."),
    ("Book club list", "The March pick for the book club is The Lantern Keeper."),
    ("Bike service log", "The bike chain was replaced in October at twelve hundred miles."),
    ("Piano practice plan", "Scales for ten minutes, then the new etude, then sight reading."),
    ("Tomato seedlings notes", "Transplant the tomato seedlings after the last frost, around May tenth."),
    ("Moving checklist", "Reserve the moving truck two weeks ahead of the move."),
    ("Chili recipe", "Let the chili simmer for ninety minutes with the smoked paprika."),
    ("Camping gear list", "The stove fuel canisters for camping are in the blue bin."),
    ("Newsletter calendar", "The autumn newsletter issue goes out on October third."),
    ("Garden notes", "The garden needs more mulch before winter."),  # shares one word with the first question
]
ASKED = [  # (question, the file that answers)
    ("What does the irrigation schedule say about the timer?", "Garden irrigation schedule"),
    ("What fabric should I bring to the kite workshop?", "Kite workshop plan"),
    ("How many bags of rice are in the pantry?", "Pantry inventory"),
    ("Where does day two of the road trip end?", "Road trip itinerary"),
    ("Which book is the March pick for the book club?", "Book club list"),
    ("When was the bike chain replaced?", "Bike service log"),
    ("What comes after scales in the piano practice?", "Piano practice plan"),
    ("When should the tomato seedlings be transplanted?", "Tomato seedlings notes"),
    ("How far ahead should I reserve the moving truck?", "Moving checklist"),
    ("How long should the chili simmer?", "Chili recipe"),
    ("Where are the stove fuel canisters for camping?", "Camping gear list"),
    ("When does the autumn newsletter issue go out?", "Newsletter calendar"),
]
NOT_ANSWERED = [
    "What is the wingspan of the lighthouse drone?",
    "Which garden gnome wears the blue hat?",
    "How many bags of cement does the kite workshop need?",
    "When does the piano truck arrive in Duluth?",
]


class Drive:
    """A made-up Drive. Its search is looser than Google's: any file that holds one of the words, best match first."""

    def __init__(self, files=FILES, pause=0.0):
        self.files, self.pause = files, pause
        self.searches, self.reads = [], []

    def search(self, account, query, limit):
        self.searches.append(query)
        time.sleep(self.pause)
        words = query.casefold().split()
        found = sorted(
            ((sum(w in f"{n} {t}".casefold() for w in words), n) for n, t in self.files), key=lambda x: -x[0]
        )
        return {
            "results": [
                {
                    "id": f"f{i:08d}",
                    "name": n,
                    "mime_type": "text/plain",
                    "web_view_link": f"https://drive.example/{i}",
                    "modified": "2026-12-20",
                }
                for hits, n in found[:limit]
                if hits
                for i in [[n for n, _ in self.files].index(n)]
            ]
        }

    def read(self, account, file_id, find, question):
        self.reads.append(file_id)
        time.sleep(self.pause)
        name, text = self.files[int(file_id[1:])]
        return {
            "name": name,
            "web_view_link": f"https://drive.example/{file_id}",
            "modified": "2026-12-20",
            "text": text,
        }


class EveryQuestion(unittest.TestCase):
    def ask(self, question, drive, client="mac-claude-code", **over):
        graph, store = loaded()
        st = {
            **state(graph, store),
            "access": mcp_access.load(),
            "honcho": lambda _recall: {"items": []},
            "drive_search": drive.search,
            "drive_read": drive.read,
            **over,
        }
        return gt.run("ask_sources", {"question": question, "_client": client}, st)

    def shown(self, out):
        return [f["subject"] for f in out["facts"] if f["source"] == "drive"]

    def test_an_ordinary_question_asks_drive_and_shows_the_file_that_answers(self):
        for question, name in ASKED:
            drive = Drive()
            out = self.ask(question, drive)
            self.assertEqual(self.shown(out), [f"Drive file {name}"], question)
            self.assertIn("drive", out["used"])
            self.assertNotIn("drive", out["skipped"])

    def test_the_search_uses_the_questions_content_words_not_the_sentence(self):
        drive = Drive()
        self.ask("What does the irrigation schedule say about the timer?", drive)
        self.assertEqual(len(drive.searches), 1)
        self.assertEqual(set(drive.searches[0].split()), {"irrigation", "timer", "schedule"})

    def test_a_file_that_only_shares_a_word_shows_nothing_and_is_not_a_failure(self):
        for question in NOT_ANSWERED:
            drive = Drive()
            out = self.ask(question, drive)
            self.assertEqual(self.shown(out), [], question)
            self.assertNotIn("drive", out["skipped"], question)
            self.assertNotIn("unreadable_files", out)
            self.assertNotIn("The files that were found do not state this", str(out["facts"]))

    def test_one_search_and_at_most_three_reads_whatever_is_found(self):
        drive = Drive([(f"Made-up list {n}", "One more made-up line about the garden.") for n in range(10)])
        self.ask("What is the made-up garden line about the list?", drive)
        self.assertEqual((len(drive.searches), len(drive.reads) <= 3), (1, True))

    def test_a_question_that_names_an_id_still_makes_the_one_search_for_the_id(self):
        drive = Drive([("Made-up tracker", "Header. | SAMPLE-42 | waiting on the made-up vendor |")])
        out = self.ask("What is said of SAMPLE-42?", drive)
        self.assertEqual((drive.searches, self.shown(out)), (["SAMPLE-42"], ["Drive file Made-up tracker"]))

    def test_a_slow_drive_never_slows_the_answer_and_is_named_as_late(self):
        release, drive = threading.Event(), Drive()
        drive.search = lambda *_a: release.wait(5) or {"results": []}
        with mock.patch.object(gt, "ANSWER_SECONDS", 1.0):
            began = time.monotonic()
            out = self.ask("What does the irrigation schedule say about the timer?", drive)
            took = time.monotonic() - began
        release.set()
        self.assertLess(took, 1.5)
        self.assertEqual((out["skipped"].get("drive"), out["status"]), ("could_not_be_read", "PARTIAL"))
        self.assertEqual(self.shown(out), [])

    def test_a_file_that_is_never_opened_is_neither_searched_for_nor_read(self):
        drive = Drive()
        with mock.patch.object(drive_text, "barred", lambda name: name == "Chili recipe"):
            out = self.ask("How long should the chili simmer?", drive)
        self.assertEqual((self.shown(out), drive.reads), ([], []))

    def test_client_matter_and_secret_lines_in_a_file_never_show(self):
        files = [
            ("TGP kite notes", "The kite workshop for TGP needs blue ripstop fabric."),
            ("Kite workshop plan", "Blue ripstop fabric for the kite workshop. Please contact the TPG office."),
        ]
        out = self.ask("What fabric does the kite workshop need?", Drive(files))
        self.assertEqual(self.shown(out), [])
        self.assertNotIn("ripstop", str(out["facts"]))

    def test_a_caller_without_drive_grants_never_asks_drive(self):
        drive = Drive()
        out = self.ask("What does the irrigation schedule say about the timer?", drive, client="council-auditor")
        self.assertEqual((drive.searches, drive.reads), ([], []))
        self.assertNotIn("drive", out["plan"])
        self.assertNotIn("drive", out["skipped"])

    def test_a_jira_key_never_starts_a_drive_search(self):
        drive = Drive()
        self.ask("What is the status of LOS8-42?", drive)
        self.assertEqual(drive.searches, [])

    def test_a_slow_drive_still_answers_inside_its_time_because_the_reads_run_together(self):
        drive = Drive()
        rows = [0, 12, 1]  # the file that answers comes third, after two that do not fit

        def search(*_a):
            time.sleep(1.0)
            return {
                "results": [
                    {
                        "id": f"f{i:08d}",
                        "name": FILES[i][0],
                        "web_view_link": "https://drive.example/x",
                        "modified": "2026-12-20",
                    }
                    for i in rows
                ][::-1]
            }

        def read(account, file_id, find, question):
            time.sleep(1.5)
            return drive.read(account, file_id, find, question)

        began = time.monotonic()
        out = self.ask(
            "What does the irrigation schedule say about the timer?", drive, drive_search=search, drive_read=read
        )
        took = time.monotonic() - began
        self.assertLess(took, 3.2)
        self.assertEqual(self.shown(out), ["Drive file Garden irrigation schedule"])
        self.assertNotIn("drive", out["skipped"])

    def test_drive_past_its_own_time_is_left_out_and_named_once(self):
        release, drive = threading.Event(), Drive()

        def read(*_a):
            release.wait(6)
            return {}

        began = time.monotonic()
        out = self.ask("What does the irrigation schedule say about the timer?", drive, drive_read=read)
        took = time.monotonic() - began
        release.set()
        self.assertLess(took, 4.7)  # inside the answer's 4.8 s
        self.assertEqual(self.shown(out), [])
        self.assertEqual(out["skipped"].get("drive"), "could_not_be_read")
        self.assertEqual(len(drive.searches), 1)

    def test_client_matter_is_judged_on_the_name_and_the_passage_shown_not_the_whole_file(self):
        far = "Padding line about nothing in particular.\n" * 60
        files = [
            (
                "Kite workshop plan",
                f"Blue ripstop fabric is needed for the kite workshop.\n{far}Ask TGP about the invoice.",
            )
        ]
        out = self.ask("What fabric does the kite workshop need?", Drive(files))
        self.assertEqual(self.shown(out), ["Drive file Kite workshop plan"])
        self.assertNotIn("TGP", str(out["facts"]))

    def test_the_whole_service_reads_at_most_three_files_at_once_over_every_question(self):
        lock, live, peak = threading.Lock(), [0], [0]
        drive = Drive()
        inner = drive.read

        def read(*a):
            with lock:
                live[0] += 1
                peak[0] = max(peak[0], live[0])
            try:
                time.sleep(0.4)
                return inner(*a)
            finally:
                with lock:
                    live[0] -= 1

        outs = []
        asks = [
            threading.Thread(
                target=lambda: outs.append(
                    self.ask("What does the irrigation schedule say about the timer?", drive, drive_read=read)
                )
            )
            for _ in range(4)
        ]
        [t.start() for t in asks]
        [t.join() for t in asks]
        self.assertLessEqual(peak[0], 3)
        self.assertEqual(len(outs), 4)

    def test_a_question_that_gets_no_place_in_its_time_leaves_drive_out_and_waits_for_nothing(self):
        taken = [gt.DRIVE_PLACES.acquire() for _ in range(3)]  # every place is held by reads of other questions
        try:
            began = time.monotonic()
            out = self.ask("What does the irrigation schedule say about the timer?", Drive())
            took = time.monotonic() - began
        finally:
            for _ in taken:
                gt.DRIVE_PLACES.release()
        self.assertLess(took, 4.7)  # inside the answer's 4.8 s
        self.assertEqual((self.shown(out), out["skipped"].get("drive")), ([], "could_not_be_read"))

    def google(self, mime, body, pause=0.0, track=None):
        """A real google_read.Google over a made-up network: `body` is the file's bytes; `track` counts bytes served."""
        import io
        import json

        from lifeos.platform import google_read

        class Body(io.BytesIO):
            def read(self, n=-1):
                piece = super().read(n)
                if track is not None:
                    track[0] += len(piece)
                return piece

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

        def opener(request, timeout=None):
            if "fields=id,name" in request.full_url:
                meta = {
                    "id": "ID123456",
                    "name": "Big",
                    "mimeType": mime,
                    "webViewLink": "https://x",
                    "modifiedTime": "2026-12-20",
                }
                return Body(json.dumps(meta).encode())
            time.sleep(pause)
            return Body(body)

        google = google_read.Google(lambda *_a: None, opener)
        google.tokens[("personal", "drive")] = "t"
        return google

    def test_the_byte_limits_are_the_old_ones_and_a_fact_inside_them_is_found(self):
        from lifeos.platform import google_read

        self.assertEqual((google_read.FIND_BYTES, google_read.WORKBOOK_BYTES), (2_000_000, 8_000_000))
        served = [0]
        # the test holds its own generous limits: it is about bytes and the fact, not about the machine's speed
        patches = (
            mock.patch.object(google_read, "QUESTION_SECONDS", 120.0),
            mock.patch.object(drive_text, "SECONDS_MAX", 120.0),
        )
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        line = (b"A made-up line of text about nothing in particular " * 3)[:119] + b"\n"
        body = (
            line * 12_500 + b"The made-up irrigation timer runs at six every morning.\n" + line * 50_000
        )  # the fact: 1.5 MB in
        out = self.google("text/plain", body, track=served).drive_read(
            "personal", "ID123456", None, "When does the irrigation timer run?"
        )
        self.assertIn("six every morning", out["text"])
        self.assertLessEqual(served[0], google_read.FIND_BYTES + 400)  # 7 MB more were never fetched

    def test_only_the_lines_that_hold_an_asked_word_go_through_the_expensive_check(self):
        line = (b"A made-up line of text about nothing in particular " * 3)[:119] + b"\n"
        body = line * 12_500 + b"The made-up irrigation timer runs at six every morning.\n" + line * 12_500
        calls = [0]
        real = drive_text.private_line

        def counting(text, by=None):
            calls[0] += 1
            return real(text, by)

        with mock.patch.object(drive_text, "private_line", counting):
            out = self.google("text/plain", body).drive_read(
                "personal", "ID123456", None, "When does the irrigation timer run?"
            )
        self.assertIn("six every morning", out["text"])
        self.assertLessEqual(calls[0], 100)  # of 25,000 lines: the start of the file and the line that holds the words

    def test_a_heading_that_names_secrets_leaves_out_the_values_under_it(self):
        body = (
            b"Passwords for the sites\nbluefin2291x\nkiteflyer77\n\n"
            b"The irrigation schedule covers the garden sites at six.\n"
        )
        out = self.google("text/plain", body).drive_read(
            "personal", "ID123456", None, "Which sites does the irrigation schedule cover?"
        )
        self.assertIn("irrigation schedule covers", out["text"])
        self.assertNotIn("bluefin2291x", out["text"])
        self.assertNotIn("kiteflyer77", out["text"])

    def test_an_ordinary_question_works_on_the_best_ranked_file_alone_when_it_answers(self):
        order, lock = [], threading.Lock()
        google = self.google(drive_text.XLSX, b"PK-made-up")

        def workbook(box, limit=None, wanted=()):
            with lock:
                order.append(len(order))
            time.sleep(0.3)
            return "[Plan, row 1] The irrigation schedule sets the timer at six every morning.", 0, []

        def search(*_a):
            return {
                "results": [
                    {
                        "id": f"ID{i}aaaa",
                        "name": f"Big sheet {i}",
                        "web_view_link": "https://x",
                        "modified": f"2026-12-2{9 - i}",
                    }
                    for i in range(3)
                ]
            }

        seen = []

        def read(account, file_id, find, question):
            seen.append(file_id)
            return google.drive_read(account, file_id, find, question)

        with mock.patch.object(drive_text, "workbook", workbook):
            out = self.ask(
                "What does the irrigation schedule say about the timer?", Drive(), drive_search=search, drive_read=read
            )
        self.assertEqual(self.shown(out), ["Drive file Big"])
        self.assertEqual((seen, order), (["ID0aaaa"], [0]))  # the others were never downloaded nor parsed
        self.assertNotIn("drive", out["skipped"])

    def test_a_text_file_cut_at_the_limit_says_it_was_read_in_part(self):
        body = b"A line of made-up text.\n" * 120_000
        out = self.google("text/plain", body).drive_read("personal", "ID123456", None, "What does the big file say?")
        self.assertEqual(out["text_note"], "read_in_part")

    def test_a_file_read_in_part_is_never_called_unreadable_or_said_not_to_state_it(self):
        base = {
            "name": "Garden irrigation schedule",
            "web_view_link": "https://drive.example/1",
            "modified": "2026-12-20",
        }
        cut = {**base, "text": "The garden gets mulch before winter.", "text_note": "read_in_part"}
        drive = Drive()
        out = self.ask("What does the irrigation schedule say about the timer?", drive, drive_read=lambda *_a: cut)
        self.assertNotIn("unreadable_files", out)
        self.assertEqual(out.get("read_in_part_files"), 1)
        self.assertNotIn("drive", out["skipped"])
        self.assertNotIn("do not state this", str(out["facts"]))
        fits = {**base, "text": "The irrigation timer runs at six every morning.", "text_note": "read_in_part"}
        out = self.ask("What does the irrigation schedule say about the timer?", Drive(), drive_read=lambda *_a: fits)
        self.assertEqual(self.shown(out), ["Drive file Garden irrigation schedule"])
        self.assertIn("read in part", str(out["facts"]))
        self.assertNotIn("unreadable_files", out)

    def test_one_workbook_is_parsed_at_a_time_in_the_whole_service_but_downloads_overlap(self):
        from lifeos.platform import drive_text, google_read

        lock, live, parsing, downloading = threading.Lock(), [0], [0], [0]
        peak = {"parse": 0, "download": 0}
        google = self.google(drive_text.XLSX, b"PK-made-up", pause=0.3)
        inner = google.opener

        def counting_opener(request, timeout=None):
            if "alt=media" in request.full_url:
                with lock:
                    downloading[0] += 1
                    peak["download"] = max(peak["download"], downloading[0])
                try:
                    return inner(request, timeout=timeout)
                finally:
                    with lock:
                        downloading[0] -= 1
            return inner(request, timeout=timeout)

        google.opener = counting_opener
        held = []

        def workbook(box, limit=None, wanted=()):
            held.append(isinstance(box, list) and len(box) == 1)  # the bytes come in a box that the parse empties
            with lock:
                parsing[0] += 1
                peak["parse"] = max(peak["parse"], parsing[0])
            time.sleep(0.2)
            with lock:
                parsing[0] -= 1
            box.clear()
            return "[T, row 1] made-up", 0, []

        with mock.patch.object(drive_text, "workbook", workbook):
            ts = [
                threading.Thread(target=google.drive_read, args=("personal", "ID123456", None, "What is made-up?"))
                for _ in range(3)
            ]
            [t.start() for t in ts]
            [t.join() for t in ts]
        self.assertEqual((peak["parse"], held), (1, [True, True, True]))
        self.assertGreaterEqual(peak["download"], 2)
        self.assertTrue(google_read.PARSE.acquire(blocking=False))  # nothing is left holding the place
        google_read.PARSE.release()

    def test_drive_starts_with_the_question_beside_a_slow_target_lookup_and_is_the_one_search(self):
        drive, begun, lookup_saw = Drive(), threading.Event(), []
        search = drive.search

        def noticed(account, query, limit):
            begun.set()
            return search(account, query, limit)

        drive.search = noticed

        def slow_lookup(*_a, **_k):  # waits for Drive's search to begin; no clock decides the test
            lookup_saw.append(begun.wait(2.0))
            time.sleep(2.0)  # the lookup stays slow after that: Drive must not depend on it
            return (None, False)

        with mock.patch.object(gt, "_discover_target", slow_lookup):
            out = self.ask("What does the irrigation schedule say about the timer?", drive)
        self.assertEqual(lookup_saw, [True])  # Drive's search began while the lookup was still running
        self.assertEqual(len(drive.searches), 1)  # the early call is the provider's call: never a second search
        self.assertEqual(self.shown(out), ["Drive file Garden irrigation schedule"])
        self.assertIn("drive", out["used"])
        self.assertNotIn("drive", out["skipped"])

    def test_a_caller_without_drive_grants_starts_nothing_early_either(self):
        drive = Drive()
        with mock.patch.object(gt, "_discover_target", lambda *_a, **_k: (None, False)):
            out = self.ask("What does the irrigation schedule say about the timer?", drive, client="council-auditor")
        self.assertEqual((drive.searches, drive.reads), ([], []))
        self.assertNotIn("drive", out["skipped"])
        self.assertNotIn("drive", out["plan"])

    def test_a_right_that_ends_in_the_middle_gives_nothing(self):
        drive, revoked = Drive(), threading.Event()
        search = drive.search

        def search_then_revoke(account, query, limit):
            got = search(account, query, limit)
            revoked.set()  # the grant ends while the call is under way
            return got

        drive.search = search_then_revoke
        real = gt._drive_allowed
        with mock.patch.object(gt, "_drive_allowed", lambda *a: real(*a) and not revoked.is_set()):
            out = self.ask("What does the irrigation schedule say about the timer?", drive)
        self.assertEqual(self.shown(out), [])
        self.assertEqual(drive.reads, [])
        self.assertNotIn("drive", out["used"])

    def test_a_question_that_ended_without_the_early_call_opens_no_file_for_it(self):
        drive, stop = Drive(), threading.Event()
        search = drive.search

        def search_then_stop(account, query, limit):
            got = search(account, query, limit)
            stop.set()  # the question ended while the search was running
            return got

        args = {"question": "What does the irrigation schedule say about the timer?", "_quiet": True, "_stop": stop}
        with mock.patch.object(gt, "_drive_allowed", lambda *a: True):
            got = gt._asked("drive", args, {"drive_search": search_then_stop, "drive_read": drive.read}, None)
        self.assertIsNone(got)
        self.assertEqual((len(drive.searches), drive.reads), (1, []))

    def counted_google(self, mime="text/plain", body=b"The irrigation timer runs at six.\n"):
        """A real Google over a made-up network that records every URL it is asked for."""
        urls = []
        google = self.google(mime, body)
        inner = google.opener

        def opener(request, timeout=None):
            urls.append(request.full_url)
            return inner(request, timeout=timeout)

        google.opener = opener
        return google, urls

    def hit(self, file_id="ID123456", **over):
        return {
            "id": file_id,
            "name": "Irrigation notes",
            "mime_type": "text/plain",
            "modified": "2026-12-20",
            "web_view_link": "https://x",
            **over,
        }

    def test_a_questions_read_skips_the_metadata_call_and_an_ordinary_read_keeps_it(self):
        question = "What does the irrigation schedule say about the timer?"
        google, urls = self.counted_google()
        mark = drive_text.READ_FOR.set((self.hit(), time.monotonic() + 30))  # only the gateway's own code sets this
        try:
            out = google.drive_read("personal", "ID123456", None, question)
        finally:
            drive_text.READ_FOR.reset(mark)
        self.assertEqual(out["name"], "Irrigation notes")
        self.assertEqual([u for u in urls if "fields=id,name" in u], [])
        self.assertEqual(len(urls), 1)  # the download only
        google, urls = self.counted_google()
        google.drive_read("personal", "ID123456")  # an ordinary read
        self.assertEqual(len([u for u in urls if "fields=id,name" in u]), 1)
        google, urls = self.counted_google()
        mark = drive_text.READ_FOR.set((self.hit("ID999999"), time.monotonic() + 30))  # a hit of another file
        try:
            google.drive_read("personal", "ID123456", None, question)
        finally:
            drive_text.READ_FOR.reset(mark)
        self.assertEqual(len([u for u in urls if "fields=id,name" in u]), 1)

    def test_a_barred_name_in_the_search_hit_is_still_never_opened(self):
        google, urls = self.counted_google()
        mark = drive_text.READ_FOR.set((self.hit(), time.monotonic() + 30))
        try:
            with mock.patch.object(drive_text, "barred", lambda name: name == "Irrigation notes"):
                with self.assertRaises(google_read.GoogleError) as seen:
                    google.drive_read("personal", "ID123456", None, "What does the irrigation schedule say?")
        finally:
            drive_text.READ_FOR.reset(mark)
        self.assertEqual(seen.exception.reason, "not_found")
        self.assertEqual(urls, [])  # nothing was downloaded

    def test_the_true_reason_of_a_failed_read_is_told_apart_and_users_see_one_reason(self):
        import io
        import urllib.error

        def failing(error):
            google, _ = self.counted_google()

            def opener(request, timeout=None):
                if "fields=id,name" in request.full_url:
                    raise AssertionError("no metadata call")
                raise error

            google.opener = opener
            return google

        question = "What does the irrigation schedule say about the timer?"
        cases = {
            "google_5xx": urllib.error.HTTPError("u", 503, "x", {}, io.BytesIO(b"")),
            "google_4xx": urllib.error.HTTPError("u", 403, "x", {}, io.BytesIO(b"")),
            "network": urllib.error.URLError(OSError("down")),
            "out_of_time": TimeoutError("slow"),
        }
        for why, error in cases.items():
            drive = Drive()
            google = failing(error)
            before = gt.DRIVE_WHY[why]
            out = self.ask(
                "What does the irrigation schedule say about the timer?",
                drive,
                drive_read=lambda a, f, find, q, g=google, h=drive: g.drive_read(a, f, find, q),
            )
            self.assertEqual(out["skipped"].get("drive"), "could_not_be_read", why)
            self.assertGreaterEqual(gt.DRIVE_WHY[why], before + 1, (why, dict(gt.DRIVE_WHY)))
        self.assertTrue(all(re.fullmatch(r"[a-z_0-9]+", k) for k in gt.DRIVE_WHY))  # classes only: no name, no id
        # no place to parse in the time there is
        google, _ = self.counted_google(drive_text.XLSX, b"PK")
        mark = drive_text.READ_FOR.set((self.hit(mime_type=drive_text.XLSX), time.monotonic() + 0.3))
        google_read.PARSE.acquire()
        try:
            with self.assertRaises(google_read.GoogleError) as seen:
                google.drive_read("personal", "ID123456", None, question)
        finally:
            google_read.PARSE.release()
            drive_text.READ_FOR.reset(mark)
        self.assertEqual((seen.exception.reason, seen.exception.why), ("google_unavailable", "no_place"))

    def test_a_lower_file_that_fits_is_used_when_the_best_one_is_late_and_the_late_one_is_counted(self):
        release, drive = threading.Event(), Drive()
        rows = [
            {"id": "f00000000", "name": FILES[0][0], "web_view_link": "https://x", "modified": "2026-12-22"},
            {"id": "f00000001", "name": FILES[1][0], "web_view_link": "https://x", "modified": "2026-12-21"},
        ]
        rows[1]["name"] = FILES[0][0] + " copy"

        def read(account, file_id, find, question):
            if file_id == "f00000000":
                release.wait(10)
                return {}
            got = drive.read(account, "f00000000", find, question)
            return {**got, "name": rows[1]["name"], "web_view_link": "https://drive.example/copy"}

        before = gt.DRIVE_WHY["out_of_time"]
        try:
            out = self.ask(  # with the real limits: Drive must stop waiting before the answer stops waiting for Drive
                "What does the irrigation schedule say about the timer?",
                drive,
                drive_search=lambda *_a: {"results": rows},
                drive_read=read,
            )
        finally:
            release.set()
        self.assertEqual(self.shown(out), [f"Drive file {rows[1]['name']}"])
        self.assertNotIn("drive", out["skipped"])
        self.assertEqual(out.get("unreadable_files"), 1)  # the late one is counted, never named
        self.assertGreaterEqual(gt.DRIVE_WHY["out_of_time"], before + 1)
        self.assertNotIn("f00000000", str(out))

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
