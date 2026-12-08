import json
import unittest
from datetime import date

from lifeos.dcc import security_section as sec
from lifeos.dcc import weekly_review as wr
from lifeos.jobs.security_audit import CHECKS
from lifeos.platform import security_checks

STATUS = {"credential_exposure": "UNVERIFIED", "dependency_advisories": "FAIL", "agent_operations": "PASS"}


def row(name, status=None, code="OK", counts=None):
    return {
        "check": name,
        "status": status or STATUS.get(name, "UNVERIFIED"),
        "code": code,
        "counts": counts or {"files_scanned": 3},
    }


def log(rows=None, summary=True, noise=True):
    rows = rows if rows is not None else [row(n) for n in CHECKS]
    lines = ["2026-12-07T14:20:01.1234567Z ##[group]Run python -m lifeos.run safety-security-audit" if noise else ""]
    lines += ["2026-12-07T14:20:02.0000000Z " + security_checks.encode(r) for r in rows]
    if summary:
        lines.append(
            "2026-12-07T14:20:03.0000000Z "
            + security_checks.encode({"as_of": "2026-12-07T14:20:00+00:00", "summary": {"FAIL": 1}})
        )
    return "\n".join(lines)


class Parse(unittest.TestCase):
    def test_nine_valid_rows_and_the_summary_are_read_in_check_order(self):
        out = sec.parse(log())
        self.assertEqual([r["check"] for r in out["rows"]], list(CHECKS))
        self.assertEqual(out["as_of"], "2026-12-07T14:20:00+00:00")

    def test_anything_short_duplicated_or_malformed_is_none_never_a_partial_section(self):
        full = [row(n) for n in CHECKS]
        self.assertIsNone(sec.parse(log(full[:-1])))
        self.assertIsNone(sec.parse(log(full + [row("host_drift")])))
        self.assertIsNone(sec.parse(log(full, summary=False)))
        self.assertIsNone(sec.parse(log([dict(r, status="GREEN") if i == 0 else r for i, r in enumerate(full)])))
        self.assertIsNone(sec.parse(log([dict(r, code="free text") if i == 0 else r for i, r in enumerate(full)])))
        self.assertIsNone(
            sec.parse(log([dict(r, counts={"x": "s3cret"}) if i == 0 else r for i, r in enumerate(full)]))
        )
        self.assertIsNone(sec.parse(log([dict(r, check="made_up") if i == 0 else r for i, r in enumerate(full)])))
        self.assertIsNone(sec.parse(""))


class Lines(unittest.TestCase):
    def test_a_section_says_counts_and_what_unverified_means(self):
        head, rows = sec.lines(sec.parse(log()), "Dec 7")
        self.assertIn("1 PASS, 1 FAIL, 7 UNVERIFIED", head)
        self.assertIn("not a pass", head)
        self.assertEqual(len(rows), 9)
        self.assertTrue(rows[1].startswith("dependency_advisories: FAIL (OK)"))

    def test_an_unreadable_run_reports_nine_unverified_rows_never_green(self):
        head, rows = sec.lines(None, "Dec 7")
        self.assertIn("UNVERIFIED", head)
        self.assertEqual([r.split(":")[0] for r in rows], list(CHECKS))
        self.assertTrue(all("UNVERIFIED" in r for r in rows))

    def test_exceptions_are_routed_once_per_week_a_fail_each_and_one_line_for_the_unverified(self):
        items = sec.queue_items(sec.parse(log()))
        self.assertEqual(sum("FAIL" in text for _, text in items), 1)
        self.assertEqual(sum("UNVERIFIED" in text for _, text in items), 1)
        self.assertTrue(all(group == "System Maintenance" for group, _ in items))
        self.assertEqual(items, sec.queue_items(sec.parse(log())))  # the same week gives the same lines: no duplicates
        self.assertEqual(len(sec.queue_items(None)), 1)


