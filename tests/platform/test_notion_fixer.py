"""The fixer's gates: what it may touch, the off switch, the daily limit, and output without ids. No Notion call."""

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from lifeos.platform.notion import notion_fixer as F

NOW = datetime(2026, 12, 26, 18, tzinfo=timezone.utc)
ROOT, HELD, ART, CANON = "a" * 32, "b" * 32, "c" * 32, "e" * 32
IDS = {"LIFEOS_NOTION_IDS": json.dumps({"MADE_UP_CANON": CANON})}


def page(parent=ROOT, kind="page_id", **more):
    return {"parent": [kind, parent], "edited": "2026-12-01T00:00:00.000Z", "chars": 100, "chars_v": 2, **more}


def manifest():
    return {
        "pages": {
            ROOT: page("", "workspace", title_key="r"),
            "1" * 32: page(title_key=""),  # untitled: a candidate
            "2" * 32: page(title_key="same"),  # a pair of same titles under one parent: a candidate
            "3" * 32: page(title_key="same"),
            "4" * 32: page(HELD, title_key=""),  # under a protected page: never touched
            "5" * 32: page(ART, title_key=""),  # under a creative page: never touched
            "6" * 32: page(title_key="", findings=[["x", "api_key"]]),  # a credential: listed only
            "7" * 32: page("d" * 32, "data_source_id", chars=40_000),  # a database row: never touched
            "8" * 32: page(links=["9" * 32], title_key="l"),  # links to a trashed page: a candidate
            "9" * 32: page(trashed=True, title_key="gone"),
            "f" * 32: page(CANON, title_key=""),  # under a page the code names: never touched
            HELD: page(title_key="h"),
            ART: page(title_key="a"),
            CANON: page(title_key="c"),
        }
    }


POLICY = {"protected": {HELD: "original"}, "creative": {ART: "chapters"}}


