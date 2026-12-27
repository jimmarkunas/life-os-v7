"""Publishing to the Job Ledger: the Ledger's Apply URLs are read once, so a second run reads none and changes
nothing; and the read-back fails a page whose link or body marker is not what was sent."""

import unittest
from unittest import mock

from lifeos.jobs import ledger, publish, readback
from tests.lean import Db, Notion, make, props

URL = "https://boards.example.com/a/1"


class Ledger(Notion):
    source = "ledger"

    def __init__(self):
        super().__init__()
        self.meta["ledger"] = {"properties": {name: {"type": kind} for name, kind in ledger.REQUIRED.items()}}

    @property
    def calls(self):
        return len(self.log)

    def scans(self):
        """The Apply URL scans: Ledger queries with no filter."""
        return [body for verb, path, body in self.log if path.endswith("/query") and "filter" not in (body or {})]


class Publish(unittest.TestCase):
    def setUp(self):
        self.db, self.notion = Db(), Ledger()
        self.enterContext(mock.patch.object(publish.store, "connect", self.db.connect))
        self.enterContext(mock.patch.object(publish.store, "ensure_schema", lambda connection: None))
        self.enterContext(mock.patch.object(publish, "Client", lambda environ: self.notion))

    def job(self, job_id, url, **cols):
        self.db.insert("v7_jobs", **make("jobs_row", id=job_id, dedupe_key=f"k{job_id}", final_apply_url=url, **cols))
        self.db.insert("v7_job_fit", **make("store_fit_row", job_id=job_id))

    def states(self):
        return {r["id"]: r["status"] for r in self.db.rows("v7_jobs")}

    def test_a_second_run_reads_no_ledger_urls_and_changes_nothing(self):
        on_ledger = "https://careers.example.com/jobs/director-ta"
        self.notion.page("old", source="ledger", **props(**{"Apply URL": ("url", on_ledger), "Stable Job Key": "k0"}))
        for job_id, url in ((1, on_ledger), (2, "https://careers.example.com/jobs/other")):
            self.job(job_id, url, status="DUPLICATE", unresolved_reason="in_ledger")
        first = publish.run(0, True, {"V7_FIT_GATE": "true"})
        self.assertEqual((first["seeded"], first["released"], self.states()), (1, 1, {1: "DUPLICATE", 2: "READY"}))
        scans, urls = len(self.notion.scans()), self.db.rows("v7_ledger_urls")
        again = publish.run(0, True, {"V7_FIT_GATE": "true"})
        self.assertEqual((again["seeded"], again.get("released", 0)), (0, 0))
        self.assertEqual((len(self.notion.scans()), self.db.rows("v7_ledger_urls")), (scans, urls))
        changed = [entry for entry in self.notion.writes() if not entry[1].endswith("/query")]
        self.assertEqual((self.states(), changed), ({1: "DUPLICATE", 2: "READY"}, []))

    def test_a_wrong_url_or_a_missing_body_marker_fails_the_page(self):
        for job_id, page, url, marker in ((1, "page1", "https://wrong.example/x", True), (2, "page2", URL, False)):
            self.job(job_id, URL, status="PUBLISHED", notion_page_id=page)
            self.notion.page(
                page,
                source="ledger",
                **props(
                    "Product Manager",
                    title_name="Job",
                    **{"Stable Job Key": f"k{job_id}", "Apply URL": ("url", url), "LIFE OS Fit": 80},
                ),
            )
            self.notion.block(page, "paragraph", f"v7-jd:1 | key=k{job_id}" if marker else "something else")
            self.notion.block(page, "paragraph", "Summary")
        counts = readback.run(self.notion, True)
        self.assertEqual(counts["why"], {"url_mismatch": 1, "no_description": 1})
        self.assertEqual([r["verified_at"] for r in self.db.rows("v7_jobs")], [None, None])
