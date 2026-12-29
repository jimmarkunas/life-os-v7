"""Synthetic people rows only: no real name, email or company."""

import json
import importlib.util
import io
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
import unittest
from datetime import date, datetime, timezone
from unittest.mock import mock_open, patch

from lifeos.platform.graph import graph_index as gi, graph_people_sources as P
from lifeos.platform.graph.graph_life_key import id_key, key
from lifeos.platform.graph.graph_sources import SourceError
from tests.platform.test_people_mail import MemoryCache

DAY = "2026-12-12"
ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("graph_index_sync", ROOT / "tools" / "graph_index_sync.py")
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)


class DayAfterImport(datetime):
    """A clock fixed near the fixture dates, so freshness does not drift with the real date."""

    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 14, 12, tzinfo=tz or timezone.utc)


def row(s, name, company="", email="", day=DAY, mid="", mtitle="", **more):
    return {"s": s, "name": name, "company": company, "email": email, "day": day, "mid": mid, "mtitle": mtitle, **more}


def mail(local, host):
    return f"{local}@{host}.example.com"  # built, so no address is written out in the file


def fact(name, kind, company, src, day="2026-11-01", **more):
    return {
        "s": "fact",
        "name": name,
        "kind": kind,
        "company": company,
        "src": src,
        "day": day,
        "rel": "worked together",
        **more,
    }


