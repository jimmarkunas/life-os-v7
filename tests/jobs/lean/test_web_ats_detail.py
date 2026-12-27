"""The ATS detail readers: one public-JSON call per JavaScript-shell job page -> title, description and posted day,
{"closed": True}, or None. The cases (URL, what each answering URL says, what is read) are in
tests/lean/data/ats_detail_pages.json.
"""

import unittest
from unittest import mock

from lifeos.jobs import ats_detail
from tests.lean import Http, example, rows

PAGES = example("ats_detail_pages", "pages")
WD = "https://acme.wd5.myworkdayjobs.com"


class Readers(unittest.TestCase):
    def read(self, url, routes):
        with mock.patch.object(ats_detail, "fetch", Http(routes).fetch):
            return ats_detail.read(url)

    def test_each_reader_reads_its_ats_or_says_the_job_is_closed(self):
        def check(case, url, routes, want):
            got = self.read(url, {fragment: PAGES[name] for fragment, name in routes.items()})
            self.assertEqual({k: got[k] for k in want} if got and want and want != {"closed": True} else got, want)

        rows(self, [tuple(case) for case in example("ats_detail_pages", "cases")], check)

    def test_a_broken_reader_returns_none_instead_of_raising(self):
        self.assertIsNone(self.read("https://acme.bamboohr.com/careers/5", {"bamboohr": RuntimeError("boom")}))

    def test_the_workday_json_url_and_a_browser_wrapped_answer(self):
        rows(
            self,
            [
                (WD + "/en-US/Careers/job/Remote/PM_R1/apply", WD + "/wday/cxs/acme/Careers/job/Remote/PM_R1"),
                ("https://acme.example.com/job/1", None),
            ],
            lambda url, want: self.assertEqual(ats_detail.workday_cxs_url(url), want),
        )
        self.assertEqual(ats_detail.parse_workday(PAGES["workday_in_browser"])["title"], "PM")
        self.assertIsNone(ats_detail.parse_workday("<html>nothing here</html>"))
