import unittest
from dataclasses import asdict
from io import StringIO

from lifeos.platform.notion import notion_credential_audit as audit


class TextScanTests(unittest.TestCase):
    def test_password_assignment_returns_location_and_category_without_value(self):
        marker = "synthetic-never-real-password-731"
        findings = audit.scan_text(f'password = "{marker}"', "property[2]")

        self.assertEqual([(item.category, item.location) for item in findings], [("password", "property[2]")])
        self.assertNotIn(marker, repr([asdict(item) for item in findings]))

    def test_placeholder_assignment_is_not_reported_as_a_credential(self):
        self.assertEqual(audit.scan_text("api_key = YOUR_API_KEY_HERE", "code_block[0]"), [])

    def test_private_key_header_reports_only_its_category(self):
        marker = "synthetic-never-real-private-key-line"
        header = "-----BEGIN " + "PRIVATE KEY-----\n"
        findings = audit.scan_text(f"{header}{marker}", "block[3]")

        self.assertEqual([item.category for item in findings], ["private_key"])
        self.assertNotIn(marker, repr([asdict(item) for item in findings]))

    def test_short_password_values_are_detected_from_password_context(self):
        findings = audit.scan_text("password=abc", "properties[0]")
        self.assertEqual([item.category for item in findings], ["password"])

    def test_nested_table_text_is_discovered_but_signed_file_url_is_skipped(self):
        marker = "synthetic-never-real-api-token-284"
        content = {
            "type": "table_row",
            "table_row": {
                "cells": [[{"plain_text": f"access_token={marker}"}], [{"plain_text": "ordinary note"}]],
            },
            "file": {"url": "https://files.example.invalid/download?signature=synthetic-signed-value"},
        }

        fields = list(audit._iter_text_fields(content, "block[4]"))
        hits = [audit.scan_text(text, location) for location, text in fields]
        flattened = [item for group in hits for item in group]

        self.assertEqual([item.category for item in flattened], ["token"])
        serialized = repr([asdict(item) for item in flattened])
        self.assertNotIn(marker, serialized)
        self.assertNotIn("synthetic-signed-value", serialized)


class NotionClientFixture:
    def __init__(self, pages=None, data_sources=None, blocks=None, rows=None, search_status=None):
        self.pages = pages or {}
        self.data_sources = data_sources or []
        self.blocks = blocks or {}
        self.rows = rows or {}
        self.search_status = search_status

    def call(self, method, path, body=None):
        if path == "/search":
            kind = (body.get("filter") or {}).get("value")
            results = self.pages.values() if kind == "page" else self.data_sources
            response = {"results": list(results), "has_more": False}
            if self.search_status:
                response["request_status"] = self.search_status
            return response
        if "/blocks/" in path and path.endswith("/children?page_size=100"):
            block_id = path.split("/blocks/", 1)[1].split("/children", 1)[0]
            return {"results": self.blocks.get(block_id, []), "has_more": False}
        raise AssertionError("unexpected synthetic API route")

    def get_page(self, page_id):
        return self.pages[page_id]

    def query_data_source(self, source_id, body):
        return {"results": self.rows.get(source_id, []), "has_more": False}


