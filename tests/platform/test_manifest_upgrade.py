"""The approved one-time manifest upgrade: ledger checks, the guarded write, read-back, pre-images and rollback."""

import csv
import hashlib
import io
import json
import os
import stat
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from lifeos.platform.notion import manifest_upgrade as U
from lifeos.platform.notion import reconstruction as R
from lifeos.platform import source_lookup as S
from tools import notion_block_batch

BASE = datetime(2026, 12, 1, tzinfo=timezone.utc)
NOW = BASE + timedelta(days=2)
CREATED = "2026-11-20T00:00:00.000Z"


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def rich(text):
    return [{"type": "text", "text": {"content": text}, "plain_text": text}]


class Fake:
    """An in-memory Notion holding pages and their blocks. A PATCH to a code block replaces its text; `bump` says whether the
    page's edit time moves (Notion's is to the minute, so a write can leave it unchanged)."""

    def __init__(self):
        self.pages, self.blocks, self.kids, self.writes = {}, {}, {}, []
        self.bump, self.fail, self.corrupt = True, None, False
        self.after_write, self.unreadable = None, False

    def page(self, pid, title="T"):
        self.pages[pid] = {"edited": 0, "title": title}
        self.kids.setdefault(pid, [])

    def add(self, parent, bid, kind, payload):
        self.blocks[bid] = {
            "id": bid,
            "type": kind,
            kind: payload,
            "has_children": False,
            "created_time": CREATED,
            "last_edited_time": CREATED,
            "parent": {"type": "page_id", "page_id": parent},
        }
        self.kids[parent].append(bid)

    def stamp(self, pid):
        return (BASE + timedelta(minutes=self.pages[pid]["edited"])).isoformat()

    def get_page(self, pid):
        pid = pid.replace("-", "")
        if pid not in self.pages:
            raise S.NotionError("NOTION_HTTP_404")
        return {
            "last_edited_time": self.stamp(pid).replace("+00:00", ".000Z"),
            "properties": {"Name": {"type": "title", "title": [{"plain_text": self.pages[pid]["title"]}]}},
        }

    def call_once(self, method, path, body=None):
        return self.call(method, path, body)

    def call(self, method, path, body=None):
        parts = path.split("?")[0].strip("/").split("/")
        if method == "GET" and parts[-1] == "children":
            return {"results": [json.loads(json.dumps(self.blocks[b])) for b in self.kids[parts[1]]], "has_more": False}
        if method == "GET":
            if self.unreadable:
                raise S.NotionError("NOTION_HTTP_502")
            return json.loads(json.dumps(self.blocks[parts[1]]))
        self.writes.append((method, path))
        if self.fail == "before":
            raise S.NotionError("NOTION_HTTP_502")
        block = self.blocks[parts[1]]
        texts = [p["text"]["content"] for p in body["code"]["rich_text"]]
        if self.corrupt:
            texts = ["{}"]
            self.corrupt = False
        block["code"] = {"language": body["code"]["language"], "rich_text": [rich(t)[0] for t in texts]}
        block["last_edited_time"] = "2026-12-03T00:00:00.000Z"
        owner = block["parent"]["page_id"]
        if self.bump:
            self.pages[owner]["edited"] += 1
        hook, self.after_write = self.after_write, None
        if hook:  # another writer, right after this write
            hook()
        if self.fail == "after":
            self.fail = None
            raise S.NotionError("NOTION_HTTP_502")
        return block


