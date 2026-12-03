"""(synthetic fixtures): the governed block-native batch moves blocks as objects and proves the rebuild."""

import json
import unittest
from datetime import datetime, timedelta, timezone

from lifeos.platform import block_batch as B
from lifeos.platform import hidden, notion_credential_audit as audit
from lifeos.platform import reconstruction as R
from lifeos.platform import source_lookup as S

MASTER = "11111111-0000-0000-0000-000000000001"
OTHER = "11111111-0000-0000-0000-000000000002"


def rt(text, **note):
    part = {"type": "text", "text": {"content": text, "link": None}, "plain_text": text, "href": None}
    if note.get("link"):
        part["text"]["link"] = {"url": note["link"]}
        part["href"] = note["link"]
    if note.get("bold"):
        part["annotations"] = {"bold": True}
    return part


class FakeNotion:
    """An in-memory Notion: pages, blocks, ordered children, append, archive and restore, with a write-failure injector."""

    def __init__(self):
        self.blocks, self.kids, self.trash, self.pages, self.writes, self.clock = {}, {}, {}, {}, [], 0
        self.fail_on = None
        self.counter = 0
        self.owner = {}
        self.filler = False
        self.restore_to = "place"

    def new_id(self):
        self.counter += 1
        return f"22222222-0000-0000-0000-{self.counter:012d}"

    def page(self, page_id, title="Row", props=None):
        self.pages[page_id] = {
            "title": title,
            "props": props or {"Requirement ID": "REQ-84", "Status": "Researching"},
            "edited": 0,
        }
        self.kids.setdefault(page_id.replace("-", ""), [])
        return page_id

    @staticmethod
    def _fill(parts):
        for part in parts or []:
            if "plain_text" not in part:
                part["plain_text"] = (part.get("text") or {}).get("content", "")
                part["href"] = ((part.get("text") or {}).get("link") or {}).get("url")

    def add(self, parent, block, kids=()):
        body = block.get(block["type"]) or {}
        self._fill(body.get("rich_text"))
        for cell in body.get("cells") or []:
            self._fill(cell)
        block = dict(block, id=self.new_id(), has_children=bool(kids))
        self.blocks[block["id"]] = block
        key = parent.replace("-", "")
        self.owner[block["id"].replace("-", "")] = self.owner.get(key, key)
        self.kids.setdefault(key, []).append(block["id"])
        for kid in kids:
            self.add(block["id"], kid)
        return block["id"]

    def touch(self, parent):
        key = str(parent or "").replace("-", "")
        root = self.owner.get(key, key)
        for name, page in self.pages.items():
            if name.replace("-", "") == root:
                page["edited"] += 1

    def get_page(self, page_id):
        page = self.pages[self._pid(page_id)]
        stamp = (
            (datetime(2026, 12, 1, tzinfo=timezone.utc) + timedelta(minutes=page["edited"]))
            .isoformat()
            .replace("+00:00", ".000Z")
        )
        return {
            "last_edited_time": stamp,
            "properties": {"Name": {"type": "title", "title": [{"plain_text": page["title"]}]}},
        }

    def _pid(self, page_id):
        for key in self.pages:
            if key.replace("-", "") == str(page_id).replace("-", ""):
                return key
        raise S.NotionError("NOTION_HTTP_404")

    def call_once(self, method, path, body=None):
        return self.call(method, path, body)

    def call(self, method, path, body=None):
        if method == "GET" and "/children" in path and getattr(self, "omit_cursor", False):
            return {"results": [], "has_more": True, "next_cursor": None}
        key = (method, path.split("?")[0].rsplit("/", 1)[-1] if method == "GET" else path.split("/")[1])
        if method != "GET":
            self.writes.append((method, path))
            if self.fail_on and self.fail_on(method, path, len(self.writes)):
                raise S.NotionError("NOTION_NETWORK")
        if method == "GET" and "/children" in path:
            parent = path.split("/")[2]
            ids = [i for i in self.kids.get(parent.replace("-", ""), []) if i not in self.trash]
            start = int(path.split("start_cursor=")[1]) if "start_cursor=" in path else 0
            chunk = ids[start : start + 100]
            return {
                "results": [self._view(i) for i in chunk],
                "has_more": start + 100 < len(ids),
                "next_cursor": str(start + 100) if start + 100 < len(ids) else None,
            }
        if method == "PATCH" and path.endswith("/children"):
            parent = path.split("/")[2]
            made = []
            for block in body["children"]:
                kids = block.get(block["type"], {}).pop("children", [])
                made.append({"id": self.add(parent, {k: v for k, v in block.items()}, kids)})
            self.touch(parent)
            return {"results": made}
        if method == "DELETE":
            block = path.split("/")[2]
            self.trash[self._full(block)] = True
            self.touch(block)
            return {}
        if method == "PATCH" and path.startswith("/blocks/") and body.get("in_trash") is False:
            full = self._full(path.split("/")[2])
            self.trash.pop(full, None)
            for ids in self.kids.values():  # where Notion puts the block back: its old place, the end or the front
                if full in ids and self.restore_to in ("end", "front"):
                    ids.remove(full)
                    ids.insert(len(ids) if self.restore_to == "end" else 0, full)
            self.touch(path.split("/")[2])
            return {}
        if method == "PATCH" and path.startswith("/pages/"):
            self.trash[self._pid(path.split("/")[2])] = True
            return {}
        raise AssertionError((method, path))

    def _full(self, block):
        for key in self.blocks:
            if key.replace("-", "") == block.replace("-", ""):
                return key
        raise AssertionError(block)

    def _view(self, block_id):
        block = dict(self.blocks[block_id])
        block["has_children"] = bool(self.kids.get(block_id.replace("-", "")))
        return block

    def make_page(self, client, parent, title):
        page = self.new_id()
        self.pages[page] = {"title": title, "props": {}, "edited": 0}
        self.kids[page.replace("-", "")] = []
        self.owner[page.replace("-", "")] = page.replace("-", "")
        if self.filler:  # the Full Width template can leave one blank first block
            self.add(page, {"type": "paragraph", "paragraph": {"rich_text": [], "color": "default"}})
        block = {"type": "child_page", "child_page": {"title": title}}
        self.blocks[page] = dict(block, id=page, has_children=True)
        self.kids.setdefault(parent.replace("-", ""), []).append(page)
        self.touch(parent)
        return page