class AuditTests(unittest.TestCase):
    def test_report_contains_only_metadata_and_marks_search_coverage_unverified(self):
        marker = "synthetic-never-real-password-842"
        page = {
            "id": "synthetic-page-1",
            "url": "https://www.notion.so/synthetic-page-1",
            "properties": {
                "Name": {"type": "title", "title": [{"plain_text": "Control notes"}]},
                "Notes": {"type": "rich_text", "rich_text": [{"plain_text": f"password={marker}"}]},
            },
        }
        client = NotionClientFixture(
            pages={page["id"]: page},
            blocks={page["id"]: [{"id": "synthetic-block-1", "type": "paragraph", "paragraph": {"rich_text": []}}]},
        )

        report = audit.audit_workspace(client)
        payload = repr(report.as_dict())

        self.assertEqual(len(report.findings), 1)
        finding = report.findings[0]
        self.assertEqual(finding.category, "password")
        self.assertEqual(finding.confidence, "suspected")
        self.assertEqual(finding.activity_status, "unknown")
        self.assertEqual(finding.bitwarden_status, "unknown")
        self.assertNotIn(marker, payload)
        self.assertFalse(report.coverage.complete)
        self.assertTrue(report.coverage.unverified)

    def test_cli_output_does_not_repeat_source_text_or_sensitive_title(self):
        marker = "synthetic-never-real-title-" + "ghp_" + "ABCDEFGHIJKLMNOPQRSTUVWXYZ123456"
        page = {
            "id": "synthetic-page-2",
            "url": "https://www.notion.so/synthetic-page-2",
            "properties": {
                "Name": {"type": "title", "title": [{"plain_text": marker}]},
                "Notes": {"type": "rich_text", "rich_text": [{"plain_text": "api_key=synthetic-never-real-value-929"}]},
            },
        }
        client = NotionClientFixture(pages={page["id"]: page}, blocks={page["id"]: []})
        output = StringIO()

        audit.main(client=client, stdout=output)

        self.assertNotIn(marker, output.getvalue())
        self.assertNotIn("synthetic-never-real-value-929", output.getvalue())

    def test_finding_withholds_unclassified_title_text_and_rebuilds_source_link(self):
        marker = "synthetic-title-could-be-an-unlabeled-secret-917"
        page_id = "a" * 32
        page = {
            "id": page_id,
            "url": f"https://www.notion.so/{marker}",
            "properties": {
                "Name": {"type": "title", "title": [{"plain_text": marker}]},
                "Notes": {"type": "rich_text", "rich_text": [{"plain_text": "password=value"}]},
            },
        }
        report = audit.audit_workspace(NotionClientFixture(pages={page_id: page}, blocks={page_id: []}))
        finding = report.findings[0]

        self.assertEqual(finding.source_title, "[page title withheld]")
        self.assertEqual(finding.source_url, f"https://www.notion.so/{page_id}")
        self.assertNotIn(marker, repr(report.as_dict()))

    def test_untrusted_property_names_do_not_escape_as_finding_locations(self):
        property_marker = "synthetic-never-real-property-label-934"
        value_marker = "synthetic-never-real-password-935"
        page = {
            "id": "synthetic-page-3",
            "url": "https://www.notion.so/synthetic-page-3",
            "properties": {
                "Name": {"type": "title", "title": [{"plain_text": "Safe title"}]},
                property_marker: {"type": "rich_text", "rich_text": [{"plain_text": f"password={value_marker}"}]},
            },
        }
        client = NotionClientFixture(pages={page["id"]: page}, blocks={page["id"]: []})

        report = audit.audit_workspace(client)

        self.assertNotIn(property_marker, repr(report.as_dict()))
        self.assertNotIn(value_marker, repr(report.as_dict()))

    def test_database_rows_nested_table_cells_and_attachments_are_accounted_for(self):
        marker = "synthetic-never-real-api-key-319"
        parent = {
            "id": "synthetic-parent-page",
            "url": "https://www.notion.so/synthetic-parent-page",
            "properties": {"Name": {"type": "title", "title": [{"plain_text": "Parent"}]}},
        }
        row = {
            "id": "synthetic-row-page",
            "url": "https://www.notion.so/synthetic-row-page",
            "properties": {
                "Name": {"type": "title", "title": [{"plain_text": "Row"}]},
                "Settings": {"type": "rich_text", "rich_text": [{"plain_text": f"api_key={marker}"}]},
            },
        }
        source = {"id": "synthetic-data-source", "object": "data_source"}
        client = NotionClientFixture(
            pages={parent["id"]: parent, row["id"]: row},
            data_sources=[source],
            rows={source["id"]: [row]},
            blocks={
                parent["id"]: [
                    {"id": "synthetic-table", "type": "table", "has_children": True, "table": {}},
                    {
                        "id": "synthetic-file",
                        "type": "file",
                        "file": {"url": "https://files.invalid/?signature=synthetic"},
                    },
                ],
                "synthetic-table": [
                    {
                        "id": "synthetic-row",
                        "type": "table_row",
                        "table_row": {"cells": [[{"plain_text": f"api_key={marker}"}]]},
                    }
                ],
                row["id"]: [],
            },
        )

        report = audit.audit_workspace(client)
        payload = repr(report.as_dict())

        self.assertGreaterEqual(len(report.findings), 2)
        self.assertEqual(report.coverage.data_sources_scanned, 1)
        self.assertEqual(report.coverage.attachments_unverified, 1)
        self.assertNotIn(marker, payload)
        self.assertNotIn("signature=synthetic", payload)

    def test_api_exception_text_is_suppressed(self):
        marker = "synthetic-never-real-error-payload"

        class BrokenClient:
            def call(self, *_args, **_kwargs):
                raise RuntimeError(marker)

        report = audit.audit_workspace(BrokenClient())
        self.assertNotIn(marker, repr(report.as_dict()))
        self.assertTrue(report.coverage.unverified)

    def test_search_result_limit_is_explicitly_marked_unverified(self):
        page = {
            "id": "synthetic-page-4",
            "url": "https://www.notion.so/synthetic-page-4",
            "properties": {"Name": {"type": "title", "title": [{"plain_text": "Safe title"}]}},
        }
        client = NotionClientFixture(
            pages={page["id"]: page},
            blocks={page["id"]: []},
            search_status={"type": "complete", "incomplete_reason": "query_result_limit_reached"},
        )

        report = audit.audit_workspace(client)

        self.assertIn("search_results_incomplete", report.coverage.unverified)

    def test_search_pagination_continues_beyond_the_old_twenty_page_cap(self):
        class ManyPagesClient:
            def __init__(self):
                self.pages = {
                    f"synthetic-page-{index}": {
                        "id": f"synthetic-page-{index}",
                        "url": f"https://www.notion.so/synthetic-page-{index}",
                        "properties": {"Name": {"type": "title", "title": [{"plain_text": f"Page {index}"}]}},
                    }
                    for index in range(21)
                }

            def call(self, method, path, body=None):
                if path == "/search":
                    self.assert_no_query = "query" not in body
                    filter_value = body["filter"]["value"]
                    if filter_value != "page" or body["filter"].get("in_trash"):
                        return {"results": [], "has_more": False}
                    cursor = body.get("start_cursor")
                    start = int(cursor) if cursor else 0
                    results = [{"id": f"synthetic-page-{start}"}]
                    more = start < 20
                    return {"results": results, "has_more": more, "next_cursor": str(start + 1) if more else None}
                if path.startswith("/blocks/"):
                    return {"results": [], "has_more": False}
                raise AssertionError("unexpected synthetic API route")

            def get_page(self, page_id):
                return self.pages[page_id]

            def query_data_source(self, _source_id, _body):
                return {"results": [], "has_more": False}

        client = ManyPagesClient()
        report = audit.audit_workspace(client)

        self.assertEqual(report.coverage.pages_scanned, 21)
        self.assertTrue(client.assert_no_query)


