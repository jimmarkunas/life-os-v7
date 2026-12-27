"""What a job page carries: its structured posting and embedded description, and the counts-only link check."""

import unittest

from lifeos.jobs import jsonld, linkcheck
from tests.lean import Http, example, rows


class StructuredData(unittest.TestCase):
    def test_missing_or_bad_structured_data_gives_none(self):
        rows(
            self,
            [
                ("no script", lambda: jsonld.job_posting("<html></html>")),
                ("bad json", lambda: jsonld.job_posting('<script type="application/ld+json">{bad json</script>')),
                ("a date that is no date", lambda: jsonld.posted_date({"datePosted": "soon"})),
                ("no posting", lambda: jsonld.posted_date(None)),
            ],
            lambda case, read: self.assertIsNone(read()),
        )

    def test_the_longest_description_like_text_in_next_data_is_the_description(self):
        self.assertEqual(jsonld.embedded_description(example("resolve_web", "next_data_page")), "Build things. " * 30)
        self.assertIsNone(jsonld.embedded_description("<p>no data</p>"))
        self.assertIsNone(jsonld.embedded_description('<script id="__NEXT_DATA__">{"description": "short"}</script>'))


class LinkCheck(unittest.TestCase):
    def test_a_readable_page_is_described_by_fixed_codes_only(self):
        web = Http({"example.com": example("resolve_web", "careers_page")})
        got = linkcheck.classify("https://example.com/jobs/1", "Senior Project Manager", web.fetch)
        self.assertIn("status_200", got)
        self.assertIn("w_80plus", got)
        self.assertNotIn("example.com", got)

    def test_a_revolut_403_is_tried_again_as_a_browser_and_both_are_reported(self):
        plain, browser = Http({"revolut.com": (403, "")}), Http({"revolut.com": (403, "")})
        url = "https://www.revolut.com/en-GB/careers/position/x-1/"
        got = linkcheck.classify(url, "Product Owner", plain.fetch, browser.fetch)
        self.assertEqual(got.split("/")[-2:], ["plain_403", "status_403"])
        self.assertEqual(len(browser.asked), 1)
