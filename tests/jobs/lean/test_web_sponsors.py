"""The UK sponsor register: which employers are on it, and the stage that loads it into v7_sponsors."""

import unittest
from datetime import datetime
from unittest import mock

from lifeos.jobs import sponsors
from lifeos.jobs.lanes import NEGATIVE, POSITIVE, UNRESOLVED
from lifeos.sources.discovery import sponsor_register as reg
from tests.lean import Db, Http, example, rows

NOW = datetime(2026, 11, 12, 20, 0)
REGISTER = example("sponsor_register")


def csv_text(lines):
    return "\n".join([REGISTER["header"], *lines]) + "\n"


class Dated(Db):
    """sqlite gives MAX() of a DATETIME column back as text; MySQL gives a datetime."""

    def cursor(self):
        cursor = super().cursor()
        fetchone = cursor.fetchone
        cursor.fetchone = lambda: tuple(
            datetime.fromisoformat(v) if isinstance(v, str) and v[:4].isdigit() else v for v in fetchone() or ()
        )
        return cursor


class Register(unittest.TestCase):
    def test_an_employer_is_on_off_or_unresolved(self):
        entries, why = reg.parse(csv_text(REGISTER["rows"]))
        self.assertIsNone(why)
        register = sponsors.Register(entries)
        rows(
            self,
            [
                ("Zentaro", register, POSITIVE),
                ("Acme Widgets Inc", register, POSITIVE),
                ("Downgraded Co", register, NEGATIVE),  # not on the Skilled Worker, A-rated register
                ("Quillbrook Recruitment", register, UNRESOLVED),  # an intermediary
                ("", register, UNRESOLVED),
                ("Zentaro", sponsors.Register([]), UNRESOLVED),  # no register loaded: Review, never NEGATIVE
            ],
            lambda company, register, want: self.assertEqual(register.state(company), want),
        )


class Stage(unittest.TestCase):
    def run_stage(self, target):
        names = [f"Qx{i:05d}z Ltd" for i in range(reg.MIN_ROWS + 25)]
        link = "https://assets.publishing.service.gov.uk/media/x/2026-11-01_Worker.csv"
        web = Http(
            {
                reg.PAGE: '{"details": {"attachments": [{"url": "%s"}]}}' % link,
                link: csv_text(f"{name},Leeds,,Worker (A rating),Skilled Worker" for name in names),
            }
        )
        db = Dated()
        db.insert("v7_sponsors", name_key="old sponsor", name="Old Sponsor Ltd", refreshed_at="2026-10-01 00:00:00")
        with mock.patch.multiple(reg.store, connect=db.connect, ensure_schema=lambda c: None):
            counts = target(40, True, now=NOW, fetcher=web.fetch, environ={})
        return counts, db.rows("v7_sponsors"), names

    def test_write_mode_through_the_contract_replaces_the_table_and_reports_the_same_counts(self):
        counts, saved, names = self.run_stage(reg.CONTRACT)
        self.assertEqual(counts, {"status": "OK", "sponsors": reg.MIN_ROWS + 25, "saved": True})
        self.assertEqual(sorted(r["name"] for r in saved), names)  # the old register is gone
        self.assertEqual({r["refreshed_at"] for r in saved}, {NOW})
        self.assertEqual(counts, self.run_stage(reg.run)[0])
