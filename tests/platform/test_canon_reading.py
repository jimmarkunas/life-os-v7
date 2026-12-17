"""(synthetic): source_read resolves stable canon page names without dispatch citations."""

import unittest
from unittest.mock import patch

from lifeos.platform import canon_pages as C


class CanonPageLookupTests(unittest.TestCase):
    def test_notion_links_return_their_page_id_without_loading_a_route(self):
        self.assertEqual(
            C.resolve_page("https://www.notion.so/Platform-11111111111111111111111111111111"),
            {"source": "notion", "page_id": "11111111111111111111111111111111"},
        )

    def test_named_route_resolves_against_the_live_bootstrap_index(self):
        index = {
            "routes": [{"key": "platform_canon", "url": "https://www.notion.so/22222222222222222222222222222222"}],
            "component_owners": [],
            "role_pages": [],
        }
        with patch.object(C, "_current_index", return_value=(None, None, index, {})):
            self.assertEqual(
                C.resolve_page("route:platform_canon"),
                {"source": "notion", "page_id": "22222222222222222222222222222222"},
            )

    def test_unknown_names_fail_without_guessing_a_page(self):
        index = {"routes": [], "component_owners": [], "role_pages": [], "landing_page": ""}
        with patch.object(C, "_current_index", return_value=(None, lambda _page: {}, index, {})):
            with self.assertRaisesRegex(C.CanonReadError, "route_page_missing"):
                C.resolve_page("route:unknown")


if __name__ == "__main__":
    unittest.main()
