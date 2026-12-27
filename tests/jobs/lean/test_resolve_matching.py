"""Finding the employer's own posting when the alert hides it: the public ATS boards, the web search, and the LinkedIn
lane that tries both before falling back to the LinkedIn page.
"""

import unittest
import urllib.error
from contextlib import ExitStack
from unittest import mock

from lifeos.jobs.resolve import ats_match, search_match, stage
from lifeos.jobs.resolve.aggregators import linkedin
from lifeos.platform import tinyfish_search
from lifeos.platform.tinyfish import TinyFishError
from tests.lean import Http, example, no_sleep, rows

SEARCH = "api.search.tinyfish.ai"
RESULTS = example("resolve_web", "search_results")


class Web(unittest.TestCase):
    """Every board, guest page and search answered by one stand-in web."""

    def web(self, routes, key="sk-tinyfish-abc"):
        web, stack = Http(routes), ExitStack()
        self.addCleanup(stack.close)
        for patch in (
            mock.patch.object(ats_match, "fetch", web.fetch),
            mock.patch.object(linkedin, "fetch", web.fetch),
            mock.patch.object(tinyfish_search.urllib.request, "urlopen", web.urlopen),
            mock.patch.dict("os.environ", {"TINYFISH_API_KEY": key or ""}),
            no_sleep(linkedin, tinyfish_search),
        ):
            stack.enter_context(patch)
        return web

    def searches(self, web):
        return [url for url in web.asked if SEARCH in url]


class Boards(Web):
    def test_each_board_shape_is_read(self):
        def check(kind, fragment, want):
            self.web({fragment: (200, example("ats_boards", kind))})  # a list body is one answer, not a script
            self.assertEqual(ats_match.board(kind, "acme"), want)

        rows(
            self,
            [
                ("recruitee", "acme.recruitee.com/api/offers", [("PM", "u", "Austin US")]),
                (
                    "bamboohr",
                    "acme.bamboohr.com/careers/list",
                    [("PM", "https://acme.bamboohr.com/careers/5", "Austin TX")],
                ),
                ("breezy", "acme.breezy.hr/json", [("PM", "u", "Remote")]),
                ("pinpoint", "acme.pinpointhq.com/postings.json", [("PM", "u", "NYC")]),
                ("workable", "widget/accounts/acme", [("PM", "https://apply.workable.com/acme/j/AB12/", "Austin")]),
            ],
            check,
        )

    def test_a_missing_board_is_empty_not_an_error(self):
        self.web({})
        rows(
            self,
            ["recruitee", "bamboohr", "breezy", "pinpoint"],
            lambda kind: self.assertEqual(ats_match.board(kind, "acme"), []),
        )

    def test_smartrecruiters_pages_until_a_short_page(self):
        full = {"content": [{"id": str(i), "name": "J"} for i in range(100)]}
        web = self.web({"offset=0": full, "offset=100": {"content": [{"id": "x", "name": "J"}]}})
        self.assertEqual(len(ats_match.board("smartrecruiters", "acme")), 101)
        self.assertEqual(len(web.asked), 2)

    def test_one_failing_company_gives_no_jobs_instead_of_raising(self):
        self.web({"greenhouse": RuntimeError("boom")})
        self.assertEqual(ats_match.boards_for("Acme Corp"), [])

    def test_an_ambiguous_or_missing_title_is_not_a_hit(self):
        jobs = [
            ("greenhouse", "Senior Data Engineer", "https://boards.greenhouse.io/a/jobs/1", "New York, NY"),
            ("greenhouse", "Senior Data Engineer", "https://boards.greenhouse.io/a/jobs/2", "Austin, TX"),
            ("greenhouse", "Product Manager", "https://boards.greenhouse.io/a/jobs/3", "Remote"),
        ]
        rows(
            self,
            [
                ("Senior Data Engineer", "Denver, CO", ("ambiguous",)),
                ("Staff Data Engineer", "Austin, TX", ("no_title",)),
            ],
            lambda title, where, want: self.assertEqual(ats_match.why(jobs, title, where), want),
        )


