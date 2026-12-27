"""What leaves the Job Ledger: nothing while a human pursuit may exist, a stale page once its employer's board drops it,
an aggregator twin of an ATS vacancy; a trashed page counts as trashed; a repost links only on clear evidence."""

import datetime as dt
import unittest
from unittest import mock

from lifeos.jobs import audit, guard, hiring_pipeline as hp, repost, retention, store
from lifeos.platform.notion.notion_adapter import NotionError
from tests.kit.notion import LANE_OPTIONS
from tests.lean import Db, Ledger, Notion, example, make, props, rows

NOW, ENV, KEY = dt.datetime(2026, 10, 11, 3, 10), {"HIRING_PIPELINE_PAGE_ID": ""}, f"{1:064d}"  # job 1's dedupe key
LANES = {"Visible Lane": {"type": "select", "select": {"options": [{"name": n} for n in LANE_OPTIONS]}}}
ITEM = {"source_id": "acme", "material_hash": "h", "first_seen": NOW, "last_seen": NOW, "job_id": 1}
UNTOUCHED = {"Applied": False, "Applied On": {"type": "date", "date": None}, "Saturn Decision": ("select", None)}
OPP = [hp.Opportunity("o1", "Acme — Program Manager", hp.ACTIVE, 0, "Acme", "Program Manager")]
LINKEDIN = "https://www.linkedin.com/jobs/view/4482175447"
WORKDAY = "https://example.wd12.myworkdayjobs.com/northwind/job/Chicago-IL/Project-Manager---Advanced_JR102945"
TITLE = {"company": "Northwind Technology", "title": "Project Manager - Advanced"}
REFUSED = NotionError("NOTION_HTTP_400")
REFUSED.detail = "validation_error body.filter.and[3]"  # the part of the filter Notion could not take


