"""Outcome mail: rejections and offers matched to one pipeline row or none, direct contact from the hiring team, the
twelve-hourly scan that saves what it found (and keeps what it could not re-read), and Gmail's own-messages reader.
"""

import contextlib
import io
import json
import unittest
import urllib.request
from datetime import datetime, timedelta, timezone
from unittest import mock
from zoneinfo import ZoneInfo

from lifeos import run as entry
from lifeos.hiring import outcomes, snapshot
from lifeos.platform import db, mail, names
from lifeos.platform.gmail import Gmail, GmailError
from tests.hiring.lean.ledger import Store
from tests.lean import Http, Mail, clock, example, make, rows

NOW = datetime(2026, 10, 13, 12, 0, tzinfo=ZoneInfo("America/Chicago"))
REJECTION = "Thank you for interviewing. Unfortunately we will not be moving forward with your candidacy at Fabrikam."


def msg(days_ago=3, **over):
    return make("hiring_mail", received=(NOW - timedelta(days=days_ago)).isoformat(), **over)


def row(company, role, event_days_ago=None):
    key = "|".join(names.tokens(company)) + "|" + "|".join(sorted(names.tokens(role)))
    event = (NOW - timedelta(days=event_days_ago)).isoformat() if event_days_ago is not None else None
    return {"key": key, "company": company, "role": role, "event_start": event, "applied_on": "2026-09-01"}


FABRIKAM = row("Fabrikam", "Senior Manager, Operations and Implementation", 35)
CONTOSO = row("Contoso", "Technical Project Manager", 14)
TWIN = row("Contoso", "Senior Program Manager", 14)
EXAMPLE = row("Example", "Program Manager", 14)
OLD = {"kind": "REJECTED", "received": (NOW - timedelta(days=9)).isoformat(), "match": "role", "exact": False}


class Inbox(Mail):
    """Gmail as the scan reads it: one complete listing (or a broken one) and one record per message."""

    def __init__(self, *records, broken=False):
        super().__init__({r["id"]: r for r in records})
        self.broken, self.queries = broken, []

    def _default_list_ids_complete(self, query, limit, **kw):
        self.queries.append(query)
        if self.broken:
            raise GmailError("GMAIL_LISTING_INCOMPLETE")
        return self._default_list_ids(query, limit)

    def _default_mail_record(self, mid):
        r = self.messages[mid]
        sender = f"{r['sender_name']} <{r['sender_address']}>"
        headers = {"from": sender, "subject": r["subject"]}
        return {"id": mid, "received_at": r["received"], "headers": headers, "body_text": r["body"], "thread": mid}


class BrokenOutlook:
    def __getattr__(self, name):
        raise mail.MailError("MAIL_OUTLOOK_LISTING_INCOMPLETE")


class Matching(unittest.TestCase):
    def test_a_message_naming_two_pipeline_companies_or_two_unreadable_roles_is_never_guessed(self):
        def check(case, message, roster, keys, ambiguous):
            found, stats = outcomes.find([message], roster)
            self.assertEqual((list(found), stats["ambiguous"]), (keys, ambiguous))

        rows(
            self,
            [
                ("two companies", msg(subject="Fabrikam and Contoso", body=REJECTION), [FABRIKAM, CONTOSO], [], 1),
                ("two roles", msg(subject="Contoso application", body=REJECTION), [CONTOSO, TWIN], [], 1),
                (
                    "role named",
                    msg(subject="Contoso application", body=REJECTION + " Technical Project Manager."),
                    [CONTOSO, TWIN],
                    [CONTOSO["key"]],
                    0,
                ),
            ],
            check,
        )

    def test_a_person_at_the_employer_writing_after_the_last_evidence_is_a_contact_and_the_newest_wins(self):
        person = {"subject": "Next steps", "sender_name": "Robin Vale", "sender_address": "robin.vale@example.com"}
        found = outcomes.contacts([msg(9, id="a", **person), msg(2, id="b", **person)], [EXAMPLE])
        self.assertEqual(found, {EXAMPLE["key"]: (NOW - timedelta(days=2)).astimezone(timezone.utc).isoformat()})