def para(text, **note):
    return {"type": "paragraph", "paragraph": {"rich_text": [rt(text, **note)], "color": "default"}}


def build():
    f = FakeNotion()
    f.page(MASTER)
    marker = {"type": "paragraph", "paragraph": {"rich_text": [rt("v7-transcript:1;accepted=" + "a" * 64)]}}
    ids = {"marker": f.add(MASTER, marker), "source": f.add(MASTER, para("Source: Granola transcript via LIFE OS."))}
    ids["head"] = f.add(
        MASTER,
        {"type": "heading_2", "heading_2": {"rich_text": [rt("Notes")], "color": "default", "is_toggleable": False}},
    )
    ids["p"] = [
        f.add(MASTER, para(f"line {n} " + "x" * 400, bold=(n == 3), link="https://example.com/a" if n == 4 else None))
        for n in range(12)
    ]
    ids["list"] = f.add(
        MASTER,
        {"type": "bulleted_list_item", "bulleted_list_item": {"rich_text": [rt("parent item")], "color": "default"}},
        [para("nested one"), para("nested two")],
    )
    ids["code"] = f.add(
        MASTER, {"type": "code", "code": {"rich_text": [rt('{"a": 1,\n\n "b": 2}')], "language": "json", "caption": []}}
    )
    ids["table"] = f.add(
        MASTER,
        {"type": "table", "table": {"table_width": 2, "has_column_header": True, "has_row_header": False}},
        [
            {"type": "table_row", "table_row": {"cells": [[rt("h1")], [rt("h2")]]}},
            {"type": "table_row", "table_row": {"cells": [[rt("a")], [rt("b")]]}},
        ],
    )
    ids["image"] = f.add(
        MASTER, {"type": "image", "image": {"type": "external", "external": {"url": "https://example.com/x.png"}}}
    )
    ids["tail"] = [f.add(MASTER, para(f"tail {n} " + "y" * 400)) for n in range(6)]
    ids["child"] = f.make_page(None, MASTER, "Existing child")
    return f, ids


