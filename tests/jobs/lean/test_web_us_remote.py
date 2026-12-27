"""The US Remote lane: what the employer-board pass stores, and the audit that removes a second Ledger page for one
vacancy only when identity is shown and no human is pursuing it.
"""

import unittest
from datetime import date, datetime, timedelta
from unittest import mock

from lifeos.jobs import audit, enrich, guard, ledger, store
from lifeos.sources.web import boards, lister
from tests.lean import Db, Http, Notion, example, make, props

TITLE = "Senior Technical Program Manager"
REQ = "https://boards.greenhouse.io/acme/jobs/"


class Stores(unittest.TestCase):
    def setUp(self):
        self.db = Db()
        for patch in (
            mock.patch.object(store, "connect", self.db.connect),
            mock.patch.object(store, "ensure_schema", lambda c: None),
        ):
            patch.start()
            self.addCleanup(patch.stop)


class BoardPass(Stores):
    def test_an_irrelevant_profession_is_never_stored(self):
        data = example("us_remote_board")
        jobs = [{**job, "posted": date.today() - timedelta(days=2)} for job in data["jobs"]]
        listing = lambda source: lister.Listing(lister.COMPLETE, jobs)  # noqa: E731
        now = datetime.now().replace(microsecond=0)
        with mock.patch.object(enrich, "fetch", Http().fetch):
            boards.backfill(
                40, True, now, lister_fn=listing, sources=[data["board"]], environ={"BOARDS_BACKFILL": "on"}
            )
            boards.run(40, True, now, lister_fn=listing, sources=[data["board"]], environ={})
        self.assertEqual([r["source_url"] for r in self.db.rows("v7_jobs")], [REQ + "7001"])  # the engineer is not


class Audit(Stores):
    def setUp(self):
        super().setUp()
        self.notion, self.n = Notion(), 0
        self.notion.source = "ledger"
        self.notion.meta["ledger"] = {"properties": {n: {"type": t} for n, t in ledger.REQUIRED.items()}}
        for ident in ("8001", "8002", "8003"):  # three requisitions with one company and title
            self.published(REQ + ident, "p" + ident, place="Remote - US")

    def published(self, url, page_id, source="web:gh-acme", place=None, applied=False):
        self.n += 1
        self.db.insert(
            "v7_jobs",
            **make(
                "jobs_row",
                id=self.n,
                dedupe_key=url,
                status="PUBLISHED",
                source=source,
                source_url=url,
                final_apply_url=url,
                notion_page_id=page_id,
                location_text=place,
                lane="US Remote",
            ),
        )
        self.db.insert(
            "v7_job_descriptions",
            job_id=self.n,
            source_kind="ats",
            full_text=example("resolve_web", "pm_description"),
            fingerprint="f" * 64,
            fetched_at="2026-12-01 00:00:00",
        )
        blank = {"Applied On": ("date", None), "Saturn Decision": ("select", None)}
        self.notion.page(page_id, source="ledger", **props(TITLE, title_name="Job", Applied=applied, **blank))

    def audit(self):
        with mock.patch.object(audit.notion_adapter, "Client", lambda environ: self.notion):
            counts = audit.run(500, True, {"V7_FIT_GATE": "true"})
        return counts, [page_id for page_id, page in self.notion.pages.items() if page["in_trash"]]

    def status(self, url):
        (row,) = self.db.rows("v7_jobs", "dedupe_key=?", url)
        return row["status"], row["unresolved_reason"]

    def test_a_second_page_for_one_vacancy_is_trashed_unless_a_human_is_pursuing_it(self):
        self.published("https://www.acme.example/careers?gh_jid=8002", "dup0")
        self.published("https://job-boards.greenhouse.io/acme/jobs/8002?gh_src=x", "dup1", applied=True)
        counts, trashed = self.audit()
        self.assertEqual((trashed, counts["protected"].get("applied")), (["dup0"], 1))  # the pursued page stays
        self.assertEqual(self.status("https://www.acme.example/careers?gh_jid=8002"), ("DUPLICATE", "same_opening"))
        self.assertEqual(self.status(REQ + "8002")[0], "PUBLISHED")  # the first page is never the one that goes

    def test_an_unknown_or_one_sided_identity_is_never_trashed(self):
        url = "https://www.linkedin.com/jobs/view/4455667788"  # same company and title, no vacancy id on this link
        self.published(url, "li", source="linkedin-alerts")
        counts, trashed = self.audit()
        self.assertEqual((counts["by_reason"].get("duplicate_page", 0), trashed), (0, []))
        del self.notion.pages["li"]["properties"]["Saturn Decision"]
        self.assertEqual(guard.protection(self.notion, "li", "Acme", TITLE), guard.UNREADABLE)
