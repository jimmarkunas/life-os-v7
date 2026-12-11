import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

import notion_block_batch_dispatch as dispatch  # noqa: E402

PAGE = "0" * 8 + "-1111-2222-3333-" + "4" * 12


def go(inputs, printed):
    seen = {}

    def run(argv):
        seen["argv"] = argv
        seen["spec"] = json.loads(Path(argv[0]).read_text())
        print(printed)
        return 0

    with tempfile.TemporaryDirectory() as tmp:
        event = Path(tmp) / "event.json"
        event.write_text(json.dumps({"inputs": inputs}))
        out = io.StringIO()
        code = dispatch.main(str(event), tmp, run=run, out=out)
    return code, out.getvalue(), seen


class Dispatch(unittest.TestCase):
    def test_plan_is_the_default_and_every_notion_id_is_redacted_but_hashes_stay(self):
        sha = "ab" * 32
        code, out, seen = go(
            {"page_id": PAGE}, json.dumps({"page_id": PAGE.replace("-", ""), "sha256": sha, "child": PAGE})
        )
        self.assertEqual((code, seen["argv"][1:]), (0, []))
        self.assertEqual(seen["spec"]["allow"], [PAGE])
        self.assertEqual(seen["spec"]["items"][0]["auto"], {"max_chars": 10_000})
        self.assertNotIn("1111", out)
        self.assertIn(sha, out)
        self.assertEqual(out.count("<id>"), 2)

    def test_apply_remove_quotes_the_planned_revision_and_hash(self):
        inputs = {
            "page_id": PAGE,
            "mode": "apply-remove",
            "expect_revision": "2026-12-03T20:00:00.000Z",
            "expect_sha256": "cd" * 32,
        }
        _, _, seen = go(inputs, "{}")
        self.assertEqual(seen["argv"][1:], ["--apply", "--remove"])
        self.assertEqual(seen["spec"]["items"][0]["expect_sha256"], "cd" * 32)

    def test_a_bad_page_id_or_mode_is_refused_before_any_run(self):
        for inputs in ({"page_id": "not-an-id"}, {"page_id": PAGE, "mode": "delete"}):
            code, out, seen = go(inputs, "{}")
            self.assertEqual((code, out.strip(), seen), (2, '{"error": "bad_input"}', {}))


class Nested(unittest.TestCase):
    def run_mode(self, inputs, client):
        with tempfile.TemporaryDirectory() as tmp:
            event = Path(tmp) / "event.json"
            event.write_text(json.dumps({"inputs": inputs}))
            out = io.StringIO()
            code = dispatch.main(str(event), tmp, out=out, client=client)
        return code, out.getvalue()

    def test_unwrap_is_a_dry_run_unless_confirmed_and_prints_no_id(self):
        from tests.platform.test_nest_split import PAGE as TOGGLE, EditingNotion, toggle_page

        f = EditingNotion()
        toggle_page(f)
        code, out = self.run_mode({"page_id": TOGGLE, "mode": "unwrap"}, f)
        self.assertEqual((code, json.loads(out)["state"], f.writes), (0, "planned", []))
        self.assertNotIn("3333", out)

    def test_mark_logical_needs_a_parent_id(self):
        code, out = self.run_mode({"page_id": PAGE, "mode": "mark-logical"}, object())
        self.assertEqual((code, json.loads(out)["reason"]), (1, "bad_input"))

    def test_reorganize_passes_its_numbers_and_is_a_dry_run_unless_confirmed(self):
        seen = {}

        def fake(client, page, apply, max_chars, cuts, drop, prefix):
            seen.update(apply=apply, max_chars=max_chars, cuts=cuts, drop=drop, prefix=prefix)
            return {"page_id": page, "state": "planned"}

        from lifeos.platform.notion import nest_split
        from unittest import mock

        with mock.patch.object(nest_split, "reorganize", fake):
            code, out = self.run_mode(
                {"page_id": PAGE, "mode": "reorganize", "cuts": "8, 51", "drop": "95,114", "prefix": "Reading"},
                object(),
            )
        self.assertEqual((code, json.loads(out)["page_id"]), (0, "<id>"))
        self.assertEqual(
            seen, {"apply": False, "max_chars": 10_000, "cuts": [8, 51], "drop": [95, 114], "prefix": "Reading"}
        )
