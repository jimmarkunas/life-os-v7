"""Independent synthetic probes for Notion preservation and reconstruction contracts."""

import hashlib
import json
import unittest
from datetime import datetime, timedelta, timezone

from lifeos.platform import reconstruction as R
from lifeos.platform import source_lookup as S

NOW = datetime(2026, 12, 1, 22, 0, tzinfo=timezone.utc)
PAGE = "00000000-0000-0000-0000-000000000102"
C1 = "00000000-0000-0000-0000-000000000201"
C2 = "00000000-0000-0000-0000-000000000202"
UNRELATED = "00000000-0000-0000-0000-000000000203"
UNLISTED = "00000000-0000-0000-0000-000000000204"
SERIALIZER = "lifeos-plain/1"


def _attachment_identity(block):
    """Return durable media identity only; signed file URLs and source text are deliberately excluded."""
    kind = block.get("type")
    body = block.get(kind) or {}
    file_obj = body.get("file") or body.get("external") or {}
    return block.get("id"), kind, file_obj.get("name")


def _database_record_identity(page):
    """Fingerprint stable row placement and properties without copying page body or transient URLs."""
    parent = page.get("parent") or {}
    props = page.get("properties") or {}
    return (
        page.get("id"),
        parent.get("type"),
        parent.get("data_source_id") or parent.get("database_id"),
        json.dumps(props, sort_keys=True, separators=(",", ":")),
    )


def _assert_unique_preserved(testcase, before, after):
    testcase.assertEqual(len({item[0] for item in before}), len(before), "baseline identities must be unique")
    testcase.assertEqual(len({item[0] for item in after}), len(after), "result identities must be unique")
    testcase.assertEqual(
        {item[0]: item[1:] for item in after},
        {item[0]: item[1:] for item in before},
        "stable identities, placement, and properties must persist",
    )


class NativePreservationContracts(unittest.TestCase):
    def test_attachment_inventory_detects_missing_recreated_or_changed_native_blocks(self):
        before_blocks = [
            {
                "id": "attachment-image-1",
                "type": "image",
                "image": {"type": "file", "file": {"name": "chart.png", "url": "signed-before"}},
            },
            {
                "id": "attachment-pdf-2",
                "type": "file",
                "file": {
                    "type": "external",
                    "external": {"name": "brief.pdf", "url": "https://example.test/brief.pdf"},
                },
            },
        ]
        after_blocks = [dict(block) for block in before_blocks]
        before = [_attachment_identity(block) for block in before_blocks]
        after = [_attachment_identity(block) for block in after_blocks]
        _assert_unique_preserved(self, before, after)

        refreshed_url_blocks = [
            {**before_blocks[0], "image": {"type": "file", "file": {"name": "chart.png", "url": "signed-after"}}},
            before_blocks[1],
        ]
        _assert_unique_preserved(self, before, [_attachment_identity(block) for block in refreshed_url_blocks])

        # The logical-text serializer emits only a type marker, so a text hash cannot prove media identity.
        self.assertEqual(S._block_lines(before_blocks[0], "image"), ["[image]"])
        self.assertEqual(S._block_lines(before_blocks[1], "file"), ["[file]"])
        self.assertNotEqual(
            _attachment_identity(before_blocks[0]),
            _attachment_identity({**before_blocks[0], "id": "replacement-image"}),
        )

        with self.assertRaises(AssertionError):
            _assert_unique_preserved(self, before, after[:1])
        with self.assertRaises(AssertionError):
            _assert_unique_preserved(self, before, [after[0], after[0]])
        with self.assertRaises(AssertionError):
            _assert_unique_preserved(self, before, [after[0], ("replacement-pdf", *after[1][1:])])

    def test_all_39_database_record_fingerprints_require_same_rows_parent_and_properties(self):
        source_id = "synthetic-data-source"
        rows = [
            {
                "id": f"synthetic-row-{index:02d}",
                "parent": {"type": "data_source_id", "data_source_id": source_id},
                "properties": {
                    "Requirement ID": {"rich_text": [{"plain_text": f"R-{index:02d}"}]},
                    "Status": {"select": {"name": "Active"}},
                },
                "body": "synthetic body intentionally excluded from this identity fingerprint",
            }
            for index in range(39)
        ]
        before = [_database_record_identity(page) for page in rows]
        # Query result ordering may change; identity and each record's native parent/properties may not.
        after = [_database_record_identity(page) for page in reversed(rows)]
        _assert_unique_preserved(self, before, after)

        mutated = [dict(page) for page in rows]
        mutated[-1] = {
            **mutated[-1],
            "properties": {**mutated[-1]["properties"], "Status": {"select": {"name": "Archived"}}},
        }
        with self.assertRaises(AssertionError):
            _assert_unique_preserved(self, before, [_database_record_identity(page) for page in mutated])

        with self.assertRaises(AssertionError):
            _assert_unique_preserved(self, before, before[:-1])

        moved = {**rows[0], "parent": {"type": "database_id", "database_id": "different-container"}}
        with self.assertRaises(AssertionError):
            _assert_unique_preserved(self, before, [_database_record_identity(moved), *before[1:]])


