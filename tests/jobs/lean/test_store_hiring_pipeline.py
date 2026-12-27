"""The hiring-pipeline handoff: every page of the Ledger's pursuits is read, and an unreadable page tree is reported,
never raised."""

import unittest

from lifeos.jobs import hiring_pipeline as hp
from tests.lean import Notion, props


class PagedLedger(Notion):
    """The Job Ledger's data source, answered one row per page with a next cursor."""

    source = "ledger"

    def query_data_source(self, source_id=None, body=None):
        found = super().query_data_source(source_id or self.source, body)["results"]
        at = int((body or {}).get("start_cursor") or 0)
        more = at + 1 < len(found)
        return {"results": found[at : at + 1], "has_more": more, "next_cursor": str(at + 1) if more else None}


class HiringPipeline(unittest.TestCase):
    def test_several_ledger_pages_are_all_read(self):
        ledger = PagedLedger()
        for row_id, company in (("r1", "Acme"), ("r2", "Beta")):
            ledger.page(
                row_id, source="ledger", **props("PM", title_name="Job", Company=company, Stage=("select", "Applied"))
            )
        self.assertEqual([o.page_id for o in hp.from_ledger(ledger)], ["r1", "r2"])

    def test_an_unreadable_page_tree_is_reported_not_raised(self):
        self.assertEqual(hp.snapshot(Notion(), "root"), ([], "unreadable"))