def item(f, remove=False, **extra):
    page = B.read_page(f, MASTER, B._titles({}))
    return {
        "page_id": MASTER,
        "expect_revision": page["revision"],
        "expect_sha256": page["sha256"],
        "auto": {"max_chars": 2500},
        **extra,
    }


def run(f, it, apply=True, remove=True):
    return B.run_batch(f, {"allow": [MASTER], "items": [it]}, apply=apply, remove=remove, make_page=f.make_page)[0]


class Plan(unittest.TestCase):
    def test_a_dry_run_lists_the_plan_and_writes_nothing(self):
        f, ids = build()
        result = run(f, item(f), apply=False)
        self.assertEqual(result["state"], "planned")
        self.assertGreater(len(result["parts"]), 1)
        self.assertEqual(f.writes, [])
        kept = B.plan_item(B.read_page(f, MASTER, B._titles({})), item(f))["kept"]
        why = {k["block"]: k["why"] for k in kept}
        self.assertEqual(
            (why[ids["marker"]], why[ids["source"]], why[ids["image"]]),
            (
                "hidden_marker" if hidden.refs(f.blocks[ids["marker"]]) else "writer_marker",
                "writer_marker",
                "type:image",
            ),
        )
        self.assertIn(ids["child"], why)

    def test_a_page_that_promises_another_chunk_without_a_cursor_is_incomplete(self):
        f, _ = build()
        f.omit_cursor = True
        with self.assertRaises(B.BatchError) as raised:
            B.read_page(f, MASTER)
        self.assertEqual(raised.exception.reason, "incomplete_source")

    def test_named_blocks_and_hidden_runs_stay_and_a_part_cannot_contain_a_kept_block(self):
        f, ids = build()
        f.blocks[ids["head"]]["heading_2"]["rich_text"] = [hidden.run("ref-1")]
        plan = B.plan_item(B.read_page(f, MASTER, B._titles({})), item(f, protect=[ids["p"][5]]))
        why = {k["block"]: k["why"] for k in plan["kept"]}
        self.assertEqual((why[ids["head"]], why[ids["p"][5]]), ("hidden_marker", "named"))
        bad = item(f, parts=[{"title": "x", "from_block": ids["p"][0], "to_block": ids["image"]}])
        del bad["auto"]
        with self.assertRaises(B.BatchError) as raised:
            B.plan_item(B.read_page(f, MASTER, B._titles({})), bad)
        self.assertEqual(raised.exception.reason, "part_has_kept_block")

    def test_a_block_that_cannot_be_copied_as_an_object_keeps_its_place(self):
        f, ids = build()
        f.blocks[ids["p"][2]]["paragraph"]["rich_text"].append(
            {"type": "mention", "mention": {"type": "link_preview", "link_preview": {"url": "u"}}, "plain_text": "u"}
        )
        plan = B.plan_item(B.read_page(f, MASTER, B._titles({})), item(f))
        self.assertEqual({k["block"]: k["why"] for k in plan["kept"]}[ids["p"][2]], "mention")


