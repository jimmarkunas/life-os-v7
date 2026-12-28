"""The question tool asks Jira by the question's words and Drive newest first; results only."""

import hashlib
import unittest
from unittest import mock

from lifeos.platform import drive_text
from lifeos.platform.gate import mcp_access
from lifeos.platform.graph import graph_tools as gt
from lifeos.platform.jira import jira_ticket
from tests.platform.test_graph_tools import loaded, state

ROWS = [
    {
        "key": "LOS8-901",
        "summary": "Pick the staging window",
        "status": "Done",
        "updated": "2026-12-20",
        "text": "[comment 2026-12-19] The staging window is Tuesday evening, agreed with the owner.",
    },
    {
        "key": "LOS8-902",
        "summary": "Staging window for TGP work",
        "status": "Done",
        "updated": "2026-12-21",
        "text": "The staging window for the client is Friday.",
    },
]


class AskJiraAndDrive(unittest.TestCase):
    def st(self, **over):
        client, store = loaded()
        base = {
            **state(client, store),
            "access": mcp_access.load(),
            "honcho": lambda _recall: {"items": []},
            "jira_read": lambda key: {"status": "Done", "summary": ""},
        }
        return {**base, **over}

    def ask(self, question, **over):
        return gt.run("ask_sources", {"question": question, "_client": "mac-claude-code"}, self.st(**over))

    def test_jira_is_asked_by_the_questions_words_and_shows_the_passage_with_key_and_day(self):
        seen = []
        out = self.ask("When is the staging window?", jira_text=lambda words, n: seen.append(words) or ROWS)
        fact = next(f for f in out["facts"] if f["source"] == "jira")
        self.assertEqual(fact["subject"], "Jira LOS8-901")
        self.assertIn("Tuesday evening", fact["value"])
        self.assertIn("2026-12-20", fact["value"])
        self.assertNotIn("LOS8-902", str(out["facts"]))  # client matter stays out
        self.assertTrue(seen and seen[0])

    def test_a_question_nothing_in_jira_answers_shows_no_jira_fact(self):
        out = self.ask("When is the staging window?", jira_text=lambda words, n: [])
        self.assertFalse([f for f in out["facts"] if f["source"] == "jira"])

    def test_jira_text_search_reads_only_the_projects_the_lookup_reads_and_never_writes(self):
        urls = []

        class Reply:
            sent = False

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read1(self, n):
                if self.sent:
                    return b""
                self.sent = True
                return b'{"issues": [{"key": "ABC-1", "fields": {"summary": "x"}}, {"key": "MEJ-1", "fields": {"summary": "x"}}, {"key": "JFM-3", "fields": {"summary": "z"}}, {"key": "LOS8-5", "fields": {"summary": "y", "description": {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "hello"}]}]}}}]}'

        def opener(request, timeout):
            urls.append((request.get_method(), request.full_url))
            return Reply()

        rows = jira_ticket.text_searcher("https://jira.example", "a@example.com", "t", opener)(["staging", "window"], 5)
        self.assertEqual(sorted(r["key"] for r in rows), ["JFM-3", "LOS8-5"])  # never another project
        self.assertIn("hello", next(r["text"] for r in rows if r["key"] == "LOS8-5"))
        self.assertEqual(urls[0][0], "GET")
        self.assertIn("project+in+%28LIFE%2C+LOS8%2C+JFM%29", urls[0][1])

    def test_a_blocked_name_is_blocked_with_an_extension_a_copy_suffix_or_words_around_it(self):
        name = "Zeta Orchard Ledger 2031"  # made up; the real name is only a hash in drive_text.BARRED
        squashed = "zetaorchardledger2031"
        with (
            mock.patch.object(drive_text, "BARRED", frozenset({hashlib.sha256(squashed[:15].encode()).hexdigest()})),
            mock.patch.object(drive_text, "BARRED_LENGTH", 15),
        ):
            for variant in (name, name + ".xlsx", name + " (1)", "Copy of " + name, name + " - backup"):
                self.assertTrue(drive_text.barred(variant), variant)
            self.assertFalse(drive_text.barred("Zeta Plan"))

    def shown(self, row):
        out = self.ask(
            "When is the staging window?", jira_text=lambda words, n: [{**ROWS[0], "summary": "Notes", **row}]
        )
        return [f for f in out["facts"] if f["source"] == "jira"]

    def test_only_what_is_shown_is_checked_for_a_client_name_and_a_title_with_one_keeps_the_ticket_out(self):
        base = ROWS[0]["text"]
        self.assertTrue(
            self.shown({"text": base + "\n" + "filler " * 2000 + "\nTGP"})
        )  # elsewhere in the ticket: shown
        self.assertFalse(self.shown({"text": "The staging window is Friday for TGP."}))  # in the passage: out
        self.assertFalse(self.shown({"summary": "Staging window for TPG", "text": base}))  # in the title: out whole
        self.assertTrue(self.shown({"text": "The staging window is Friday, set in ChatGPT1 and chat-gpt."}))

    def test_when_only_a_field_word_is_rare_a_ticket_needs_all_the_other_words(self):
        shared = [
            {
                **ROWS[0],
                "key": f"JFM-{n}",
                "summary": "Kite festival banner budget",
                "text": "The kite festival banner.",
            }
            for n in range(1, 6)
        ]
        right = {**ROWS[0], "key": "JFM-9", "summary": "Kite festival banner string: buy it", "text": "Buy it."}
        out = self.ask("When is the kite festival banner string due?", jira_text=lambda words, n: [*shared, right])
        self.assertEqual([f["subject"] for f in out["facts"] if f["source"] == "jira"], ["Jira JFM-9"])
        out = self.ask("When is the kite festival banner string due?", jira_text=lambda words, n: shared)
        self.assertEqual([f for f in out["facts"] if f["source"] == "jira"], [])

    def test_a_passage_that_may_not_be_shown_gives_way_to_the_next_best_one_once(self):
        two = "The staging window is Friday for TGP.\nThe staging window is Tuesday evening."
        got = self.shown({"text": two})
        self.assertTrue(got and "Tuesday" in got[0]["value"] and "TGP" not in got[0]["value"])

    def test_words_like_credential_secret_and_restricted_pass_but_a_secret_value_a_card_and_email_text_do_not(self):
        word = "The staging window is Tuesday; the credential list and the restricted secret rows are checked."
        self.assertTrue(self.shown({"text": word}))
        for line in (
            "The staging window password: hunter2value",
            "The staging window card 4012 8888 8888 1881 is Tuesday",
            "Re: the staging window is Tuesday",
            "From: someone@example.com the staging window is Tuesday",
        ):
            self.assertFalse(self.shown({"text": line}), line)

    def test_a_value_goes_out_with_its_label_in_a_table_column_on_the_next_line_and_in_a_code_block(self):
        answer = "The staging window is Tuesday."
        for text in (
            f"| API key | Value |\n| --- | --- |\n| sample123 | {answer} |",  # the column under the heading
            f"| Note | Password |\n| --- | --- |\n| {answer} | sample123 |\n| other | abc9 |",
            f"{answer}\n\nAPI key:\nsample123",  # the label on one line, the value on the next
            f"{answer}\n\n## Passwords\n\n- sample123",  # a heading over a list
            f"{answer}\n\nThe API key\n```\nsample123\n```",  # a label over a code block
            f"{answer}\n\n### Token\n\n    sample123",
        ):
            got = self.shown({"text": text})
            self.assertTrue(got and "Tuesday" in got[0]["value"], text)
            self.assertNotIn("sample123", got[0]["value"], text)

    def test_a_heading_table_title_or_short_line_that_holds_the_name_of_a_secret_hides_all_that_hangs_under_it(self):
        answer = "The staging window is Tuesday."
        for text in (
            f"{answer}\n\n## API key values\n- sample123\n- other456",  # a heading over a list
            f"| Note | API key value |\n| --- | --- |\n| {answer} | sample123 |",  # a table titled with the name
            f"{answer}\n\n### Tokens in rotation\n\n- sample123\n\nThe token is sample123.",
            f"{answer}\n\n## Token values\n\nThe token is sample123.\nmore sample123",  # a sentence too
            f"{answer}\n\nRecovery codes for the staging account:\nsample123\nother456",
            f"{answer}\n\n## Private key backup\n```\nsample123\n```\nmore sample123\n\n## Other",
        ):
            got = self.shown({"text": text})
            self.assertTrue(got and "Tuesday" in got[0]["value"], text)
            self.assertNotIn("sample123", got[0]["value"], text)
        plain = "The credential list and the restricted secret rows are checked.\nThe staging window is Tuesday evening"
        self.assertIn("Tuesday", self.shown({"text": plain})[0]["value"])  # the three words alone are no label

    def test_a_line_with_a_secrets_name_and_something_like_its_value_goes_out_but_plain_work_sentences_stay(self):
        answer = "The staging window is Tuesday."
        for line in ("My password was Tuesday9.", 'The API key equals "blue"', "The token is sample123."):
            got = self.shown({"text": f"{answer}\n{line}"})
            self.assertTrue(got and "Tuesday" in got[0]["value"], line)
            self.assertNotIn(line[:20], got[0]["value"], line)
        for line in (
            "The token was renewed in LOS8-30.",
            "Rotate the API key every 90 days.",
            "PR #2745 checks tokens on Dec 27, 2026.",
        ):
            self.assertEqual(drive_text.labelled(f"{answer}\n{line}"), f"{answer}\n{line}")  # nothing is left out

    def test_two_shared_words_do_not_make_an_answer_to_a_longer_question(self):
        out = self.ask(
            "Which vendor signed the staging window contract for the pilot region?", jira_text=lambda w, n: [ROWS[0]]
        )
        self.assertFalse([f for f in out["facts"] if f["source"] == "jira"])

    def test_five_tickets_with_all_the_words_show_the_best_and_a_short_question_needs_all_its_rare_words(self):
        rows = [{**ROWS[0], "key": f"LOS8-9{n}"} for n in range(5)]
        out = self.ask("When is the staging window?", jira_text=lambda w, n: rows)
        self.assertTrue([f for f in out["facts"] if f["source"] == "jira"])
        out = self.ask("When is the staging window pilot?", jira_text=lambda w, n: rows[:1])
        self.assertFalse([f for f in out["facts"] if f["source"] == "jira"])

    def test_three_jira_hits_leave_a_place_to_a_drive_answer_and_a_repeated_question_keeps_its_jira_answer(self):
        rows = [{**ROWS[0], "key": f"LOS8-9{n}"} for n in range(4)]
        file = {"id": "file123456", "name": "Notes", "modified": "2026-12-20T00:00:00Z", "web_view_link": "https://x"}
        st = self.st(
            jira_text=lambda w, n: rows,
            drive_search=lambda *a: {"results": [file]},
            drive_read=lambda *a: {**file, "text": "The staging window is Tuesday evening."},
        )
        for _ in range(2):
            out = gt.run(
                "ask_sources",
                {"question": "What does the staging window document say?", "_client": "mac-claude-code"},
                st,
            )
            sources = [f["source"] for f in out["facts"]]
            self.assertIn("drive", sources)
            self.assertTrue(sources.count("jira") >= 1, sources)

    def test_drive_keeps_its_order_and_the_older_copy_is_tried_when_the_newest_has_no_answer(self):
        rows = [
            {
                "id": "old1234567",
                "name": "Staging plan",
                "modified": "2026-01-01T00:00:00Z",
                "web_view_link": "https://old",
            },
            {"id": "other23456", "name": "Other", "modified": "2026-12-30T00:00:00Z", "web_view_link": "https://o"},
            {
                "id": "new1234567",
                "name": "Staging plan",
                "modified": "2026-12-01T00:00:00Z",
                "web_view_link": "https://new",
            },
        ]
        self.assertEqual([r["id"] for r in gt._newest_first(rows)], ["new1234567", "other23456", "old1234567"])
        texts = {"new1234567": "Nothing here.", "old1234567": "The staging window is Tuesday evening."}
        row = {r["id"]: r for r in rows}
        out = self.ask(
            "What does the staging window document say?",
            drive_search=lambda *a: {"results": rows},
            drive_read=lambda acct, ident, *a: {**row[ident], "text": texts.get(ident, "Nothing.")},
        )
        self.assertIn("Tuesday evening", next(f for f in out["facts"] if f["source"] == "drive")["value"])

    def drive_retry(self, text):
        asked = []
        file = {"id": "file123456", "name": "Notes", "modified": "2026-12-20T00:00:00Z", "web_view_link": "https://x"}
        out = self.ask(
            "When does the Zorblat feeder happen to refill?",
            drive_search=lambda account, query, n: asked.append(query) or {"results": [file] if len(asked) > 1 else []},
            drive_read=lambda *a: {**file, "text": text},
        )
        return asked, [f for f in out["facts"] if f["source"] == "drive"]

    def test_jira_and_drive_never_cost_a_memory_its_place(self):
        """Before both were asked for every question an answer held three memories; it still does, beside them."""
        said = [f"The staging window memory number {n} is kept." for n in range(3)]
        out = gt._gate(
            {
                "facts": [
                    {"subject": s, "value": v, "source": s.split()[0].casefold(), "authority": a, "cite": s}
                    for s, v, a in (
                        ("Jira LOS8-901", "Done", "canonical"),
                        ("Drive file Plan", "Tuesday", "canonical"),
                        *((f"Honcho {n}", v, "derived") for n, v in enumerate(said)),
                    )
                ]
            },
            {},
            {"question": "When is the staging window?", "_client": "x"},
            True,
        )
        self.assertEqual([f["value"] for f in out["facts"] if f["source"] == "honcho"], said)
        self.assertEqual({f["source"] for f in out["facts"]}, {"jira", "drive", "honcho"})

    def test_an_empty_drive_search_is_tried_once_with_fewer_words_and_only_a_file_holding_them_all_is_shown(self):
        asked, facts = self.drive_retry("The zorblat feeder gets a refill on Tuesday.")
        self.assertEqual(asked, ["zorblat feeder happen refill", "zorblat feeder refill"])
        self.assertIn("Tuesday", facts[0]["value"])
        asked, facts = self.drive_retry("The zorblat feeder is painted blue.")  # related, not the answer
        self.assertEqual((len(asked), facts), (2, []))

    def test_after_a_second_search_names_numbers_times_and_meaning_words_must_all_be_there(self):
        for question, text in (
            ("Does the Zorblat crate go to Lima on the next boat?", "The zorblat crate goes on the next boat to Oslo."),
            ("Is the zorblat crate with Tim on the boat?", "Priya has the zorblat crate on the boat for some time."),
            ("Is the zorblat crate due in May by boat?", "The zorblat crate may be due by boat in June."),
            ("What is the new zorblat crate price?", "The old zorblat crate price is low."),
            ("Who opens the zorblat crate at 3am in Oslo?", "Priya opens the zorblat crate."),
            ("Which zorblat crates should not get a label?", "Zorblat crates that get a label: red."),
            ("Who packed the zorblat crate of 1,200 bolts?", "Priya packed the zorblat crate of 1,300 and 200 bolts."),
            ("What is in the zorblat crate version 2.1?", "The zorblat crate version 1.2 holds bolts."),
            ("What is in zorblat crate B?", "The zorblat crate C holds bolts."),
            ("How many zorblat crates did Jim order?", "Priya made the order of four zorblat crates."),
            ("did jim happen to pay the zorblat crate deposit?", "Priya did pay the zorblat crate deposit."),
            ("Jim should get which zorblat crate paint?", "Priya should get the blue zorblat crate paint."),
            ("does the zorblat crate go to lima on the next boat?", "The zorblat crate goes on the next boat to oslo."),
            (
                "is the zorblat crate on the staging boat for Quill?",
                "The zorblat crate for Quill is on the production boat.",
            ),
            (
                "is the zorblat crate for Quill due in may by boat?",
                "The zorblat crate for Quill is due by boat in june.",
            ),
            (
                "what is the new zorblat crate price in the Quill contract?",
                "The old zorblat crate price in the Quill contract.",
            ),
        ):
            self.assertFalse(gt._drive_fits("Notes", text, question, True), question)
            row = {"key": "LOS8-901", "summary": "Notes", "status": "Done", "updated": "2026-12-20", "text": text}
            out = self.ask(question, jira_text=lambda w, n, row=row: [{**row, "retried": True}])
            self.assertFalse([f for f in out["facts"] if f["source"] == "jira"], question)
        self.assertTrue(
            gt._drive_fits("Notes", "Tim has the zorblat crate on the boat.", "Can Tim get the zorblat crate?", True)
        )

    def test_jira_second_search_asks_names_numbers_and_not_as_before_and_a_short_number_can_be_held(self):
        question = "How many seedlings after three weeks, did Pat not water them?"
        row = {"key": "LOS8-901", "summary": "Seedling tracker", "status": "Done", "updated": "2026-12-20"}
        shown = lambda text: bool(
            [
                f
                for f in self.ask(question, jira_text=lambda w, n: [{**row, "text": text, "retried": True}])["facts"]
                if f["source"] == "jira"
            ]
        )
        self.assertTrue(shown("Pat did not water the seedlings after 3 weeks."))
        for text in (
            "Pat did not water the seedlings after 4 weeks.",
            "Pat did water the seedlings after 3 weeks.",
            "Lee did not water the seedlings after 3 weeks.",
        ):
            self.assertFalse(shown(text), text)