class ParallelTests(unittest.TestCase):
    def tree(self, count=40):
        pages = {
            f"{n:032x}": {
                "id": f"{n:032x}",
                "url": f"https://www.notion.so/{n:032x}",
                "properties": {
                    "Notes": {"type": "rich_text", "rich_text": [{"plain_text": "password=synthetic-secret-1"}]}
                }
                if n % 7 == 0
                else {},
            }
            for n in range(1, count + 1)
        }
        blocks = {pid: [{"id": f"b{pid}", "type": "paragraph", "paragraph": {"rich_text": []}}] for pid in pages}
        return NotionClientFixture(pages=pages, blocks=blocks)

    def test_several_workers_find_the_same_pages_blocks_and_findings_as_one(self):
        one = audit.audit_workspace(self.tree(), workers=1)
        many = audit.audit_workspace(self.tree(), workers=8)
        self.assertEqual(one.coverage.pages_scanned, 40)
        self.assertEqual(
            (many.coverage.pages_scanned, many.coverage.blocks_scanned, many.coverage.unverified),
            (one.coverage.pages_scanned, one.coverage.blocks_scanned, one.coverage.unverified),
        )
        self.assertEqual(many.findings, one.findings)
        self.assertEqual(len(many.findings), 5)

    def test_a_search_result_that_is_already_the_whole_page_is_not_fetched_again(self):
        tree = self.tree(10)
        fetched = []
        original = tree.get_page
        tree.get_page = lambda pid: fetched.append(pid) or original(pid)
        report = audit.audit_workspace(tree, workers=4)
        self.assertEqual((report.coverage.pages_scanned, fetched), (10, []))

    def test_trashed_and_archived_pages_are_counted_but_their_content_is_not_read(self):
        tree = self.tree(6)
        for index, page in enumerate(tree.pages.values()):
            if index < 2:
                page["in_trash"] = True
            elif index < 3:
                page["is_archived"] = True
        report = audit.audit_workspace(tree, workers=2)
        c = report.coverage
        self.assertEqual((c.pages_scanned, c.trashed_pages_seen, c.archived_pages_seen), (3, 2, 1))
        self.assertIn("trashed_and_archived_page_content_not_read", c.unverified)

    def test_a_pool_spreads_calls_over_every_token_and_counts_them_all(self):
        class Lane(NotionClientFixture):
            calls = 0

            def call(self, method, path, body=None):
                Lane.calls += 1
                self.mine = getattr(self, "mine", 0) + 1
                return super().call(method, path, body)

        tree = self.tree()
        lanes = []
        for _ in range(4):
            lane = Lane(pages=tree.pages, blocks=tree.blocks)
            lanes.append(lane)
        report = audit.audit_workspace(audit.ClientPool(lanes), workers=12)
        self.assertEqual(report.coverage.pages_scanned, 40)
        self.assertTrue(all(getattr(lane, "mine", 0) > 0 for lane in lanes))

    def test_scan_tokens_in_the_environment_make_one_client_each_and_none_falls_back_to_the_one_token(self):
        env = {"NOTION_SCAN_TOKEN_1": "a" * 30, "NOTION_SCAN_TOKEN_2": "b" * 30, "NOTION_SCAN_TOKEN_4": "c" * 30}
        self.assertEqual(len(audit.scan_clients(env)), 3)
        self.assertEqual(len(audit.scan_clients({"NOTION_API_TOKEN": "d" * 30})), 1)


