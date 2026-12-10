from tests.fakes.gmail import FakeGmail as SharedGmail

from tests.fakes.notion import FakeNotion as SharedNotion

import unittest
from datetime import datetime, timedelta, timezone

from lifeos.megibow import card, classify as C, review
from lifeos.megibow.windows import CHI
from lifeos.sources.cards import megibow as stage

NOW = datetime(2026, 10, 7, 13, 0, tzinfo=CHI)  # Wednesday
UTC = timezone.utc
CELL = lambda t: [{"type": "text", "plain_text": t, "text": {"content": t}}]


def make_notion(review_rows=None):
    fake = SharedNotion()

    def call(self, method, path, body=None):
        if method == "POST" and path == "/search":
            return {"results": [], "has_more": False}
        if method == "GET" and path.startswith("/blocks/page/children"):
            return {
                "results": [{"id": "para", "type": "paragraph"}, {"id": "cal", "type": "callout"}],
                "has_more": False,
            }
        if method == "GET" and path.startswith("/blocks/para"):
            return {"id": "para", "type": "paragraph"}
        if method == "GET" and path.startswith("/blocks/cal/children"):
            extra = (
                [{"id": "leg", "type": "paragraph", "paragraph": {"rich_text": CELL(self.legacy)}}]
                if self.legacy
                else []
            )
            if getattr(self, "phone", ""):
                extra.append({"id": "phone", "type": "paragraph", "paragraph": {"rich_text": CELL(self.phone)}})
            return {
                "results": [{"id": "tbl", "type": "table", "table": {"table_width": 10 if self.shape_ok else 4}}]
                + extra,
                "has_more": False,
            }
        if method == "GET" and path.startswith("/blocks/tbl/children"):
            return {
                "results": [
                    {"id": k, "type": "table_row", "table_row": {"cells": [CELL(c) for c in v]}}
                    for k, v in self.rows.items()
                ],
                "has_more": False,
            }
        if method == "GET" and path.startswith("/blocks/cal"):
            return {"id": "cal", "type": "callout", "callout": {"rich_text": CELL(self.callout)}}
        if method == "PATCH" and path == "/blocks/cal":
            self.callout = body["callout"]["rich_text"][0]["text"]["content"]
            self.patches.append("cal")
            return {}
        if method == "PATCH" and path.startswith("/blocks/r"):
            self.rows[path.split("/")[-1]] = [c[0]["text"]["content"] for c in body["table_row"]["cells"]]
            self.bold = getattr(self, "bold", {})
            self.bold[path.split("/")[-1]] = all(
                c[0].get("annotations", {}).get("bold") for c in body["table_row"]["cells"]
            )
            self.patches.append(path)
            return {}
        if method == "GET" and path.startswith("/data_sources/"):
            return {"properties": {n: {"type": t} for n, t in review.SCHEMA.items()}}
        raise AssertionError((method, path))

    fake.handle('call', call)

    def call_once(self, method, path, body=None):
        if path.endswith("/children"):
            self.appended = getattr(self, "appended", []) + [
                body["children"][0]["paragraph"]["rich_text"][0]["text"]["content"]
            ]
            self.phone = body["children"][0]["paragraph"]["rich_text"][0]["text"]["content"]
            return {}
        self.created.append(body["properties"])
        return {}

    fake.handle('call_once', call_once)

    def query_data_source(self, source_id, body):
        return {"results": self.review_rows, "has_more": False}

    fake.handle('query_data_source', query_data_source)

    def update_page_properties(self, page_id, props):
        self.updated.append((page_id, props))

    fake.handle('update_page_properties', update_page_properties)
    self = fake
    self.callout = "old"
    self.rows = {f"r{i}": [["x"] * 10][0] for i in range(7)}
    self.patches, self.created, self.updated = [], [], []
    self.review_rows = review_rows or []
    self.shape_ok = True
    self.legacy = ""
    return fake


def make_gmail(records):
    fake = SharedGmail()
    self = fake
    self.records = records

    def list_ids_complete(self, query, limit):
        return list(self.records)

    fake.handle('list_ids_complete', list_ids_complete)

    def sent_record(self, i):
        return self.records[i]

    fake.handle('sent_record', sent_record)

    def profile_address(self):
        return 'jim@example.com'

    fake.handle('profile_address', profile_address)
    return fake


class FakeGcal:
    def __init__(self, items):
        self.items = items

    def list_events(self, a, b):
        return self.items


