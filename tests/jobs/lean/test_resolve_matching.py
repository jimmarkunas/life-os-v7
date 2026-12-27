"""Finding the employer's own posting when the alert hides it: the public ATS boards, the web search, and the LinkedIn
lane that tries both before falling back to the LinkedIn page."""

import json
import unittest
import urllib.error
from unittest import mock

from lifeos.jobs.resolve import ats_match, search_match, stage
from lifeos.jobs.resolve.aggregators import linkedin
from lifeos.platform import tinyfish_search
from lifeos.platform.tinyfish import TinyFishError
from tests.lean import Http, example, no_sleep, rows

SEARCH, SDE, PAGE = "api.search.tinyfish.ai", "Senior Data Engineer", example("resolve_web")
LI = "https://www.linkedin.com/comm/jobs/view/pm-at-acme-3912345678?refId=abc&trk=eml"


class Matching(unittest.TestCase):
    def web(self, routes, key="sk-tinyfish-abc"):
        """Every board, guest page and search answered by one stand-in web."""
        web = Http(routes)
        for patch in (
            mock.patch.object(ats_match, "fetch", web.fetch),
            mock.patch.object(linkedin, "fetch", web.fetch),
            mock.patch.object(tinyfish_search.urllib.request, "urlopen", web.urlopen),
            mock.patch.dict("os.environ", {"TINYFISH_API_KEY": key}),
            no_sleep(linkedin, tinyfish_search),
        ):
            self.enterContext(patch)
        return web

    def met(self, jobs, title=SDE, location="", company="Acme Data"):
        """What a company's Greenhouse board of `jobs` [title, place] gives for this role, and the boards asked."""
        shown = [
            {"title": t, "absolute_url": f"u{n}" if t != "No Link" else None, "location": {"name": at} if at else None}
            for n, (t, at) in enumerate(jobs)
        ]
        web = self.web({"greenhouse": {"jobs": shown}} if jobs else {})
        return [ats_match.match_many([(company, title, location)])[0], len(web.asked)]

    def read(self, kind, body):
        """The jobs of one board that answers `body`."""
        self.web({kind: body})
        return ats_match.board(kind, "acme")

    def sought(self, results, title=SDE, company="Acme Data"):
        """What the web search gives for a role when it answers `results` [url, title, snippet]."""
        self.web({SEARCH: {"results": [dict(zip(("url", "title", "snippet"), r, strict=True)) for r in results]}})
        return search_match.find(company, title)

    def lane(self, answers, given, left=5, **routes):
        """The LinkedIn lane over alert rows `given` [url, company, title, place, source]: outcomes, searches made."""
        guest = {"jobPosting/": [tuple(a) if isinstance(a, list) else a for a in answers]}
        more = {k: tuple(v) if isinstance(v, list) else v for k, v in routes.pop("web", {}).items()}
        web = self.web(guest | {SEARCH: {"results": []}} | more)
        out = linkedin.resolve_rows(
            [(n, *row) for n, row in enumerate(given)], None if left is None else {"left": left}
        )
        return [out, sum(SEARCH in url for url in web.asked)]

    def test_a_role_is_taken_only_when_title_company_and_place_leave_one_posting(self):
        def case(name, helper, args, want):
            self.assertEqual(json.loads(json.dumps(getattr(self, helper)(*args[0], **args[1]))), want)

        rows(self, PAGE["matching"], case)

    def test_a_board_is_read_in_its_shape_and_matched_precisely(self):
        def check(case, routes, kind, want, asked):
            web = self.web(routes)
            self.assertEqual([list(job) for job in ats_match.board(kind, "acme")], want)
            self.assertEqual(len(web.asked), asked)

        smart = [{"content": [{"id": str(i), "name": "J"} for i in ids]} for ids in (range(100), ["x"])]
        paged = [["J", f"https://jobs.smartrecruiters.com/acme/{i}", ""] for i in [*range(100), "x"]]
        table = [(kind, {fragment: (200, body)}, kind, want, 1) for kind, fragment, body, want in PAGE["boards"]]
        table += [(f"no {kind} board", {}, kind, [], 1) for kind in ("recruitee", "bamboohr", "breezy", "pinpoint")]
        table += [("smartrecruiters pages until a short page", {"offset=": smart}, "smartrecruiters", paged, 2)]
        rows(self, table, check)
        self.web({"greenhouse": RuntimeError("boom")})
        self.assertEqual(ats_match.boards_for("Acme Corp"), [])  # one failing company gives no jobs, never raises
        jobs = [("greenhouse", SDE, "u1", "New York, NY"), ("greenhouse", SDE, "u2", "Austin, TX")]
        self.assertEqual(ats_match.why(jobs, SDE, "Denver, CO"), ("ambiguous",))
        self.assertEqual(ats_match.why(jobs, "Staff Data Engineer", "Austin, TX"), ("no_title",))

    def test_a_search_takes_only_a_fitting_employer_page_and_names_a_failed_search(self):
        def check(case, answer, want, title=SDE, company="Acme Data", key="sk-tinyfish-abc"):
            self.web({SEARCH: answer}, key)
            self.assertEqual(search_match.find(company, title), want)

        found = PAGE["search_results"]
        hit, miss, failed = {"results": [found["ats_page"]]}, ("miss", "no_fit"), "failed_search"
        rows(
            self,
            [
                ("fits", hit, ("hit", "ats", found["ats_page"]["url"]), SDE, "Acme Data, Inc."),
                ("another title", hit, miss, "Staff Data Engineer"),
                ("another company", hit, miss, SDE, "Globex"),
                ("an aggregator", {"results": [found["aggregator"]]}, miss),
                ("no posting", {"results": [found["social_page"]]}, miss),
                ("rate limited", (429, ""), (failed, "rate_limited")),
                ("unreadable", {"queued": True}, (failed, "unreadable_answer")),
                ("network", urllib.error.URLError("offline"), (failed, "network")),
                ("http 503", (503, ""), (failed, "http_503")),
                ("any other failure: no key", hit, (failed, "error"), SDE, "Acme Data", ""),
            ],
            check,
        )

    def test_an_answer_without_a_results_list_is_unreadable_not_empty(self):
        def check(want, answer):
            self.web({SEARCH: answer})
            if want == []:
                return self.assertEqual(tinyfish_search.search("acme"), [])
            with self.assertRaises(TinyFishError) as caught:
                tinyfish_search.search("acme")
            self.assertEqual(str(caught.exception), want)

        rows(
            self,
            [
                ("TINYFISH_SEARCH_UNREADABLE", (200, {"queued": True})),
                ("TINYFISH_SEARCH_UNREADABLE", (200, [])),
                ("TINYFISH_SEARCH_HTTP_202", (202, {"results": []})),
                ([], {"results": []}),
            ],
            check,
        )

    def test_the_linkedin_lane_tries_boards_and_one_search_before_its_own_page(self):
        web = self.web({SEARCH: (429, "")})
        hidden = [{"outcome": "external_hidden"} for _ in range(2)]
        out = linkedin.match_rows(
            [(1, "u1", "Acme", "PM", ""), (2, "u2", "Globex", "PM", "")], hidden, budget={"left": 5}
        )
        self.assertEqual([r["outcome"] for r in out], ["failed_search:rate_limited", "deferred"])  # not attempts
        self.assertEqual(stage.why(out[0]), "failed_search")  # the run summary counts it as a Failed Search
        self.assertEqual(sum(SEARCH in url for url in web.asked), 1)  # a failed search stops the run's searches
        web = self.web({"jobPosting/3912345678": "<html>nothing here</html>", SEARCH: {"results": []}})
        (out,) = linkedin.resolve_rows([(1, LI, "Acme Limited", "PM", "")], budget={"left": 5})
        want = {"outcome": "landed", "via": "linkedin_page", "kind": "aggregator"}
        self.assertEqual(out, {**want, "url": "https://www.linkedin.com/jobs/view/3912345678"})
        self.assertEqual(sum(SEARCH in url for url in web.asked), 1)  # the board and search matchers ran first
