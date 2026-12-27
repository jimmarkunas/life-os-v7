"""Finding the employer's own posting when the alert hides it: the public ATS boards, the web search, and the LinkedIn
lane that tries both before falling back to the LinkedIn page."""

import json
import unittest
from unittest import mock

from lifeos.jobs.resolve import ats_match, search_match
from lifeos.jobs.resolve.aggregators import linkedin
from lifeos.platform import tinyfish_search
from tests.lean import Http, example, no_sleep, rows

SEARCH, SDE, PAGE = "api.search.tinyfish.ai", "Senior Data Engineer", example("resolve_web")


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

    def test_a_board_is_read_in_its_own_shape(self):
        def check(case, kind, routes, want, asked=1):
            web = self.web(routes)
            self.assertEqual([[list(job) for job in ats_match.board(kind, "acme")], len(web.asked)], [want, asked])

        smart = [{"content": [{"id": str(i), "name": "J"} for i in ids]} for ids in (range(100), ["x"])]
        paged = [["J", f"https://jobs.smartrecruiters.com/acme/{i}", ""] for i in [*range(100), "x"]]
        table = [(kind, kind, {at: (200, body)}, want) for kind, at, body, want in PAGE["boards"]]
        table += [(f"no {kind} board", kind, {}, []) for kind in ("recruitee", "bamboohr", "breezy", "pinpoint")]
        rows(self, [*table, ("pages until a short one", "smartrecruiters", {"offset=": smart}, paged, 2)], check)

    def test_a_role_is_taken_only_when_title_company_and_place_leave_one_posting(self):
        def case(name, helper, args, want):
            self.assertEqual(json.loads(json.dumps(getattr(self, helper)(*args[0], **args[1]))), want)

        rows(self, PAGE["matching"], case)
