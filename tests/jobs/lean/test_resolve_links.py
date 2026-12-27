"""The resolvers that turn an alert link into the final apply link: Dice redirects, Jobright pages, LinkedIn guest
pages, and how the resolve stage writes each outcome.
"""

import asyncio
import itertools
import json
import unittest
import urllib.error
import urllib.request
from types import SimpleNamespace
from unittest import mock

from lifeos.jobs import store
from lifeos.jobs.resolve import stage
from lifeos.jobs.resolve.aggregators import dice, jobright, li_apply
from lifeos.platform import limits
from tests.kit.http import http_error
from tests.lean import Db, Http, example, make, many, no_sleep, rows

TRACK1, TRACK2 = "https://elinks.dice.com/a/sc/example-one", "https://elinks.dice.com/a/sc/example-two"
JOB = "https://www.dice.com/job-detail/EXAMPLE123"


def moved(to):
    return http_error(urllib.request.Request(TRACK1), 302, headers={"Location": to})


class Dice(unittest.TestCase):
    """The real redirect-following fetch over a stand-in web."""

    def web(self, routes):
        web = Http(routes)
        opener = mock.patch.object(dice.http, "_OPENER", SimpleNamespace(open=web.urlopen))
        opener.start()
        self.addCleanup(opener.stop)
        return web

    def test_a_link_off_dice_or_a_dead_network_never_lands(self):
        def check(case, routes, outcome):
            self.web(routes)
            self.assertEqual(dice.resolve(TRACK1)["outcome"], outcome)

        rows(
            self,
            [
                ("off dice", {TRACK1: moved("https://example.com/job-detail/EXAMPLE123")}, "not_a_job_page"),
                ("offline", {TRACK1: urllib.error.URLError("offline")}, "network_error"),
            ],
            check,
        )

    def test_a_rate_limit_stops_the_rest_of_the_batch_without_charging_attempts(self):
        web = self.web({"elinks.dice.com": (429, "")})
        with no_sleep(dice):
            results = dice.make_resolver()([(1, TRACK1), (2, TRACK2), (3, TRACK1)])
        self.assertEqual([r["outcome"] for r in results], ["rate_limited", "deferred", "deferred"])
        self.assertEqual(len(web.asked), 1)

    def test_one_gap_is_kept_between_requests_across_batches(self):
        page = example("resolve_web", "dice_job_page")
        self.web({TRACK1: moved(JOB), TRACK2: moved(JOB + "?x=1"), "job-detail": page})
        resolver = dice.make_resolver()
        with no_sleep(dice) as slept:
            first, second = resolver([(1, TRACK1)]) + resolver([(2, TRACK2)])
        self.assertEqual((first["url"], second["url"], first["outcome"]), (JOB, JOB, "landed"))
        self.assertEqual(len(slept), 1)
        self.assertAlmostEqual(slept[0], limits.DICE_GAP_SECONDS, delta=0.1)

    def test_a_network_error_stays_pending_never_closed_or_duplicate(self):
        self.web({TRACK1: urllib.error.URLError("offline")})
        db = Db()
        db.insert("v7_jobs", **make("jobs_row", id=7))
        self.assertEqual(stage.apply_result(db, 7, dice.resolve(TRACK1)), "pending")
        (row,) = db.rows("v7_jobs")
        self.assertEqual(
            (row["status"], row["resolve_attempts"], row["unresolved_reason"]), ("NEW", 1, "network_error")
        )

    def test_a_run_is_capped_and_stops_at_the_short_dice_deadline(self):
        db, ticks = Db(), itertools.count(0, 90)  # every look at the clock is 90 seconds later
        for row in many("jobs_row", limits.DICE_PER_RUN + 5, key="dedupe_key"):
            db.insert("v7_jobs", **row)
        self.web({"elinks.dice.com": (429, "")})
        with (
            mock.patch.object(store, "connect", db.connect),
            mock.patch.object(store, "ensure_schema", lambda c: None),
            mock.patch.object(
                stage.run_rows, "__defaults__", (stage.BATCH_ROWS, stage.DEADLINE_MINUTES, ticks.__next__)
            ),
            no_sleep(dice),
        ):
            counts = dice.run(10000, True)
        # 15 picked of 20; batches of 5; the 3-minute deadline is past before the second batch starts
        self.assertEqual(
            counts, {"picked": 15, "resolved": 0, "closed": 0, "duplicate": 0, "pending": 5, "rate_limited": 1}
        )
        self.assertLessEqual(limits.DICE_DEADLINE_MINUTES, 3)  # Dice is low value: never a long job


