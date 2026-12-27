"""Outcome mail: matched to one pipeline row or none, direct contact, the twelve-hourly scan, Gmail's sent reader."""

import contextlib
import io
import json
import unittest
import urllib.request
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

from lifeos import run as entry
from lifeos.hiring import outcomes, snapshot
from lifeos.platform import db, mail, names
from lifeos.platform.gmail import Gmail, GmailError
from tests.lean import Db, Http, Mail, clock, example, make, rows

NOW = datetime(2026, 10, 13, 12, 0, tzinfo=ZoneInfo("America/Chicago"))
REJECTION = "Thank you for interviewing. Unfortunately we will not be moving forward with your candidacy at Fabrikam."


def msg(days_ago=3, **over):
    return make("hiring_mail", received=(NOW - timedelta(days=days_ago)).isoformat(), **over)


def row(company, role, days=14):
    key, event = "|".join(names.tokens(company)) + "|" + "|".join(sorted(names.tokens(role))), NOW - timedelta(days)
    return {"key": key, "company": company, "role": role, "event_start": event.isoformat(), "applied_on": "2026-09-01"}


FABRIKAM, CONTOSO = row("Fabrikam", "Senior Manager, Operations", 35), row("Contoso", "Technical Project Manager")
TWIN, EXAMPLE = row("Contoso", "Senior Program Manager"), row("Example", "Program Manager")


def inbox(*records, broken=False):  # Gmail as the scan reads it: one complete listing (or a broken one), records

    def listing(gmail, query, limit, **kw):
        if gmail.calls.append(query) or broken:
            raise GmailError("GMAIL_LISTING_INCOMPLETE")
        return list(gmail.messages)

    def record(gmail, mid):
        r = gmail.messages[mid]
        headers = {"from": f"{r['sender_name']} <{r['sender_address']}>", "subject": r["subject"]}
        return {"id": mid, "received_at": r["received"], "headers": headers, "body_text": r["body"], "thread": mid}

    return Mail({r["id"]: r for r in records}, list_ids_complete=listing, mail_record=record)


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

    def test_a_message_naming_two_pipeline_companies_or_two_unreadable_roles_is_never_guessed(self):
        def check(case, subject, extra, roster, keys):
            found, stats = outcomes.find([msg(subject=subject, body=REJECTION + extra)], roster)
            self.assertEqual((list(found), stats["ambiguous"]), (keys, 0 if keys else 1))

        cases = [
            ("two companies", "Fabrikam and Contoso", "", [FABRIKAM, CONTOSO], []),
            ("two roles", "Contoso application", "", [CONTOSO, TWIN], []),
            ("role named", "Contoso application", " Technical Project Manager.", [CONTOSO, TWIN], [CONTOSO["key"]]),
        ]
        rows(self, cases, check)

    def test_a_person_at_the_employer_writing_after_the_last_evidence_is_a_contact_and_the_newest_wins(self):
        person = {"subject": "Next steps", "sender_name": "Robin Vale", "sender_address": "robin.vale@example.com"}
        found = outcomes.contacts([msg(9, id="a", **person), msg(2, id="b", **person)], [EXAMPLE])
        self.assertEqual(found, {EXAMPLE["key"]: (NOW - timedelta(days=2)).astimezone(timezone.utc).isoformat()})

    def test_a_dry_run_an_empty_pipeline_or_a_source_left_unread_saves_nothing_and_prior_outcomes_stay(self):
        store, pipeline = Db(), {"schema": 1, "taken_at": NOW.isoformat(), "accepted_at": NOW.isoformat()}

        snapshot.STORE.save_verified(store, snapshot.KEY, {**pipeline, "rows": []}, snapshot.fail)
        found = {CONTOSO["key"]: {"kind": "REJECTED", "received": (NOW - timedelta(9)).isoformat(), "match": "role"}}
        record = {"schema": 1, "taken_at": NOW.isoformat(), "scanned_at": (NOW - timedelta(hours=30)).isoformat()}
        outcomes.STORE.save_verified(store, outcomes.KEY, {**record, "outcomes": found}, outcomes.fail)
        before = outcomes.STORE.load(store, outcomes.KEY)

        def check(case, live, gmail, outlook, code, want, error):
            with (
                mock.patch.object(db, "connect", store.connect),
                mock.patch.object(outcomes.Gmail, "from_env", lambda *a: gmail),
                mock.patch.object(mail, "outlook_accounts", lambda environ: outlook),
                clock(NOW, outcomes),
                contextlib.redirect_stdout(out := io.StringIO()),
                contextlib.redirect_stderr(err := io.StringIO()),
            ):
                got = entry.main(["hiring-outcomes", "--limit", "0", *live])  # as the schedule runs it
            counts = json.loads(next(t for t in out.getvalue().splitlines() if t.startswith("hiring-outcomes:"))[16:])
            self.assertEqual((got, {k: counts[k] for k in want}, err.getvalue().strip()), (code, want, error))
            stored, partial = outcomes.STORE.load(store, outcomes.KEY), case == "outlook unread"
            self.assertEqual(stored["outcomes"] if partial else stored, found if partial else before)  # kept as is
            self.assertEqual(gmail.calls == [], case == "empty pipeline")

        failed, live = "HIRING-OUTCOMES FAILED: OUTCOMES_DEGRADED_SOURCE_INCOMPLETE", ["--live"]
        unread = inbox(msg(body=REJECTION), broken=True)
        cases = [
            ("dry run", [], inbox(msg(subject="Fabrikam", body=REJECTION)), [], 0, {"matched": 1, "saved": 0}, ""),
            ("all unread", live, unread, [("work", None)], 1, {"status": "degraded", "saved": 0}, failed),
            ("outlook unread", live, inbox(), [("work", BrokenOutlook())], 0, {"status": "partial", "matched": 0}, ""),
            ("empty pipeline", live, inbox(), [], 0, {"status": "empty"}, ""),
        ]
        rows(self, cases[3:], check)  # first: the pipeline is empty until the compiler accepts its rows
        snapshot.STORE.save_verified(store, snapshot.KEY, {**pipeline, "rows": [FABRIKAM, CONTOSO]}, snapshot.fail)
        rows(self, cases[:3], check)

    def test_the_reader_keeps_only_sent_messages_and_their_subject(self):
        web, gmail = Http({"oauth2": {"access_token": "at"}, "/t1": example("hiring_gmail_thread")}), Gmail(*"isr")
        with mock.patch.object(urllib.request, "urlopen", web.urlopen):
            subjects = [subject for _, subject in gmail.thread_sent("t1")]
            self.assertEqual((subjects, "format=metadata" in web.asked[-1]), (["Re: Interview"], True))
            web.routes["/t1"] = {}
            self.assertRaises(GmailError, gmail.thread_sent, "t1")
