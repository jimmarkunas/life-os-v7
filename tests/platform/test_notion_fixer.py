"""The fixer's gates: what it may touch, the off switch, the daily limit, and output without ids. No Notion call."""

import fcntl
import json
import os
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timezone
from pathlib import Path

from lifeos.platform.notion import notion_credential_audit as audit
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
TOP = {"type": "workspace", "workspace": True}


class Notion:
    """Made-up live answers by path; a path it does not hold cannot be read. Every write is kept, and none may come."""

    def __init__(self, objects):
        self.objects, self.writes = objects, []

    def get_page(self, pid):
        return self.call("GET", f"/pages/{pid}")

    def call(self, method, path, body=None):
        if method != "GET":
            self.writes.append(path)
        if path.startswith("/comments"):
            return {"results": []}
        if path not in self.objects:
            raise F.NotionError("not shared")
        return self.objects[path]

    def call_once(self, method, path, body=None):
        self.writes.append(path)


EMPTY = {"top": [], "ours": [], "sha256": "made-up", "revision": "r"}
EDITED = {"last_edited_time": "2026-12-01T00:00:00.000Z"}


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

    def test_the_fixer_trashes_nothing_and_lists_an_empty_page_for_jims_yes(self):
        live = {
            f"/pages/{'1' * 32}": {"id": "1" * 32, "parent": {"type": "page_id", "page_id": ROOT}, **EDITED},
            f"/pages/{ROOT}": {"id": ROOT, "parent": TOP},
        }
        client, report = Notion(live), []
        env = {
            **IDS,
            F.SWITCH: "on",
            "NOTION_FIXER_BACKUP_DIR": str(self.tmp),
            "NOTION_FIXER_STATE": str(self.tmp / "s"),
        }
        with mock.patch.object(F.B, "read_page", return_value=EMPTY):
            out = F.run(manifest(), POLICY, client, apply=True, environ=env, now=NOW, report=report)
        self.assertEqual((out["for_jim"], out["changed"], client.writes), ({"for_jim_trash_empty": 1}, {}, []))
        self.assertIn(
            {"case": "untitled", "pages": ["1" * 32], "for_jim": "for_jim_trash_empty", "jim_yes": ""}, report
        )
        self.assertNotIn('"in_trash": True', Path(F.__file__).read_text())

    def test_nothing_changes_unless_the_whole_parent_chain_reaches_the_workspace_unprotected(self):
        toggle, row, source, base = "t" * 32, "r" * 32, "d" * 32, "9" * 32
        live = {
            f"/blocks/{toggle}": {"parent": {"type": "page_id", "page_id": HELD}},  # a toggle in a protected page
            f"/pages/{row}": {"parent": {"type": "data_source_id", "data_source_id": source, "database_id": base}},
            f"/data_sources/{source}": {"parent": {"type": "database_id", "database_id": base}},
            f"/databases/{base}": {"parent": {"type": "page_id", "page_id": ART}},  # a database in a creative page
            f"/pages/{ROOT}": {"parent": TOP},
        }
        never = F._never(POLICY, F.system_ids(IDS))
        for parent, reason in (
            ({"type": "block_id", "block_id": toggle}, "protected_or_creative"),
            ({"type": "page_id", "page_id": row}, "protected_or_creative"),
            ({"type": "block_id", "block_id": "0" * 32}, "parent_chain_incomplete"),  # a step it cannot read
            ({"type": "unknown"}, "parent_chain_incomplete"),
        ):
            with self.assertRaisesRegex(F.Skip, reason):
                F._chain(Notion(live), {"parent": parent}, never)
        self.assertIsNone(F._chain(Notion(live), {"parent": {"type": "page_id", "page_id": ROOT}}, never))

    def test_a_page_with_an_unsupported_block_is_skipped(self):
        tree = {"block": {"id": "x", "type": "unsupported", "unsupported": {}}, "kids": [], "lines": []}
        with mock.patch.object(F.B, "read_page", return_value={**EMPTY, "top": [tree]}):
            with self.assertRaisesRegex(F.Skip, "unsupported_block"):
                F._read(None, "1" * 32)

    def test_links_by_web_address_count_and_splits_wait_until_every_page_was_scanned_for_them(self):
        made_up = "ab" * 16
        href = {"href": f"https://www.notion.so/deadbeef-{made_up}#heading", "plain_text": "x"}
        self.assertEqual(audit.page_links({"paragraph": {"rich_text": [href]}}), [made_up])
        self.assertEqual(audit.page_links({"bookmark": {"url": f"https://example.com/{made_up}"}}), [])
        with self.assertRaisesRegex(F.Skip, "links_by_address_not_scanned"):
            F._split(None, "1" * 32, {}, {}, set(), addresses=False)

    def test_one_run_at_a_time_a_damaged_state_file_stops_and_a_split_counts_its_pages(self):
        state = self.tmp / "state.json"
        env = {**IDS, "NOTION_FIXER_STATE": str(state)}
        lock = os.open(str(state) + ".lock", os.O_WRONLY | os.O_CREAT, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            self.assertEqual(F.run(manifest(), POLICY, None, environ=env)["reason"], "another_run_holds_the_lock")
        finally:
            os.close(lock)
        for damaged in ('{"day": "2026-12-26", "chan', '{"changed": "ten"}', "[]"):
            state.write_text(damaged)
            self.assertEqual(F.run(manifest(), POLICY, None, environ=env)["reason"], "state_damaged")
        self.assertEqual(F._cost({"action": "split_at_headings", "item": {"parts": [{}, {}, {}]}}), 3)
        self.assertEqual(F._cost({"action": "relink"}), 1)

    def test_output_holds_counts_and_no_page_ids(self):
        only_listed = {"pages": {ROOT: page("", "workspace", title_key="r", findings=[["x", "api_key"]])}}
        out = F.run(only_listed, POLICY, None, environ=IDS)
        self.assertEqual((out["mode"], out["listed_only"], out["changed"]), ("preview", {"credential": 1}, {}))
        self.assertIn("comments", out["saved_copy_holds"])
        self.assertIn("trashes nothing", out["limits"][0])
        self.assertNotIn(ROOT, json.dumps(out))