class ApplyResult(unittest.TestCase):
    def test_a_link_another_job_already_has_is_a_duplicate(self):
        url = "https://careers.acme.example/j/1"
        db = Db()
        db.insert("v7_jobs", **make("jobs_row", id=1))
        db.insert("v7_jobs", **make("jobs_row", id=99, dedupe_key="other", status="RESOLVED", final_apply_url=url))
        landed = {"outcome": "landed", "url": url, "kind": "employer"}
        self.assertEqual(stage.apply_result(db, 1, landed), "duplicate")
        row = db.rows("v7_jobs", "id=1")[0]
        self.assertEqual(
            (row["status"], row["unresolved_reason"], row["final_apply_url"]), ("DUPLICATE", "dup_of_final_url", None)
        )

    def test_an_ambiguous_link_not_read_off_the_jobs_own_page_is_refused(self):
        def check(via):
            db = Db()
            db.insert("v7_jobs", **make("jobs_row", id=1))
            landed = {"outcome": "landed", "url": "https://careers-acme.icims.com/jobs/intro", "kind": "employer"}
            self.assertEqual(stage.apply_result(db, 1, {**landed, **via}), "pending")
            self.assertEqual(db.rows("v7_jobs")[0]["final_apply_url"], None)

        rows(self, [{}, {"via": "clicked"}], check)


def jobright_data(job, **extra):
    return json.dumps({"props": {"pageProps": {"dataSource": {"jobResult": job, **extra}}}})


class Jobright(unittest.TestCase):
    def test_where_a_landing_url_points(self):
        rows(
            self,
            [
                ("https://boards.greenhouse.io/acme/jobs/9", True, ("ats", "https://boards.greenhouse.io/acme/jobs/9")),
                ("https://careers.acme.example/j/9", True, ("employer", "https://careers.acme.example/j/9")),
                ("https://jobright.ai/jobs/info/1", False, ("internal", None)),
                ("", True, ("internal", None)),
            ],
            lambda url, popup, want: self.assertEqual(jobright.outcome_for(url, popup), want),
        )

    def test_only_this_jobs_own_employer_link_is_taken(self):
        rows(
            self,
            [
                (
                    "own link, a similar job ignored",
                    jobright_data(
                        {"originalUrl": "https://boards.greenhouse.io/acme/jobs/9?jr_id=x"},
                        similarJobs=[{"applyLink": "https://boards.greenhouse.io/other/jobs/1"}],
                    ),
                    "https://boards.greenhouse.io/acme/jobs/9",
                ),
                ("a Jobright link", jobright_data({"originalUrl": "https://jobright.ai/jobs/info/1"}), None),
                ("none", None, None),
                ("empty", "", None),
                ("not json", "not json", None),
                ("no props", "{}", None),
                ("props of the wrong shape", '{"props": []}', None),
            ],
            lambda case, text, want: self.assertEqual(jobright.job_result_link(text), want),
        )

    def test_missing_credentials_never_launch_a_browser(self):
        self.assertEqual(
            asyncio.run(jobright.resolve_many(["https://jobright.ai/jobs/info/1"], {})),
            [{"outcome": "auth_unavailable"}],
        )


class LinkedInGuestPage(unittest.TestCase):
    def test_what_the_guest_page_says_about_applying(self):
        want = {
            "unwraps the redirect wrapper": ("external", "https://boards.greenhouse.io/acme/jobs/42"),
            "a JSON-style key": ("external", "https://careers.acme.example/apply/9"),
            "native easy apply": ("easy_apply", None),
            "external without a link": ("external_unlinked", None),
            "nothing on the page": ("unknown", None),
            "an empty page": ("unknown", None),
        }
        pages = example("resolve_web", "linkedin_pages")
        rows(self, list(want.items()), lambda case, read: self.assertEqual(li_apply.read(pages[case]), read))
