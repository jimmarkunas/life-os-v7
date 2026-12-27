"""What a job page carries: the ATS detail readers (cases in tests/lean/data/ats_detail_pages.json), its structured
posting and embedded description, and the counts-only link check.
"""

import unittest
from unittest import mock

from lifeos.jobs import ats_detail, linkcheck
from tests.lean import Http, example, rows

DETAIL, PAGE = example("ats_detail_pages"), example("resolve_web")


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

    def checked(self, url, title, body, status=200, browser=(403, "")):
        """What the link check says of one page."""
        plain, other = Http({"": (status, body)}), Http({"": tuple(browser)})
        return linkcheck.classify(url, title, plain.fetch, other.fetch)

    def test_the_link_check_names_what_a_page_lacks(self):
        rows(self, PAGE["checked"], lambda case, *given: self.assertEqual(self.checked(*given[:-1]), given[-1]))