def legacy(fake, n, kept="kept one", section="part one", pin_child=True):
    """A legacy batch master: kept text, its section page, the navigation note and a v1 manifest without anchors."""
    master, child = f"{n:02d}" + "a" * 30, f"{n:02d}" + "c" * 30
    fake.page(master)
    fake.page(child, "01")
    fake.add(child, f"{n:02d}" + "d" * 30, "paragraph", {"rich_text": rich(section)})
    fake.add(master, f"{n:02d}" + "b" * 30, "paragraph", {"rich_text": rich(kept)})
    fake.add(master, child, "child_page", {"title": "01"})
    fake.add(master, f"{n:02d}" + "e" * 30, "paragraph", {"rich_text": rich(R.NAV_NOTE)})
    original = kept + "\n" + section
    segment = {"type": "child", "page_id": child, "blocks": 1}
    if pin_child:
        segment["revision"] = fake.stamp(child)
    manifest = {
        "schema": R.SCHEMA,
        "serializer": S.SERIALIZER,
        "unit": "code_points",
        "hash": "sha256",
        "join": "\n",
        "original": {"length": len(original), "sha256": sha(original)},
        "segments": [{"type": "master", "start": 0, "end": len(kept), "sha256": sha(kept)}, segment],
    }
    fake.add(master, f"{n:02d}" + "f" * 30, "code", {"language": "json", "rich_text": rich(json.dumps(manifest))})
    return master, manifest, original


def ledger_row(fake, master):
    """What the dry run recorded for this master: the derived anchored manifest and its digests."""
    fetch = S.notion_fetch(fake)
    got = fetch(master)
    manifest, body = R._manifest_block(got["text"])
    fence = R._fence(got["text"])
    upgraded = R.anchor_manifest(manifest, got["top"], body, fence, proven=True)
    text, _ = R.live_text(got, fetch, S.SERIALIZER, NOW, (master,))
    block = next(b["id"] for b in got["top"] if b["type"] == "code")
    return {
        "page_id": master,
        "revision": got["modified"].isoformat(),
        "class": "eligible",
        "manifest_block_id": block,
        "old_manifest_sha256": sha(fence),
        "new_manifest_sha256": sha(U.fence(upgraded)),
        "content_sha256": sha(text),
        "content_length": len(text),
        "matches_original": True,
        "proposed_manifest": upgraded,
    }


def files(rows, extra=()):
    ledger = json.dumps({"pages": rows + list(extra)}).encode()
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(U.COLUMNS)
    for r in rows:
        writer.writerow([r["page_id"], r["revision"]] + [r[c] for c in U.COLUMNS[2:]])
    listed = out.getvalue().encode()
    return ledger, hashlib.sha256(ledger).hexdigest(), listed, hashlib.sha256(listed).hexdigest()