class Apply(unittest.TestCase):
    def test_blocks_move_as_objects_and_the_logical_read_equals_the_original(self):
        f, ids = build()
        f.pages[MASTER]["props"]["Related"] = {"relation": [{"id": OTHER}]}
        it = item(f)
        original = (it["expect_sha256"], B.read_page(f, MASTER, B._titles({}))["length"])
        props = dict(f.pages[MASTER]["props"])
        result = run(f, it)
        self.assertEqual((result["state"], result["verified"]), ("done", True))
        text, info = B._verify_logical(f, MASTER)
        self.assertEqual((B._digest(text), len(text)), original)
        self.assertEqual(f.pages[MASTER]["props"], props)  # the row's identity and properties are untouched
        self.assertEqual(f.pages[MASTER]["props"]["Related"], {"relation": [{"id": OTHER}]})
        kept_live = [i for i in f.kids[MASTER.replace("-", "")] if i not in f.trash]
        for key in ("marker", "source", "image", "child"):
            self.assertIn(ids[key], kept_live)  # kept blocks keep their own ids and place
        self.assertEqual(kept_live[:2], [ids["marker"], ids["source"]])
        self.assertNotIn(ids["p"][0], kept_live)
        self.assertEqual(len(info["children"]), len(result["children"]))

    def test_formatting_links_and_nested_blocks_arrive_unchanged_without_a_text_round_trip(self):
        f, ids = build()
        run(f, item(f))
        moved = [
            b
            for b in f.blocks.values()
            if b["type"] == "paragraph"
            and b["paragraph"]["rich_text"]
            and b["paragraph"]["rich_text"][0]["text"]["content"].startswith("line 4")
        ]
        self.assertEqual(moved[-1]["paragraph"]["rich_text"][0]["text"]["link"], {"url": "https://example.com/a"})
        bold = [
            b
            for b in f.blocks.values()
            if b["type"] == "paragraph"
            and b["paragraph"]["rich_text"]
            and b["paragraph"]["rich_text"][0]["text"]["content"].startswith("line 3")
        ]
        self.assertEqual(bold[-1]["paragraph"]["rich_text"][0]["annotations"], {"bold": True})
        copies = [b for b in f.blocks.values() if b["type"] == "bulleted_list_item" and b["id"] != ids["list"]]
        self.assertEqual(len(f.kids[copies[-1]["id"].replace("-", "")]), 2)  # nested children came along
        tables = [b for b in f.blocks.values() if b["type"] == "table" and b["id"] != ids["table"]]
        self.assertEqual(len(f.kids[tables[-1]["id"].replace("-", "")]), 2)
        self.assertNotEqual(copies[-1]["id"], ids["list"])  # copies have new ids

    def test_a_second_run_changes_nothing_and_a_staged_run_resumes_to_done(self):
        f, ids = build()
        it = item(f)
        first = run(f, it)
        writes, pages = len(f.writes), len(f.pages)
        again = run(f, it)
        self.assertEqual((again["state"], again["verified"]), ("already_done", True))
        self.assertEqual((len(f.writes), len(f.pages)), (writes, pages))
        g, _ = build()
        git = item(g)
        staged = run(g, git, remove=False)
        self.assertEqual(staged["state"], "staged")
        self.assertEqual(run(g, git, remove=False)["state"], "staged")  # staging twice makes no second child
        self.assertEqual(
            len([p for p in g.pages if p != MASTER]), len(staged["children"]) + 1
        )  # plus the page that was already a child
        self.assertEqual(run(g, git)["state"], "done")
        self.assertEqual(len([p for p in g.pages if p != MASTER]), len(staged["children"]) + 1)

    def test_the_wrong_revision_or_hash_or_page_is_refused_before_any_write(self):
        f, _ = build()
        for change in ({"expect_revision": "2020-01-01T00:00:00.000Z"}, {"expect_sha256": "0" * 64}):
            self.assertEqual(run(f, {**item(f), **change})["reason"], "revision_or_hash_changed")
        self.assertEqual(f.writes, [])
        out = B.run_batch(f, {"allow": [OTHER], "items": [item(f)]}, apply=True, remove=True, make_page=f.make_page)
        self.assertEqual(out[0]["reason"], "not_allowlisted")
        self.assertEqual(f.writes, [])

    def test_a_failed_copy_archives_its_half_made_child_removes_nothing_and_a_rerun_succeeds(self):
        f, _ = build()
        it = item(f)
        f.fail_on = lambda method, path, n: method == "PATCH" and path.endswith("/children") and n >= 4
        result = run(f, it)
        self.assertEqual(result["state"], "failed")
        self.assertEqual([w for w in f.writes if w[0] == "DELETE"], [])
        stubs = [p for p in f.pages if p != MASTER and p in f.trash]
        self.assertTrue(stubs)
        f.fail_on = None
        self.assertEqual(
            run(f, it)["reason"], "revision_or_hash_changed"
        )  # the failed attempt itself edited the master's stamp
        again = item(f)  # a fresh plan: same content hash, new revision stamp
        self.assertEqual(again["expect_sha256"], it["expect_sha256"])
        self.assertEqual(run(f, again)["state"], "done")

    def test_a_failed_proof_after_removal_restores_the_blocks_and_removes_the_manifest(self):
        f, ids = build()
        it = item(f)
        before = [i for i in f.kids[MASTER.replace("-", "")] if i not in f.trash]
        real = B._verify_logical
        B._verify_logical = lambda client, page_id: ("different", {})
        try:
            result = run(f, it)
        finally:
            B._verify_logical = real
        self.assertEqual((result["state"], result["reason"]), ("restored", "logical_mismatch"))
        self.assertNotIn("reordered", result)  # blocks that come back in place need no second pass
        live = [i for i in f.kids[MASTER.replace("-", "")] if i not in f.trash]
        self.assertEqual([i for i in live if i in before], before)  # every original block, same id, same order
        self.assertEqual(B.read_page(f, MASTER, B._titles({}))["sha256"], it["expect_sha256"])
        self.assertEqual(
            B.read_page(f, MASTER, B._titles({}))["ours"][-1]["block"]["type"], "child_page"
        )  # no manifest or note left

    def failed_proof(self, restore_to):
        f, ids = build()
        f.restore_to = restore_to
        it = item(f)
        before = [i for i in f.kids[MASTER.replace("-", "")] if i not in f.trash]
        real = B._verify_logical
        B._verify_logical = lambda client, page_id: ("different", {})
        try:
            result = run(f, it)
        finally:
            B._verify_logical = real
        return f, it, before, result

    def test_blocks_notion_puts_back_at_the_end_are_put_back_in_order_with_the_same_ids(self):
        f, it, before, result = self.failed_proof("end")  # rows 207, 236, 237 and 242: restored blocks landed last
        self.assertEqual(result["state"], "restored")
        self.assertGreater(result["reordered"], 0)
        live = [i for i in f.kids[MASTER.replace("-", "")] if i not in f.trash]
        self.assertEqual(
            live[: len(before)], before
        )  # the page's own blocks first, in order; this run's child pages after
        self.assertEqual({B._key(i) for i in live[len(before) :]}, set(result["children"]))
        self.assertEqual(B.read_page(f, MASTER, B._titles({}))["sha256"], it["expect_sha256"])

    def test_after_a_restore_the_original_blocks_are_unchanged_and_a_rerun_finishes_once(self):
        f, it, before, result = self.failed_proof("end")
        self.assertEqual(result["state"], "restored")
        snapshot = {i: json.dumps(f.blocks[i], sort_keys=True) for i in before}
        pages = len(f.pages)
        again = run(f, it)  # the proof now passes: the run reuses its child pages and finishes
        self.assertEqual((again["state"], again["verified"]), ("done", True))
        self.assertEqual(len(f.pages), pages)  # no second set of child pages
        self.assertGreater(again["mapped"], 0)  # children made by the first run are still mapped
        text, _ = B._verify_logical(f, MASTER)
        self.assertEqual(B._digest(text), it["expect_sha256"])
        kept = [i for i in before if i not in f.trash]
        self.assertTrue(kept)
        self.assertTrue(
            all(json.dumps(f.blocks[i], sort_keys=True) == snapshot[i] for i in before)
        )  # content unchanged
        writes = len(f.writes)
        self.assertEqual(run(f, it)["state"], "already_done")
        self.assertEqual(len(f.writes), writes)

    def test_a_restore_that_cannot_be_put_back_in_order_is_unverified_never_restored(self):
        f, it, before, result = self.failed_proof("front")
        self.assertEqual(result["state"], "restore_unverified")
        self.assertEqual(result["restore_problem"], "order_or_hash_differs")
        self.assertIsInstance(result["first_out_of_place"], int)
        self.assertNotEqual(B.read_page(f, MASTER, B._titles({}))["sha256"], it["expect_sha256"])


