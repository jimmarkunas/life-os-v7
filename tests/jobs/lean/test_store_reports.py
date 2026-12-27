"""The private reports and read-only counts: the text goes to one private Notion page, the log gets counts and fixed
codes only, a keyed page is remembered by id, and every report run that is not live only reads."""

import contextlib
import io
import os
import unittest
from datetime import datetime
from unittest import mock

from lifeos.jobs import backlog, exclusions as ex, explain, funnel, private_report as pr, review
from lifeos.platform.notion import full_width, stored_pages
from tests.lean import Db, Notion, Rows, example, make, no_sleep, rows

HEADER, ROWS = ["company", "link"], [["ExampleCo", "https://example.com/1"], ["OtherCo", "https://example.com/2"]]


class Ledger(Notion):
    """Notion with the Job Ledger's page create (properties and blocks in one call)."""

    source = "ledger"

    def create(self, properties, blocks):
        body = {"parent": {"data_source_id": self.source}, "properties": properties, "children": blocks}
        return self.call("POST", "/pages", body)["id"]


class Reports(unittest.TestCase):
    def setUp(self):
        self.db, self.notion = Db(), Ledger()
        self.db.statements.clear()  # the schema it was built with
        self.enterContext(mock.patch.dict(os.environ, {"LIFEOS_NOTION_FULL_WIDTH_TEMPLATE": "e" * 32}))
        self.enterContext(no_sleep(full_width))  # the template's settle time
        self.enterContext(mock.patch.object(review.store, "ensure_schema", lambda connection: None))
        self.enterContext(mock.patch.object(review.store, "connect", self.db.connect))

    def job(self, job_id, fit=None, **cols):
        self.db.insert("v7_jobs", **make("jobs_row", id=job_id, dedupe_key=f"k{job_id}", **cols))
        if fit is not None:
            self.db.insert("v7_job_fit", **make("store_fit_row", job_id=job_id, **fit))

    def read_only(self):
        return all(statement.upper().startswith("SELECT") for statement in self.db.statements)

    def page(self):
        """The one page written: (its properties, its lines of text, its block types)."""
        (page,) = self.notion.pages.values()
        kids = [self.notion.blocks[k]["type"] for k in self.notion.kids[page["id"]]]
        return page["properties"], self.notion.text(page["id"]), kids

    # exclusions ------------------------------------------------------------------------------------------------------
    def excluded(self):
        for n, job in enumerate(example("store_reports", "exclusion_review"), 1):
            self.job(n, status="EXCLUDED_FIT", source="web:su-x", **job)

    def test_the_exclusion_run_only_selects_and_adds_the_floors_and_status_totals(self):
        self.excluded()
        report = ex.run(0, False, connect=self.db.connect)
        got = (report["floor"], report["near_miss_floor"], report["review_floor"], report["status_totals"])
        self.assertEqual((got, report["total"], self.read_only()), ((72, 68, 60, {"EXCLUDED_FIT": 4}), 4, True))

    def test_the_exclusion_report_splits_by_reason_band_and_source_with_counts_only(self):
        report = ex.tally(example("store_reports", "exclusion_tally"))
        self.assertEqual((report["total"], report["near_floor"]), (4, 1))
        self.assertEqual(report["by_reason"], {"lane_exclude": 1, "fit_exclude": 3})
        self.assertEqual(report["by_band"], {"72_plus": 1, "68_to_71": 1, "under_60": 1, "unscored": 1})
        self.assertEqual(report["by_band_and_reason"]["72_plus/lane_exclude"], 1)
        self.assertEqual(report["by_source"], {"web:su-a": 2, "web:su-b": 2})
        self.assertEqual(report["by_admission"]["exclude/pay_below_floor"], 1)
        self.assertEqual(report["high_score"], {"lane_exclude/pay_below_floor/none": 1})  # only the one at 72 or over

    def test_the_exclusion_review_text_goes_to_the_private_page_and_the_log_gets_counts_only(self):
        self.excluded()
        dry = ex.review(0, False, connect=self.db.connect, client=self.notion)
        self.assertEqual(dry, {"rows": 2, "page": "dry", "failed": 0, "why": {}})
        self.assertEqual((self.read_only(), self.notion.writes()), (True, []))
        report = ex.review(0, True, connect=self.db.connect, client=self.notion)
        self.assertEqual((report["rows"], report["page"]), (2, "new"))
        self.assertIn("ExampleCo", " ".join(self.page()[1]))  # the plaintext only ever went to Notion
        self.assertNotIn("ExampleCo", str(report))

    # private report --------------------------------------------------------------------------------------------------
    def test_a_keyed_report_is_remembered_by_page_id_and_left_alone_next_time(self):
        first = pr.publish(self.notion, "T", HEADER, ROWS, True, key="k", connect=self.db.connect)
        (page_id,) = [page["id"] for page in self.notion.pages.values()]
        self.assertEqual((first["page"], stored_pages.STORE.load(self.db, "k")["page_id"]), ("new", page_id))
        writes = len(self.notion.writes())
        second = pr.publish(self.notion, "T", HEADER, ROWS, True, key="k", connect=self.db.connect)
        self.assertEqual((second["page"], len(self.notion.writes())), ("present", writes))

    def test_a_notion_error_is_a_fixed_code(self):
        self.notion.fail = {"/pages": "NOTION_HTTP_500"}
        self.assertEqual(pr.publish(self.notion, "T", HEADER, ROWS, True)["why"], {"PRIVATE_REPORT_NOTION_FAILED": 1})

    # backlog ---------------------------------------------------------------------------------------------------------
    def test_a_backlog_dry_run_reads_only_and_a_live_run_writes_one_dated_page(self):
        now = datetime(2026, 10, 31, 7, 0)  # 2:00 AM CT
        for n, job in enumerate(example("store_reports", "backlog"), 1):
            self.job(n, **job)
        dry = backlog.run(0, False, connect=self.db.connect, client=self.notion, now=now)
        self.assertEqual((dry["total"], dry["page"], dry["failed"], dry["left_out"]), (5, "dry", 0, 0))
        self.assertEqual((self.read_only(), self.notion.writes()), (True, []))
        n = 100
        for status, source, count in example("store_reports", "backlog_released"):
            for _ in range(count):
                n += 1
                self.job(n, status=status, source=source, notion_page_id="p", recovered_at="2026-10-31 11:00:00")
        live = backlog.run(0, True, connect=self.db.connect, client=self.notion, now=now)
        self.assertEqual((live["page"], live["rows"], live["failed"]), ("new", 5, 0))
        properties, lines, kinds = self.page()
        self.assertEqual(
            properties["title"]["title"][0]["text"]["content"],
            "LIFE-212 Jobs backlog — Oct 31, 2026 02:00 AM CT — 5 not on the board",
        )
        self.assertEqual(kinds[:2], ["paragraph", "table"])
        for part in (
            "5 jobs are not on the Job Ledger yet",
            "1 · ready · waiting to publish",
            "LIFE-212 release: 43 jobs got their one retry",
            "32 · on the board (30 from LinkedIn)",
            "5 · bounced: excluded by the lane rules (5 from LinkedIn)",
            "4 · bounced: its retry failed (4 from LinkedIn)",
            "1 · bounced: same job already on the board (1 from LinkedIn)",
            "1 · still on its way (0 from LinkedIn)",
        ):
            self.assertIn(part, lines[0])
        self.assertEqual(live["release"][0], "32 · on the board (30 from LinkedIn)")

    # fit review ------------------------------------------------------------------------------------------------------
    def test_the_fit_review_log_carries_counts_only_and_a_short_or_missing_input_is_refused(self):
        for n, job in enumerate(example("store_reports", "fit_review"), 1):
            self.job(n, company="Examplecorp Ltd", source="web:su-examplecorp", **job)
        self.notion.meta["ledger"] = {"properties": {n: {"type": k} for n, k in review.ledger.REQUIRED.items()}}
        with mock.patch.object(review, "Client", lambda environ: self.notion):
            counts = review.run(0, True, environ={"REVIEW_COMPANY": "Examplecorp"})
        self.assertEqual((counts["matched"], counts["written"]), (2, True))
        self.assertNotIn("Senior Product Manager", repr(counts))
        self.assertIn("Senior Product Manager | London | Fit 55 | Fit 55 below 60", " ".join(self.page()[1]))
        refused = {"error": "REVIEW_COMPANY_missing_or_short"}
        rows(
            self,
            [("short", {"REVIEW_COMPANY": "ab"}), ("missing", {})],
            lambda name, environ: self.assertEqual(review.run(0, True, environ=environ), refused),
        )

    # explain and funnel ----------------------------------------------------------------------------------------------
    def test_explain_counts_and_open_lines_carry_codes_only_and_it_needs_a_company(self):
        out = explain.summarize([tuple(row) for row in example("store_reports", "explain")])
        self.assertEqual(out["by_status"], {"PUBLISHED": 1, "RESOLVED": 1, "HOLD": 1, "EXCLUDED_FIT": 1})
        self.assertEqual((out["open_total"], [j["status"] for j in out["open"]]), (2, ["RESOLVED", "HOLD"]))
        self.assertEqual(
            (out["open"][0]["why"], out["open"][1]["stop"], out["open"][1]["via"]), ("Fit N below N", "http_N", "lensa")
        )
        for job in out["open"]:
            self.assertEqual(len(job["h"]), 6)
            self.assertNotIn("examplecorp", str(job))
        self.assertEqual(explain.run(1, False, environ={}), {"error": "EXPLAIN_COMPANY_missing_or_short"})

    def test_the_funnel_only_reads_and_gives_each_source_a_verdict(self):
        database = Rows()
        with mock.patch.object(funnel.store, "connect", lambda: database), contextlib.redirect_stdout(io.StringIO()):
            funnel.run(0, False, now=datetime(2026, 10, 10, 12, 0))
        self.assertTrue(database.sql and all(sql.upper().startswith("SELECT") for sql, _ in database.sql))
        cases = (
            ("silent", {}),
            ("stuck_at_link", {"NEW": 5}),
            ("stuck_at_read", {"RESOLVED": 4, "EXCLUDED_FIT": 1}),
            ("found_none_published", {"EXCLUDED_FIT": 5}),
            ("flowing", {"EXCLUDED_FIT": 5, "PUBLISHED": 1}),
        )
        rows(self, cases, lambda verdict, counts: self.assertEqual(funnel.verdict(counts), verdict))
