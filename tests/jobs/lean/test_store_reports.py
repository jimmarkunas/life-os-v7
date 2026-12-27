"""The private reports: their text goes to one private Notion page, the log gets counts and fixed codes only, a keyed
page is remembered by id, and every report run that is not live only reads."""

import contextlib
import functools
import io
import json
import os
import unittest
from datetime import datetime, timedelta
from unittest import mock

from lifeos.jobs import backlog, explain, funnel, review
from lifeos.jobs import exclusions as ex
from lifeos.platform.notion import full_width
from tests.lean import Db, Ledger, Rows, example, make, no_sleep, rows

DRY, REFUSED = {"rows": 2, "page": "dry", "failed": 0, "why": {}}, {"error": "REVIEW_COMPANY_missing_or_short"}


def known(value):  # the parts of a report that say something: no zero, no empty value; a long list as its length
    if isinstance(value, list):
        return [known(v) for v in value] if len(value) < 20 else len(value)
    return {k: known(v) for k, v in value.items() if v} if isinstance(value, dict) else value


class Reports(unittest.TestCase):
    def setUp(self):
        self.db, self.notion = Db().serve(self, review.store), Ledger()
        self.db.statements.clear()  # the schema it was built with
        self.enterContext(mock.patch.dict(os.environ, {"LIFEOS_NOTION_FULL_WIDTH_TEMPLATE": "e" * 32}))
        self.enterContext(no_sleep(full_width))  # the template's settle time

    def seed(self, kind, **cols):
        for job in example("store_reports", kind):
            fit = job.pop("fit", None)
            n = self.db.job(**{**cols, **job})
            if fit is not None:
                self.db.insert("v7_job_fit", **make("store_fit_row", job_id=n, **fit))

    def read_only(self):
        return all(statement.upper().startswith("SELECT") for statement in self.db.statements)

    def page(self):
        """The one page written: (its properties, its lines of text, its block types)."""
        (page,) = self.notion.pages.values()
        kids = [self.notion.blocks[k]["type"] for k in self.notion.kids[page["id"]]]
        return page["properties"], self.notion.text(page["id"]), kids

    def told(self, report, jobs, given=None, live=True):
        """What one report counts, and the lines of the page it writes. Each job says how many `hours` ago it came."""
        now, given = datetime(2026, 10, 31, 12, 0), given or {}
        for job in jobs:
            fit, hours = job.pop("fit", None), job.pop("hours", 1)
            n = self.db.job(**{"first_seen": now - timedelta(hours=hours), "company": "Acme", "source": "dice", **job})
            if fit is not None:
                self.db.insert("v7_job_fit", **make("store_fit_row", job_id=n, **fit))
        runs = {
            "funnel": lambda: funnel.run(0, live, now=now),
            "review": lambda: review.run(0, live, environ={"REVIEW_COMPANY": "Acme", **given}),
            "backlog": lambda: backlog.run(0, live, connect=self.db.connect, client=self.notion, now=now),
            "excluded": lambda: ex.run(0, live, connect=self.db.connect),
            "excluded_review": lambda: ex.review(0, live, connect=self.db.connect, client=self.notion),
            "explain": lambda: explain.run(0, live, environ={"EXPLAIN_COMPANY": "Acme", **given}),
        }
        self.notion.fail = given.pop("fail", {})
        with mock.patch.object(review, "Client", lambda env: self.notion), contextlib.redirect_stdout(io.StringIO()):
            counts = runs[report]()
        lines = [f"{self.notion.blocks[k]['type'][:2]}: {t}" for k, t in self.written()]
        return [known(counts), lines]

    def written(self):
        """Every block under the pages made, with its text; a linked cell is shown in <>."""
        for ident, block in self.notion.blocks.items():
            body = block[block["type"]]
            cells = body.get("cells") or [body.get("rich_text") or []]
            shown = ["".join(p["text"]["content"] for p in cell)[:260] for cell in cells]
            links = [any(p["text"].get("link") for p in cell) for cell in cells]
            yield ident, " | ".join(f"<{t[:20]}>" if link else t for t, link in zip(shown, links, strict=True))

    def test_each_report_says_where_every_job_stands_and_why(self):
        def case(name, *given):
            self.setUp()
            self.assertEqual(json.loads(json.dumps(self.told(*given[:-1]))), given[-1])

        rows(self, example("store_reports", "told"), case)

    def test_the_exclusion_run_and_review_only_select_and_the_report_text_goes_to_the_private_page(self):
        self.seed("exclusion_review", status="EXCLUDED_FIT", source="web:su-x")
        report = ex.run(0, False, connect=self.db.connect)
        got = (report["floor"], report["near_miss_floor"], report["review_floor"], report["status_totals"])
        self.assertEqual((got, report["total"], self.read_only()), ((72, 68, 60, {"EXCLUDED_FIT": 4}), 4, True))
        dry = ex.review(0, False, connect=self.db.connect, client=self.notion)
        self.assertEqual((dry, self.read_only(), self.notion.writes()), (DRY, True, []))
        report = ex.review(0, True, connect=self.db.connect, client=self.notion)
        self.assertEqual((report["rows"], report["page"]), (2, "new"))
        self.assertIn("ExampleCo", " ".join(self.page()[1]))  # the plaintext only ever went to Notion
        self.assertNotIn("ExampleCo", str(report))
        tally, want = ex.tally(example("store_reports", "exclusion_tally")), example("store_reports", "tally_counts")
        self.assertEqual({key: functools.reduce(dict.get, key.split("."), tally) for key in want}, want)

    def test_the_fit_review_log_carries_counts_only_and_a_short_or_missing_input_is_refused(self):
        self.seed("fit_review", company="Examplecorp Ltd", source="web:su-examplecorp")
        with mock.patch.object(review, "Client", lambda environ: self.notion):
            counts = review.run(0, True, environ={"REVIEW_COMPANY": "Examplecorp"})
            self.assertEqual((counts["matched"], counts["written"]), (2, True))
            self.assertNotIn("Senior Product Manager", repr(counts))
            self.assertIn("Senior Product Manager | London | Fit 55 | Fit 55 below 60", " ".join(self.page()[1]))
            refused = lambda name, environ: self.assertEqual(review.run(0, True, environ=environ), REFUSED)  # noqa: E731
            rows(self, [("short", {"REVIEW_COMPANY": "ab"}), ("missing", {})], refused)

    def test_explain_counts_and_open_lines_carry_codes_only_and_it_needs_a_company(self):
        out = explain.summarize([tuple(row) for row in example("store_reports", "explain")])
        self.assertEqual(out["by_status"], {"PUBLISHED": 1, "RESOLVED": 1, "HOLD": 1, "EXCLUDED_FIT": 1})
        self.assertEqual((out["open_total"], [j["status"] for j in out["open"]]), (2, ["RESOLVED", "HOLD"]))
        got = (out["open"][0]["why"], out["open"][1]["stop"], out["open"][1]["via"])
        self.assertEqual(got, ("Fit N below N", "http_N", "lensa"))
        self.assertEqual([(len(j["h"]), "examplecorp" in str(j)) for j in out["open"]], [(6, False)] * 2)
        self.assertEqual(explain.run(1, False, environ={}), {"error": "EXPLAIN_COMPANY_missing_or_short"})

    def test_the_funnel_only_reads_and_gives_each_source_a_verdict(self):
        database = Rows()
        with mock.patch.object(funnel.store, "connect", lambda: database), contextlib.redirect_stdout(io.StringIO()):
            funnel.run(0, False, now=datetime(2026, 10, 10, 12, 0))
        self.assertTrue(database.sql and all(sql.upper().startswith("SELECT") for sql, _ in database.sql))