def sent(i, to, when, subject="Hello"):
    return {
        "id": i,
        "thread": "t",
        "sender": "jim@example.com",
        "to": to,
        "cc": "",
        "subject": subject,
        "snippet": "",
        "sent_at": when,
        "labels": [],
        "bulk": False,
    }


def gevent(uid, who, start, created, summary="Intro", bridged=False):
    e = {
        "iCalUID": uid,
        "id": uid,
        "summary": summary,
        "start": {"dateTime": start.isoformat()},
        "end": {"dateTime": (start + timedelta(hours=1)).isoformat()},
        "created": created.isoformat(),
        "organizer": {"self": True},
        "attendees": [
            {"email": "jim@example.com", "self": True, "organizer": True},
            {"email": who, "responseStatus": "accepted"},
        ],
    }
    if bridged:
        e["extendedProperties"] = {"private": {"v7_src": "outlook"}}
    return e


ENV = {"MEGIBOW_BLOCK_ID": "cal", "MEGIBOW_REVIEW_DB_ID": "abc123", "NOTION_JIRA_TOKEN": "t"}
KNOWN = {"lensa"}


def run(gmail, gcal, notion, live=True, env=ENV, now=NOW):
    return stage.run(
        0, live, environ=env, gmail=gmail, gcal=gcal, outlook_clients=[], notion=notion, now=now, known=KNOWN
    )


class Card(unittest.TestCase):
    def table(self):
        return [[str(i)] * 10 for i in range(7)]

    def test_writes_in_place_then_noops(self):
        n = make_notion()
        first = card.write(n, "cal", "status", self.table(), True)
        self.assertEqual((first["rows_written"], first["text_written"]), (7, True))
        again = card.write(n, "cal", "status", self.table(), True)
        self.assertEqual((again["rows_written"], again["text_written"]), (0, False))

    def test_dry_run_writes_nothing(self):
        n = make_notion()
        card.write(n, "cal", "status", self.table(), False)
        self.assertEqual(n.patches, [])

    def test_wrong_shape_writes_nothing(self):
        n = make_notion()
        n.shape_ok = False
        with self.assertRaises(card.CardError):
            card.write(n, "cal", "status", self.table(), True)
        self.assertEqual(n.patches, [])

    def test_degraded_leaves_table_alone(self):
        n = make_notion()
        before = dict(n.rows)
        card.write(n, "cal", "DEGRADED", None, True)
        self.assertEqual(n.rows, before)
        self.assertEqual(n.callout, "DEGRADED")


