import json
import subprocess
import unittest
from unittest import mock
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
        index["component_owners"].append(
            {
                "component": "AuraDB",
                "owner": "https://app.notion.com/p/66666666666666666666666666666666",
                "approved": False,
            }
        )
        routes = dict(canon_reading._route_pages(index, "coding", "fix the AuraDB sync", dispatch=True))
        self.assertNotIn("component_owner:AuraDB", routes)  # a research page is never a required source
        self.assertIn("component_owner:Platform/runtime", routes)


class FakeNotion(unittest.TestCase):
    """A Notion that records every search, page GET and body read."""

    BOOT = "12345678123412341234123456789abc"
    ROUTE = "22222222222222222222222222222222"

    def setUp(self):
        for held in (
            canon_reading._CLIENTS,
            canon_reading._BOOTSTRAP,
            canon_reading._INDEX,
            canon_reading._PAGES,
            canon_reading._WHOLE,
        ):
            held.clear()
        self.calls, self.edited = [], "2026-12-15T22:53:00.000Z"
        index = {
            "schema": "lifeos.navigation.v1",
            "routes": [
                {
                    "key": "platform_canon",
                    "url": "https://app.notion.com/p/" + self.ROUTE,
                    "availability": "approved_canon",
                }
            ],
            "task_type_routes": [{"task_type": "coding", "must_read": ["platform_canon"]}],
        }
        test = self

        class Client:
            def __init__(self, *a, **k):
                pass

            def call(self, method, path, body=None):
                test.calls.append("search")
                title = {"type": "title", "title": [{"plain_text": canon_reading.BOOTSTRAP_TITLE}]}
                return {"results": [{"id": test.BOOT, "properties": {"t": title}}], "has_more": False}

            def get_page(self, page_id):
                test.calls.append("page " + page_id[:4])
                title = canon_reading.BOOTSTRAP_TITLE if page_id == test.BOOT else "Platform"
                when = test.edited if page_id == test.BOOT else "2026-12-01T10:00:00.000Z"
                return {
                    "id": page_id,
                    "last_edited_time": when,
                    "properties": {"t": {"type": "title", "title": [{"plain_text": title}]}},
                }

        def fetch(client):
            def read(page_id):
                test.calls.append("body " + page_id[:4])
                from datetime import datetime

                modified = datetime.fromisoformat(test.edited.replace("Z", "+00:00"))
                return {"text": "```json\n" + json.dumps(index) + "\n```", "modified": modified, "title": "Bootstrap"}

            return read

        self.patches = [
            mock.patch.object(canon_reading, "Client", Client),
            mock.patch.object(canon_reading.source_lookup, "notion_fetch", fetch),
            mock.patch.object(canon_reading, "PAGE_TTL", 0),
        ]
        for patch in self.patches:
            patch.start()
        self.env = {"NOTION_READONLY_TOKEN": "t"}

    def tearDown(self):
        for patch in self.patches:
            patch.stop()

    def check(self):
        route = canon_reading.resolve_sources("LIFE-1", "fix the code", self.env)
        return [canon_reading.read_live_source(source, self.env) for source in route["sources"]]


class LiveCheckCostTests(FakeNotion):
    """A dispatch check reads revisions, not bodies: after the first, one GET per Notion page and no search."""

    def test_a_client_serves_one_check_only_so_a_rate_limit_slowdown_never_outlives_it(self):
        canon_reading._CLIENTS.clear()
        self.enterContext(mock.patch.object(canon_reading, "PAGE_TTL", 5))
        first = canon_reading._client_for("t")
        self.assertIs(canon_reading._client_for("t"), first)  # within one check
        with mock.patch.object(canon_reading.time, "monotonic", return_value=canon_reading.time.monotonic() + 6):
            self.assertIsNot(canon_reading._client_for("t"), first)

    def test_the_second_check_makes_no_search_and_no_body_read_and_an_edited_bootstrap_is_read_again(self):
        first = self.check()
        self.assertEqual([r["revision"] for r in first], ["2026-12-15T22:53:00+00:00", "2026-12-01T10:00:00+00:00"])
        self.calls.clear()
        self.check()
        self.assertEqual(
            self.calls,
            ["page " + self.BOOT[:4], "page " + self.BOOT[:4], "page " + self.BOOT[:4], "page " + self.ROUTE[:4]],
        )
        self.calls.clear()
        self.edited = "2026-12-16T01:00:00.000Z"
        self.assertEqual(self.check()[0]["revision"], "2026-12-16T01:00:00+00:00")
        self.assertIn("body " + self.BOOT[:4], self.calls)
        self.assertNotIn("search", self.calls)