class EntrypointTests(unittest.TestCase):
    def test_the_command_line_entry_is_the_last_statement_so_every_function_exists_when_it_runs(self):
        import ast
        from pathlib import Path

        tree = ast.parse(Path(audit.__file__).read_text())
        guards = [
            i for i, node in enumerate(tree.body) if isinstance(node, ast.If) and "__main__" in ast.dump(node.test)
        ]
        self.assertEqual(guards, [len(tree.body) - 1])


class IncrementalTests(unittest.TestCase):
    def tree(self):
        marker = "synthetic-secret-1"
        pages = {
            f"{n:032x}": {
                "id": f"{n:032x}",
                "url": f"https://www.notion.so/{n:032x}",
                "last_edited_time": "2026-11-30T10:00:00.000Z",
                "properties": {"Notes": {"type": "rich_text", "rich_text": [{"plain_text": f"password={marker}"}]}}
                if n == 3
                else {},
            }
            for n in range(1, 7)
        }
        blocks = {pid: [{"id": f"b{pid}", "type": "paragraph", "paragraph": {"rich_text": []}}] for pid in pages}
        return NotionClientFixture(pages=pages, blocks=blocks)

    def test_a_second_run_reads_only_pages_edited_since_and_keeps_the_findings_of_the_rest(self):
        state = {"pages": {}}
        first = audit.audit_workspace(self.tree(), workers=2, state=state)
        self.assertEqual((first.coverage.pages_scanned, first.coverage.pages_unchanged, len(first.findings)), (6, 0, 1))
        self.assertEqual(first.coverage.blocks_scanned, 6)
        again = self.tree()
        again.pages[f"{2:032x}"]["last_edited_time"] = "2026-12-01T09:00:00.000Z"
        second = audit.audit_workspace(again, workers=2, state=state)
        self.assertEqual((second.coverage.pages_scanned, second.coverage.pages_unchanged), (6, 5))
        self.assertEqual(second.coverage.blocks_scanned, 1)  # only the edited page was read
        self.assertEqual(second.findings, first.findings)

    def test_a_page_that_was_not_read_completely_is_read_again_and_state_is_metadata_only(self):
        state = {"pages": {"x" * 32: {"edited": "t", "ok": False, "findings": [], "children": []}}}
        tree = self.tree()
        audit.audit_workspace(tree, workers=1, state=state)
        text = repr(state)
        self.assertNotIn("synthetic-secret-1", text)
        self.assertTrue(all(row["ok"] for row in state["pages"].values()))

    def test_state_files_are_owner_only_and_replaced_whole(self):
        import os
        import tempfile

        path = os.path.join(tempfile.mkdtemp(), "state.json")
        audit.save_state(path, {"pages": {"a": {"edited": "t", "ok": True, "findings": [], "children": []}}})
        self.assertEqual(oct(os.stat(path).st_mode & 0o777), "0o600")
        self.assertEqual(audit.load_state(path)["pages"]["a"]["edited"], "t")
        self.assertEqual(audit.load_state(path + ".missing"), {"pages": {}})