class Scan(unittest.TestCase):
    def setUp(self):
        self.db = Store()
        pipeline = {"schema": 1, "taken_at": NOW.isoformat(), "accepted_at": NOW.isoformat()}
        snapshot.STORE.save_verified(self.db, snapshot.KEY, {**pipeline, "rows": [FABRIKAM, CONTOSO]}, snapshot.fail)

    def accepted(self, found):
        scanned = (NOW - timedelta(hours=30)).isoformat()
        record = {"schema": 1, "taken_at": NOW.isoformat(), "scanned_at": scanned, "outcomes": found}
        outcomes.STORE.save_verified(self.db, outcomes.KEY, record, outcomes.fail)
        return self.stored()

    def stored(self):
        return outcomes.STORE.load(self.db, outcomes.KEY)

    def scan(self, gmail, accounts):
        """`lifeos.run hiring-outcomes --live`, as the schedule runs it -> (exit code, its counts, its error line)."""
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(db, "connect", self.db.connect),
            mock.patch.object(outcomes.Gmail, "from_env", lambda *a: gmail),
            mock.patch.object(mail, "outlook_accounts", lambda environ: accounts),
            clock(NOW, outcomes),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = entry.main(["hiring-outcomes", "--limit", "0", "--live"])
        line = next(t for t in out.getvalue().splitlines() if t.startswith("hiring-outcomes:"))
        return code, json.loads(line.split(":", 1)[1]), err.getvalue().strip()

    def test_a_dry_run_reads_and_saves_nothing(self):
        gmail = Inbox(msg(subject="Fabrikam", body=REJECTION))
        counts = outcomes.run(0, False, {}, gmail, [], self.db, NOW)
        self.assertEqual((counts["matched"], counts["saved"], outcomes.load(self.db)[1]), (1, 0, None))

    def test_an_empty_pipeline_reads_no_mail(self):
        snapshot.STORE.save(self.db, snapshot.KEY, {"schema": 1, "taken_at": NOW.isoformat(), "rows": []})
        gmail = Inbox()
        counts = outcomes.run(0, True, {}, gmail, [], self.db, NOW)
        self.assertEqual((counts["status"], gmail.queries), ("empty", []))

    def test_every_source_unread_still_fails_closed_and_saves_nothing(self):
        before = self.accepted({CONTOSO["key"]: OLD})
        code, counts, err = self.scan(Inbox(msg(body=REJECTION), broken=True), [("work", None)])
        self.assertEqual(
            (code, counts["status"], counts["saved"], err),
            (1, "degraded", 0, "HIRING-OUTCOMES FAILED: OUTCOMES_DEGRADED_SOURCE_INCOMPLETE"),
        )
        self.assertEqual(self.stored(), before)

    def test_nothing_is_concluded_from_the_unread_source_so_prior_outcomes_stay(self):
        self.accepted({CONTOSO["key"]: OLD})
        code, counts, _ = self.scan(Inbox(), [("work", BrokenOutlook())])  # Gmail read fine and holds no outcome
        self.assertEqual((code, counts["status"], counts["matched"]), (0, "partial", 0))
        self.assertEqual(self.stored()["outcomes"], {CONTOSO["key"]: OLD})  # not turned into "no outcome"


class SentMailReader(unittest.TestCase):
    THREAD = "18f2a3b4c5d6e7f8"

    def test_the_reader_keeps_only_sent_messages_and_their_subject(self):
        web = Http({"oauth2": {"access_token": "at"}, f"/threads/{self.THREAD}": example("hiring_gmail_thread")})
        gmail = Gmail("id", "secret", "refresh")
        with mock.patch.object(urllib.request, "urlopen", web.urlopen):
            self.assertEqual([subject for _, subject in gmail.thread_sent(self.THREAD)], ["Re: Interview"])
            self.assertIn("format=metadata", web.asked[-1])
            web.routes[f"/threads/{self.THREAD}"] = {}
            with self.assertRaises(GmailError):
                gmail.thread_sent(self.THREAD)


if __name__ == "__main__":
    unittest.main()
