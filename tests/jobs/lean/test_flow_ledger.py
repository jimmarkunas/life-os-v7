"""The Job Ledger and the newsletter mail it closes: publish never takes an unreadable key lookup for "no page", and a
mail whose vacancy is a duplicate closes only once the job it duplicates has a verified Ledger row.
"""

import copy
import unittest
from datetime import datetime
from unittest import mock

from lifeos.jobs import publish, store
from lifeos.sources.newsletters import finalize
from tests.lean import Db, Ledger, make, rows

NOW = datetime(2026, 11, 22, 12, 0)


class Store(unittest.TestCase):
    def job(self, status, mail=None, **over):
        job = self.db.job(status=status, **over)
        if mail:
            self.db.insert("v7_job_sources", job_id=job, source="jobright", source_url_hash=f"h{job}",
                           gmail_message_id=mail, seen_at=NOW)  # fmt: skip
        return job

    def test_a_twin_that_is_itself_a_duplicate_is_followed_to_its_verified_survivor(self):
        def check(case, chain, expected):
            self.db, twin = Db(), None
            for status, verified in chain:
                twin = self.job(status, verified_at=verified, repost_of=twin)
            self.job("DUPLICATE", mail=case, repost_of=twin)
            self.assertEqual(finalize.blockers(self.db, [case]), expected)

        survivor = [("PUBLISHED", NOW), ("DUPLICATE", None)]  # survivor -> middle -> this mail's job
        rows(self, [("m1", survivor, {}), ("m2", [("DUPLICATE", None)], {"m2": "twin_unverified"})], check)

    def test_an_unreadable_key_lookup_is_refused_never_treated_as_no_page(self):
        def check(case, answer):
            self.db, notion = Db().serve(self, store), Ledger()
            notion.calls, query = 0, notion.query_data_source  # the client's call counter, which publish reports

            def lookup(source, body):  # a lookup by Stable Job Key reads this back
                keyed = {"rich_text", "or"} & set(body.get("filter", {}))
                return copy.deepcopy(answer) if keyed else query(source, body)

            notion.query_data_source = lookup
            job = self.job("READY", mail="m1", final_apply_url="https://boards.example.com/acme/jobs/100")
            self.db.insert("v7_job_descriptions", **make("store_description_row", job_id=job))
            self.db.insert("v7_job_fit", **make("store_fit_row", job_id=job))
            with mock.patch.object(publish, "Client", lambda environ: notion):
                counts = publish.run(60, True, {"V7_FIT_GATE": "true"})
            self.assertEqual((counts["failed"], counts.get("error"), notion.pages), (1, "ledger_lookup_unreadable", {}))
            self.assertEqual(self.db.rows("v7_jobs", "id=?", job)[0]["status"], "READY")
            self.assertEqual(finalize.blockers(self.db, ["m1"]), {"m1": "in_flight"})  # the mail stays open

        answers = [{"results": [{}]}, {"results": None}, {"results": {"id": "page1"}}, {}]
        rows(self, [(f"answer {answer}", answer) for answer in answers], check)