class Template(unittest.TestCase):
    def test_the_blank_first_block_a_new_page_template_leaves_is_trimmed_and_each_childs_block_count_is_recorded(self):
        f, _ = build()
        f.filler = True
        it = item(f)
        self.assertEqual(run(f, it)["state"], "done")
        counts = []
        for name in [p for p in f.pages if p != MASTER and p.replace("-", "") in f.kids]:
            live = [i for i in f.kids[name.replace("-", "")] if i not in f.trash]
            if live:
                self.assertFalse(B._empty_paragraph(f.blocks[live[0]]))  # no blank first block is left
                counts.append(len(live))
        manifest = B._manifest_of(B.read_page(f, MASTER, B._titles({})))
        self.assertEqual(
            sorted(seg["blocks"] for seg in manifest["segments"] if seg["type"] == "child"), sorted(counts)
        )

    def test_a_second_surplus_block_is_an_error_and_never_trimmed(self):
        f, _ = build()
        f.filler = True
        real = f.make_page

        def two(client, parent, title):
            page = real(client, parent, title)
            f.add(page, {"type": "paragraph", "paragraph": {"rich_text": [], "color": "default"}})
            return page

        result = (
            run(f, item(f), remove=False)
            if False
            else B.run_batch(f, {"allow": [MASTER], "items": [item(f)]}, apply=True, remove=True, make_page=two)[0]
        )
        self.assertEqual((result["state"], result["reason"]), ("refused", "child_block_count"))
        self.assertEqual([w for w in f.writes if w[0] == "DELETE"], [])


