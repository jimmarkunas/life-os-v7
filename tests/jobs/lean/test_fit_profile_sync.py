"""The Fit profile sync: the approved block on the Notion page is stored, anything else is a fixed code with the stored
row untouched, and the loader adds the stored block to the secret profile.
"""

import json
import unittest
from unittest import mock

from lifeos.jobs.fit import profile_sync as ps
from lifeos.jobs.fit.profile import ProfileError, load
from tests.lean import Notion, Rows, example, rows

SYNC = example("fit_examples", "sync")
CAP = SYNC["capability"]
BLOCK = {"capabilities": [CAP], "functions": []}
ENVIRON = {"FIT_PROFILE_JSON": json.dumps(SYNC["base"])}


class Vault:
    """The one stored row (content hash, block); `broken` drops writes silently."""

    def __init__(self, row=(None, None), broken=False):
        self.row, self.broken, self.writes = row, broken, 0

    def read(self):
        return self.row

    def write(self, block):
        self.writes += 1
        if not self.broken:
            self.row = (ps.content_hash(block), json.loads(json.dumps(block)))


class LongPage(Notion):
    """A page with more blocks than one read returns."""

    def call(self, method, path, body=None, **kw):
        return {**super().call(method, path, body, **kw), "has_more": True}


def approved_for(block):
    return ps.content_hash(ps.parse(json.dumps(block)))


def page(text, approved=None, language="json", notion=None):
    """-> (the Notion stand-in, the sync's environment) for a page with one code block and an approval line."""
    notion = notion or Notion()
    page_id = notion.page()
    notion.block(page_id, "code", text=text, language=language)
    if approved:
        notion.block(page_id, "paragraph", text=f"APPROVED HASH: {approved}")
    return notion, {"NOTION_FIT_SYNC_PAGE_ID": page_id}


def sync(text, vault, approved=None, **kw):
    notion, environ = page(text, approved, **kw)
    return ps.run(10, True, environ=environ, notion=notion, vault=vault)["code"]


class Adoption(unittest.TestCase):
    def test_an_unchanged_block_writes_nothing(self):
        vault = Vault()
        self.assertEqual(sync(json.dumps(BLOCK), vault, approved_for(BLOCK)), "SYNC_WRITTEN")
        self.assertEqual((sync(json.dumps(BLOCK), vault, approved_for(BLOCK)), vault.writes), ("SYNC_UNCHANGED", 1))

    def test_a_failed_readback_is_reported_and_never_a_success(self):
        code = sync(json.dumps(BLOCK), Vault(broken=True), approved_for(BLOCK))
        self.assertEqual(code, "SYNC_READBACK_MISMATCH")


class Refusals(unittest.TestCase):
    def test_bad_blocks_are_refused_with_a_fixed_code_and_the_stored_row_is_untouched(self):
        def check(label, block, code):
            vault = Vault(("keep", {"capabilities": []}))
            text = block if isinstance(block, str) else json.dumps(block)
            self.assertEqual(sync(text, vault, "0" * 16), code)
            self.assertEqual((vault.writes, vault.row), (0, ("keep", {"capabilities": []})))

        rows(
            self,
            [
                ("not json", "not json", "SYNC_BLOCK_NOT_JSON"),
                ("adds exclusions", {"capabilities": [CAP], "exclusions": []}, "SYNC_BLOCK_KEYS"),
                ("claims another id", {"capabilities": [{**CAP, "id": "other"}]}, "SYNC_CAPABILITY_ID"),
                ("invalid", {"capabilities": [{**CAP, "class": "nope", "committed": False}]}, "SYNC_BLOCK_INVALID"),
                ("empty", {"capabilities": []}, "SYNC_BLOCK_SIZE"),
                ("too large", {"capabilities": [{**CAP, "terms": ["x" * 30000]}]}, "SYNC_BLOCK_TOO_LARGE"),
            ],
            check,
        )

    def test_page_problems_are_fixed_codes(self):
        self.assertEqual(sync(json.dumps(BLOCK), Vault(), notion=LongPage()), "SYNC_PAGE_TOO_LARGE")
        self.assertEqual(sync(json.dumps(BLOCK), Vault(), language="plain text"), "SYNC_NO_BLOCK")
        notion, _ = page("{}")
        self.assertEqual(ps.run(10, True, environ={}, notion=notion, vault=Vault())["code"], "SYNC_PAGE_UNCONFIGURED")


class Loader(unittest.TestCase):
    def test_the_stored_block_is_added_and_the_secret_profile_is_kept(self):
        block = ps.parse(json.dumps(BLOCK))
        merged = load(ENVIRON, ps.stored_block(ENVIRON, Vault((ps.content_hash(block), block))))
        self.assertEqual([c["id"] for c in merged.capabilities], ["kept", "nsync_example"])
        self.assertNotEqual(merged.hash, load(ENVIRON).hash)  # a changed profile hash re-scores every job

    def test_any_other_database_error_makes_the_profile_unavailable(self):
        with mock.patch.object(ps.store, "connect", lambda: Rows(fail="v7_fit_profile_sync")):
            with self.assertRaises(ProfileError):
                ps.stored_block({"LIFEOS_ACQ_DB_NAME": "x"})