class People(unittest.TestCase):
    def test_a_person_with_no_company_takes_the_one_company_of_their_mail_domain_as_a_guess(self):
        rows = [
            row("contacts", "Made-Up Alpha", "Made-up Firm", mail("alpha", "firm")),
            row("calendar", "Made-Up Beta", "", mail("beta", "firm"), mid="m1", mtitle="Made-up call"),
            row("calendar", "Made-Up Gamma", "", mail("gamma", "solo"), mid="m1", mtitle="Made-up call"),
            row("contacts", "Made-Up Delta", "Other Firm", mail("delta", "shared")),
            row("contacts", "Made-Up Echo", "Third Firm", mail("echo", "shared")),
            row("calendar", "Made-Up Foxtrot", "", mail("foxtrot", "shared"), mid="m1", mtitle="Made-up call"),
        ]
        nodes, edges, _, excluded, _, _ = self.build(rows)
        who = {n["name"]: f"Person:{n['person']}" for n in nodes if n["kind"] == "Person"}
        works = {(e["src"], e["dst"]): e for e in edges if e["type"] == "WORKS_AT"}
        firm = f"Company:{P.key('co', 'Made-up Firm')}"
        beta = works[(who["Made-Up Beta"], firm)]
        self.assertEqual(beta["basis"], "inferred")  # a guess from a mail domain, never confirmed
        self.assertEqual(works[(who["Made-Up Alpha"], firm)]["basis"], "confirmed")
        self.assertEqual(
            {s for s, _ in works},
            {who["Made-Up Alpha"], who["Made-Up Beta"], who["Made-Up Delta"], who["Made-Up Echo"]},
        )
        self.assertEqual(
            excluded["people_company_from_domain"], 1
        )  # a domain no firm holds and a domain of two firms name none

    def setUp(self):
        MemoryCache.reset()
        self.addCleanup(MemoryCache.reset)
        patcher = patch.object(P.people_mail, "Cache", MemoryCache)
        patcher.start()
        self.addCleanup(patcher.stop)

    def build(self, rows):
        excluded, proposals, info = {}, [], {}
        nodes, edges, people = P.people_records(rows, DAY, excluded, proposals, info)
        gi.validate_all(nodes, edges)  # the graph's own rules accept every record
        return nodes, edges, people, excluded, proposals, info

    def test_live_gmail_reader_uses_only_sender_and_recipient_values_and_reports_counts(self):
        calls = []

        def read(operation, arguments):
            calls.append((operation, arguments))
            return {
                "ok": True,
                "data": {
                    "results": [
                        {
                            "id": "msg111111",
                            "internal_date": "1796083200000",
                            "from": "Alex Example <alex@example.com>",
                            "to": "Sam Sample <sam@example.com>, Pat Person <pat@example.com>",
                        }
                    ],
                    "truncated": False,
                },
            }

        excluded = {}
        rows = P._gmail_people(read, "2026-06-13", excluded)
        self.assertEqual([row["name"] for row in rows], ["Alex Example", "Sam Sample", "Pat Person"])
        self.assertEqual([row["s"] for row in rows], ["gmail"] * 3)
        self.assertEqual(calls, [("gmail_headers", {"account": "personal", "after": "2026-06-13", "limit": 25})])
        self.assertEqual((excluded["people_gmail_messages"], excluded["people_gmail_rows"]), (1, 3))

    def test_live_gmail_reader_pages_through_all_twelve_months(self):
        calls = []

        def read(operation, arguments):
            calls.append((operation, arguments.copy()))
            page = len(calls)
            return {
                "ok": True,
                "data": {
                    "results": [
                        {
                            "id": f"msg{page:06d}",
                            "internal_date": "1796083200000",
                            "from": f"Alex Example <alex{page}@example.com>",
                            "to": "",
                        }
                    ],
                    "next_page_token": "page2" if page == 1 else None,
                    "truncated": page == 1,
                },
            }

        excluded = {}
        rows = P._gmail_people(read, "2025-12-15", excluded)
        self.assertEqual(len(rows), 2)
        self.assertEqual([c[1].get("page_token") for c in calls], [None, "page2"])
        self.assertEqual(calls[0][1]["after"], "2025-12-15")
        self.assertEqual(excluded["people_gmail_messages"], 2)

    def test_calendar_reader_pages_twelve_months_of_attendees(self):
        calls = []

        def read(operation, arguments):
            calls.append((operation, arguments.copy()))
            if arguments.get("page_token"):
                return {
                    "ok": True,
                    "data": {
                        "results": [
                            {
                                "id": "ev000002",
                                "summary": "Review",
                                "start": "2026-12-01T09:00:00-06:00",
                                "attendees": [{"name": "Sam Sample", "email": "sam@example.com"}],
                            }
                        ],
                        "has_more": False,
                        "next_page_token": None,
                    },
                }
            return {
                "ok": True,
                "data": {
                    "results": [
                        {
                            "id": "ev000001",
                            "summary": "Planning",
                            "start": "2026-11-30T09:00:00-06:00",
                            "attendees": [{"name": "Alex Example", "email": "alex@example.com"}],
                        }
                    ],
                    "has_more": True,
                    "next_page_token": "event-page-2",
                },
            }

        excluded = {}
        rows = P._calendar_people(read, datetime(2026, 12, 1, 12, tzinfo=timezone.utc), excluded)
        self.assertEqual({r["name"] for r in rows}, {"Alex Example", "Sam Sample"})
        self.assertEqual({r["s"] for r in rows}, {"calendar"})
        self.assertEqual(calls[0][1]["time_min"][:10], "2025-12-01")
        self.assertIsNone(calls[0][1].get("page_token"))
        self.assertEqual(calls[1][1]["page_token"], "event-page-2")
        self.assertGreater(len({c[1]["time_min"] for c in calls}), 1)

    def test_granola_reader_pages_thirty_days_of_meeting_attendees(self):
        calls = []

        def read(operation, arguments):
            calls.append((operation, arguments.copy()))
            meeting = {
                "id": f"meet{len(calls):06d}",
                "start": f"{arguments['from_date']}T10:00:00-06:00",
                "title": "Sync",
                "attendees": ["Alex Example <alex@example.com>"],
            }
            return {"ok": True, "data": {"meetings": [meeting], "next_offset": None}}

        excluded = {}
        rows = P._granola_people(read, "2026-12-01", excluded)
        self.assertEqual(len(rows), 30)
        self.assertEqual({r["name"] for r in rows}, {"Alex Example"})
        self.assertEqual((calls[0][1]["from_date"], calls[-1][1]["to_date"]), ("2026-11-02", "2026-12-01"))
        self.assertEqual(excluded["people_granola_meetings"], 30)

    def test_one_transient_gmail_or_calendar_fault_is_retried_and_a_lasting_one_still_fails_the_source(self):
        good = {"ok": True, "data": {"results": [], "truncated": False, "has_more": False}}
        bad_reply = {"ok": False, "error": "google_unavailable"}

        def flaky(operation, fails, raises):
            left = [fails]

            def read(op, arguments):
                if op == operation and left[0] > 0:
                    left[0] -= 1
                    if raises:
                        raise SourceError("google_unavailable")
                    return bad_reply
                return good

            return read

        for name, operation in (("gmail", "gmail_headers"), ("calendar", "calendar_events")):
            for raises in (True, False):
                for fails, unavailable in ((1, 0), (9, 1)):
                    excluded = {}
                    MemoryCache.reset()  # each case starts with an empty Gmail cache
                    read = flaky(operation, fails, raises)
                    with patch.object(P, "RETRY_WAITS", (0, 0)):
                        if name == "gmail":
                            P._gmail_people(read, "2026-06-13", excluded)
                        else:
                            P._calendar_people(read, None, excluded)
                    self.assertEqual(excluded.get("people_" + name + "_unavailable", 0), unavailable)

    def test_the_nine_hostinger_settings_are_read_by_name_and_a_missing_one_is_simply_absent(self):
        self.assertEqual(len(P.HOSTINGER_NAMES), 9)
        self.assertTrue(all(v == "lifeos/github-actions/" + k for k, v in P.HOSTINGER_NAMES.items()))
        listed = [{"key": v, "value": "x"} for k, v in P.HOSTINGER_NAMES.items() if k != "LIFEOS_ACQ_SSH_JUMP_KEY"]
        done = type("Done", (), {"returncode": 0, "stdout": json.dumps(listed)})()
        with (
            patch.object(sync.subprocess, "run", return_value=done),
            patch("builtins.open", mock_open(read_data="BWS_ACCESS_TOKEN=t\n")),
        ):
            got = sync.load_secrets({}, optional=P.HOSTINGER_NAMES)
        self.assertEqual(len(got), 8)
        self.assertNotIn("LIFEOS_ACQ_SSH_JUMP_KEY", got)

    def test_every_unavailable_source_names_a_fixed_reason_and_the_gateway_error_code(self):
        bad = {"ok": False, "error": "google_unavailable"}
        excluded = {}
        with patch.object(P, "RETRY_WAITS", ()):
            P._gmail_people(lambda op, a: bad, "2026-06-13", excluded)
        self.assertEqual(
            (excluded["people_gmail_reason"], excluded["people_gmail_error"]), ("bad_reply", "google_unavailable")
        )
        excluded = {}
        with patch.object(P, "GMAIL_SECONDS", -1):
            P._gmail_people(lambda op, a: self.fail("no call after the time cap"), "2026-06-13", excluded)
        self.assertEqual(excluded["people_gmail_reason"], "time_cap")
        excluded = {}
        wrong_day = {"ok": True, "data": {"meetings": [{"id": "m1", "attendees": [], "start": "2000-01-01"}]}}
        P._granola_people(lambda op, a: wrong_day, DAY, excluded)
        self.assertEqual(excluded["people_granola_reason"], "bad_attendees_or_day")
        excluded = {}
        P._memory_people(None, DAY, excluded)
        self.assertEqual(excluded["people_memory_reason"], "no_key")

    def test_live_memory_reader_keeps_only_explicit_structured_employment_rows(self):
        calls = []

        def read(operation, arguments):
            calls.append((operation, arguments))
            return {
                "ok": True,
                "items": [
                    {
                        "id": "mem111111",
                        "text": "Alex Example works at Acme Inc",
                        "stored_at_ct": "2026-11-01T09:00:00-06:00",
                    },
                    {
                        "id": "mem222222",
                        "text": "The quarterly planning reminder",
                        "stored_at_ct": "2026-11-01T09:00:00-06:00",
                    },
                ],
            }

        excluded = {}
        rows = P._memory_people(read, DAY, excluded)
        self.assertEqual([(r["s"], r.get("kind")) for r in rows], [("memory", None), ("fact", "works_at")])
        self.assertEqual(rows[1]["stated"], "1")
        self.assertEqual(calls[0][0], "memory_recall")
        self.assertEqual(calls[0][1]["workspace"], "Personal")
        self.assertEqual(calls[0][1]["top_k"], 3)
        self.assertEqual((excluded["people_memory_items"], excluded["people_memory_rows"]), (2, 2))

    def test_memory_reader_reads_jims_quoted_co_founder_decision_and_never_as_a_former_employee(self):
        text = (
            '[decision] chat (CHAT-XX), Dec 12 2026, Jim: "Alex Example is my business partner/co-founder at Acme, '
            "and I've worked for him on several previous projects\"; the two records are the same person."
        )
        items = [
            {"id": "m1", "text": text, "stored_at_ct": "2026-12-12T16:38:04-06:00"},
            {"id": "m2", "text": 'Alex Example is my co-founder at Acme', "stored_at_ct": "2026-12-12T16:38:04-06:00"},
        ]
        rows = P._memory_people(lambda operation, arguments: {"ok": True, "items": items}, DAY, {})
        self.assertEqual(
            [(r["s"], r["name"], r["company"], r.get("kind"), r.get("stated")) for r in rows],
            [
                ("memory", "Alex Example", "Acme", None, None),
                ("fact", "Alex Example", "Acme", "co_founder_of", "1"),
            ],
        )  # an unquoted line is not Jim's own words and adds nothing
        self.assertEqual({r["day"] for r in rows}, {"2026-12-12"})
        nodes, edges, _ = P.people_records(
            [*rows, {"s": "contacts", "name": "Alex Example", "day": DAY}], DAY, {}, [], {}
        )
        self.assertEqual(
            [e["type"] for e in edges if e["type"] in ("CO_FOUNDER_OF", "WORKED_FOR")],
            ["CO_FOUNDER_OF"],
        )
        person = next(n for n in nodes if n.get("rel"))
        self.assertEqual((person["rel"], person["relc"]), ("business partner/co-founder at Acme", "high"))

    def test_memory_reader_accepts_the_flat_reply_the_first_class_tool_really_returns(self):
        import json
        from lifeos.platform import memory_tools

        envelope = {
            "ok": True,
            "data": {
                "items": [
                    {
                        "id": "mem111111",
                        "text": "Alex Example works at Acme Inc",
                        "stored_at_ct": "2026-11-01T09:00:00-06:00",
                    }
                ],
                "count": 1,
                "excluded": {},
                "label": "memory",
            },
        }
        reply = memory_tools.unwrap(
            {"result": {"content": [{"type": "text", "text": json.dumps(envelope)}]}}, {"_memory_tool": "memory_recall"}
        )
        flat = json.loads(reply["result"]["content"][0]["text"])
        self.assertNotIn("data", flat)
        excluded = {}
        rows = P._memory_people(lambda operation, arguments: flat, DAY, excluded)
        self.assertNotEqual(excluded.get("people_memory_reason"), "source_error")
        self.assertEqual((excluded["people_memory_items"], excluded["people_memory_rows"]), (1, 2))
        self.assertEqual([(r["s"], r.get("kind")) for r in rows], [("memory", None), ("fact", "works_at")])

    def test_live_people_records_combines_sources_and_gracefully_counts_unavailable_grants(self):
        def read(operation, arguments):
            return None

        excluded = {}
        nodes, edges = P.live_people_records(read, DAY, excluded)
        self.assertEqual((nodes, edges), ([], []))
        self.assertEqual((excluded["people_gmail_unavailable"], excluded["people_memory_unavailable"]), (1, 1))

    @patch.object(P, "datetime", DayAfterImport)
    def test_linkedin_reads_the_existing_network_store_and_marks_freshness_in_ct(self):
        class Connection:
            rows = []

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def cursor(self):
                return self

            def execute(self, _query):
                return None

            def fetchall(self):
                return self.rows

        Connection.rows = [
            (
                "a" * 64,
                "Alex Example",
                None,
                "2026-12-13",
                "Acme",
                "Engineer",
                "2026-12-13",
                "CURRENT",
                datetime(2026, 12, 13, 18),
                date(2026, 12, 9),
                0,
            )
        ]
        excluded = {}
        with patch("lifeos.platform.db.connect", return_value=Connection()):
            rows = P._linkedin_people(DAY, excluded)
        self.assertEqual(
            [(r["s"], r["name"], r["company"], r["source_key"]) for r in rows],
            [("linkedin", "Alex Example", "Acme", "a" * 64)],
        )
        self.assertEqual(excluded["people_linkedin_status"], "LinkedIn last updated Dec 9 2026")
        self.assertNotIn("people_linkedin_degraded", excluded)

        Connection.rows = [
            (
                "b" * 64,
                "Alex Example",
                None,
                "2026-12-01",
                "Acme",
                "Engineer",
                "2026-12-01",
                "CURRENT",
                datetime(2026, 12, 1, 18),
                date(2026, 9, 5),
                0,
            )
        ]
        with patch("lifeos.platform.db.connect", return_value=Connection()):
            rows = P._linkedin_people(DAY, excluded := {})
        self.assertEqual(
            [(r["name"], r["company"]) for r in rows], [("Alex Example", "Acme")]
        )  # an old import still loads
        self.assertEqual((excluded["people_linkedin_partial"], excluded["people_linkedin_reason"]), (1, "stale"))
        self.assertNotIn("people_linkedin_unavailable", excluded)
        self.assertEqual(excluded["people_linkedin_status"], "LinkedIn last updated Sep 5 2026")

        Connection.rows = [(*Connection.rows[0][:-1], 1)]  # a newer batch that stopped halfway
        with patch("lifeos.platform.db.connect", return_value=Connection()):
            P._linkedin_people(DAY, excluded := {})
        self.assertEqual(excluded["people_linkedin_reason"], "import_unfinished")

        with patch("lifeos.platform.db.connect", side_effect=RuntimeError("private driver detail")):
            rows = P._linkedin_people(DAY, excluded := {})
        self.assertEqual(rows, [])
        self.assertEqual(
            excluded,
            {
                "people_linkedin_unavailable": 1,
                "people_linkedin_degraded": 1,
                "people_linkedin_reason": "store_error",
                "people_linkedin_error": "RuntimeError",
            },
        )

    def test_contacts_stream_is_counted_as_read_even_when_empty(self):
        excluded = {"people_contacts_unavailable": 1}
        rows = P.live_people_records(
            lambda *_: {"ok": True, "data": {"results": [], "has_more": False, "next_page_token": None}},
            DAY,
            excluded,
            additional_sources=("contacts",),
        )
        self.assertEqual(rows, ([], []))
        self.assertNotIn("people_contacts_unavailable", excluded)
        self.assertEqual(excluded["people_contacts_rows"], 0)

    def test_a_full_name_from_different_sources_is_one_person_with_dated_company_history_tagged_name_match(self):
        rows = [
            row("contacts", "Alex Example", "Acme Inc", "alex@example.com", "2026-11-01"),
            row("linkedin", "Alex Example", "Newco", "", "2026-12-01"),
            row("gmail", "A. Example", "", "ALEX@example.com", "2026-11-30"),
        ]
        nodes, edges, people, ex, _, _ = self.build(rows)
        self.assertEqual((len(people), ex["people_name_match_merged"]), (1, 1))
        works = sorted((e["evidence_at"], e["dst"]) for e in edges if e["type"] == "WORKS_AT")
        self.assertEqual(len(works), 2)
        self.assertEqual(works[-1][0], "2026-12-01")  # the newest company comes first in the history
        self.assertTrue([e for e in edges if e["type"] == "DOCUMENTED_IN" and "name-match" in e["ref"]])
        person = next(n for n in nodes if n["kind"] == "Person")
        self.assertEqual(person["alias"], "A. Example")

    def test_a_full_name_joins_records_from_one_source_and_a_one_word_name_and_an_initial_stay_apart(self):
        _, edges, people, ex, _, _ = self.build(
            [
                row("gmail", "Alex Example", "", "alex@example.com"),
                row("gmail", "Alex Example", "", "alex.work@example.com"),
                row("contacts", "Alex Example", "A Co"),
                row("contacts", "Alex Example", "B Co"),
            ]
        )
        self.assertEqual((len(people), ex["people_name_match_merged"]), (1, 3))
        self.assertNotIn("people_apart_same_source", ex)
        refs = [e["ref"] for e in edges if e["type"] == "DOCUMENTED_IN"]
        self.assertEqual({r.split(":")[0] for r in refs}, {"gmail", "contacts"})  # every source stays on the one person
        self.assertTrue(any("name-match" in r for r in refs))  # the join is tagged, so it can be reversed
        _, _, people, ex, _, _ = self.build(
            [row("contacts", "Alexander", "A Co"), row("gmail", "Alexander", "", "x@example.com")]
        )
        # a one-word name from Gmail is a handle, not a person: it never makes a Person, Jim's own contact stays
        self.assertEqual((len(people), ex["people_apart_short_name"], ex["people_handles_dropped"]), (1, 2, 1))
        _, _, people, _, _, _ = self.build(
            [row("contacts", "A. Example", "A Co"), row("gmail", "A. Example", "", "x@example.com")]
        )
        self.assertEqual(len(people), 2)

    def test_records_sharing_a_phone_or_any_email_are_one_person_with_every_source(self):
        rows = [
            row("contacts", "Jordan Example", "A Co", phones="(312)555-0100"),
            row("contacts", "Jordan Example", "B Co", phones="+1 (312)555-0100,555-0199"),
            row("linkedin", "Jordan Example", "C Co"),
            row(
                "contacts",
                "Casey Sample",
                "D Co",
                "casey@example.com",
                emails="casey@example.com Casey.Work@example.com",
            ),
            row("gmail", "C. Sample", "", "casey.work@example.com"),
        ]
        nodes, edges, people, ex, _, _ = self.build(rows)
        self.assertEqual(len(people), 2)
        self.assertEqual(
            ex["people_email_phone_merged"], 2
        )  # the two cards by phone, the card and the mail by its second email
        jordan = next(gi.node_id(n) for n in nodes if n["kind"] == "Person" and n["name"] == "Jordan Example")
        companies = {e["dst"] for e in edges if e["type"] == "WORKS_AT" and e["src"] == jordan}
        sources = {e["ref"].split(":")[0] for e in edges if e["type"] == "DOCUMENTED_IN" and e["src"] == jordan}
        self.assertEqual(len(companies), 3)
        self.assertEqual(sources, {"contacts", "drive"})

    def test_a_phone_that_different_first_names_share_or_a_short_number_joins_nothing(self):
        _, _, people, ex, _, _ = self.build(
            [
                row("contacts", "Jordan Example", "A Co", phones="312/555/0100"),
                row("contacts", "Riley Example", "A Co", phones="3125550100"),
                row("contacts", "Sam Sample", "B Co", phones="555-0199"),
                row("contacts", "Sam Other", "C Co", phones="555-0199"),
            ]
        )
        self.assertEqual((len(people), ex["people_phone_shared_skipped"], ex["people_email_phone_merged"]), (4, 1, 0))
        self.assertEqual(P._row(row("contacts", "X Y", phones="+1(312)555-0100, ext 9"))["phones"], "3125550100")
        self.assertEqual(
            P._row(row("linkedin", "Alex\u200d Example\u200b\n"))["name"], "Alex Example"
        )  # invisible characters go
        self.assertEqual(
            P._row(row("contacts", "X Y", emails="Alex@example.com, not-an-email"))["emails"], "alex@example.com"
        )

    def test_a_unique_name_is_keyed_by_the_name_alone_and_attendance_is_kept(self):
        nodes, edges, people, _, _, _ = self.build(
            [row("calendar", "Sam Sample", "", "", "2026-10-01", "ev9", "Review")]
        )
        self.assertIn("Person:" + key("person", "Sam Sample"), people)
        self.assertIn("Meeting:" + id_key("meet", "ev9"), {gi.node_id(n) for n in nodes})
        self.assertEqual(sorted({e["type"] for e in edges}), ["ATTENDED", "DOCUMENTED_IN"])

    def test_a_relationship_is_written_on_two_sources_or_jims_word_and_one_inferred_source_is_a_proposal(self):
        base = [row("contacts", "Alex Example", "Acme"), row("gmail", "Sam Sample", "", "s@example.com")]
        rows = [
            *base,
            fact("Alex Example", "co_founder_of", "Acme", "gmail"),
            fact("Alex Example", "co_founder_of", "Acme", "calendar"),
            fact("Sam Sample", "advises", "Beta", "granola"),
            fact("Sam Sample", "worked_for", "Gamma", "memory", stated="1"),
        ]
        nodes, edges, people, ex, proposals, info = self.build([*rows, fact("Kim Keeper", "bytalos", "", "gmail")])
        self.assertEqual(len(people), 2)  # a Bytalos contact is a proposal only: no Person is written for them
        self.assertEqual(proposals.pop(0)["kind"], "bytalos")
        self.assertEqual(
            sorted(e["type"] for e in edges if e["type"] in P.LINKS.values() and e["type"] != "WORKS_AT"),
            ["CO_FOUNDER_OF", "WORKED_FOR"],
        )
        self.assertEqual([(p["kind"], p["company"]) for p in proposals], [("advises", "Beta")])
        person = next(n for n in nodes if n.get("name") == "Alex Example")
        self.assertEqual(person["relc"], "high")
        self.assertEqual((ex["people_links_co_founder_of"], ex["people_links_proposed"]), (1, 2))
        self.assertEqual({v["name"]: v["links"] for v in info.values()}["Alex Example"], {"co_founder_of"})

    def test_suggestions_are_at_most_three_skip_what_was_sent_and_name_a_meeting_or_a_quiet_relationship(self):
        rows = [
            row("calendar", "Alex Example", "", "", "2026-12-13", "ev1", "Sync", up="1"),
            row("gmail", "Sam Sample", "", "s@example.com", "2026-01-05"),
            fact("Sam Sample", "advises", "Beta", "gmail"),
            fact("Sam Sample", "advises", "Beta", "granola"),
            *[fact(f"Pat Person{c}", "advises", "Beta", "gmail") for c in "abcd"],
            *[row("contacts", f"Pat Person{c}") for c in "abcd"],
        ]
        _, _, _, _, proposals, info = self.build(rows)
        items = P.suggestions(proposals, info, DAY, [])
        self.assertEqual(len(items), 5)  # 3 facts to confirm and 2 suggestions, each group capped at 3
        again = P.suggestions(proposals, info, DAY, [i["key"] for i in items])
        self.assertFalse({i["key"] for i in items} & {i["key"] for i in again})
        subjects = " ".join(i["subject"] for i in P.suggestions([], info, DAY, []))
        self.assertIn("meeting in the next 24 hours", subjects)
        self.assertIn("no contact for 6 months", subjects)

    def test_a_refresh_without_the_private_file_keeps_the_people_and_names_resolve_by_alias(self):
        nodes, edges, _, _, _, _ = self.build(
            [row("contacts", "Alex Example", "Acme", "a@example.com"), row("gmail", "A. Example", "", "a@example.com")]
        )
        client = gi.MemoryClient()
        gi.apply(client, gi.MemoryStore(), "gi3-prod-v1", nodes, edges, datetime(2026, 12, 12, tzinfo=timezone.utc))
        kept_nodes, kept_edges = P.carry(*client.read_namespace("gi3-prod-v1")[:2])
        self.assertEqual((len(kept_nodes), len(kept_edges)), (len(nodes), len(edges)))
        self.assertTrue(all("suppressed" not in x for x in (*kept_nodes, *kept_edges)))

    def test_notetakers_bots_and_handles_are_not_people_and_a_service_suffix_is_stripped(self):
        rows = [
            row("calendar", "Pat Example (via Google Sheets)", email="drive-shares-dm-noreply@example.com", mid="m1"),
            row("calendar", "Sam Other (via Google Docs)", email="drive-shares-dm-noreply@example.com", mid="m2"),
            row("contacts", "Pat Example", "Acme Co"),
            row("calendar", "AI-Pat Example", mid="m3"),
            row("calendar", "Pat Example - AI", mid="m3"),
            row("calendar", "Fred from Fireflies.ai"),
            row("calendar", "Taylor Real", email="notetaker@example.com"),
            row("calendar", "rahul example via Read AI"),
            row("calendar", "Some Conference 2026 (via Sessionize)"),
            row("calendar", "handle42"),
            row("calendar", "360Daysofrandomness"),
            row("calendar", "Quinn Potter", mid="m4"),
            row("contacts", "Nickname"),
        ]
        counts = {}
        nodes, _edges, _people = P.people_records(rows, "2026-12-15", counts)

        names = sorted(n["name"] for n in nodes if n["kind"] == "Person")
        self.assertEqual(names, ["Nickname", "Pat Example", "Quinn Potter", "Sam Other"])
        self.assertEqual(counts["people_bots_dropped"], 6)
        self.assertEqual(counts["people_handles_dropped"], 2)
        self.assertEqual(counts["people_via_stripped"], 2)
        self.assertEqual(counts["people_system_email_cleared"], 2)

    def test_an_address_that_more_than_three_names_share_joins_nobody(self):
        rows = [
            row(
                "gmail",
                f"Person{n} Example".replace("1", "One").replace("2", "Two").replace("3", "Three").replace("4", "Four"),
                email="team@example.com",
            )
            for n in range(1, 5)
        ]
        counts = {}
        nodes, _edges, _people = P.people_records(rows, "2026-12-15", counts)

        self.assertEqual(len([n for n in nodes if n["kind"] == "Person"]), 4)
        self.assertEqual(counts["people_email_shared_skipped"], 1)

    def test_a_handle_that_shares_an_email_with_a_real_person_joins_that_person(self):
        rows = [
            row("contacts", "Real Person", "Acme Co", email="rp@example.com"),
            row("gmail", "rp9", email="rp@example.com"),
        ]
        counts = {}
        nodes, _edges, people = P.people_records(rows, "2026-12-15", counts)

        self.assertEqual(len(people), 1)
        self.assertEqual(counts["people_handles_dropped"], 0)

    def test_short_names_are_counted_and_a_row_of_the_wrong_shape_stops_the_load(self):
        _, _, people, ex, _, _ = self.build([row("contacts", "Al"), row("contacts", "Alex Example")])
        self.assertEqual((len(people), ex["people_rows_no_name"]), (1, 1))
        for bad in (
            {"s": "outlook", "name": "Alex Example"},
            {"s": "contacts", "name": 5},
            {"s": "fact", "kind": "owns", "name": "Alex Example"},
            "x",
        ):
            with self.assertRaises(SourceError):
                P.people_records([bad], DAY)

    def test_the_private_file_is_json_lines_and_a_bad_line_stops_the_load(self):
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl") as f:
            f.write(json.dumps(row("contacts", "Alex Example")) + "\n\n")
            f.flush()
            self.assertEqual(len(P.load_rows(f.name)), 1)
            f.write("{nope\n")
            f.flush()
            with self.assertRaises(SourceError):
                P.load_rows(f.name)

    def test_reads_never_pass_the_gateway_call_limit_in_any_minute(self):
        clock, calls = [0.0], []
        sleeps = []

        def sleep(seconds):
            sleeps.append(seconds)
            clock[0] += seconds

        paced = None
        with patch.object(P.time, "monotonic", lambda: clock[0]), patch.object(P.time, "sleep", sleep):
            paced = P._paced(lambda op, args: calls.append(clock[0]))
            for _ in range(P.CALLS_PER_MINUTE * 2 + 5):
                paced("op", {})
        self.assertEqual(len(calls), P.CALLS_PER_MINUTE * 2 + 5)
        for at in calls:
            self.assertLessEqual(sum(1 for c in calls if at - 60.0 < c <= at), P.CALLS_PER_MINUTE)
        self.assertTrue(sleeps)

    def test_the_driver_folder_is_on_the_path_before_any_source_is_read(self):
        text = (ROOT / "tools" / "graph_index_sync.py").read_text()
        self.assertLess(text.index('(ROOT / "vendor")'), text.index("def main("))
        self.assertLess(text.index('(ROOT / "vendor")'), text.index("from lifeos.platform.graph import ("))

    def test_granola_and_memory_retry_a_refused_call_once_the_wait_has_passed(self):
        seen = []

        def flaky(op, args):
            seen.append(op)
            if seen.count(op) == 1:
                raise SourceError("SOURCE_INCOMPLETE")
            return {"ok": True, "data": {"meetings": [], "items": []}}

        excluded = {}
        with patch.object(P, "RETRY_WAITS", (0,)):
            P._granola_people(flaky, DAY, excluded)
            P._memory_people(flaky, DAY, excluded)
        self.assertNotIn("people_granola_unavailable", excluded)
        self.assertNotEqual(excluded.get("people_memory_reason"), "source_error")
        self.assertGreaterEqual(seen.count("granola_search"), 2)
        self.assertEqual(seen.count("memory_recall"), 2)

    def test_a_page_link_joined_to_a_people_table_person_by_name_alone_is_inferred(self):
        nodes, edges, *_ = self.build([row("linkedin", "Robin Sample", "Acme")])
        both = next(n for n in nodes if n["kind"] == "Person")
        only = {"kind": "Person", "person": key("person", "Sasha Invented"), "name": "Sasha Invented"}
        for ref in ("notion:recruiter-outreach", "notion:hiring-pipeline"):
            pages = [
                dict(
                    type="DOCUMENTED_IN",
                    src=gi.node_id(n),
                    dst=f"SourceRef:{ref}",
                    ws="Personal",
                    evidence_at=DAY,
                    basis="confirmed",
                    ref=ref,
                )
                for n in (both, only)
            ]
            new_nodes, new_edges = P.page_name_only([*nodes, only, {"kind": "SourceRef", "src": ref}], [*edges, *pages])
            gi.validate_all(new_nodes, new_edges)
            got = {e["src"]: (e["basis"], e["dst"]) for e in new_edges if e["ref"].startswith(ref)}
            self.assertEqual(got[gi.node_id(both)], ("inferred", f"SourceRef:{ref}-name-match"))
            self.assertEqual(got[gi.node_id(only)], ("confirmed", f"SourceRef:{ref}"))


if __name__ == "__main__":
    unittest.main()