LIMITS = {}


def _issue(key, summary, text=""):
    body = {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": text}]}]}
    return {"key": key, "fields": {"summary": summary, "description": body}}


def _search(by_field, seen, wait=0, slow=None):
    """A Jira that answers the title search, the text search and the whole-text read differently, and records what was asked."""
    import json as _json
    import time as _time
    import urllib.parse as _up

    class Reply:
        def __init__(self, body):
            self.body, self.sent = body, False

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read1(self, n):
            if self.sent:
                return b""
            self.sent = True
            return self.body

    def opener(request, timeout):
        query = _up.parse_qs(_up.urlparse(request.full_url).query)
        jql = query["jql"][0]
        field = "full" if jql.startswith("key in") else "summary" if 'summary ~ "' in jql else "text"
        seen.append((field, jql, query["fields"][0]))
        LIMITS[field] = query["maxResults"][0]
        if wait and field != "full" and slow in (None, field):
            _time.sleep(wait)
        answer = by_field[field]
        if isinstance(answer, Exception):
            raise answer
        if callable(answer):
            answer = answer(jql)
        return Reply(answer if isinstance(answer, bytes) else _json.dumps({"issues": answer}).encode())

    return jira_ticket.text_searcher("https://jira.example", "a@example.com", "t", opener)


def _full(rows):
    return lambda jql: [r for r in rows if r["key"] in jql]


class JiraAsksForTicketsThatFit(unittest.TestCase):
    WORDS = ["backup", "weekly", "folders", "left", "mac", "runs"]

    def test_it_asks_for_tickets_holding_most_words_together_and_drops_words_that_say_little(self):
        seen = []
        one = _issue("LOS8-7", "Weekly Mac backup", "a")
        _search({"summary": [one], "text": [], "full": _full([one])}, seen)(self.WORDS, 8)
        seen = [s for s in seen if s[0] != "full"]
        self.assertEqual(sorted(f for f, _, _ in seen), ["summary", "text"])
        for _, jql, _ in seen:
            self.assertNotIn(" left", jql)  # a word that says little is not asked
            clauses = [c.split("~")[1].strip().strip('"') for c in jql.split("AND (", 1)[1].rstrip(")").split(" OR ")]
            self.assertTrue(all(len(c.split()) >= 3 for c in clauses), clauses)  # never one word alone
        text = next(j for f, j, _ in seen if f == "text")
        self.assertTrue(all(len(c.split('"')[1].split()) == 4 for c in text.split(" OR ")))  # 5 words: all but one

    def test_a_field_word_is_not_asked_of_a_title_when_that_would_ask_for_more_than_an_answer_needs(self):
        one, seen = _issue("JFM-7", "Q3 2031 kite list: fill it", "a"), []
        titles = lambda jql: [] if "due" in jql else [one]  # noqa: E731  no title says "due"
        got = _search({"summary": titles, "text": [], "full": _full([one])}, seen)(["2031", "kite", "list", "due"], 8)
        self.assertEqual([r["key"] for r in got], ["JFM-7"])
        seen.clear()
        five = ["2031", "kite", "list", "tail", "due"]  # without "due" all four would be needed instead of three
        _search({"summary": [one], "text": [], "full": _full([one])}, seen)(five, 8)
        self.assertIn("due", next(jql for field, jql, _ in seen if field == "summary"))

    def test_a_search_that_finds_nothing_is_tried_once_more_with_fewer_words_and_no_time(self):
        one = _issue("LOS8-7", "Zorblat feeder", "a")
        seen = []
        texts = lambda jql: [one] if jql.count(" OR ") < 4 else []  # noqa: E731  the first search asks five groups
        words = ["zorblat", "feeder", "happens", "morning", "crate", "14:30"]
        got = _search({"summary": [], "text": texts, "full": _full([one])}, seen)(words, 8)
        self.assertEqual([(r["key"], r.get("retried")) for r in got], [("LOS8-7", True)])
        again = [jql for field, jql, _ in seen if field == "text"][-1]
        self.assertNotIn("happens", again)
        self.assertNotIn("1430", again)
        self.assertEqual(sum(f != "full" for f, _, _ in seen), 3)  # once more, not again and again
        unread = _search({"summary": [], "text": texts, "full": OSError("down")}, [])
        self.assertEqual(unread(words, 8), [])  # as empty as before the second search, not "Jira is down"

    def test_25_candidates_come_by_title_only_and_the_whole_text_is_read_for_the_best_few_in_one_request(self):
        titled = _issue("LOS8-7", "Weekly Mac backup", "the weekly Mac backup ran")
        many = [_issue(f"LOS8-{n}", "Other", "x") for n in range(100, 125)]
        seen = []
        got = _search({"summary": [titled], "text": many, "full": _full([titled, *many])}, seen)(self.WORDS, 8)
        self.assertEqual((LIMITS["summary"], LIMITS["text"]), ("8", "25"))
        first = [f for k, _, f in seen if k != "full"]
        self.assertTrue(all("description" not in f and "comment" not in f for f in first))  # no bodies in round one
        full = [(j, f) for k, j, f in seen if k == "full"]
        self.assertEqual(len(full), 1)  # one second request
        self.assertIn("description", full[0][1])
        self.assertEqual(LIMITS["full"], "5")  # the best five, not 26
        self.assertEqual(got[0]["key"], "LOS8-7")  # the title that holds the words comes first
        self.assertEqual(
            got[0]["text"].strip(), "the weekly Mac backup ran"
        )  # and only a ticket with its whole text is shown
        self.assertEqual(len(got), 5)

    def test_a_late_or_failed_first_request_never_costs_the_other_its_rows(self):
        one = _issue("LOS8-7", "Weekly Mac backup", "a")
        other = _issue("LOS8-9", "Other", "b")
        both = {"summary": OSError("down"), "text": [other], "full": _full([other])}
        self.assertEqual([r["key"] for r in _search(both, [])(self.WORDS, 8)], ["LOS8-9"])
        both = {"summary": [one], "text": OSError("down"), "full": _full([one])}
        self.assertEqual([r["key"] for r in _search(both, [])(self.WORDS, 8)], ["LOS8-7"])
        with self.assertRaises(jira_ticket.TicketError):
            _search({"summary": OSError("a"), "text": OSError("b")}, [])(self.WORDS, 8)

    def test_an_answer_over_the_read_limit_is_a_failed_read_and_never_shows_a_ticket(self):
        one = _issue("LOS8-7", "Weekly Mac backup", "a")
        huge = b'{"issues": [' + b" " * (jira_ticket.TEXT_READ + 1) + b"]}"
        with self.assertRaises(jira_ticket.TicketError):
            _search({"summary": [one], "text": [], "full": huge}, [])(self.WORDS, 8)
        self.assertLessEqual(jira_ticket.TEXT_READ, 3_000_000)

    def test_everything_Jira_does_for_a_question_ends_by_the_one_deadline(self):
        import time

        one = _issue("LOS8-7", "Weekly Mac backup", "a")
        began = time.monotonic()
        with mock.patch.object(jira_ticket, "TEXT_DEADLINE", 0.3):
            with self.assertRaises(jira_ticket.TicketError):
                _search({"summary": [one], "text": [one], "full": _full([one])}, [], wait=1.0)(self.WORDS, 8)
        self.assertLess(time.monotonic() - began, 0.8)  # not 1 s of waiting, not a second round after it

    def test_one_slow_first_request_still_gives_the_tickets_of_the_other(self):
        import time

        one = _issue("LOS8-7", "Weekly Mac backup", "a")
        other = _issue("LOS8-9", "Other", "b")
        began = time.monotonic()
        with mock.patch.object(jira_ticket, "TEXT_FIRST", 0.3):
            got = _search(
                {"summary": [one], "text": [other], "full": _full([one, other])}, [], wait=1.5, slow="summary"
            )(self.WORDS, 8)
        self.assertEqual([r["key"] for r in got], ["LOS8-9"])
        self.assertLess(time.monotonic() - began, 1.0)

    def test_a_dripping_reply_leaves_no_thread_alive_after_the_deadline_plus_a_second(self):
        import threading
        import time

        class Drip:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read1(self, n):
                time.sleep(0.1)
                return b" "  # one byte at a time, for ever

        before = threading.active_count()
        search = jira_ticket.text_searcher(
            "https://jira.example", "a@example.com", "t", lambda request, timeout: Drip()
        )
        with mock.patch.object(jira_ticket, "TEXT_DEADLINE", 0.4):
            for _ in range(3):
                with self.assertRaises(jira_ticket.TicketError):
                    search(self.WORDS, 8)
        time.sleep(1.4)
        self.assertLessEqual(threading.active_count(), before)


if __name__ == "__main__":
    unittest.main()
