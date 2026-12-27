"""The Hiring Pipeline: the compiler's holds and retired pages, the floating region other writers protect, and the
hourly stage reading the Ledger, the pipeline pages and the outcome-mail record into one saved snapshot.
"""

import unittest
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from lifeos.hiring import compile as C, models as M, outcomes, render, snapshot
from lifeos.platform import router
from lifeos.platform.notion import report_region as R
from lifeos.sources.pipeline import hiring as stage
from tests.hiring.lean.ledger import SIBLING, TARGET, Ledger, Store, pipeline
from tests.lean import Notion, make

NOW = datetime(2026, 10, 6, 14, 0, tzinfo=ZoneInfo("America/Chicago"))
OK = {"ledger": True, "parents": True, "calendar": True}
PAUSED = M.hold_line(M.PAUSED, "2026-10-05T19:00:00-05:00", "0123456789abcdef")
EVENT = {"id": "e1", "title": "Interview Acme", "start": "2026-10-08T10:00:00-05:00"}


def applied(**over):
    return make("hiring_applied_row", **over)


def held(hand=(PAUSED,), **over):
    return {**applied(**over), "id": TARGET, "hand": hand}


def compiled(rows, parents=(), events=(), prior=None, now=NOW):
    return C.compile_rows(list(rows), list(parents), list(events), prior, OK, now)


def cells(row, now=NOW):
    return [text for text, _ in render.row_cells(row, now)]


class Holds(unittest.TestCase):
    def test_a_cleared_hold_stays_cleared_after_its_evidence_leaves_the_window_until_jim_sets_a_new_one(self):
        first = compiled([held()], events=[{**EVENT, "updated": "2026-10-06T09:00:00-05:00"}])
        later = NOW + timedelta(days=40)
        again = compiled([held()], prior=first, now=later)["rows"][0]
        self.assertNotIn("hold", again)
        self.assertNotIn("cleared", cells(again, later)[2])  # the note shows for a week only
        fresh = held((M.hold_line(M.PAUSED, "2026-11-10T09:00:00-06:00", "e" * 16),))
        self.assertEqual(compiled([fresh], prior=first, now=later)["rows"][0]["hold"]["state"], M.PAUSED)

    def test_two_ledger_rows_for_one_pursuit_carry_no_hold(self):
        got = compiled([held(), {**applied(), "id": SIBLING}])
        self.assertNotIn("hold", got["rows"][0])


class RetiredPages(unittest.TestCase):
    def test_a_retired_page_closes_the_pursuit_it_names_and_only_that_one(self):
        rows = [applied(company="Fabrikam", role=r) for r in ("Senior Manager", "Director")]
        retired = {"id": "r1", "company": "Fabrikam", "role": "Senior Manager", "rounds": 1, "retired": True}
        got = compiled(rows + [applied(role="PM")], [retired])
        self.assertEqual(
            sorted((r["company"], r["role"]) for r in got["rows"]), [("Acme", "PM"), ("Fabrikam", "Director")]
        )
        self.assertEqual(got["closed"], 1)


class ProtectedRegion(unittest.TestCase):
    HEADING, TABLE, JIRA = "0" * 28 + "a001", "0" * 28 + "a003", "0" * 28 + "a004"

    def test_other_writers_digest_the_hiring_region_and_notice_a_change_to_it(self):
        notion = Notion()
        right = notion.block(notion.block(notion.page(), "column_list"), "column")
        heading = notion.block(right, "heading_3", M.TITLE, block_id=self.HEADING)
        table = notion.block(right, "table", block_id=self.TABLE, table_width=4)
        cell = lambda text: [{"plain_text": text, "text": {"content": text}}]  # noqa: E731
        notion.block(table, "table_row", cells=[cell(h) for h in M.HEADERS])
        row = notion.block(table, "table_row", cells=[cell("old 0"), cell("s"), cell("a"), cell("Needs Notes")])
        jira = notion.block(right, "callout", block_id=self.JIRA)
        notion.block(jira, "heading_3", "JIRA Execution")
        after = notion.block(notion.block(right, "callout"), "heading_3", "Clients & Projects")
        ids = {router.JIRA_REGION: self.JIRA, router.HIRING_REGION: self.HEADING}

        def digest():
            return R.protected(notion, ids, RuntimeError)

        before = digest()
        self.assertEqual(set(before), set(ids))
        self.assertTrue(router.protected_intact("v7-mail-alerts", before, digest()))
        notion.blocks[row]["table_row"]["cells"][0][0]["plain_text"] = "edited"
        self.assertFalse(router.protected_intact("v7-mail-alerts", before, digest()))
        before = digest()
        notion.blocks[after]["heading_3"]["rich_text"] = cell("the block after the table is not part of the region")
        self.assertTrue(router.protected_intact("v7-mail-alerts", before, digest()))
        notion.blocks[heading]["heading_3"]["rich_text"] = cell("another heading")
        self.assertFalse(router.protected_intact("v7-mail-alerts", before, digest()))


class Calendar:
    def list_events(self, *window, **kw):
        return []


class HourlyStage(unittest.TestCase):
    """The stage end to end: the Ledger and the pipeline pages in Notion, the snapshot and outcome mail in the
    database."""

    KEY = "acme|manager|program|senior"
    FOUND = {KEY: {"kind": "REJECTED", "received": (NOW - timedelta(days=1)).isoformat(), "match": "role"}}

    def setUp(self):
        self.notion, self.db = Ledger(), Store()
        self.notion.row(TARGET, company="Acme", role="Senior Program Manager")
        self.root, _ = pipeline(self.notion, "Acme — Senior Program Manager")

    def outcome_mail(self, found, hours_ago, unread=()):
        scanned = (NOW - timedelta(hours=hours_ago)).astimezone(timezone.utc).isoformat()
        record = {"schema": 1, "taken_at": scanned, "scanned_at": scanned, "outcomes": found, "unread": list(unread)}
        outcomes.STORE.save_verified(self.db, outcomes.KEY, record, outcomes.fail)

    def hourly(self):
        environ = {"HIRING_PIPELINE_PAGE_ID": self.root, "HIRING_AUTO_CLOSE": "off"}
        return stage.run(0, True, environ, self.notion, self.notion, Calendar(), self.db, None, NOW)

    def test_the_ledger_is_only_ever_read_and_the_applied_state_is_never_written(self):
        self.outcome_mail(self.FOUND, 2)
        counts = self.hourly()
        self.assertEqual((counts["applied"], counts["mail_outcomes"], counts["saved"]), (1, 1, 1))
        self.assertEqual(self.notion.writes(), [])

    def test_a_pipeline_with_no_accepted_state_yet_is_not_degraded_by_a_scan_that_has_nothing_to_look_for(self):
        self.assertEqual(self.hourly()["status"], "fresh")

    def test_an_old_partial_record_is_both_partial_and_stale(self):
        self.outcome_mail({}, 2)
        self.hourly()  # a first fresh run saves the accepted state
        self.assertEqual(len(self.db.rows(snapshot.STORE.table)), 1)
        self.outcome_mail(self.FOUND, 19, unread=["Outlook work"])
        self.assertEqual(self.hourly()["reasons"], ["OUTCOME_MAIL_PARTIAL", "OUTCOME_MAIL_STALE"])


if __name__ == "__main__":
    unittest.main()