class Read(unittest.TestCase):
    ENV = {"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "t"}

    class Reply:
        def __init__(self, doc):
            self.doc = doc

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return self.doc if isinstance(self.doc, bytes) else json.dumps(self.doc).encode()

    def opener(self, runs):
        def go(request, timeout=0):
            url = request.full_url
            if "/runs?" in url:
                return self.Reply({"workflow_runs": runs})
            if url.endswith("/jobs?per_page=10"):
                return self.Reply({"jobs": [{"name": "other", "id": 1}, {"name": "safety", "id": 9}]})
            raise AssertionError(url)

        return go

    def test_the_newest_finished_run_of_the_week_is_read_and_a_cancelled_one_is_skipped(self):
        runs = [{"id": 5, "conclusion": "cancelled"}, {"id": 4, "conclusion": "failure"}]
        out = sec.read(
            self.ENV,
            date(2026, 12, 11),
            opener=self.opener(runs),
            log_opener=lambda r, timeout=0: self.Reply(log().encode()),
        )
        self.assertEqual(len(out["rows"]), 9)

    def test_no_run_no_token_or_a_bad_log_is_none(self):
        log_ok = lambda r, timeout=0: self.Reply(log().encode())  # noqa: E731
        self.assertIsNone(sec.read(self.ENV, date(2026, 12, 11), opener=self.opener([]), log_opener=log_ok))
        self.assertIsNone(sec.read({}, date(2026, 12, 11)))
        bad = lambda r, timeout=0: self.Reply(b"nothing")  # noqa: E731
        self.assertIsNone(
            sec.read(
                self.ENV, date(2026, 12, 11), opener=self.opener([{"id": 4, "conclusion": "success"}]), log_opener=bad
            )
        )

    def test_a_github_failure_is_none_not_a_crash(self):
        def down(request, timeout=0):
            raise OSError("no route")

        self.assertIsNone(sec.read(self.ENV, date(2026, 12, 11), opener=down))


class Page(unittest.TestCase):
    def test_the_review_page_gets_the_callout_and_nine_rows_and_keeps_its_other_blocks(self):
        section = sec.lines(sec.parse(log()), "Dec 7")
        from datetime import datetime
        from zoneinfo import ZoneInfo

        now = datetime(2026, 12, 11, 22, 5, tzinfo=ZoneInfo("America/Chicago"))
        from lifeos.dcc import weekly_lanes as wl

        lanes = [wl.Lane(n) for n in ("Jira", "Calendar", "Mail", "Notion", "Automation", "Drive")]
        blocks = wr.body(date(2026, 12, 11), lanes, [], now, "natural", security=section)
        kinds = [b["type"] for b in blocks]
        self.assertEqual(kinds.count("callout"), 2)
        self.assertEqual(kinds.count("bulleted_list_item"), 9 + len(lanes[-1].lines))
        self.assertIn("heading_2", kinds)
        plain = wr.body(date(2026, 12, 11), lanes, [], now, "natural")
        self.assertEqual(len(blocks) - len(plain), 10)


class NotionOverlay(unittest.TestCase):
    class Cov:
        def __init__(self, pages, unverified=()):
            self.pages_scanned, self.unverified = pages, list(unverified)

    class Report:
        def __init__(self, pages, findings, unverified=()):
            self.coverage, self.findings = NotionOverlay.Cov(pages, unverified), [object()] * findings

    def section(self):
        return sec.parse(log())

    def test_a_bounded_scan_asks_only_for_the_review_week_and_keeps_counts_only(self):
        seen = {}

        def scan(client, **kw):
            seen.update(kw)
            return self.Report(7, 0)

        self.assertEqual(sec.notion_scan(object(), date(2026, 12, 11), scan), {"pages": 7, "findings": 0})
        self.assertTrue(seen["incremental"] and seen["max_calls"] > 0 and seen["max_seconds"] > 0)
        self.assertTrue(seen["state"]["checkpoint"].startswith("2026-12-05"))

    def test_a_scan_that_failed_or_raised_is_none(self):
        self.assertIsNone(
            sec.notion_scan(
                object(), date(2026, 12, 11), lambda c, **k: self.Report(0, 0, ["scanner_failed_unverified"])
            )
        )

        def boom(c, **k):
            raise OSError("x")

        self.assertIsNone(sec.notion_scan(object(), date(2026, 12, 11), boom))

    def test_a_finding_is_a_fail_and_a_clean_scan_never_turns_unverified_into_pass(self):
        base = self.section()
        row = lambda s: next(r for r in s["rows"] if r["check"] == "credential_exposure")  # noqa: E731
        failed = row(sec.overlay(base, {"pages": 5, "findings": 2}))
        self.assertEqual((failed["status"], failed["code"]), ("FAIL", "NOTION_CREDENTIAL_SHAPE_FOUND"))
        self.assertEqual(failed["counts"]["notion_findings"], 2)
        clean = row(sec.overlay(base, {"pages": 5, "findings": 0}))
        self.assertEqual(clean["status"], row(base)["status"])
        self.assertEqual(clean["counts"]["notion_pages_read"], 5)
        self.assertEqual(len(sec.overlay(base, {"pages": 1, "findings": 0})["rows"]), 9)

    def test_no_section_or_no_scan_changes_nothing(self):
        base = self.section()
        self.assertIs(sec.overlay(base, None), base)
        self.assertIsNone(sec.overlay(None, {"pages": 1, "findings": 1}))


if __name__ == "__main__":
    unittest.main()
