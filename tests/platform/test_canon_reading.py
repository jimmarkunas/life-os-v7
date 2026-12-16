import subprocess
import unittest
from pathlib import Path

from lifeos.platform import canon_reading


class CanonReadingTests(unittest.TestCase):
    def test_task_types_select_the_indexed_must_read_routes(self):
        self.assertEqual(canon_reading.task_type("design a new assistant"), "assistant_design")
        self.assertEqual(canon_reading.task_type("write a Jira ticket"), "ticket_writing")
        self.assertEqual(canon_reading.task_type("fix the gateway dispatch code"), "coding")

    def test_receipt_requires_revision_and_complete_read_for_every_page(self):
        pages = [
            {"page_id": "stable:REQ-83", "revision": "2026-12-15T12:00:00Z", "completeness": "complete"},
            {"page_id": "stable:Platform", "revision": "2026-12-15T12:01:00Z", "completeness": "complete"},
        ]
        receipt = canon_reading.receipt("coding", "repo:AGENTS.md", "stable:MEMORY.md", pages)
        self.assertEqual(receipt["completeness"], "complete")
        self.assertEqual(len(receipt["canon"]), 2)

    def test_missing_stale_denied_and_incomplete_pages_fail_closed(self):
        for pages in (
            [],
            [{"page_id": "stable:REQ-83", "revision": "", "completeness": "complete"}],
            [{"page_id": "stable:REQ-83", "revision": "rev-1", "completeness": "denied"}],
            [{"page_id": "stable:REQ-83", "revision": "rev-1", "completeness": "incomplete"}],
            [{"page_id": "stable:REQ-83", "revision": "rev-1", "completeness": "stale"}],
        ):
            with self.subTest(pages=pages), self.assertRaises(canon_reading.CanonReadError):
                canon_reading.receipt("coding", "repo:AGENTS.md", "stable:MEMORY.md", pages)

    def test_missing_figma_route_blocks_assistant_design(self):
        index = {
            "routes": [
                {
                    "key": "shared_access_requirements",
                    "url": "https://app.notion.com/p/11111111111111111111111111111111",
                },
                {"key": "platform_canon", "url": "https://app.notion.com/p/22222222222222222222222222222222"},
                {"key": "saturn_protocol", "url": "https://app.notion.com/p/33333333333333333333333333333333"},
                {
                    "key": "external_resource_catalog",
                    "url": "https://app.notion.com/p/44444444444444444444444444444444",
                },
                {"key": "figma_architecture", "availability": "unresolved_source"},
            ],
            "task_type_routes": [
                {
                    "task_type": "assistant_design",
                    "must_read": [
                        "shared_access_requirements",
                        "platform_canon",
                        "saturn_protocol",
                        "external_resource_catalog",
                        "figma_architecture",
                    ],
                }
            ],
            "component_owners": [],
        }
        with self.assertRaisesRegex(canon_reading.CanonReadError, "route_page_missing"):
            canon_reading._route_pages(index, "assistant_design", "design an assistant")

    def test_the_bootstrap_search_pages_through_notion_and_finds_the_one_index_page(self):
        page = {
            "id": "12345678-1234-1234-1234-123456789abc",
            "properties": {"title": {"type": "title", "title": [{"plain_text": canon_reading.BOOTSTRAP_TITLE}]}},
        }

        class Client:
            def call(self, method, path, body):
                return {"results": [page], "has_more": False}

        self.assertEqual(canon_reading._find_bootstrap(Client()), "12345678123412341234123456789abc")

    def test_a_repo_file_revision_is_its_git_blob_id_from_the_checkout_or_github_main(self):
        root = Path(canon_reading.__file__).resolve().parents[2]
        url = "https://github.com/jimmarkunas/life-os-v7/blob/main/AGENTS.md"
        blob = subprocess.run(
            ["git", "-C", str(root), "hash-object", "AGENTS.md"], capture_output=True, text=True
        ).stdout.strip()
        self.assertEqual(canon_reading._read_route(None, {"url": url}, None)["revision"], blob)
        github = lambda path, ref: {"commit": "c" * 40, "blob": "b" * 40, "text": "x"}  # noqa: E731
        self.assertEqual(canon_reading._read_route(None, {"url": url}, None, github)["revision"], "b" * 40)
        root_url = "https://github.com/jimmarkunas/life-os-v7"
        self.assertEqual(canon_reading._read_route(None, {"url": root_url}, None, github)["revision"], "c" * 40)

    def test_platform_gateway_coding_route_uses_platform_owner(self):
        index = {
            "routes": [
                {
                    "key": "shared_access_requirements",
                    "url": "https://app.notion.com/p/11111111111111111111111111111111",
                },
                {"key": "platform_canon", "url": "https://app.notion.com/p/22222222222222222222222222222222"},
                {
                    "key": "development_policy",
                    "url": "https://github.com/jimmarkunas/life-os-v7/blob/main/docs/life-os-development-policy.md",
                },
                {"key": "implementation", "url": "https://github.com/jimmarkunas/life-os-v7"},
            ],
            "task_type_routes": [
                {
                    "task_type": "coding",
                    "must_read": [
                        "shared_access_requirements",
                        "platform_canon",
                        "development_policy",
                        "implementation",
                        "component_owner",
                    ],
                }
            ],
            "component_owners": [
                {"component": "Platform/runtime", "owner": "https://app.notion.com/p/55555555555555555555555555555555"}
            ],
        }
        routes = canon_reading._route_pages(index, "coding", "implement gateway dispatch routing")
        self.assertTrue(any(key == "component_owner:Platform/runtime" for key, _ in routes))
        plain = "LIFE-1 proof: confirm the fix. No work."
        with self.assertRaisesRegex(canon_reading.CanonReadError, "component_owner_missing"):
            canon_reading._route_pages(index, "coding", plain)
        routes = canon_reading._route_pages(index, "coding", plain, dispatch=True)
        self.assertTrue(any(key == "component_owner:Platform/runtime" for key, _ in routes))


if __name__ == "__main__":
    unittest.main()