class Upgrade(unittest.TestCase):
    def setUp(self):
        self.fake = Fake()
        self.master, self.old, self.original = legacy(self.fake, 1)
        self.row = ledger_row(self.fake, self.master)
        ledger, lsha, listed, csha = files([self.row])
        self.rows = U.load(ledger, lsha, listed, csha, 1)
        self.dir = os.path.join(tempfile.mkdtemp(), "pre")

    def manifest_text(self, master=None):
        bid = (master or self.master)[:2] + "f" * 30
        return S._plain(self.fake.blocks[bid]["code"]["rich_text"])

    def test_check_only_run_writes_nothing(self):
        self.assertEqual(U.run(self.fake, self.rows, self.dir)[0]["state"], "dry_run_ok")
        self.assertEqual(self.fake.writes, [])
        self.assertFalse(os.path.exists(self.dir))

    def test_upgrade_writes_one_block_and_proves_it(self):
        result = U.run(self.fake, self.rows, self.dir, apply=True)[0]
        self.assertEqual(result["state"], "upgraded")
        self.assertEqual(self.fake.writes, [("PATCH", f"/blocks/{self.row['manifest_block_id']}")])
        self.assertEqual(json.loads(self.manifest_text()), self.row["proposed_manifest"])
        got = S.notion_fetch(self.fake)(self.master)
        text, info = R.live_text(got, S.notion_fetch(self.fake), S.SERIALIZER, NOW, (self.master,))
        self.assertEqual((text, info["anchors"], info["matches_original"]), (self.original, "recorded", True))
        self.assertEqual(json.loads(self.manifest_text())["original"], self.old["original"])

    def test_preimage_is_private_and_kept(self):
        U.run(self.fake, self.rows, self.dir, apply=True)
        path = os.path.join(self.dir, self.master + ".json")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.dir).st_mode), 0o700)
        with open(path) as handle:
            saved = json.load(handle)
        self.assertEqual(json.loads(S._plain(saved["rich_text"])), self.old)

    def test_second_run_is_a_verified_no_op(self):
        U.run(self.fake, self.rows, self.dir, apply=True)
        writes = len(self.fake.writes)
        self.assertEqual(U.run(self.fake, self.rows, self.dir, apply=True)[0]["state"], "already_done")
        self.assertEqual(len(self.fake.writes), writes)

    def test_same_minute_write_is_read_back_fresh(self):
        self.fake.bump = False  # the page's edit time does not move, so a cached read would still show the old manifest
        self.assertEqual(U.run(self.fake, self.rows, self.dir, apply=True)[0]["state"], "upgraded")

    def test_master_edited_after_dry_run_is_skipped(self):
        self.fake.pages[self.master]["edited"] += 3
        result = U.run(self.fake, self.rows, self.dir, apply=True)[0]
        self.assertEqual((result["state"], result["reason"]), ("skipped", "master_revision_changed"))
        self.assertEqual(self.fake.writes, [])

    def test_child_edited_since_migration_is_skipped(self):
        self.fake.pages[self.master[:2] + "c" * 30]["edited"] += 1
        result = U.run(self.fake, self.rows, self.dir, apply=True)[0]
        self.assertEqual((result["state"], result["reason"]), ("skipped", "child_revision_changed"))
        self.assertEqual(self.fake.writes, [])

    def test_changed_content_is_skipped(self):
        child = self.master[:2] + "c" * 30
        self.fake.blocks[self.master[:2] + "d" * 30]["paragraph"]["rich_text"] = rich("edited")
        row = {**self.rows[0]}
        result = U.upgrade_row(self.fake, row, self.dir, apply=True)
        self.assertEqual((result["state"], result["reason"]), ("skipped", "content_unproven"))
        self.assertEqual(self.fake.writes, [])

    def test_manifest_block_not_as_listed_is_skipped(self):
        row = {**self.rows[0], "old_manifest_sha256": "0" * 64}
        result = U.upgrade_row(self.fake, row, self.dir, apply=True)
        self.assertEqual((result["state"], result["reason"]), ("skipped", "manifest_changed"))

    def test_proposed_manifest_that_changes_more_than_anchors_is_skipped(self):
        bad = json.loads(json.dumps(self.row["proposed_manifest"]))
        bad["segments"][1]["page_id"] = "9" * 32
        row = {**self.rows[0], "manifest": bad}
        result = U.upgrade_row(self.fake, row, self.dir, apply=True)
        self.assertEqual((result["state"], result["reason"]), ("skipped", "not_anchor_only"))
        self.assertEqual(self.fake.writes, [])

    def two_pages(self):
        second, _, _ = legacy(self.fake, 2)
        ledger, lsha, listed, csha = files([self.row, ledger_row(self.fake, second)])
        return second, U.load(ledger, lsha, listed, csha, 2)

    def test_failed_read_back_restores_the_preimage_and_stops(self):
        second, loaded = self.two_pages()
        kept = self.master[:2] + "b" * 30

        def edit_other_block():  # the write landed, but the page around it changed, so the read-back is not proven
            self.fake.blocks[kept]["last_edited_time"] = "2026-12-03T00:01:00.000Z"

        self.fake.after_write = edit_other_block
        results = U.run(self.fake, loaded, self.dir, apply=True)
        self.assertEqual(len(results), 1)  # the run stopped before the second page
        self.assertEqual((results[0]["state"], results[0]["rollback"]), ("rolled_back", "verified"))
        self.assertEqual(json.loads(self.manifest_text()), self.old)
        self.assertEqual(json.loads(self.manifest_text(second))["segments"][0].get("block_ids"), None)

    def test_manifest_edited_by_another_writer_after_the_write_is_never_overwritten(self):
        _, loaded = self.two_pages()
        self.fake.corrupt = True  # the block holds neither this row's new manifest nor its old one
        results = U.run(self.fake, loaded, self.dir, apply=True)
        self.assertEqual(len(results), 1)
        self.assertEqual(
            (results[0]["state"], results[0]["reason"], results[0]["rollback"]),
            ("stop", "manifest_changed_since_upgrade", "not_written"),
        )
        self.assertEqual(len(self.fake.writes), 1)  # the upgrade's PATCH only: no rollback write over the other edit
        self.assertEqual(self.manifest_text(), "{}")
        self.assertTrue(os.path.exists(os.path.join(self.dir, self.master + ".json")))  # the pre-image is kept

    def test_rollback_of_a_block_still_old_writes_nothing(self):
        U._save_preimage(self.dir, self.rows[0], {"code": {"language": "json", "rich_text": []}}, "r")
        result = U.rollback_row(self.fake, self.rows[0], os.path.join(self.dir, self.master + ".json"))
        self.assertEqual((result["state"], result["rollback"]), ("skipped", "not_needed"))
        self.assertEqual(self.fake.writes, [])

    def test_rollback_with_the_block_unreadable_stops_without_writing(self):
        U.run(self.fake, self.rows, self.dir, apply=True)
        self.fake.unreadable = True
        result = U.rollback_row(self.fake, self.rows[0], os.path.join(self.dir, self.master + ".json"))
        self.assertEqual(
            (result["state"], result["reason"], result["rollback"]), ("stop", "state_unreadable", "not_written")
        )
        self.assertEqual(len(self.fake.writes), 1)
        self.assertTrue(os.path.exists(os.path.join(self.dir, self.master + ".json")))

    def test_uncertain_rollback_write_that_landed_is_proven(self):
        U.run(self.fake, self.rows, self.dir, apply=True)
        self.fake.fail = "after"
        result = U.run(self.fake, self.rows, self.dir, rollback=True)[0]
        self.assertEqual((result["state"], result["rollback"]), ("rolled_back", "verified"))
        self.assertEqual(json.loads(self.manifest_text()), self.old)

    def test_uncertain_write_that_landed_is_proven(self):
        self.fake.fail = "after"
        self.assertEqual(U.run(self.fake, self.rows, self.dir, apply=True)[0]["state"], "upgraded")

    def test_write_that_never_landed_stops(self):
        self.fake.fail = "before"
        result = U.run(self.fake, self.rows, self.dir, apply=True)[0]
        self.assertEqual((result["state"], result["reason"]), ("stop", "write_not_applied"))

    def test_rollback_restores_and_is_idempotent(self):
        U.run(self.fake, self.rows, self.dir, apply=True)
        self.assertEqual(U.run(self.fake, self.rows, self.dir, rollback=True)[0]["state"], "rolled_back")
        self.assertEqual(json.loads(self.manifest_text()), self.old)
        again = U.run(self.fake, self.rows, self.dir, rollback=True)[0]
        self.assertEqual((again["state"], again["reason"]), ("skipped", "not_upgraded"))

    def test_rollback_refuses_a_manifest_changed_since(self):
        U.run(self.fake, self.rows, self.dir, apply=True)
        bid = self.row["manifest_block_id"]
        self.fake.blocks[bid]["code"]["rich_text"] = rich("{}")
        result = U.run(self.fake, self.rows, self.dir, rollback=True)[0]
        self.assertEqual((result["state"], result["reason"]), ("stop", "manifest_changed_since_upgrade"))