class Leaving(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(retention.notion_adapter, "Client", lambda environ=None: self.notion))
        self.db, self.notion = Db().serve(self, store), Ledger(**LANES)

    def job(self, board, lane="Skilled Worker"):
        """One unapplied job on page p1, posted 2026-08-01, whose employer board lists it `board` (CURRENT, REMOVED)."""
        self.setUp()
        self.db.job(status="PUBLISHED", notion_page_id="p1", lane=lane, source="web:acme")
        for n, state in enumerate(["CURRENT"] * board[0] + ["REMOVED"] * board[1]):
            self.db.insert("v7_source_items", provider_job_id=f"j{n}", state=state, **ITEM)
        page = {"Posting Date": dt.date(2026, 8, 1), "Applied": False, "Visible Lane": ("select", lane)}
        self.notion.page("p1", source="ledger", **props(**page))

    def published(self, url, fit=None, **cols):
        """A sound published job on page p<id> (its link and description pass every guard)."""
        job = self.db.job(status="PUBLISHED", notion_page_id=f"p{self.db.jobs + 1}", final_apply_url=url, **cols)
        self.db.insert("v7_job_descriptions", **make("store_description_row", job_id=job))
        if fit:
            self.db.insert("v7_job_fit", **make("store_fit_row", job_id=job, **fit))

    def test_each_human_state_protects_and_every_page_of_the_ledgers_pursuits_is_read(self):
        def case(name, human, company, title, reason):
            self.notion.page("p", **props(**{**UNTOUCHED, **human}))
            self.assertEqual(guard.protection(self.notion, "p", company, title, OPP), reason)

        rows(self, map(tuple, example("store_cases", "human_states")), case)
        self.notion.per_page = 1
        for row_id, company in (("r1", "Acme"), ("r2", "Beta")):
            stage = props("PM", title_name="Job", Company=company, Stage=("select", "Applied"))
            self.notion.page(row_id, source="ledger", **stage)
        self.assertEqual([o.page_id for o in hp.from_ledger(self.notion)], ["r1", "r2"])
        self.assertEqual(hp.snapshot(Notion(), "root"), ([], "unreadable"))  # reported, never raised

    def test_a_board_listed_role_is_kept_a_dropped_one_retired_by_age_and_a_refused_query_names_its_lane(self):
        def case(name, board, trashed, kept, retired, status, tombstones):
            self.job(board)
            counts = retention.purge_notion(True, NOW, environ=ENV)
            got = [path for _, path, body in self.notion.writes() if (body or {}).get("in_trash")]
            self.assertEqual((got, counts["kept_open"], counts["retired"]), (trashed, kept, retired))
            keys = [row["dedupe_key"] for row in self.db.rows("v7_tombstones")]
            self.assertEqual((self.db.rows("v7_jobs")[0]["status"], keys), (status, tombstones))

        cases = (
            ("listed", (1, 0), [], 1, 0, "PUBLISHED", []),
            ("dropped", (0, 1), ["/pages/p1"], 0, 1, "PURGED", [KEY]),
        )
        rows(self, cases, case)
        self.job((0, 0), lane="US Remote")
        self.notion.before = lambda method, path: path.endswith("/query") and mock.Mock(side_effect=REFUSED)()
        with self.assertRaises(NotionError) as caught:
            retention.purge_notion(False, NOW, environ=ENV)
        self.assertEqual(str(caught.exception), "NOTION_HTTP_400 lane=US Remote validation_error body.filter.and[3]")

    def test_a_live_run_marks_the_attempt_first_and_the_success_after_and_a_recent_success_skips_everything(self):
        markers, seen = lambda: sorted(row["alert_key"] for row in self.db.rows("v7_alerts")), []
        self.notion.before = lambda method, path: seen.append(markers())
        self.assertEqual(sorted(retention.run(True, now=NOW, force=False)), ["database", "notion"])
        self.assertEqual((seen[0], markers()), (["purge_try"], ["purge_ok", "purge_try"]))
        alerts, calls = self.db.rows("v7_alerts"), len(self.notion.log)
        self.assertEqual(retention.run(True, now=NOW + dt.timedelta(days=3), force=False)["purge"], "not_due")
        self.assertEqual((self.db.rows("v7_alerts"), len(self.notion.log)), (alerts, calls))

    def test_a_page_already_in_the_trash_counts_as_trashed_and_the_row_is_cleared(self):
        self.published("https://careers.example.com/jobs/1", fit={"admission": "EXCLUDE"})
        self.notion.pages[self.notion.page("p1", **props(**UNTOUCHED))]["in_trash"] = True
        self.notion.fail = {"/pages/p1": "NOTION_HTTP_400"}  # a trashed page refuses every write
        counts = audit.run(100, True, environ={"V7_FIT_GATE": "true"})
        self.assertEqual((counts["trash_errors"], counts.get("already_trashed"), counts["excluded_cleared"]), (0, 1, 1))
        row = self.db.rows("v7_jobs")[0]
        self.assertEqual((row["status"], row["notion_page_id"]), ("EXCLUDED_FIT", None))

    def test_an_aggregator_page_at_an_ats_vacancys_place_goes_whichever_came_first(self):
        pages = [(n, "PUBLISHED", url, f"p{n}", None, *TITLE.values()) for n, url in ((1, LINKEDIN), (2, WORKDAY))]
        group = {("northwind technology", "project manager advanced"): pages}

        def case(name, places, going, want):
            got = audit.twins(group, {int(n): place for n, place in places.items()}, set(going))
            self.assertEqual([[r[0], twin] for r, twin in got], want)

        rows(self, map(tuple, example("store_cases", "twins")), case)
        self.published(LINKEDIN, location_text="Chicago, IL", **TITLE)
        self.published(WORKDAY, location_text="Remote", **TITLE)
        counts = audit.run(100, False, environ={})
        self.assertEqual((counts["by_reason"], counts["failed"]), ({"duplicate_page": 1}, 1))

    def test_two_repost_candidates_are_ambiguous_and_only_a_ghost_gets_a_review_note(self):
        now, cols = dt.datetime(2026, 10, 1, 12, 0), ("status", "repost_of", "unresolved_reason", "seen_count")
        for _ in range(3):
            self.db.job(fuzzy_key="f", first_seen=now)
        self.assertIsNone(repost.link(self.db.cursor(), f"{3:064d}", "f", now))
        got, new = {r["id"]: tuple(r[c] for c in cols) for r in self.db.rows("v7_jobs")}, ("NEW", None, None, 1)
        self.assertEqual(got, {1: new, 2: new, 3: ("NEW", None, "repost_ambiguous", 1)})
        young, old, today = now - dt.timedelta(days=10), now - dt.timedelta(days=30), now.date()
        cases = (
            ("3 sightings in the window", 3, young, today, True),
            ("2 sightings", 2, young, today, False),
            ("undated for weeks", 1, old, None, True),
            ("dated and old", 1, old, today, False),
        )

        def case(name, seen, first, posted, ghost):
            self.assertEqual(repost.is_ghost(seen, first, posted, now), ghost)
            self.assertEqual("Review Reason" in repost.sync_props(now, ghost), ghost)

        rows(self, cases, case)
