"""Fit sync puts the stored Fit on published pages: a page in the trash is not a failure, Notion errors stop after
three, and an empty Role is filled from the job's own title."""

import unittest
from unittest import mock

from lifeos.jobs import fit_sync
from tests.lean import Db, Notion, make, props, rows


class Ledger(Notion):
    source = "ledger"


class FitSync(unittest.TestCase):
    def setUp(self):
        self.db, self.notion = Db(), Ledger()
        self.enterContext(mock.patch.object(fit_sync.store, "connect", lambda: self.db.connect()))

    def due(self, job_id, page, title="Product Owner (UX)"):
        """A published job on `page` whose stored score was never synced."""
        self.db.insert(
            "v7_jobs",
            **make(
                "jobs_row", id=job_id, dedupe_key=f"k{job_id}", status="PUBLISHED", notion_page_id=page, title=title
            ),
        )
        self.db.insert("v7_job_fit", **make("store_fit_row", job_id=job_id))

    def synced(self):
        return {r["id"]: r["fit_synced_at"] is not None for r in self.db.rows("v7_jobs")}

    def test_notion_errors_stop_after_three(self):
        for n in range(1, 6):
            self.due(n, f"p{n}")
            self.notion.page(f"p{n}")
        self.notion.fail = {"/pages/": "NOTION_HTTP_500"}
        counts = fit_sync.run(self.notion, True)
        self.assertEqual((counts["failed"], counts["synced"], counts["failed_why"]), (3, 0, "NOTION_HTTP_500"))
        self.assertEqual(len([w for w in self.notion.writes() if w[1].startswith("/pages/")]), 3)
        self.assertEqual(set(self.synced().values()), {False})

    def test_a_refused_write_is_a_failure_unless_the_page_is_in_the_trash(self):
        cases = (
            ("in the trash", {"in_trash": True}, 0, 1, None, True),
            ("unreadable", None, 1, None, "unreadable", False),
        )

        def case(name, page, failed, gone, state, marked):
            self.db, self.notion = Db(), Ledger()
            self.due(1, "p1")
            if page:  # else Notion cannot read the page at all
                self.notion.pages[self.notion.page("p1")].update(page)
            self.notion.fail = {"/pages/p1": "NOTION_HTTP_400"}
            counts = fit_sync.run(self.notion, True, gated=True)
            self.assertEqual((counts["failed"], counts["synced"], counts.get("page_gone")), (failed, 0, gone))
            self.assertEqual((counts.get("failed_page"), "failed_why" in counts), (state, bool(failed)))
            self.assertEqual(self.synced(), {1: marked})  # a gone page is marked, so it is not asked again

        rows(self, cases, case)

    def test_a_scored_legacy_row_with_an_empty_role_is_filled_from_the_job_title(self):
        self.due(2, "page2", title="Credit Product Manager")
        self.notion.page("page2", source="ledger", **props(**{"Stable Job Key": "k2", "Role": None}))
        counts = fit_sync.backfill_roles(self.notion, True)
        self.assertEqual((counts["role_due"], counts["role_filled"], counts["role_failed"]), (1, 1, 0))
        role = self.notion.pages["page2"]["properties"]["Role"]["rich_text"][0]["text"]["content"]
        self.assertEqual(role, "Credit Product Manager")
        self.assertEqual(
            [sorted(body["properties"]) for verb, _, body in self.notion.writes() if verb == "PATCH"], [["Role"]]
        )
