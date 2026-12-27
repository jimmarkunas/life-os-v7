"""What leaves the Job Ledger: nothing while a human pursuit may exist, a stale page once its employer's board drops it,
an aggregator twin of an ATS vacancy; a trashed page counts as trashed; a repost links only on clear evidence."""

import datetime as dt
import json
import unittest
from unittest import mock

from lifeos.jobs import audit, guard, hiring_pipeline as hp, identity, intake, repost, retention, store, tombstone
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
BOARD, DESCRIPTION = "https://boards.greenhouse.io/acme/jobs/", make("store_description_row")["full_text"]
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

    def purged(self, jobs, live=True, handoff=(), fail=None):
        """What the Notion purge counts and each job's status after it. A job says how many days ago it was `posted` and
        `first` surfaced, and how its employer's `board` lists it; `handoff`: the pursuits read, or None (unreadable)."""
        self.setUp()
        days = lambda n: None if n is None else (NOW - dt.timedelta(days=n)).date()  # noqa: E731
        for job in jobs:
            posted, first, board = days(job.pop("posted", None)), days(job.pop("first", None)), job.pop("board", (0, 0))
            lane, page = job.get("lane", "Skilled Worker"), f"p{self.db.jobs + 1}"
            row = self.db.job(
                **{"status": "PUBLISHED", "notion_page_id": page, "source": "web:acme", "lane": lane} | job
            )
            for n, state in enumerate(["CURRENT"] * board[0] + ["REMOVED"] * board[1]):
                item = {"provider_job_id": f"{row}-{n}", "state": state, "job_id": row}
                self.db.insert("v7_source_items", **ITEM | item)
            dates = {k: v for k, v in (("Posting Date", posted), ("First Surfaced", first)) if v}
            self.notion.page(
                page,
                source="ledger",
                **props(**{"Applied": False, "Visible Lane": ("select", lane.replace("-U", "-u"))} | dates),
            )
        self.notion.fail = fail or {}
        read = [hp.Opportunity("o", t, hp.ACTIVE, 0, *t.split(" — ")) for t in handoff or ()], handoff is not None
        snapshot = lambda *a, **k: (read[0], "ok" if read[1] else "unreadable")  # noqa: E731
        with mock.patch.object(hp, "snapshot", snapshot):
            env = ENV if handoff == () else {"HIRING_PIPELINE_PAGE_ID": "root"}
            try:
                counts = retention.run(live, env, NOW, force=True)["notion"]
            except NotionError as error:
                counts = {"error": str(error)}
        left = [row["status"] for row in self.db.rows("v7_jobs")]
        return [{k: v for k, v in counts.items() if v}, {s: left.count(s) for s in left}]

    def tried(self, ok, tried, live=True, force=""):
        """A purge `ok` and `tried` hours after the last success and the last attempt: what it says when it does not run."""
        self.setUp()
        for key, hours in (("purge_ok", ok), ("purge_try", tried)):
            if hours is not None:
                retention._mark(self.db.cursor(), key, NOW - dt.timedelta(hours=hours))
        with mock.patch.dict(retention.os.environ, {"PURGE_FORCE": force}):
            return retention.run(live, now=NOW).get("purge") or "ran"

    def back(self, posted, retired=10, same="key", **over):
        """Whether a vacancy retired `retired` days ago comes in again, posted `posted` days ago."""
        self.setUp()
        url, day = "https://jobs.example.com/1", lambda n: NOW - dt.timedelta(days=n)
        job = dict.fromkeys(("salary", "age_days", "received", "provider_score", "provider"))
        job |= {"url": url, "status": "NEW", "title": "Program Manager", "company": "Acme", "location": "Austin, TX"}
        job |= {"source": "dice", "lane": "US Web", "posted": None if posted is None else day(posted).date()} | over
        key = identity.url_hash(url) if same == "key" else "k"
        fuzzy = identity.fuzzy_key("Acme", "Program Manager", "Austin, TX", url) if same == "role" else "f"
        tombstone.write(self.db.cursor(), key, fuzzy, day(retired))
        new = intake.add_job(self.db.cursor(), job, NOW)[1]
        return [new, len(self.db.rows("v7_tombstones")), [r["location_text"] for r in self.db.rows("v7_jobs")]]

    def aged(self, days, **cols):
        """What the database purge leaves of one job first seen `days` ago: its row and its description."""
        self.setUp()
        job = self.db.job(first_seen=NOW - dt.timedelta(days=days), **cols)
        self.db.insert("v7_job_descriptions", **make("store_description_row", job_id=job))
        counts = retention.purge_database(True, NOW)
        return [counts["descriptions"], counts["job_rows"], len(self.db.rows("v7_jobs"))]

    def audited(self, jobs, live=True, handoff=(), fail=None, gate="true", ready=False):
        """What the audit counts, and each job's status, reason and page after it. `jd`: its description (None: none),
        `admission`: its Fit; the jobs' links are in the published-link index too."""
        self.setUp()
        for job in jobs:
            text, admission = job.pop("jd", DESCRIPTION), job.pop("admission", None)
            page = f"p{self.db.jobs + 1}" if job.pop("page", True) else None
            sound = {"status": "PUBLISHED", "notion_page_id": page, "final_apply_url": f"{BOARD}{self.db.jobs + 71}"}
            row = self.db.job(**sound | {"title": f"Role {self.db.jobs}"} | job)
            if text is not None:
                self.db.insert("v7_job_descriptions", **make("store_description_row", job_id=row, full_text=text))
            if admission:
                self.db.insert("v7_job_fit", **make("store_fit_row", job_id=row, admission=admission))
            if page:
                self.notion.page(page, **props(**UNTOUCHED))
        self.notion.fail = fail or {}
        read = [hp.Opportunity("o", t, hp.ACTIVE, 0, *t.split(" — ")) for t in handoff or ()]
        snapshot = lambda *a, **k: (read, "unreadable" if handoff is None else "ok")  # noqa: E731
        with mock.patch.object(hp, "snapshot", snapshot):
            env = {"V7_FIT_GATE": gate} | ({} if handoff == () else {"HIRING_PIPELINE_PAGE_ID": "root"})
            counts = audit.run(100, live, env, ready)
        after = [[r["status"], r["unresolved_reason"], r["notion_page_id"]] for r in self.db.rows("v7_jobs")]
        return [{k: v for k, v in counts.items() if v}, after]

    def synced(self, jobs, live=True, fail=None):
        """The Last Seen sync over published jobs [times seen, days since first seen, dated?]: counts, ghosts flagged."""
        self.setUp()
        for seen, days, dated in jobs:
            first, page = NOW - dt.timedelta(days=days), self.notion.page(f"p{self.db.jobs + 1}")
            row = {"status": "PUBLISHED", "notion_page_id": page, "seen_count": seen, "first_seen": first}
            self.db.job(**row, last_seen=NOW, **({"posted_date": first.date()} if dated else {}))
        self.notion.fail = fail or {}
        with mock.patch.object(repost, "_now", lambda: NOW):
            counts = repost.sync_last_seen(live=live)
        return [counts, [r["ghost_flag"] for r in self.db.rows("v7_jobs")], len(self.notion.writes())]

    def seen_again(self, before):
        """A vacancy that comes in when jobs of its kind were first seen `before` days ago: every row after it."""
        self.setUp()
        for days in before:
            self.db.job(fuzzy_key="f", first_seen=NOW - dt.timedelta(days=days))
        self.db.job(fuzzy_key="f", first_seen=NOW)
        repost.link(self.db.cursor(), f"{len(before) + 1:064d}", "f", NOW)
        columns = ("status", "repost_of", "unresolved_reason", "seen_count")
        return [[r[c] for c in columns] for r in self.db.rows("v7_jobs")]

    def test_what_is_kept_retired_or_let_in_again_at_each_age_and_limit(self):
        def case(name, helper, args, want):
            self.assertEqual(json.loads(json.dumps(getattr(self, helper)(*args))), want)

        rows(self, map(tuple, example("store_cases", "leaving")), case)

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