class Load(unittest.TestCase):
    def setUp(self):
        self.fake = Fake()
        self.rows = []
        for n in (1, 2):
            master, _, _ = legacy(self.fake, n)
            self.rows.append(ledger_row(self.fake, master))

    def refused(self, reason, *args, **kwargs):
        with self.assertRaises(U.UpgradeError) as caught:
            U.load(*args, **kwargs)
        self.assertEqual(caught.exception.reason, reason)

    def test_exact_files_load(self):
        self.assertEqual(len(U.load(*files(self.rows), 2)), 2)

    def test_digest_mismatch_refuses_the_run(self):
        ledger, lsha, listed, csha = files(self.rows)
        self.refused("ledger_digest_mismatch", ledger, "0" * 64, listed, csha, 2)
        self.refused("write_list_digest_mismatch", ledger, lsha, listed, "0" * 64, 2)

    def test_duplicate_target_refuses_the_run(self):
        ledger, lsha, _, _ = files(self.rows)
        _, _, listed, _ = files([self.rows[0], self.rows[0]])
        self.refused("duplicate_target", ledger, lsha, listed, hashlib.sha256(listed).hexdigest(), 2)

    def test_membership_must_match_exactly(self):
        self.refused("membership_mismatch", *files(self.rows), 3)
        ledger, lsha, _, _ = files(self.rows)
        _, _, listed, csha = files(self.rows[:1])
        self.refused("membership_mismatch", ledger, lsha, listed, csha, 1)

    def test_excluded_page_refuses_the_run(self):
        self.refused("excluded_target", *files(self.rows), 2, exclude=[self.rows[1]["page_id"]])

    def test_listed_row_must_equal_the_ledger(self):
        changed = [
            self.rows[0],
            {**self.rows[1], "proposed_manifest": {**self.rows[1]["proposed_manifest"], "join": " "}},
        ]
        self.refused("ledger_row_mismatch", *files(changed), 2)

    def test_only_eligible_rows_count(self):
        held = {"page_id": "7" * 32, "class": "hold", "reason": "x"}
        self.assertEqual(len(U.load(*files(self.rows, [held]), 2)), 2)


