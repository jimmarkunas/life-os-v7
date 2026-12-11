"""(synthetic fixtures): unwrap a one-toggle page and mark a split section logical in its parent, each proved or put back."""

import unittest

from lifeos.platform.notion import block_batch as B
from lifeos.platform.notion import nest_split as N
from lifeos.platform.notion import reconstruction as R
from lifeos.platform import source_lookup as S
from tests.fakes.notion import FakeNotion as SharedNotion
from tests.platform.test_block_batch import make_notion, para, rt

PAGE = "33333333-0000-0000-0000-000000000001"


class EditingNotion(SharedNotion):
    def __init__(self):
        super().__init__(**make_notion().__dict__)

    """The batch's fake Notion, plus in-place block edits (a heading's toggle, a code block's text)."""

    def call(self, method, path, body=None):
        if method == "PATCH" and path.startswith("/blocks/") and not path.endswith("/children") and body:
            kind = next((k for k in body if k not in ("in_trash",)), None)
            if kind:
                self.writes.append((method, path))
                if self.fail_on and self.fail_on(method, path, len(self.writes)):
                    raise S.NotionError("NOTION_NETWORK")
                block = self.blocks[self._full(path.split("/")[2])]
                self._fill(body[kind].get("rich_text"))
                block[kind] = {**block[kind], **body[kind]}
                self.touch(path.split("/")[2])
                return {}
        return super().call(method, path, body)


def toggle_page(f, page=PAGE, n=8):
    f.page(page, title="06 — Section")
    head = {"type": "heading_3", "heading_3": {"rich_text": [rt("Original Description")], "is_toggleable": True}}
    return f.add(page, head, [para(f"line {i} " + "z" * 300) for i in range(n)])


class Unwrap(unittest.TestCase):
    def test_the_toggle_opens_beside_its_heading_and_the_text_is_unchanged(self):
        f = EditingNotion()
        head = toggle_page(f)
        before = B.read_page(f, PAGE, B._titles({}))
        plan = N.unwrap(f, PAGE)
        self.assertEqual((plan["state"], plan["blocks"]), ("planned", 8))
        self.assertEqual(f.writes, [])  # a plan writes nothing
        done = N.unwrap(f, PAGE, before["sha256"], apply=True)
        self.assertEqual((done["state"], done["verified"], done["moved"]), ("done", True, 9))
        after = B.read_page(f, PAGE, B._titles({}))
        self.assertEqual((after["sha256"], len(after["top"])), (before["sha256"], 9))
        self.assertIn(head, f.trash)  # the toggle is gone with the originals inside it
        new_head = after["top"][0]["block"]
        self.assertEqual((new_head["type"], new_head["heading_3"]["is_toggleable"]), ("heading_3", False))

    def test_a_changed_page_is_refused_and_a_failure_puts_everything_back(self):
        f = EditingNotion()
        toggle_page(f)
        before = B.read_page(f, PAGE, B._titles({}))
        with self.assertRaises(B.BatchError) as refused:
            N.unwrap(f, PAGE, "0" * 64, apply=True)
        self.assertEqual(refused.exception.reason, "revision_or_hash_changed")
        deletes = []
        f.fail_on = lambda method, path, n: (  # trashing the toggle (the first delete) fails; the rollback's do not
            method == "DELETE" and not deletes.append(1) and len(deletes) == 1
        )
        back = N.unwrap(f, PAGE, before["sha256"], apply=True)
        self.assertEqual(
            (back["state"], back["failed_step"], back["reason"]), ("restored", "trash_toggle", "NOTION_NETWORK")
        )
        again = B.read_page(f, PAGE, B._titles({}))
        self.assertEqual((again["sha256"], len(again["top"])), (before["sha256"], 1))

    def test_a_page_that_is_not_one_toggle_is_refused(self):
        f = EditingNotion()
        f.page(PAGE)
        f.add(PAGE, para("just text"))
        with self.assertRaises(B.BatchError) as refused:
            N.unwrap(f, PAGE)
        self.assertEqual(refused.exception.reason, "not_one_toggle")


class MarkLogical(unittest.TestCase):
    def split(self, f, page, size):
        read = B.read_page(f, page, B._titles({}))
        item = {
            "page_id": page,
            "expect_revision": read["revision"],
            "expect_sha256": read["sha256"],
            "auto": {"max_chars": size},
            "apply": True,
        }
        result = B.apply_item(f, item, {B._key(page)}, remove=True, make_page=f.make_page)
        self.assertEqual(result["state"], "done", result)
        return result

    def test_a_split_section_is_marked_logical_and_the_parent_still_rebuilds_its_original(self):
        f = EditingNotion()
        parent = "44444444-0000-0000-0000-000000000001"
        f.page(parent, title="Runbook")
        for i in range(6):
            f.add(parent, para(f"part {i} " + "p" * 900))
        first = self.split(f, parent, 2000)
        section = first["children"][0]
        before, _ = B._verify_logical(f, parent)
        self.split(f, section, 700)  # the section is now a master itself: the parent's plain read no longer adds up
        with self.assertRaises(R.ReconstructionError) as plain:
            B._verify_logical(f, parent)
        self.assertEqual(plain.exception.reason, "reconstruction_mismatch")
        self.assertEqual(N.mark_logical(f, parent, section)["state"], "planned")
        done = N.mark_logical(f, parent, section, apply=True)
        self.assertEqual((done["state"], done["verified"]), ("done", True))
        after, _ = B._verify_logical(f, parent)
        self.assertEqual(after, before)
        self.assertEqual(N.mark_logical(f, parent, section)["state"], "already_done")

    def test_an_unsplit_section_is_refused(self):
        f = EditingNotion()
        parent = "44444444-0000-0000-0000-000000000001"
        f.page(parent, title="Runbook")
        for i in range(4):
            f.add(parent, para(f"part {i} " + "p" * 900))
        section = self.split(f, parent, 2000)["children"][0]
        with self.assertRaises(B.BatchError) as refused:
            N.mark_logical(f, parent, section, apply=True)
        self.assertEqual(refused.exception.reason, "section_not_split")


