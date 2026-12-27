"""The Job Ledger and the newsletter mail it closes: publish never takes an unreadable key lookup for "no page", and a
mail whose vacancy is a duplicate closes only once the job it duplicates has a verified Ledger row.
"""

import copy
import unittest
from datetime import datetime
from unittest import mock

from lifeos.jobs import ledger, publish, store
from lifeos.platform.notion.notion_client import Client as NotionClient
from lifeos.sources.newsletters import finalize
from tests.lean import Db, Notion, make, rows

NOW = datetime(2026, 11, 22, 12, 0)
SOURCE = "00000000000000000000000000000abc"


class Ledger(Notion):
    """The Job Ledger data source; every lookup by Stable Job Key gets `answer`."""

    source, calls = SOURCE, 0
    create = NotionClient.create  # the real create: POST /pages into the data source

    def __init__(self, answer):
        super().__init__()
        self.answer = answer
        self.meta[SOURCE] = {"properties": {name: {"type": kind} for name, kind in ledger.REQUIRED.items()}}

    def call(self, method, path, body=None, **kwargs):
        if set((body or {}).get("filter") or {}) & {"rich_text", "or"}:
            return copy.deepcopy(self.answer)
        return super().call(method, path, body)


class Store(unittest.TestCase):
    def setUp(self):
        self.db, self.n = Db(), 0
        self.addCleanup(self.db.raw.close)

    def job(self, status, mail=None, **over):
        self.n += 1
        self.db.insert("v7_jobs", **make("jobs_row", id=self.n, dedupe_key=f"{self.n:064d}", status=status, **over))
        if mail:
            self.db.insert(
                "v7_job_sources",
                job_id=self.n,
                source="jobright",
                source_url_hash=f"h{self.n}",
                gmail_message_id=mail,
                seen_at=NOW,
            )
        return self.n

    def test_a_twin_that_is_itself_a_duplicate_is_followed_to_its_verified_survivor(self):
        def check(case, chain, expected):
            twin = None
            for status, verified in chain:
                twin = self.job(status, verified_at=verified, repost_of=twin)
            self.job("DUPLICATE", mail=case, repost_of=twin)
            self.assertEqual(finalize.blockers(self.db, [case]), expected)

        rows(
            self,
            [
                ("m1", [("PUBLISHED", NOW), ("DUPLICATE", None)], {}),  # survivor -> middle -> this mail's job
                ("m2", [("DUPLICATE", None)], {"m2": "twin_unverified"}),  # a twin that leads nowhere
            ],
            check,
        )

    def test_an_unreadable_key_lookup_is_refused_never_treated_as_no_page(self):
        def check(case, answer):
            self.setUp()
            job = self.job("READY", mail="m1", final_apply_url="https://boards.example.com/acme/jobs/100")
            self.db.insert(
                "v7_job_descriptions",
                job_id=job,
                source_kind="ats_api",
                full_text="t" * 300,
                fingerprint="f",
                fetched_at=NOW,
            )
            self.db.insert("v7_job_fit", **make("store_fit_row", job_id=job))
            notion = Ledger(answer)
            with (
                mock.patch.object(store, "connect", lambda: self.db),
                mock.patch.object(store, "ensure_schema", lambda c: None),
                mock.patch.object(publish, "Client", lambda environ: notion),
            ):
                counts = publish.run(60, True, {"V7_FIT_GATE": "true"})
            self.assertEqual((counts["failed"], counts.get("error"), notion.pages), (1, "ledger_lookup_unreadable", {}))
            self.assertEqual(self.db.rows("v7_jobs", "id=?", job)[0]["status"], "READY")
            self.assertEqual(finalize.blockers(self.db, ["m1"]), {"m1": "in_flight"})  # the mail stays open

        rows(
            self,
            [
                ("a page with no id", {"results": [{}]}),
                ("no results", {"results": None}),
                ("results that are not a list", {"results": {"id": "page1"}}),
                ("an empty answer", {}),
            ],
            check,
        )
