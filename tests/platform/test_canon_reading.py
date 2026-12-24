"""(synthetic): source_read resolves stable canon page names without dispatch citations."""

import unittest
from unittest.mock import patch

from lifeos.platform import canon_pages as C


class CanonPageLookupTests(unittest.TestCase):
    def test_current_index_uses_configured_bootstrap_id_before_search(self):
        token, page_id = "test-token", "configured-bootstrap"
        env = {"NOTION_READONLY_TOKEN": token, "LIFEOS_NOTION_AGENT_BOOTSTRAP_PAGE": page_id}
        key, client, fetch = C._digest(token), object(), object()
        page = {"properties": {"title": {"type": "title", "title": [{"plain_text": C.BOOTSTRAP_TITLE}]}}}
        with (
            patch.dict(C._BOOTSTRAP, {}, clear=True),
            patch.dict(C._INDEX, {key: (page_id, "revision", {}, {})}, clear=True),
        ):
            with (
                patch.object(C, "_client_for", return_value=client),
                patch.object(C.source_lookup, "notion_fetch", return_value=fetch),
                patch.object(C, "_page", return_value=page) as get_page,
                patch.object(C, "_revision", return_value="revision"),
                patch.object(C, "_find_bootstrap") as search,
            ):
                result = C._current_index(env)
        self.assertEqual(result[0:2], (client, fetch))
        get_page.assert_called_once_with(client, key, page_id)
        search.assert_not_called()

    def test_current_index_searches_when_configured_id_has_wrong_title(self):
        token = "test-token"
        env = {"NOTION_READONLY_TOKEN": token, "LIFEOS_NOTION_AGENT_BOOTSTRAP_PAGE": "wrong-bootstrap"}
        page_id, key, client, fetch = "found-bootstrap", C._digest(token), object(), object()
        wrong = {"properties": {"title": {"type": "title", "title": [{"plain_text": "Wrong title"}]}}}
        page = {"properties": {"title": {"type": "title", "title": [{"plain_text": C.BOOTSTRAP_TITLE}]}}}
        with (
            patch.dict(C._BOOTSTRAP, {}, clear=True),
            patch.dict(C._INDEX, {key: (page_id, "revision", {}, {})}, clear=True),
        ):
            with (
                patch.object(C, "_client_for", return_value=client),
                patch.object(C.source_lookup, "notion_fetch", return_value=fetch),
                patch.object(C, "_page", side_effect=[wrong, page]),
                patch.object(C, "_revision", return_value="revision"),
                patch.object(C, "_find_bootstrap", return_value=page_id) as search,
            ):
                result = C._current_index(env)
        self.assertEqual(result[0:2], (client, fetch))
        search.assert_called_once_with(client)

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