class ManifestTests(unittest.TestCase):
    def test_the_manifest_has_ids_parents_sizes_and_gaps_but_never_text(self):
        secret = "synthetic-secret-1"
        parent = {"type": "page_id", "page_id": "a" * 32}
        pages = {
            f"{n:032x}": {
                "id": f"{n:032x}",
                "url": "https://www.notion.so/x",
                "created_time": "2026-01-01T00:00:00.000Z",
                "last_edited_time": "2026-11-30T10:00:00.000Z",
                "parent": parent,
                "properties": {"Notes": {"type": "rich_text", "rich_text": [{"plain_text": f"password={secret}"}]}},
            }
            for n in range(1, 4)
        }
        pages[f"{9:032x}"] = {"id": f"{9:032x}", "in_trash": True, "parent": parent, "properties": {}}
        nested = {
            "id": "n1",
            "type": "paragraph",
            "has_children": True,
            "paragraph": {"rich_text": [{"plain_text": "hello"}]},
        }
        blocks = {pid: [nested] for pid in pages}
        blocks["n1"] = [{"id": "n2", "type": "paragraph", "paragraph": {"rich_text": [{"plain_text": "world"}]}}]
        report = audit.audit_workspace(NotionClientFixture(pages=pages, blocks=blocks), workers=2)
        record = report.manifest["pages"][f"{1:032x}"]
        self.assertEqual(record["parent"], ["page_id", "a" * 32])
        self.assertEqual((record["blocks"], record["depth"]), (2, 2))
        self.assertGreater(record["chars"], len(secret))
        self.assertTrue(report.manifest["pages"][f"{9:032x}"]["trashed"])
        self.assertNotIn(secret, repr(report.manifest))
        self.assertNotIn("hello", repr(report.manifest))
        self.assertEqual(report.manifest["gaps"], [])


if __name__ == "__main__":
    unittest.main()
