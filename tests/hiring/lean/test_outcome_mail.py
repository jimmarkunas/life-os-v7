"""Outcome mail: matched to one pipeline row or none, direct contact, the twelve-hourly scan, Gmail's sent reader."""

import contextlib
import io
import unittest
import urllib.request
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

from lifeos.hiring import outcomes, snapshot
from lifeos.platform import mail, names
from lifeos.platform.gmail import Gmail, GmailError
from tests.fakes.gmail import FakeGmail
from tests.lean import Db, Http, example, make, rows

NOW = datetime(2026, 10, 13, 12, 0, tzinfo=ZoneInfo("America/Chicago"))
REJECTION = "Thank you for interviewing. Unfortunately we will not be moving forward with your candidacy at Fabrikam."


def msg(days_ago=3, **over):
    return make("hiring_mail", received=(NOW - timedelta(days=days_ago)).isoformat(), **over)


def row(company, role, days=14):
    key, event = "|".join(names.tokens(company)) + "|" + "|".join(sorted(names.tokens(role))), NOW - timedelta(days)
    return {"key": key, "company": company, "role": role, "event_start": event.isoformat(), "applied_on": "2026-09-01"}


FABRIKAM, CONTOSO = row("Fabrikam", "Senior Manager, Operations", 35), row("Contoso", "Technical Project Manager")


def inbox(*records, broken=False):  # Gmail as the scan reads it: one complete listing (or a broken one), records

    def listing(gmail, query, limit, **kw):
        if gmail.calls.append(query) or broken:
            raise GmailError("GMAIL_LISTING_INCOMPLETE")
        return list(gmail.messages)

    def record(gmail, mid):
        r = gmail.messages[mid]
        headers = {"from": f"{r['sender_name']} <{r['sender_address']}>", "subject": r["subject"]}
        return {"id": mid, "received_at": r["received"], "headers": headers, "body_text": r["body"], "thread": mid}

    return FakeGmail({"list_ids_complete": listing, "mail_record": record}, messages={r["id"]: r for r in records})


class BrokenOutlook:
    def __getattr__(self, name):
        raise mail.MailError("MAIL_OUTLOOK_LISTING_INCOMPLETE")


class OutcomeMail(unittest.TestCase):
    def read(self, message, roster=(["Fabrikam", "Senior Manager, Operations"],)):
        """What one mail is taken for: the row it settles, how sure, and whether it is that row's own contact."""
        mail = {**msg(), "subject": "Fabrikam", "body": REJECTION.partition(" at ")[0], **message}
        fields = ("company", "role", "applied_on", "event_start")
        pursuits = [{"key": r[0] + "|" + r[1], **dict(zip(fields, r, strict=False))} for r in roster]
        found, stats = outcomes.find([mail], pursuits)
        settled = [[k, v["kind"], v["match"], v["exact"]] for k, v in found.items()]
        return [settled, [k for k, n in stats.items() if n], list(outcomes.contacts([mail], pursuits))]

    def scan(self, stored, messages, outlook=(), live=True, roster=(FABRIKAM, CONTOSO)):
        """One scheduled scan: what it reports (or why it stopped) and the record it leaves."""
        store = Db()
        accepted = {"schema": 1, "taken_at": NOW.isoformat(), "accepted_at": NOW.isoformat(), "rows": list(roster)}
        snapshot.STORE.save_verified(store, snapshot.KEY, accepted, snapshot.fail)
        if stored:
            outcomes.STORE.save_verified(store, outcomes.KEY, {**accepted, "outcomes": {}} | stored, outcomes.fail)
        gmail = inbox(*[msg(id=str(i), body=REJECTION) | m for i, m in enumerate(messages or [])])
        if messages is None:
            gmail = inbox(broken=True)
        clients = {"broken": BrokenOutlook(), "empty": SimpleNamespace(messages=lambda *a, **k: [])}
        try:
            counts = outcomes.run(0, live, {}, gmail, [(n, clients.get(c)) for n, c in outlook], store, NOW)
        except outcomes.OutcomeError as error:
            return [str(error)]
        found, _, heard, unread = outcomes.load(store)
        kept = [[k, v["kind"], v["received"][:10]] for k, v in found.items()]
        return [{k: v for k, v in counts.items() if v}, kept, heard, unread, gmail.calls]

    def test_a_mail_settles_or_reaches_a_row_only_when_it_names_it_and_each_scan_keeps_what_was_accepted(self):
        case = lambda name, act, given, want: self.assertEqual(getattr(self, act)(*given), want)  # noqa: E731
        with contextlib.redirect_stdout(io.StringIO()):
            rows(self, example("hiring_cases", "mail"), case)

    def test_the_reader_keeps_only_sent_messages_and_their_subject(self):
        web, gmail = Http({"oauth2": {"access_token": "at"}, "/t1": example("hiring_gmail_thread")}), Gmail(*"isr")
        with mock.patch.object(urllib.request, "urlopen", web.urlopen):
            subjects = [subject for _, subject in gmail.thread_sent("t1")]
            self.assertEqual((subjects, "format=metadata" in web.asked[-1]), (["Re: Interview"], True))
            web.routes["/t1"] = {}
            self.assertRaises(GmailError, gmail.thread_sent, "t1")
