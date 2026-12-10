"""an incremental Gmail read: mail an earlier COMPLETE read holds is not read again, the result equals a full read, and
anything uncertain falls back to.
"""

import json
import unittest
import zlib
from datetime import datetime, timedelta, timezone

from tests.fakes.gmail import FakeGmail as SharedGmail

from lifeos.platform import mail
from lifeos.platform.gmail import GmailError
from lifeos.sources.interview import mail_snapshot as snap

UTC = timezone.utc
NOW = datetime(2026, 11, 23, 3, 0, tzinfo=UTC)


def make_gmail(listing, received, bad=()):
    fake = SharedGmail()
    self = fake
    self.listing, self.received, self.bad, self.reads, self.retries = (list(listing), received, set(bad), [], 0)

    def list_ids_complete(self, query, limit, include_spam=False):
        self.queries = getattr(self, 'queries', []) + [query]
        if query.startswith('in:spam'):
            if getattr(self, 'spam_down', False):
                raise GmailError('GMAIL_LISTING_INCOMPLETE')
            return [i for i in self.listing if i in getattr(self, 'moved', ())]
        return list(self.listing)

    fake.handle('list_ids_complete', list_ids_complete)

    def message_labels(self, message_id):
        raise AssertionError('a verify pass reads no per-message labels')

    fake.handle('message_labels', message_labels)

    def mail_record(self, message_id):
        self.reads.append(message_id)
        if message_id in self.bad:
            raise GmailError('GMAIL_MESSAGE_INCOMPLETE')
        return {
            'id': message_id,
            'received_at': self.received[message_id],
            'headers': {'from': f'P <{message_id}@example.test>', 'subject': f'S {message_id}'},
            'body_text': 'b ' + message_id,
            'label_ids': ['INBOX'],
            'thread': 't' + message_id,
        }

    fake.handle('mail_record', mail_record)
    return fake


def ago(hours):
    return (NOW - timedelta(hours=hours)).isoformat()


RECEIVED = {"new1": ago(0.5), "new2": ago(5), "old1": ago(30), "old2": ago(60), "old3": ago(90)}


class Incremental(unittest.TestCase):
    def full(self, listing):
        return mail.gmail_records(make_gmail(listing, RECEIVED), NOW)

    def test_unchanged_mail_is_not_read_again_and_the_result_equals_a_full_read(self):
        held = {r["id"]: r for r in self.full(["old1", "old2", "old3"])[0]}
        listing = ["new1", "new2", "old1", "old2", "old3"]
        gmail, timing = make_gmail(listing, RECEIVED), {}
        got = mail.gmail_records(gmail, NOW, reuse=held, timing=timing)
        self.assertEqual(sorted(gmail.reads), ["new1", "new2"])  # new mail is read once, nothing else
        self.assertEqual(got, self.full(listing))  # same records, same order, same unreadable count
        self.assertEqual((timing["read"], timing["reused"]), (2, 3))

    def test_mail_that_arrived_in_the_last_two_hours_is_read_again_and_an_unlisted_id_is_dropped(self):
        held = {r["id"]: r for r in self.full(["new1", "old1", "old3"])[0]}
        gmail = make_gmail(["new1", "old1"], RECEIVED)  # old3 aged out of the listing
        got, _ = mail.gmail_records(gmail, NOW, reuse=held)
        self.assertEqual(gmail.reads, ["new1"])  # fresh: its folder can still change
        self.assertEqual([r["id"] for r in got], ["new1", "old1"])

    def test_no_checkpoint_reads_the_full_window_and_a_held_record_without_a_usable_time_is_read(self):
        gmail = make_gmail(["old1", "old2"], RECEIVED)
        mail.gmail_records(gmail, NOW, reuse={})
        self.assertEqual(sorted(gmail.reads), ["old1", "old2"])
        bad = {"old1": {"id": "old1", "received": "not a time"}}
        gmail = make_gmail(["old1"], RECEIVED)
        mail.gmail_records(gmail, NOW, reuse=bad)
        self.assertEqual(gmail.reads, ["old1"])

    def test_a_reused_record_is_a_copy_and_an_unreadable_new_message_is_counted_not_reused(self):
        held = {r["id"]: r for r in self.full(["old1"])[0]}
        got, unreadable = mail.gmail_records(make_gmail(["new2", "old1"], RECEIVED, bad={"new2"}), NOW, reuse=held)
        self.assertEqual((unreadable, [r["id"] for r in got]), (1, ["old1"]))
        got[0]["subject"] = "changed"
        self.assertNotEqual(held["old1"]["subject"], "changed")  # the checkpoint is never edited through a result