class Bounds(unittest.TestCase):
    def test_the_batch_is_bounded_unique_and_allowlisted(self):
        f, _ = build()
        with self.assertRaises(B.BatchError):
            B.run_batch(f, {"allow": [MASTER], "items": []})
        with self.assertRaises(B.BatchError):
            B.run_batch(f, {"allow": [MASTER], "items": [{"page_id": MASTER}] * 2})
        with self.assertRaises(B.BatchError):
            B.run_batch(f, {"allow": [MASTER], "items": [{"page_id": f"{n:032x}"} for n in range(B.MAX_ITEMS + 1)]})

    def test_two_pages_run_side_by_side_and_each_succeeds_or_fails_alone(self):
        f, _ = build()
        second = "33333333-0000-0000-0000-000000000003"
        f.page(second)
        for n in range(4):
            f.add(second, para(f"s{n} " + "z" * 900))
        a = item(f)
        page = B.read_page(f, second, B._titles({}))
        b = {
            "page_id": second,
            "expect_revision": page["revision"],
            "expect_sha256": page["sha256"],
            "auto": {"max_chars": 1500},
        }
        out = B.run_batch(
            f,
            {"allow": [MASTER, second], "items": [a, b, {"page_id": OTHER}]},
            apply=True,
            remove=True,
            make_page=f.make_page,
            workers=2,
        )
        self.assertEqual([o["state"] for o in out[:2]], ["done", "done"])
        self.assertEqual(out[2]["state"], "refused")

    def test_the_client_pool_offers_the_non_retried_write_the_batch_uses(self):
        f, _ = build()
        pool = audit.ClientPool([f])
        pool.call_once("PATCH", f"/blocks/{MASTER}/children", {"children": [para("pooled")]})
        self.assertEqual(f.writes[-1][0], "PATCH")


class CommandLine(unittest.TestCase):
    def test_the_command_defaults_to_a_dry_run_prints_ids_and_counts_only_and_needs_apply_for_remove(self):
        import contextlib
        import io
        import os
        import tempfile

        from tools import notion_block_batch as cli

        f, _ = build()
        spec = {"allow": [MASTER], "items": [item(f)]}
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "spec.json")
            with open(path, "w") as handle:
                json.dump(spec, handle)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = cli.main([path], client=f)
            printed = json.loads(out.getvalue())
            self.assertEqual((code, printed[0]["state"], f.writes), (0, "planned", []))
            self.assertNotIn("xxxx", out.getvalue())  # no page text
            with self.assertRaises(SystemExit):
                with contextlib.redirect_stderr(io.StringIO()):
                    cli.main([path, "--remove"], client=f)


