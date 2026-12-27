"""Weekly retention: stale unprotected pages are retired, a role still on its employer's board is kept, the purge
catches up after a missed run; and reposts are linked only on unambiguous evidence."""

import datetime as dt
import unittest
from unittest import mock

from lifeos.jobs import ledger, repost, retention
from lifeos.platform.notion.notion_adapter import NotionError
from tests.kit.notion import LANE_OPTIONS
from tests.lean import Db, Notion, make, props, rows

NOW = dt.datetime(2026, 10, 11, 3, 10)
SCHEMA = {
    **{name: {"type": kind} for name, kind in ledger.REQUIRED.items()},
    "Visible Lane": {"type": "select", "select": {"options": [{"name": n} for n in LANE_OPTIONS]}},
}


class Ledger(Notion):
    """The Job Ledger: a data source with the required schema; `before` runs ahead of every call."""

    source, before = "ledger", None

    def __init__(self):
        super().__init__()
        self.meta["ledger"] = {"properties": SCHEMA}

    def call(self, method, path, body=None, **kw):
        if self.before:
            self.before(method, path)
        return super().call(method, path, body, **kw)


class Retention(unittest.TestCase):
    def setUp(self):
        self.db, self.notion = Db(), Ledger()
        self.enterContext(mock.patch.object(retention.store, "connect", lambda: self.db.connect()))
        self.enterContext(mock.patch.object(retention.store, "ensure_schema", lambda connection: None))
        self.enterContext(mock.patch.object(retention.notion_adapter, "Client", lambda environ=None: self.notion))

    def job(self, board, lane="Skilled Worker", source="web:acme"):
        """One unapplied job on page p1, posted 2026-08-01, whose employer board record is `board` (CURRENT, REMOVED)."""
        self.db.insert(
            "v7_jobs",
            **make(
                "jobs_row",
                id=7,
                dedupe_key="k",
                fuzzy_key="f",
                status="PUBLISHED",
                notion_page_id="p1",
                lane=lane,
                source=source,
            ),
        )
        for n, state in enumerate(["CURRENT"] * board[0] + ["REMOVED"] * board[1]):
            self.db.insert(
                "v7_source_items",
                source_id="acme",
                provider_job_id=f"j{n}",
                material_hash="h",
                state=state,
                first_seen=NOW,
                last_seen=NOW,
                job_id=7,
            )
        self.notion.page("p1", source="ledger", **props(**{"Posting Date": dt.date(2026, 8, 1)}))

    def test_an_employer_board_role_is_kept_while_listed_and_retired_by_age_once_the_board_drops_it(self):
        cases = (
            ("still listed", (1, 0), [], 1, 0, "PUBLISHED", []),
            ("dropped by the board", (0, 1), ["/pages/p1"], 0, 1, "PURGED", ["k"]),
        )

        def case(name, board, trashed, kept, retired, status, tombstones):
            self.db, self.notion = Db(), Ledger()
            self.job(board)
            counts = retention.purge_notion(True, NOW, environ={"HIRING_PIPELINE_PAGE_ID": ""})
            got = [path for method, path, body in self.notion.writes() if (body or {}).get("in_trash")]
            self.assertEqual((got, counts["kept_open"], counts["retired"]), (trashed, kept, retired))
            self.assertEqual(self.db.rows("v7_jobs")[0]["status"], status)
            self.assertEqual([r["dedupe_key"] for r in self.db.rows("v7_tombstones")], tombstones)

        rows(self, cases, case)

    def test_a_refused_query_names_the_lane_and_what_notion_named_but_nothing_else(self):
        def refuse(method, path):
            if path.endswith("/query"):
                error = NotionError("NOTION_HTTP_400")
                error.detail = "validation_error body.filter.and[3]"
                raise error

        self.job((0, 0), lane="US Remote")
        self.notion.before = refuse
        with self.assertRaises(NotionError) as caught:
            retention.purge_notion(False, NOW, environ={"HIRING_PIPELINE_PAGE_ID": ""})
        self.assertEqual(str(caught.exception), "NOTION_HTTP_400 lane=US Remote validation_error body.filter.and[3]")

    def markers(self):
        return sorted(row["alert_key"] for row in self.db.rows("v7_alerts"))

    def test_a_recent_success_skips_everything_and_writes_nothing(self):
        ok = NOW - dt.timedelta(days=3)
        self.db.insert(
            "v7_alerts", alert_key="purge_ok", severity="info", status="RESOLVED", first_seen=ok, last_seen=ok
        )
        before = self.db.rows("v7_alerts")
        self.assertEqual(retention.run(True, now=NOW, force=False)["purge"], "not_due")
        self.assertEqual((self.db.rows("v7_alerts"), self.notion.log), (before, []))

    def test_a_live_run_marks_the_attempt_first_and_the_success_after(self):
        seen = []
        self.notion.before = lambda method, path: seen.append(self.markers())
        result = retention.run(True, now=NOW, force=False)
        self.assertEqual(
            (sorted(result), seen[0], self.markers()),
            (["database", "notion"], ["purge_try"], ["purge_ok", "purge_try"]),
        )


class Repost(unittest.TestCase):
    NOW = dt.datetime(2026, 10, 1, 12, 0)

    def test_two_candidates_are_ambiguous_and_only_the_new_row_is_marked(self):
        db = Db()
        for job_id, key in ((7, "a"), (9, "b"), (11, "k")):
            db.insert("v7_jobs", **make("jobs_row", id=job_id, dedupe_key=key, fuzzy_key="f", first_seen=self.NOW))
        self.assertIsNone(repost.link(db.cursor(), "k", "f", self.NOW))
        got = {
            r["id"]: (r["status"], r["repost_of"], r["unresolved_reason"], r["seen_count"]) for r in db.rows("v7_jobs")
        }
        self.assertEqual(
            got, {7: ("NEW", None, None, 1), 9: ("NEW", None, None, 1), 11: ("NEW", None, "repost_ambiguous", 1)}
        )

    def test_a_ghost_is_evidence_only_and_only_a_ghost_gets_a_review_note(self):
        young, old, today = self.NOW - dt.timedelta(days=10), self.NOW - dt.timedelta(days=30), self.NOW.date()
        cases = (
            ("3 sightings in the window", 3, young, today, True),
            ("2 sightings", 2, young, today, False),
            ("undated for weeks", 1, old, None, True),
            ("dated and old", 1, old, today, False),
        )

        def case(name, seen, first, posted, ghost):
            self.assertEqual(repost.is_ghost(seen, first, posted, self.NOW), ghost)
            self.assertEqual("Review Reason" in repost.sync_props(self.NOW, ghost), ghost)

        rows(self, cases, case)
