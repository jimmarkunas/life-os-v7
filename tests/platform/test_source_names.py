"""A page named the way the routing index names it is read by its id (the live failure of Dec 16 2026: component:,
notion:MEMORY.md, role and Vision Master names were unknown_source). Fabricated index and pages only."""

import unittest

from lifeos.platform import source_lookup as S
from tests.platform.test_source_lookup import NOW, nt, refused


class NamedPages(unittest.TestCase):
    def test_a_page_named_as_the_routing_index_names_it_is_read_by_its_id(self):
        """The live failure of Dec 16 2026: component:, notion:MEMORY.md, role and Vision Master names were unknown_source."""
        from unittest import mock

        from lifeos.platform import canon_reading as C

        ids = {
            k: f"{n:032x}"
            for n, k in enumerate(("boot", "memory", "brain", "contract", "role", "home", "jm", "vision"), 1)
        }
        url = lambda k: f"https://app.notion.com/p/{ids[k]}"  # noqa: E731
        index = {
            "landing_page": url("home"),
            "assistant_role": {"memory_pointer": url("memory")},
            "component_owners": [{"component": "Notion / shared knowledge brain", "owner": url("brain")}],
            "routes": [{"key": "production_contract", "url": url("contract")}],
            "role_pages": [{"role": "ChatGPT", "url": url("role")}],
        }
        children = {
            ids["home"]: f"[child_page {ids['jm']} Jim & Matt V3]",
            ids["jm"]: f"[child_page {ids['vision']} Vision Master (Jim)]",
        }
        fetch = lambda page: {"text": children.get(page, "")}  # noqa: E731
        with mock.patch.object(C, "_current_index", return_value=(None, fetch, index, {"page_id": ids["boot"]})):
            for name, key in (
                ("component:Notion / shared knowledge brain", "brain"),
                ("route:production_contract", "contract"),
                ("notion:MEMORY.md", "memory"),
                ("ChatGPT", "role"),
                ("Vision Master", "vision"),
                ("Agent Bootstrap", "boot"),
            ):
                out = S.read_source(
                    {"source": "notion", "page_id": name}, {"notion": nt(), "resolve": C.resolve_page}, NOW
                )
                self.assertEqual((out["page_id"], out["resolved_from"]), (ids[key], name), name)
            self.assertEqual(
                refused({"source": "notion", "page_id": "Nowhere Page"}, {"notion": nt(), "resolve": C.resolve_page}),
                "unknown_source",
            )
        self.assertEqual(
            C.resolve_page(f"https://www.notion.so/Some-Title-{ids['vision']}"),
            {"source": "notion", "page_id": ids["vision"]},
        )


if __name__ == "__main__":
    unittest.main()