class Gates(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.tmp = Path(self.folder.name)

    def tearDown(self):
        self.folder.cleanup()

    def test_candidates_leave_held_rows_and_credentials_alone(self):
        found, listed, skipped = F.candidates(manifest(), POLICY, NOW, F.system_ids(IDS))
        touched = {pid for _, ids in found for pid in ids}
        self.assertEqual(touched, {"1" * 32, "2" * 32, "3" * 32, "8" * 32})
        self.assertIn(("duplicate_title", ["2" * 32, "3" * 32]), found)
        self.assertEqual(listed, {"credential": 1})
        self.assertEqual(skipped, {"protected_or_creative": 2, "credential_or_unread": 1, "database_row": 1})

    def test_nothing_runs_without_the_policy_file(self):
        for policy in (None, {}, {"protected": {HELD: "x"}}, {"creative": {ART: "x"}}):
            out = F.run(manifest(), policy, None, environ=IDS)
            self.assertEqual(out, {"mode": "refused", "reason": "policy_missing"})

    def test_nothing_runs_without_the_systems_own_page_ids(self):
        self.assertEqual(F.run(manifest(), POLICY, None, environ={})["reason"], "system_ids_missing")

    def test_apply_is_refused_while_the_switch_is_off(self):
        env = {**IDS, "NOTION_FIXER_BACKUP_DIR": str(self.tmp), "NOTION_FIXER_STATE": str(self.tmp / "s.json")}
        out = F.run(manifest(), POLICY, None, apply=True, environ=env)
        self.assertEqual(out, {"mode": "refused", "reason": "switch_off"})

    def test_apply_needs_a_backup_folder_outside_the_repository_and_a_state_file(self):
        for folder in ("", str(F.REPO), str(F.REPO / "lifeos")):
            env = {**IDS, F.SWITCH: "on", "NOTION_FIXER_BACKUP_DIR": folder, "NOTION_FIXER_STATE": str(self.tmp / "s")}
            out = F.run(manifest(), POLICY, None, apply=True, environ=env)
            self.assertEqual(out["reason"], "backup_dir_missing_or_in_repo")
        env = {**IDS, F.SWITCH: "on", "NOTION_FIXER_BACKUP_DIR": str(self.tmp)}
        self.assertEqual(F.run(manifest(), POLICY, None, apply=True, environ=env)["reason"], "state_path_missing")

    def test_ten_changes_a_day_are_counted_in_the_state_file(self):
        state = self.tmp / "state.json"
        state.write_text(json.dumps({"day": "2026-12-26", "changed": 10}))
        env = {**IDS, F.SWITCH: "on", "NOTION_FIXER_BACKUP_DIR": str(self.tmp), "NOTION_FIXER_STATE": str(state)}
        out = F.run(manifest(), POLICY, None, apply=True, environ=env, now=NOW)  # no page is read: the day is used up
        self.assertEqual((out["inspected"], out["changed_today"], out["changed"]), (0, 10, {}))

    def test_pages_skipped_before_do_not_block_later_ones(self):
        found, _, _ = F.candidates(manifest(), POLICY, NOW, F.system_ids(IDS))
        recs = manifest()["pages"]
        state = self.tmp / "state.json"
        state.write_text(json.dumps({"skipped": {F._print(c, ids, recs): "2026-12-25" for c, ids in found}}))
        out = F.run(manifest(), POLICY, None, environ={**IDS, "NOTION_FIXER_STATE": str(state)}, now=NOW)
        self.assertEqual((out["inspected"], out["skipped_on_an_earlier_run"]), (0, len(found)))
        edited = manifest()
        edited["pages"]["1" * 32]["edited"] = "2026-12-26T00:00:00.000Z"  # an edited page is looked at again
        self.assertNotIn(F._print("untitled", ["1" * 32], edited["pages"]), json.loads(state.read_text())["skipped"])

    def test_a_trashed_target_points_to_its_one_replacement_or_loses_the_link(self):
        recs = dict(manifest()["pages"])
        self.assertEqual(F.replacement("9" * 32, recs), "")
        recs["0" * 32] = page(title_key="gone")
        self.assertEqual(F.replacement("9" * 32, recs), "0" * 32)
        recs["ab" * 16] = page(title_key="gone")
        with self.assertRaisesRegex(F.Skip, "replacement_unclear"):
            F.replacement("9" * 32, recs)

    def test_a_link_is_never_repointed_to_a_numbered_section_page(self):
        recs = dict(manifest()["pages"])
        recs["9" * 32] = {**recs["9" * 32], "title_key": "section"}
        recs["0" * 32] = page(title_key="section")
        self.assertEqual(F.replacement("9" * 32, recs), "")  # sections share one key: the link becomes its words

    def test_the_same_words_nested_differently_are_not_the_same_page(self):
        def tree(ident, text, kids=()):
            body = {"type": "paragraph", "paragraph": {"rich_text": [{"plain_text": text}]}}
            return {"block": {"id": ident, **body}, "kids": list(kids)}

        nested = {"top": [tree("a", "One", [tree("b", "Two")])], "ours": [], "sha256": "same"}
        flat = {"top": [tree("c", "One"), tree("d", "Two")], "ours": [], "sha256": "same"}
        again = {"top": [tree("e", "One", [tree("f", "Two")])], "ours": [], "sha256": "same"}
        self.assertEqual(F._canon(F._blocks(nested)), F._canon(F._blocks(flat)))  # the flat walk could not tell
        self.assertFalse(F._same({}, nested, {}, flat))
        self.assertTrue(F._same({}, nested, {}, again))

    def test_identical_means_every_field_but_ids_times_and_file_signatures(self):
        def block(checked, url):
            return {
                "id": "x",
                "last_edited_time": "t",
                "type": "to_do",
                "to_do": {"checked": checked, "rich_text": []},
                "image": {"type": "file", "file": {"url": url, "expiry_time": "t"}},
            }

        signed = "https://example.amazonaws.com/made-up.png?X-Amz-Signature="
        self.assertEqual(F._canon(block(False, signed + "1")), F._canon({**block(False, signed + "2"), "id": "y"}))
        self.assertNotEqual(F._canon(block(False, signed)), F._canon(block(True, signed)))  # a tick box differs
        self.assertNotEqual(
            F._canon(block(False, "https://made-up.test/a")), F._canon(block(False, "https://made-up.test/b"))
        )

    def test_output_holds_counts_and_no_page_ids(self):
        only_listed = {"pages": {ROOT: page("", "workspace", title_key="r", findings=[["x", "api_key"]])}}
        out = F.run(only_listed, POLICY, None, environ=IDS)
        self.assertEqual((out["mode"], out["listed_only"], out["changed"]), ("preview", {"credential": 1}, {}))
        self.assertIn("comments", out["saved_copy_holds"])
        self.assertIn("web link", out["limits"][0])
        self.assertNotIn(ROOT, json.dumps(out))
