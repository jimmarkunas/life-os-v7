"""The human-state guard and the audit: nothing is trashed while a human pursuit may exist, a page already in the
trash counts as trashed, and an aggregator page repeating an ATS vacancy goes, whichever came first."""

import datetime as dt
import unittest
from unittest import mock

from lifeos.jobs import audit, guard, hiring_pipeline as hp, ledger
from tests.lean import Db, Notion, make, props, rows

UNTOUCHED = {"Applied": False, "Applied On": {"type": "date", "date": None}, "Saturn Decision": ("select", None)}
OPP = [hp.Opportunity("o1", "Acme — Program Manager", hp.ACTIVE, 0, "Acme", "Program Manager")]
LINKEDIN = "https://www.linkedin.com/jobs/view/4482175447"
WORKDAY = "https://example.wd12.myworkdayjobs.com/northwind/job/Chicago-IL/Project-Manager---Advanced_JR102945"
TITLE = ("Northwind Technology", "Project Manager - Advanced")


class Guard(unittest.TestCase):
    def test_each_human_state_protects(self):
        cases = (
            ("applied", {"Applied": True}, "X", "Y", "applied"),
            ("applied on", {"Applied On": dt.date(2026, 9, 1)}, "X", "Y", "applied_on"),
            ("saturn decision", {"Saturn Decision": ("select", "Pursue")}, "X", "Y", "saturn_decision"),
            ("hiring pipeline", {}, "Acme Inc", "Programme Manager", "hiring_pipeline"),
        )

        def case(name, human, company, title, reason):
            notion = Notion()
            notion.page("p", **props(**{**UNTOUCHED, **human}))
            self.assertEqual(guard.protection(notion, "p", company, title, OPP), reason)

        rows(self, cases, case)


class Ledger(Notion):
    source = "ledger"

    def __init__(self):
        super().__init__()
        self.meta["ledger"] = {"properties": {name: {"type": kind} for name, kind in ledger.REQUIRED.items()}}


class Audit(unittest.TestCase):
    def setUp(self):
        self.db, self.notion = Db(), Ledger()
        self.enterContext(mock.patch.object(audit.store, "connect", self.db.connect))
        self.enterContext(mock.patch.object(audit.store, "ensure_schema", lambda connection: None))
        self.enterContext(mock.patch.object(audit.notion_adapter, "Client", lambda environ=None: self.notion))

    def published(self, job_id, url, company="Co", title="Program Manager", fit=None, **cols):
        """A sound published job on page p<id> (its link and description pass every guard)."""
        self.db.insert(
            "v7_jobs",
            **make(
                "jobs_row",
                id=job_id,
                dedupe_key=f"k{job_id}",
                status="PUBLISHED",
                notion_page_id=f"p{job_id}",
                final_apply_url=url,
                company=company,
                title=title,
                **cols,
            ),
        )
        self.db.insert("v7_job_descriptions", **make("store_description_row", job_id=job_id))
        if fit:
            self.db.insert("v7_job_fit", **make("store_fit_row", job_id=job_id, **fit))

    def test_a_page_already_in_the_trash_counts_as_trashed_and_the_row_is_cleared(self):
        self.published(1, "https://careers.example.com/jobs/1", fit={"admission": "EXCLUDE"})
        self.notion.pages[self.notion.page("p1", **props(**UNTOUCHED))]["in_trash"] = True
        self.notion.fail = {"/pages/p1": "NOTION_HTTP_400"}  # a trashed page refuses every write
        counts = audit.run(100, True, environ={"V7_FIT_GATE": "true"})
        self.assertEqual((counts["trash_errors"], counts.get("already_trashed"), counts["excluded_cleared"]), (0, 1, 1))
        row = self.db.rows("v7_jobs")[0]
        self.assertEqual((row["status"], row["notion_page_id"]), ("EXCLUDED_FIT", None))

    def test_an_aggregator_page_at_an_ats_vacancys_place_goes_whichever_came_first(self):
        pages = [(1, "PUBLISHED", LINKEDIN, "p1", None, *TITLE), (2, "PUBLISHED", WORKDAY, "p2", None, *TITLE)]
        group = {("northwind technology", "project manager advanced"): pages}
        cases = (
            ("the aggregator page came first", {1: "Chicago, IL", 2: "Remote / Enterprise Software"}, set(), [(1, 2)]),
            ("another place", {1: "Austin, TX", 2: "Remote"}, set(), []),
            ("no place to match", {1: "Remote", 2: "Remote"}, set(), []),
            ("the ATS page is going", {1: "Chicago, IL"}, {2}, []),
            ("the aggregator page is going", {1: "Chicago, IL"}, {1}, []),
        )
        rows(
            self,
            cases,
            lambda name, places, going, want: self.assertEqual(
                [(r[0], twin) for r, twin in audit.twins(group, places, going)], want
            ),
        )
        self.published(1, LINKEDIN, *TITLE, location_text="Chicago, IL")
        self.published(2, WORKDAY, *TITLE, location_text="Remote")
        counts = audit.run(100, False, environ={})
        self.assertEqual((counts["by_reason"], counts["failed"]), ({"duplicate_page": 1}, 1))