class UnreachableCursorClient:
    def __init__(self):
        self.calls = []

    def get_page(self, page_id):
        return {
            "last_edited_time": "2026-12-01T21:00:00.000Z",
            "properties": {"Name": {"type": "title", "title": [{"plain_text": "Synthetic"}]}},
        }

    def call(self, method, path, body=None):
        self.calls.append(path)
        if len(self.calls) == 1:
            return {
                "results": [],
                "has_more": True,
                "next_cursor": "synthetic-invalid-cursor",
            }
        error = S.NotionError("NOTION_HTTP_400")
        error.detail = "validation_error body.start_cursor"
        raise error


class CursorContract(unittest.TestCase):
    def test_invalid_continuation_never_returns_partial_content_and_records_current_reason(self):
        """The API's invalid start_cursor detail is currently misclassified as source_unavailable.

        The retrieval contract calls an unreachable continuation incomplete_source. This captures the
        reproducible current result for OC to correct; the contract verdict is FAIL until that correction
        maps the cursor-specific error to incomplete_source.
        """
        client = UnreachableCursorClient()
        with self.assertRaises(S.LookupError_) as raised:
            S.read_source({"source": "notion", "page_id": PAGE}, {"notion": S.notion_fetch(client)}, NOW)
        self.assertEqual(raised.exception.reason, "source_unavailable")
        self.assertEqual(len(client.calls), 2)

    def test_client_can_prove_a_join_from_truncated_markers_when_final_slice_complete_flag_is_false(self):
        source = "0123456789"
        fetchers = {
            "github": lambda path, ref: {
                "commit": "a" * 40,
                "last_change": "b" * 40,
                "blob": "c" * 40,
                "modified": NOW,
                "text": source,
            }
        }
        first = S.read_source({"source": "github", "path": "synthetic.md", "max_chars": 4}, fetchers, NOW)
        final = S.read_source(
            {
                "source": "github",
                "path": "synthetic.md",
                "offset": first["next_offset"],
                "max_chars": 10,
                "expect_sha256": first["content_sha256"],
            },
            fetchers,
            NOW,
        )
        joined = first["content"] + final["content"]
        self.assertTrue(first["truncated"])
        self.assertFalse(final["truncated"])
        self.assertFalse(final["complete"])
        self.assertEqual(joined, source)
        self.assertEqual(final["content_sha256"], hashlib.sha256(joined.encode()).hexdigest())


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _fenced(manifest):
    return "```json\n" + json.dumps(manifest) + "\n```"


def _master_body():
    return f"retained master header\n[child_page {C1} First]\n[child_page {C2} Second]\n[child_page {UNRELATED} Existing reference]"