class Verified(unittest.TestCase):
    def held(self):
        return {r["id"]: r for r in mail.gmail_records(make_gmail(["old1", "old2", "old3"], RECEIVED), NOW)[0]}

    def test_an_unchanged_folder_costs_one_spam_listing_and_no_read(self):
        gmail, timing = make_gmail(["old1", "old2", "old3"], RECEIVED), {}
        got, _ = mail.gmail_records(gmail, NOW, reuse=self.held(), verify=True, workers=4, timing=timing)
        self.assertEqual(gmail.reads, [])
        self.assertEqual(len(gmail.queries), 2)  # the window, then Spam alone: not one call per held message
        self.assertTrue(gmail.queries[1].startswith("in:spam newer_than:14d"))
        self.assertEqual((timing["verified"], timing["moved"], timing["reused"], timing["read"]), (3, 0, 3, 0))
        self.assertEqual(got, mail.gmail_records(make_gmail(["old1", "old2", "old3"], RECEIVED), NOW)[0])

    def test_a_message_that_moved_to_spam_is_read_in_full(self):
        gmail, timing = make_gmail(["old1", "old2", "old3"], RECEIVED), {}
        gmail.moved = {"old1"}
        mail.gmail_records(gmail, NOW, reuse=self.held(), verify=True, timing=timing)
        self.assertEqual(gmail.reads, ["old1"])  # old2 and old3 are reused
        self.assertEqual((timing["verified"], timing["moved"], timing["reused"]), (3, 1, 2))

    def test_a_failed_spam_listing_reads_every_held_message_in_full(self):
        gmail, timing = make_gmail(["old1", "old2"], RECEIVED), {}
        gmail.spam_down = True
        mail.gmail_records(gmail, NOW, reuse=self.held(), verify=True, timing=timing)
        self.assertEqual(sorted(gmail.reads), ["old1", "old2"])
        self.assertEqual((timing["moved"], timing["reused"]), (2, 0))

    def test_without_verify_no_spam_listing_is_made(self):
        gmail = make_gmail(["old1", "old2"], RECEIVED)
        mail.gmail_records(gmail, NOW, reuse=self.held())
        self.assertEqual(len(gmail.queries), 1)


class Db:
    """Only the checkpoint query: rows are (taken_at, days, complete, fingerprint, payload)"""

    def __init__(self, rows, down=False):
        self.rows, self.down = rows, down

    def __call__(self):
        if self.down:
            raise RuntimeError("down")
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return self

    def execute(self, sql, args=()):
        assert "complete = 1" in sql
        self.found = sorted((r for r in self.rows if r[2]), key=lambda r: r[0], reverse=True)[:1]

    def fetchone(self):
        return (self.found[0][0], self.found[0][1], self.found[0][3], self.found[0][4]) if self.found else None


def row(taken, days=14, complete=True, records=None, corrupt=False):
    records = (
        records
        if records is not None
        else [
            {"provider": "gmail", "id": "g1", "received": ago(30)},
            {"provider": "outlook", "id": "a:1", "received": ago(30)},
        ]
    )
    return (
        taken,
        days,
        complete,
        "0" * 64 if corrupt else snap.fingerprint(records),
        zlib.compress(json.dumps({"records": records}).encode()),
    )


class FullHours(unittest.TestCase):
    def test_the_checkpoint_is_used_in_every_hour_and_verified_in_the_full_read_hours(self):
        from unittest import mock
        from lifeos.sources.interview import interview_evidence as ev

        seen = []

        def fake_read(environ, now, gmail, outlook, days, seconds, detail, **kw):
            seen.append((bool(kw.get("reuse")), bool(kw.get("verify"))))
            detail["gmail"] = {
                "listed": 1,
                "read": 0 if kw.get("reuse") else 1,
                "reused": 1 if kw.get("reuse") else 0,
                "retries": 0,
            }
            return [], 0

        for hour, checked in ((12, True), (13, False), (18, True), (23, False)):
            when = datetime(2026, 11, 23, hour, 5, tzinfo=ev.TZ)
            with (
                mock.patch.object(ev, "read_mail", fake_read),
                mock.patch.object(snap, "previous", return_value={"g1": {"id": "g1"}}),
                mock.patch.object(snap, "save", return_value=True),
            ):
                counts = snap.stage(0, True, environ={}, now=when, connect=lambda: None)
            self.assertEqual((seen[-1], counts["gmail"]["reused"]), ((True, checked), 1), hour)


class Checkpoint(unittest.TestCase):
    def test_the_latest_complete_snapshot_of_this_window_is_the_checkpoint_gmail_only(self):
        got = snap.previous(Db([row(NOW - timedelta(minutes=50))]), NOW, 14)
        self.assertEqual(list(got), ["g1"])

    def test_a_partial_read_never_becomes_the_checkpoint_the_older_complete_one_stays(self):
        older, partial = (
            row(NOW - timedelta(minutes=110), records=[{"provider": "gmail", "id": "old", "received": ago(30)}]),
            row(NOW - timedelta(minutes=50), complete=False),
        )
        self.assertEqual(list(snap.previous(Db([older, partial]), NOW, 14)), ["old"])

    def test_stale_other_window_corrupt_future_or_unreadable_all_fall_back_to_the_full_window(self):
        for rows in (
            [row(NOW - timedelta(hours=4))],
            [row(NOW - timedelta(minutes=50), days=7)],
            [row(NOW - timedelta(minutes=50), corrupt=True)],
            [row(NOW + timedelta(minutes=5))],
            [],
        ):
            self.assertEqual(snap.previous(Db(rows), NOW, 14), {})
        self.assertEqual(snap.previous(Db([], down=True), NOW, 14), {})


if __name__ == "__main__":
    unittest.main()
