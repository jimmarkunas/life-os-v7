"""What a job page carries: the ATS detail readers (cases in tests/lean/data/ats_detail_pages.json), its structured
posting and embedded description, and the counts-only link check.
"""

import json
import unittest
from unittest import mock

from lifeos.jobs import ats_detail, jd, jsonld, linkcheck
from tests.lean import Http, example, rows

DETAIL, PAGE = example("ats_detail_pages"), example("resolve_web")
WD = "https://acme.wd5.myworkdayjobs.com"


def embedded(data):
    return f'<script id="__NEXT_DATA__">{json.dumps(data)}</script>'


def linkedin(text):  # a guest posting page: its own text between the sign-in forms
    return jd.linkedin_description(
        f'<br/><p>Sign in</p><div class="{jd.LINKEDIN_MARKUP}">{text}</div><br/><p>Sign in</p>'
    )


class Pages(unittest.TestCase):
    def test_each_ats_reader_reads_its_job_says_it_is_closed_or_gives_none(self):
        def check(case, url, routes, want):
            page = lambda name: DETAIL["pages"].get(name, name) if isinstance(name, str) else [page(n) for n in name]  # noqa: E731
            pages = DETAIL["pages"].update(busy=(403, ""), down=(500, "")) or routes.items()
            routes = {part: name if isinstance(name, Exception) else page(name) for part, name in pages}
            with mock.patch.object(ats_detail, "fetch", Http(routes).fetch):
                got = ats_detail.read(url)
            self.assertEqual({k: got[k] for k in want} if got and want and want != {"closed": True} else got, want)

        broken = ("a broken reader", "https://acme.bamboohr.com/careers/5", {"bamboohr": RuntimeError("boom")}, None)
        rows(self, [tuple(case) for case in DETAIL["cases"]] + [broken], check)

    def test_a_page_gives_its_structured_posting_or_none(self):
        cxs, workday = ats_detail.workday_cxs_url, ats_detail.parse_workday
        ld, day, text = jsonld.job_posting, jsonld.posted_date, jsonld.embedded_description
        rows(
            self,
            [
                ("workday json url", cxs(WD + "/en-US/C/job/R/PM_R1/apply"), WD + "/wday/cxs/acme/C/job/R/PM_R1"),
                ("not workday", cxs("https://acme.example.com/job/1"), None),
                ("browser-wrapped workday", workday(DETAIL["pages"]["workday_in_browser"])["title"], "PM"),
                ("no workday json", workday("<html>nothing here</html>"), None),
                ("no json-ld", ld("<html></html>"), None),
                ("bad json-ld", ld('<script type="application/ld+json">{bad json</script>'), None),
                ("a date that is no date", day({"datePosted": "soon"}), None),
                ("no posting, no date", day(None), None),
                ("next data", text(PAGE["next_data_page"]), "Build things. " * 30),
                ("no next data", text("<p>no data</p>"), None),
                (
                    "the longest text",
                    text(embedded({"a": {"description": "a" * 200}, "b": [{"jobDetails": "b" * 201}]})),
                    "b" * 201,
                ),
                ("200 characters", text(embedded({"description": "a" * 200})), "a" * 200),
                ("199 characters", text(embedded({"description": "a" * 199})), None),
                ("LinkedIn's own text", linkedin("Lead<br/>it<hr><span/>all<p>now</p>"), "Lead\nitall\nnow"),
                ("LinkedIn, no text", linkedin(""), ""),
                ("no LinkedIn text", jd.linkedin_description("<p>Sign in</p>"), None),
                ("only short text", text('<script id="__NEXT_DATA__">{"description": "x"}</script>'), None),
            ],
            lambda case, got, want: self.assertEqual(got, want),
        )

    def checked(self, url, title, body, status=200, browser=(403, "")):
        """What the link check says of one page."""
        plain, other = Http({"": (status, body)}), Http({"": tuple(browser)})
        return linkcheck.classify(url, title, plain.fetch, other.fetch)

    def test_the_link_check_names_what_a_page_lacks(self):
        rows(self, PAGE["checked"], lambda case, *given: self.assertEqual(self.checked(*given[:-1]), given[-1]))

    def test_the_link_check_reports_fixed_codes_and_retries_a_revolut_403_as_a_browser(self):
        page, plain, browser = Http({"": PAGE["careers_page"]}), Http({"": (403, "")}), Http({"": (403, "")})
        got = linkcheck.classify("https://example.com/jobs/1", "Senior Project Manager", page.fetch)
        self.assertEqual(("status_200" in got, "w_80plus" in got, "example.com" in got), (True, True, False))
        got = linkcheck.classify("https://www.revolut.com/en-GB/careers/position/x/", "PO", plain.fetch, browser.fetch)
        self.assertEqual((got.split("/")[-2:], len(browser.asked)), (["plain_403", "status_403"], 1))