class Stage(unittest.TestCase):
    def test_counts_dedupe_bridged_and_writes_table(self):
        mon = datetime(2026, 10, 5, 15, 0, tzinfo=UTC)
        gm = make_gmail(
            {
                "a": sent("a", "Pat <pat@lensa.com>", mon),
                "b": sent("b", "pat@lensa.com", mon + timedelta(hours=1)),
                "c": sent("c", "noreply@lensa.com", mon),
                "d": sent("d", "jim@example.com", mon),
            }
        )
        n = make_notion()
        gc = FakeGcal(
            [
                gevent("u1", "pat@lensa.com", NOW + timedelta(days=2), NOW - timedelta(hours=5)),
                gevent("u2", "pat@lensa.com", NOW + timedelta(days=3), NOW, bridged=True),
            ]
        )
        counts = run(gm, gc, n)
        self.assertEqual(counts["status"][C.OUTREACH], 2)
        self.assertEqual(counts["status"][C.SCHEDULED], 1)
        self.assertEqual(n.rows["r1"][-1], "2")  # Outreach, current week
        self.assertEqual(n.rows["r2"][-1], "1")  # Scheduled
        self.assertEqual(n.rows["r6"][-1], "3")  # the total is the LAST row
        self.assertTrue(n.bold["r6"])  # and it is bold
        self.assertFalse(any(n.bold.get(r) for r in ("r1", "r2", "r3", "r4", "r5")))
        self.assertTrue(n.callout.startswith("MegIBOW (10/7 · 1:00 PM CT)"))

    def test_review_row_created_once_and_answer_applied(self):
        mon = datetime(2026, 10, 5, 15, 0, tzinfo=UTC)
        gm = make_gmail({"a": sent("a", "lee@jobright.ai", mon, "Career introduction")})
        n = make_notion()
        counts = run(gm, FakeGcal([]), n)
        self.assertEqual((counts["review_open"], counts["status"][C.OUTREACH]), (1, 0))
        self.assertEqual(len(n.created), 1)
        key = n.created[0]["Source key"]["rich_text"][0]["text"]["content"]
        answered = [
            {
                "id": "page1",
                "last_edited_time": "2026-10-07T12:00:00Z",
                "properties": {
                    "Source key": {"rich_text": [{"plain_text": key}]},
                    "Resolution": {"select": {"name": "Count as Outreach"}},
                    "Status": {"select": {"name": "Open"}},
                },
            }
        ]
        n2 = make_notion(answered)
        counts2 = run(gm, FakeGcal([]), n2, live=False)
        self.assertEqual(
            (counts2["decisions_applied"], counts2["status"][C.OUTREACH], counts2["review_open"]), (1, 1, 0)
        )
        self.assertEqual(n2.created, [])

    def test_failed_source_is_degraded_and_keeps_table(self):
        class Boom(FakeGcal):
            def list_events(self, a, b):
                from lifeos.platform.gcal import GcalError

                raise GcalError("GCAL_DOWN")

        n = make_notion()
        before = dict(n.rows)
        with self.assertRaises(stage.MegibowError):
            run(make_gmail({}), Boom([]), n)
        self.assertEqual(n.rows, before)
        self.assertTrue(n.callout.startswith("MegIBOW (DEGRADED at "))
        self.assertIn("incomplete", n.callout)

    def test_jims_phone_call_line_is_added_once_and_his_counts_reach_the_week_and_the_totals(self):
        n = make_notion()
        run(make_gmail({}), FakeGcal([]), n)
        self.assertEqual(n.appended, ["Phone calls: none"])  # added once, live
        run(make_gmail({}), FakeGcal([]), n)
        self.assertEqual(len(n.appended), 1)  # never again
        n.phone = (
            "Phone calls: Oct 5 Recruiter Calls 2; Oct 6 Company Calls 1; Oct 7 Outreach 1; Oct 7 Bogus 4; nonsense"
        )
        counts = run(make_gmail({}), FakeGcal([]), n)
        self.assertEqual(counts["manual_unreadable"], 2)  # counted and ignored, never guessed
        self.assertEqual(counts["status"][C.RECRUITER], 2)
        self.assertEqual(counts["status"][C.COMPANY], 1)
        self.assertEqual(n.rows["r6"][-1], "4")  # the bold totals row (last): 2 + 1 + 1 this week

    def test_the_phone_line_parser_reads_dates_and_counts_strictly(self):
        from datetime import date

        got, bad = card.parse_manual(
            "Phone calls: Oct 5 Recruiter Calls 1; Oct 5 Recruiter Calls 2; Sep 29 Networking Calls 1; Oct 5 Recruiter Calls x; Oct 5 Recruiter Calls",
            date(2026, 10, 7),
        )
        self.assertEqual(got, {date(2026, 10, 5): {"Recruiter Calls": 3}, date(2026, 9, 28): {"Networking Calls": 1}})
        self.assertEqual(bad, 2)
        self.assertEqual(card.parse_manual("Phone calls: none", date(2026, 10, 7)), ({}, 0))

    def test_legacy_totals_seed_cumulative(self):
        n = make_notion()
        n.legacy = "Legacy totals: Outreach 20, Scheduled 13, Networking Calls 11, Recruiter Calls 36, Company Calls 15"
        run(make_gmail({}), FakeGcal([]), n)
        self.assertEqual(n.rows["r6"][1], "95")
        self.assertEqual(n.rows["r1"][1], "20")
        n.legacy = "Legacy totals: Outreach 20"
        self.assertIsNone(card.read_legacy(n, "cal"))

    def test_dry_run_changes_nothing(self):
        n = make_notion()
        run(make_gmail({}), FakeGcal([]), n, live=False)
        self.assertEqual((n.patches, n.created, n.updated), ([], [], []))


class FixedBlock(unittest.TestCase):
    def test_without_the_block_id_the_stage_refuses_and_writes_nothing(self):
        """no shape discovery"""
        n = make_notion()
        with self.assertRaises(Exception) as caught:
            run(
                make_gmail([]) if "FakeGmail" in globals() else None,
                None,
                n,
                env={"MEGIBOW_REVIEW_DB_ID": "abc123", "NOTION_JIRA_TOKEN": "t"},
            )
        self.assertIn("BLOCK_NOT_FOUND", str(caught.exception))
        self.assertEqual(n.callout, "old")


if __name__ == "__main__":
    unittest.main()