class TaskStartPrefaceDispatchTests(unittest.TestCase):
    def test_a_task_naming_no_component_still_gets_a_receipt_from_the_platform_runtime_owner(self):
        page = {"revision": "r", "completeness": "complete"}
        seen = {}

        def routes(index, kind, text, dispatch=False):
            seen["dispatch"] = dispatch
            return []

        index = {
            "routes": [{"key": "shared_access_requirements"}],
            "assistant_role": {"memory_pointer": "https://app.notion.com/p/" + "c" * 32},
        }
        with (
            mock.patch.object(
                canon_reading, "_current_index", return_value=(None, None, index, {**page, "page_id": "b" * 32})
            ),
            mock.patch.object(canon_reading, "_whole", side_effect=lambda _c, _k, pid, _f: {**page, "page_id": pid}),
            mock.patch.object(canon_reading, "_role_page", return_value="https://app.notion.com/p/" + "d" * 32),
            mock.patch.object(canon_reading, "_route_pages", side_effect=routes),
        ):
            out = canon_reading.task_start_preface(
                "claude", "implement nothing, repo proof", {"NOTION_READONLY_TOKEN": "t"}
            )
        self.assertTrue(seen["dispatch"])
        self.assertTrue(out.startswith("TASK-START CANON RECEIPT"))


class TaskStartReceiptOnReleaseTests(FakeNotion):
    """A gateway release has no checkout: repo canon and AGENTS.md come from GitHub main, and a receipt after the
    first reads no page body again until that page changes."""

    MEMORY = "33333333333333333333333333333333"

    def setUp(self):
        super().setUp()
        repo = "https://github.com/jimmarkunas/life-os-v7"
        index = {
            "schema": "lifeos.navigation.v1",
            "routes": [
                {"key": "platform_canon", "url": "https://app.notion.com/p/" + self.ROUTE},
                {"key": "shared_access_requirements", "url": "https://app.notion.com/p/" + self.ROUTE},
                {"key": "development_policy", "url": repo + "/blob/main/docs/policy.md"},
                {"key": "implementation", "url": repo},
            ],
            "task_type_routes": [
                {"task_type": "coding", "must_read": ["platform_canon", "development_policy", "implementation"]}
            ],
            "assistant_role": {"memory_pointer": "https://app.notion.com/p/" + self.MEMORY},
        }
        self.enterContext(mock.patch.object(canon_reading, "_index_text", return_value=index))
        self.github = []

        def revision(url, _env):
            self.github.append(url.rsplit("/", 1)[-1])
            return "f" * 40

        self.enterContext(mock.patch.object(canon_reading, "_github_revision", side_effect=revision))
        self.enterContext(mock.patch.object(canon_reading.Path, "read_bytes", side_effect=AssertionError("disk")))

    def receipt(self):
        out = canon_reading.task_start_preface("vsc-cc9", "say hello", self.env)
        return json.loads(out.split("\n", 1)[1])

    def test_repo_canon_and_the_coding_role_page_come_from_github_and_plain_text_takes_the_coding_route(self):
        got = self.receipt()
        self.assertEqual(got["task_type"], "coding")
        self.assertEqual(got["role_page"], "repo:AGENTS.md")
        self.assertEqual(sorted(self.github), ["AGENTS.md", "life-os-v7", "policy.md"])
        ids = [page["page_id"] for page in got["canon"]]
        self.assertEqual(ids[1:3], ["repo:AGENTS.md", self.MEMORY])
        self.assertIn("repo:life-os-v7/docs/policy.md", ids)
        self.assertIn("repo:life-os-v7", ids)

    def test_a_second_receipt_reads_no_body_and_makes_no_search(self):
        self.receipt()
        self.calls.clear()
        self.receipt()
        self.assertNotIn("search", self.calls)
        self.assertFalse([call for call in self.calls if call.startswith("body")])


if __name__ == "__main__":
    unittest.main()