def phase_one(f, page, middle):
    """A Phase-1-style master: the blocks from `middle[0]` to `middle[1]` moved to one section, the rest kept."""
    read = B.read_page(f, page, B._titles({}))
    item = {
        "page_id": page,
        "expect_revision": read["revision"],
        "expect_sha256": read["sha256"],
        "parts": [{"from_block": middle[0], "to_block": middle[1], "title": "01 — Section"}],
        "apply": True,
    }
    result = B.apply_item(f, item, {B._key(page)}, remove=True, make_page=f.make_page)
    assert result["state"] == "done", result


def live(f, page):
    from datetime import datetime, timezone

    fetch = S.notion_fetch(f)
    return R.live_text(
        fetch(B._key(page)),
        lambda k: fetch(k),
        S.SERIALIZER,
        datetime(2026, 12, 3, tzinfo=timezone.utc),
        (B._key(page),),
    )


class Reorganize(unittest.TestCase):
    def test_kept_text_becomes_sections_and_both_reads_still_equal_the_document(self):
        f = EditingNotion()
        page = "55555555-0000-0000-0000-000000000001"
        f.page(page, title="Writing Room")
        for i in range(4):
            f.add(page, para(f"intro {i} " + "a" * 500))
        f.add(page, {"type": "image", "image": {"type": "external", "external": {"url": "https://example.com/i.png"}}})
        middle = [f.add(page, para(f"middle {i} " + "b" * 500)) for i in range(3)]
        for i in range(5):
            f.add(page, para(f"tail {i} " + "c" * 500))
        phase_one(f, page, (middle[0], middle[-1]))
        before, _ = live(f, page)
        plan = N.reorganize(f, page, max_chars=1200, prefix="Part", make_page=f.make_page)
        self.assertEqual((plan["state"], plan["new_original"], plan["dropped"]), ("planned", plan["live"], 0))
        done = N.reorganize(f, page, apply=True, max_chars=1200, prefix="Part", make_page=f.make_page)
        self.assertEqual(done["state"], "done", done)
        after, details = live(f, page)
        strict, _ = B._verify_logical(f, page)
        self.assertEqual((after, strict, details["matches_original"]), (before, before, True))
        self.assertGreaterEqual(len(done["new_sections"]), 4)

    def test_one_long_paragraph_is_cut_by_reading_and_its_duplicate_span_dropped(self):
        f = EditingNotion()
        page = "55555555-0000-0000-0000-000000000002"
        f.page(page, title="Numerology")
        chart = ["Your Numbers", "Core: 13/4", "Path: 41/5"]
        lines = ["Life Path 5"] + [f"reading one {i} " + "r" * 80 for i in range(10)] + chart
        lines += (
            ["Soul 3"] + [f"reading two {i} " + "s" * 80 for i in range(10)] + chart + ["Closing words " + "t" * 80]
        )
        rich = [rt("\n".join(lines[:5])), rt("\n" + "\n".join(lines[5:]), bold=True)]
        f.add(page, {"type": "paragraph", "paragraph": {"rich_text": rich, "color": "default"}})
        section = f.add(page, para("a section of its own " + "q" * 300))
        phase_one(f, page, (section, section))
        before, _ = live(f, page)
        dup = (25, 27)  # the second copy of the chart
        self.assertEqual(lines[dup[0] : dup[1] + 1], chart)
        cuts = [14]  # "Soul 3" starts the second reading
        done = N.reorganize(
            f, page, apply=True, max_chars=600, cuts=cuts, drop=dup, prefix="Reading", make_page=f.make_page
        )
        self.assertEqual(done["state"], "done", done)
        after, details = live(f, page)
        first = before.find("\n".join(chart))
        second = before.find("\n".join(chart) + "\n", first + 1)
        expected = before[:second] + before[second + len("\n".join(chart)) + 1 :]
        self.assertEqual((after, details["matches_original"]), (expected, True))
        self.assertEqual(after.count("\n".join(chart)), 1)
        self.assertEqual(done["dropped"], len("\n".join(chart)) + 1)

    def test_a_failed_rebuild_puts_everything_back(self):
        f = EditingNotion()
        page = "55555555-0000-0000-0000-000000000003"
        f.page(page, title="General")
        for i in range(6):
            f.add(page, para(f"kept {i} " + "k" * 500))
        last = f.add(page, para("moved " + "m" * 200))
        phase_one(f, page, (last, last))
        before, _ = live(f, page)
        bad = {"n": 0}

        def fail_manifest(method, path, n):  # the only in-place block edit before the restore is the manifest write
            if method == "PATCH" and not path.endswith("/children") and path.startswith("/blocks/"):
                bad["n"] += 1
                return bad["n"] == 1
            return False

        f.fail_on = fail_manifest
        back = N.reorganize(f, page, apply=True, max_chars=1200, prefix="Part", make_page=f.make_page)
        self.assertEqual((back["state"], back["reason"]), ("restored", "NOTION_NETWORK"), back)
        again, _ = live(f, page)
        self.assertEqual(again, before)