if __name__ == "__main__":
    unittest.main()


class TextParts(unittest.TestCase):
    def test_a_long_manifest_is_several_text_elements_under_the_limit_and_joins_back_exactly(self):
        text = "x" * 4500 + "end"
        parts = B._text_parts(text)
        self.assertEqual(len(parts), 3)
        self.assertTrue(all(len(p["text"]["content"]) <= 2000 for p in parts))
        self.assertEqual("".join(p["text"]["content"] for p in parts), text)


class MovedIds(unittest.TestCase):
    def test_the_manifest_maps_every_moved_and_nested_block_to_a_live_copy_with_the_same_content(self):
        f, ids = build()
        result = run(f, item(f))
        manifest = B._manifest_of(B.read_page(f, MASTER, B._titles({}), result["children"]))
        moved_ids = manifest["moved_ids"]
        top = [ids["head"], *ids["p"], ids["list"], ids["code"], ids["table"], *ids["tail"]]
        nested = f.kids[ids["list"].replace("-", "")] + f.kids[ids["table"].replace("-", "")]
        self.assertEqual(set(moved_ids), {B._key(i) for i in top + nested})
        self.assertEqual(result["mapped"], len(moved_ids))
        for key in ("marker", "source", "image", "child"):
            self.assertNotIn(B._key(ids[key]), moved_ids)  # kept blocks keep their ids, so they are not mapped
        for old, new in moved_ids.items():
            a, b = f.blocks[f._full(old)], f.blocks[f._full(new)]
            self.assertNotIn(f._full(new), f.trash)
            self.assertEqual(a["type"], b["type"])
            self.assertEqual(S._block_lines(a, a["type"]), S._block_lines(b, b["type"]))
        self.assertEqual(len(set(moved_ids.values())), len(moved_ids))

    def test_a_copy_with_a_different_shape_is_refused_never_guessed(self):
        one = {"block": {"id": "a", "type": "paragraph"}, "kids": []}
        other = {"block": {"id": "b", "type": "heading_2"}, "kids": []}
        for originals, copies in (([one], []), ([one], [other])):
            with self.assertRaises(B.BatchError) as caught:
                B._pair(originals, copies, {})
            self.assertEqual(caught.exception.reason, "id_map_mismatch")


