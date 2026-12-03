"""(synthetic fixtures): unwrap a one-toggle page and mark a split section logical in its parent, each proved or put back."""

import unittest

from lifeos.platform import block_batch as B
from lifeos.platform import nest_split as N
from lifeos.platform import reconstruction as R
from lifeos.platform import source_lookup as S
from tests.platform.test_block_batch import FakeNotion, para, rt

PAGE = "33333333-0000-0000-0000-000000000001"


class EditingNotion(FakeNotion):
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