class AnchorsOnly(unittest.TestCase):
    OLD = {
        "schema": R.SCHEMA,
        "original": {"length": 3, "sha256": "a" * 64},
        "segments": [{"type": "master", "start": 0, "end": 1, "sha256": "b" * 64}, {"type": "child", "page_id": "c"}],
    }

    def new(self, **change):
        out = json.loads(json.dumps(self.OLD))
        out["segments"][0]["block_ids"] = ["x"]
        out.update({"excluded_blocks": [], "arrangement": [0, 1]})
        out.update(change)
        return out

    def test_anchors_and_layout_only(self):
        self.assertTrue(U.only_anchors_added(self.OLD, self.new()))

    def test_anything_else_is_refused(self):
        self.assertFalse(U.only_anchors_added(self.OLD, self.new(original={"length": 4, "sha256": "a" * 64})))
        self.assertFalse(U.only_anchors_added(self.OLD, self.new(moved_ids={})))
        changed = self.new()
        changed["segments"][1]["page_id"] = "d"
        self.assertFalse(U.only_anchors_added(self.OLD, changed))
        dropped = self.new()
        del dropped["segments"][0]["block_ids"]
        self.assertFalse(U.only_anchors_added(self.OLD, dropped))


class Command(unittest.TestCase):
    def test_check_only_command_prints_ids_and_counts(self):
        fake = Fake()
        master, _, _ = legacy(fake, 1)
        ledger, lsha, listed, csha = files([ledger_row(fake, master)])
        folder = tempfile.mkdtemp()
        paths = [os.path.join(folder, name) for name in ("ledger.json", "list.csv")]
        for path, data in zip(paths, (ledger, listed)):
            with open(path, "wb") as handle:
                handle.write(data)
        argv = [
            "--upgrade-ledger",
            paths[0],
            "--ledger-sha256",
            lsha,
            "--write-list",
            paths[1],
            "--write-list-sha256",
            csha,
            "--expect",
            "1",
            "--preimages",
            os.path.join(folder, "pre"),
        ]
        self.assertEqual(notion_block_batch.main(argv, {}, client=fake), 0)
        self.assertEqual(fake.writes, [])
        self.assertEqual(notion_block_batch.main(argv[:-4] + ["--expect", "2", "--preimages", "x"], {}, client=fake), 2)


if __name__ == "__main__":
    unittest.main()