class LongTextElement(unittest.TestCase):
    def test_a_text_element_over_the_limit_is_split_with_the_same_link_and_formatting(self):
        part = {
            "type": "text",
            "text": {"content": "y" * 4500, "link": {"url": "https://example.com/x"}},
            "annotations": {"bold": True},
        }
        out = B._rich([part])
        self.assertEqual(len(out), 3)
        self.assertTrue(all(len(p["text"]["content"]) <= 2000 for p in out))
        self.assertEqual("".join(p["text"]["content"] for p in out), "y" * 4500)
        self.assertTrue(all(p["text"]["link"] == {"url": "https://example.com/x"} for p in out))
        self.assertTrue(all(p["annotations"] == {"bold": True} for p in out))

    def test_the_limit_counts_utf16_units_so_emoji_text_is_split_without_breaking_a_character(self):
        def units(text):
            return len(text.encode("utf-16-le")) // 2

        text = "\U0001f600" * 1900 + "a\u00e9" + "\U0001f680" * 1200  # 1,900 emoji alone are 3,800 units
        part = {
            "type": "text",
            "text": {"content": text, "link": {"url": "https://example.com/x"}},
            "annotations": {"italic": True},
        }
        out = B._rich([part])
        self.assertGreater(len(out), 1)
        self.assertTrue(all(units(p["text"]["content"]) <= B.TEXT_LIMIT for p in out))
        self.assertEqual("".join(p["text"]["content"] for p in out), text)  # rebuilds exactly: no half emoji
        self.assertTrue(all(p["text"]["link"] == {"url": "https://example.com/x"} for p in out))
        self.assertTrue(all(p["annotations"] == {"italic": True} for p in out))

    def test_text_at_the_limit_stays_one_element(self):
        text = "\U0001f600" * (B.TEXT_LIMIT // 2)
        out = B._rich([{"type": "text", "text": {"content": text, "link": None}}])
        self.assertEqual([p["text"]["content"] for p in out], [text])


class NoTextRun(unittest.TestCase):
    def test_a_run_with_no_text_between_kept_blocks_is_kept_not_made_a_child_page(self):
        def tree(block_id, kind, lines):
            return {"block": {"id": block_id, "type": kind}, "lines": lines, "kids": []}

        page = {
            "top": [
                tree("a" * 32, "image", ["[image]"]),
                tree("b" * 32, "divider", []),
                tree("c" * 32, "image", ["[image]"]),
                tree("d" * 32, "paragraph", ["text"]),
                tree("e" * 32, "divider", []),
            ],
            "length": 20,
            "sha256": "0" * 64,
            "revision": "r",
        }
        plan = B.plan_item(page, {})
        self.assertEqual(len(plan["parts"]), 1)
        self.assertEqual(
            plan["parts"][0]["blocks"], ["d" * 32, "e" * 32]
        )  # trailing no-text block stays in the text run
        self.assertTrue(all(p["chars"] > 0 for p in plan["parts"]))
        self.assertIn("b" * 32, [k["block"] for k in plan["kept"]])  # the lone divider is kept in place


class LiveRead(unittest.TestCase):
    def test_a_page_the_batch_cut_over_reads_live_through_the_real_reader_and_an_edit_is_the_document(self):
        f, ids = build()
        it = item(f)
        result = run(f, it)
        manifest = B._manifest_of(B.read_page(f, MASTER, B._titles({}), result["children"]))
        masters = [seg for seg in manifest["segments"] if seg["type"] == "master"]
        self.assertTrue(masters and all(seg["block_ids"] for seg in masters))  # anchors written with every new manifest
        self.assertEqual(manifest["excluded_blocks"], [])
        now = datetime(2026, 12, 1, 2, 0, tzinfo=timezone.utc)
        fetch = S.notion_fetch(f)
        args = {"source": "notion", "page_id": MASTER, "view": "logical"}
        out = S.read_source(args, {"notion": fetch}, now)
        self.assertEqual(
            (out["content_sha256"], out["reconstruction"]["matches_original"]), (it["expect_sha256"], True)
        )
        self.assertEqual(out["reconstruction"]["anchors"], "recorded")
        child = next(b for b in f.kids[B._key(result["children"][0])] if f.blocks[b]["type"] == "paragraph")
        f.blocks[child]["paragraph"]["rich_text"][0]["text"]["content"] = "an edited first line"
        f.blocks[child]["paragraph"]["rich_text"][0]["plain_text"] = "an edited first line"
        f.touch(result["children"][0])
        f.pages[f._pid(result["children"][0])]["edited"] += 1
        out = S.read_source(args, {"notion": S.notion_fetch(f)}, now)
        self.assertIn("an edited first line", out["content"])
        self.assertEqual(out["reconstruction"]["matches_original"], False)


class HeadingFour(unittest.TestCase):
    def test_a_heading_4_moves_like_the_other_headings(self):
        f = FakeNotion()
        f.page(MASTER)
        for n in range(4):
            f.add(MASTER, {"type": "heading_4", "heading_4": {"rich_text": [rt(f"Part {n}")], "is_toggleable": False}})
            f.add(MASTER, para(f"body {n} " + "w" * 600))
        plan = B.plan_item(B.read_page(f, MASTER, B._titles({})), {"auto": {"max_chars": 1400}})
        self.assertEqual(
            (plan["kept"], len(plan["parts"])), ([], 2)
        )  # nothing kept back; two heading+body pairs per part
        self.assertEqual(
            B._payload({"block": f._view(f.kids[MASTER.replace("-", "")][0]), "kids": []})["type"], "heading_4"
        )
