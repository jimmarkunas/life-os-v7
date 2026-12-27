"""The Cloud Fit backlog batch: a named target page that is refused says why, and a page a human may be pursuing
keeps its Ledger row after a cloud exclusion. Built on the Cloud Fit batch harness (tests.jobs.fit.test_backlog):
the real store, stage and audit, with only the Oracle endpoint, the profile and the Notion page reads stood in.
"""

from tests.jobs.fit.test_backlog import ENV, Batch, Endpoint, cloud, measured

PAGE = "00000000-0000-0000-0000-000000000008"  # an invented id in the Ledger's dashed form


class Backlog(Batch):
    def test_the_refusal_names_the_first_predicate_the_target_fails(self):
        self.titled(1, "Program Manager A", status="PUBLISHED", page=PAGE)
        for change, why in (  # each change adds to the last: the reason is the earliest predicate that fails
            ("UPDATE v7_job_descriptions SET source_kind='title_only' WHERE job_id=1", "SOURCE_TITLE_ONLY"),
            ("UPDATE v7_job_fit SET exclusion='private' WHERE job_id=1", "EXCLUDED"),
            ("UPDATE v7_job_fit SET admission='EXCLUDE' WHERE job_id=1", "ADMISSION_EXCLUDE"),
            ("UPDATE v7_jobs SET status='CLOSED' WHERE id=1", "STATUS_CLOSED"),
        ):
            self.db.raw.execute(change)
            counts = self.batch(5, Endpoint(measured), environ={**ENV, "V7_CLOUD_FIT_BACKLOG_PAGE": PAGE})
            self.assertEqual((counts["cloud_calls"], counts["backlog_target_reason"]), (0, why), change)
        self.assertEqual(cloud.target_reason([("PUBLISHED", "ADMIT", 1, 0, None, "ats_api")] * 2), "AMBIGUOUS")
        self.assertEqual(cloud.target_reason([("PUBLISHED", None, 1, 1, None, None)]), "NOT_SCORED")

    def test_a_page_a_human_may_be_pursuing_keeps_its_page_after_a_cloud_exclusion(self):
        self.titled(1, "Program Manager A", status="PUBLISHED", page="page-1")
        self.batch(5, Endpoint(lambda data: measured(data, score=41)))
        audited, trashed = self.audit(lambda client, page_id, company, title, opportunities=(): "saturn_decision")
        self.assertEqual((trashed, audited["protected"]), ([], {"saturn_decision": 1}))
        got = self.db.raw.execute("SELECT status, notion_page_id FROM v7_jobs WHERE id=1").fetchone()
        self.assertEqual(got, ("PUBLISHED", "page-1"))