def _manifest(body, segments, original, join="\n---\n"):
    return {
        "schema": R.SCHEMA,
        "serializer": SERIALIZER,
        "unit": "code_points",
        "hash": "sha256",
        "join": join,
        "original": {"length": len(original), "sha256": _sha(original)},
        "segments": segments,
    }


def _read(master_body, manifest, pages):
    master = master_body + "\n" + _fenced(manifest)
    pages = {R.page_key(page_id): page for page_id, page in pages.items()}

    def fetch(page_id):
        if page_id not in pages:
            raise S.LookupError_("unknown_source")
        return pages[page_id]

    return R.logical_text(master, fetch, SERIALIZER, NOW, timedelta(days=1), (R.page_key(PAGE),))


class IndependentReconstructionFixtures(unittest.TestCase):
    def setUp(self):
        self.body = _master_body()
        stamp = datetime(2026, 12, 1, 21, 0, tzinfo=timezone.utc)
        self.c1 = "## Repeated header\n```json\n{\"keep\": true}\n```\n[LITERAL: preserve exactly]"
        self.c2_raw = (
            "## Repeated header\n"
            "Contact [writer@example.com](mailto:writer@example.com)\n"
            "</b>[<b>example.com</b>](https://example.com)<b>\n"
            "Name | Value\n--- | ---\nItem | 1"
        )
        self.c2_original = (
            "## Repeated header\nContact writer@example.com\nexample.com\nName | Value\n--- | ---\nItem | 1"
        )
        self.master_piece = "retained master header"
        self.pages = {
            C1: {"id": C1, "modified": stamp, "text": self.c1},
            C2: {"id": C2, "modified": stamp, "text": self.c2_raw},
        }
        self.segments = [
            {
                "type": "master",
                "start": 0,
                "end": len(self.master_piece),
                "sha256": _sha(self.master_piece),
            },
            {
                "type": "child",
                "page_id": C2,
                "transforms": [
                    {"id": "mailto_self_link", "count": 1},
                    {"id": "bold_domain_autolink", "count": 1},
                ],
            },
            {"type": "reference", "page_id": UNRELATED},
            {"type": "child", "page_id": C1},
        ]
        self.original = "\n---\n".join((self.master_piece, self.c2_original, self.c1))

    def test_ordered_children_keep_retained_text_references_tables_and_literal_formatting(self):
        text, detail = _read(self.body, _manifest(self.body, self.segments, self.original), self.pages)
        self.assertEqual(text, self.original)
        self.assertEqual([child["page_id"] for child in detail["children"]], [R.page_key(C2), R.page_key(C1)])
        self.assertEqual(text.count("## Repeated header"), 2)
        self.assertIn('```json\n{"keep": true}\n```', text)
        self.assertIn("[LITERAL: preserve exactly]", text)
        self.assertIn("Name | Value\n--- | ---\nItem | 1", text)
        self.assertNotIn(UNRELATED, text)

    def test_reordered_segments_wrong_original_hash_and_wrong_pinned_revision_fail_closed(self):
        base = _manifest(self.body, self.segments, self.original)
        reordered = {**base, "segments": [base["segments"][0], base["segments"][3], *base["segments"][1:3]]}
        with self.assertRaises(R.ReconstructionError) as caught:
            _read(self.body, reordered, self.pages)
        self.assertEqual(caught.exception.reason, "reconstruction_mismatch")

        wrong_hash = {**base, "original": {"length": len(self.original), "sha256": "0" * 64}}
        with self.assertRaises(R.ReconstructionError) as caught:
            _read(self.body, wrong_hash, self.pages)
        self.assertEqual(caught.exception.reason, "reconstruction_mismatch")

        pinned = [*self.segments[:1], {**self.segments[1], "revision": "2020-01-01T00:00:00+00:00"}, *self.segments[2:]]
        with self.assertRaises(R.ReconstructionError) as caught:
            _read(self.body, _manifest(self.body, pinned, self.original), self.pages)
        self.assertEqual(caught.exception.reason, "revision_changed")

    def test_missing_and_unlisted_children_are_refused(self):
        with self.assertRaises(S.LookupError_) as caught:
            _read(self.body, _manifest(self.body, self.segments, self.original), {C1: self.pages[C1]})
        self.assertEqual(caught.exception.reason, "unknown_source")

        unauthorized = [*self.segments[:1], {**self.segments[1], "page_id": UNLISTED}, *self.segments[2:]]
        with self.assertRaises(R.ReconstructionError) as caught:
            _read(self.body, _manifest(self.body, unauthorized, self.original), self.pages)
        self.assertEqual(caught.exception.reason, "unauthorized_segment")

    def test_a_cycle_through_a_logical_child_is_refused(self):
        nested_body = f"[child_page {PAGE} Parent]"
        nested_original = "cycle"
        nested = _manifest(nested_body, [{"type": "child", "page_id": PAGE, "logical": True}], nested_original)
        pages = {C1: {"id": C1, "modified": NOW, "text": nested_body + "\n" + _fenced(nested)}}
        outer_segments = [{"type": "child", "page_id": C1, "logical": True}]
        with self.assertRaises(R.ReconstructionError) as caught:
            _read(self.body, _manifest(self.body, outer_segments, nested_original), pages)
        self.assertEqual(caught.exception.reason, "reconstruction_invalid")

    def test_native_table_rows_and_repeated_headers_survive_logical_reconstruction(self):
        class NativeTableClient:
            def __init__(self, manifest):
                self.manifest = manifest

            def get_page(self, page_id):
                return {
                    "last_edited_time": "2026-12-01T21:00:00.000Z",
                    "properties": {"Name": {"type": "title", "title": [{"plain_text": "Synthetic"}]}},
                }

            def call(self, method, path, body=None):
                parent = path.split("/")[2].split("?")[0]
                if parent == PAGE.replace("-", ""):
                    return {
                        "results": [
                            {
                                "id": "opening",
                                "type": "paragraph",
                                "has_children": False,
                                "paragraph": {"rich_text": [{"plain_text": "opening"}]},
                            },
                            {
                                "id": C1,
                                "type": "child_page",
                                "has_children": True,
                                "child_page": {"title": "Rows"},
                            },
                            {
                                "id": "manifest",
                                "type": "code",
                                "has_children": False,
                                "code": {"language": "json", "rich_text": [{"plain_text": json.dumps(self.manifest)}]},
                            },
                        ],
                        "has_more": False,
                    }
                if parent == C1.replace("-", ""):
                    return {
                        "results": [{"id": "table", "type": "table", "has_children": True, "table": {}}],
                        "has_more": False,
                    }
                if parent == "table":
                    rows = (("Field", "Value"), ("one", "1"), ("Field", "Value"), ("two", "2"))
                    return {
                        "results": [
                            {
                                "id": f"row-{index}",
                                "type": "table_row",
                                "has_children": False,
                                "table_row": {"cells": [[{"plain_text": cell}] for cell in row]},
                            }
                            for index, row in enumerate(rows)
                        ],
                        "has_more": False,
                    }
                raise AssertionError("unexpected synthetic block parent")

        table_text = "Field | Value\none | 1\nField | Value\ntwo | 2"
        body = f"opening\n[child_page {C1} Rows]"
        original = "opening\n" + table_text
        manifest = _manifest(
            body,
            [
                {"type": "master", "start": 0, "end": len("opening"), "sha256": _sha("opening")},
                {"type": "child", "page_id": C1},
            ],
            original,
            join="\n",
        )
        fetcher = S.notion_fetch(NativeTableClient(manifest))
        out = S.read_source({"source": "notion", "page_id": PAGE, "view": "logical"}, {"notion": fetcher}, NOW)
        self.assertEqual(out["content"], original)
        self.assertEqual(out["content"].count("Field | Value"), 2)


if __name__ == "__main__":
    unittest.main()