class Search(Web):
    def test_a_result_is_taken_only_with_the_title_and_the_company_on_a_non_aggregator(self):
        def check(case, company, title, result, want):
            self.web({SEARCH: {"results": [RESULTS[result]]}})
            self.assertEqual(search_match.find(company, title), want)

        ats = RESULTS["ats_page"]["url"]
        rows(
            self,
            [
                (
                    "matching title and company",
                    "Acme Data, Inc.",
                    "Senior Data Engineer",
                    "ats_page",
                    ("hit", "ats", ats),
                ),
                ("another title", "Acme Data", "Staff Data Engineer", "ats_page", ("miss", "no_fit")),
                ("another company", "Globex", "Senior Data Engineer", "ats_page", ("miss", "no_fit")),
                ("an aggregator", "Acme Data", "Senior Data Engineer", "aggregator", ("miss", "no_fit")),
                ("a page that is no posting", "Acme Data", "Senior Data Engineer", "social_page", ("miss", "no_fit")),
            ],
            check,
        )

    def test_a_failed_search_names_its_cause_and_is_never_a_miss(self):
        def check(cause, answer, key="sk-tinyfish-abc"):
            self.web({SEARCH: answer}, key)
            self.assertEqual(search_match.find("Acme Data", "Senior Data Engineer"), ("failed_search", cause))

        rows(
            self,
            [
                ("rate_limited", (429, "")),
                ("unreadable_answer", {"queued": True}),
                ("network", urllib.error.URLError("offline")),
                ("http_503", (503, "")),
                ("error", {"results": []}, None),  # any other failure (here: no key)
            ],
            check,
        )

    def test_an_answer_without_a_results_list_is_unreadable_not_empty(self):
        def check(code, status, body):
            self.web({SEARCH: (status, body)})
            with self.assertRaises(TinyFishError) as caught:
                tinyfish_search.search("acme")
            self.assertEqual(str(caught.exception), code)

        rows(
            self,
            [
                ("TINYFISH_SEARCH_UNREADABLE", 200, {"queued": True}),
                ("TINYFISH_SEARCH_UNREADABLE", 200, []),
                ("TINYFISH_SEARCH_HTTP_202", 202, {"results": []}),
            ],
            check,
        )
        self.web({SEARCH: {"results": []}})
        self.assertEqual(tinyfish_search.search("acme"), [])


class LinkedInLane(Web):
    def test_a_failed_search_is_not_an_attempt_and_stops_the_runs_searches(self):
        web = self.web({SEARCH: (429, "")})
        hidden = [{"outcome": "external_hidden"}, {"outcome": "external_hidden"}]
        out = linkedin.match_rows(
            [(1, "u1", "Acme", "PM", ""), (2, "u2", "Globex", "PM", "")], hidden, budget={"left": 5}
        )
        self.assertEqual([r["outcome"] for r in out], ["failed_search:rate_limited", "deferred"])
        self.assertEqual(stage.why(out[0]), "failed_search")  # the run summary counts it as a Failed Search
        self.assertEqual(len(self.searches(web)), 1)

    def test_no_board_and_no_search_hit_lands_on_the_clean_linkedin_posting(self):
        web = self.web({"jobPosting/3912345678": "<html>nothing here</html>", SEARCH: {"results": []}})
        row = (
            1,
            "https://www.linkedin.com/comm/jobs/view/pm-at-acme-3912345678?refId=abc&trk=eml",
            "Acme Limited",
            "PM",
            "",
        )
        (out,) = linkedin.resolve_rows([row], budget={"left": 5})
        self.assertEqual(
            out,
            {
                "outcome": "landed",
                "via": "linkedin_page",
                "kind": "aggregator",
                "url": "https://www.linkedin.com/jobs/view/3912345678",
            },
        )
        self.assertEqual(len(self.searches(web)), 1)  # the matchers ran first
