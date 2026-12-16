import json
import unittest
from datetime import datetime
from unittest import mock

from lifeos.jobs import enrich
from lifeos.platform import clock
from tests.kit import shared
from tests.kit.db import FakeConn


class Page:
    def __init__(self, status=200, html=""):
        self.status, self.html = status, html


JOB = (
    "<html><head><title>Senior Data Engineer</title><script type='application/ld+json'>"
    '{"@type":"JobPosting","title":"Senior Data Engineer","datePosted":"%s","description":"%s"}'
    "</script></head><body>x</body></html>"
)
LONG = (
    "<p>"
    + (
        "Responsibilities: build pipelines and own data quality across the platform. You will need experience with SQL and Python skills. "
        * 4
    )
    + "</p>"
)


def job_html(posted):
    return JOB % (posted, LONG.replace('"', "'"))


class _EnrichTests(unittest.TestCase):
    def _read(self, html, title="Senior Data Engineer", status=200):
        with mock.patch.object(enrich, "fetch", return_value=Page(status, html)):
            return enrich.read_page("https://careers.example.com/j/1", title)

    def test_fresh_posting_is_ready(self):
        today = enrich._now().date().isoformat()
        self.assertEqual(self._read(job_html(today))["outcome"], "ready")

    def test_old_posting_is_stale(self):
        self.assertEqual(self._read(job_html("2020-01-01"))["outcome"], "stale")

    def test_dead_page_is_closed(self):
        self.assertEqual(self._read("", status=404)["outcome"], "closed")

    def test_other_job_is_a_mismatch(self):
        today = enrich._now().date().isoformat()
        self.assertEqual(self._read(job_html(today), title="Registered Nurse Manager")["outcome"], "mismatch")

    def test_blocked_page_is_retryable(self):
        self.assertEqual(self._read("", status=403)["outcome"], "blocked")

    def test_title_check_is_lenient_but_not_blind(self):
        self.assertTrue(enrich._title_ok("Sr. Data Engineer (Remote)", "Senior Data Engineer - Acme"))
        self.assertFalse(enrich._title_ok("Data Engineer", "Account Executive"))


class _BlockedReportTests(unittest.TestCase):
    def test_counts_reasons_and_host_families_without_naming_anyone(self):
        results = [
            (1, {"outcome": "blocked", "reason": "http_403"}),
            (2, {"outcome": "blocked", "reason": "http_403"}),
            (3, {"outcome": "blocked", "reason": "jd_thin"}),
            (4, {"outcome": "ready"}),
        ]
        urls = {
            1: "https://acme.wd5.myworkdayjobs.com/en/job/1",
            2: "https://careers.example.com/j/2",
            3: "https://www.linkedin.com/jobs/view/3",
            4: "https://boards.greenhouse.io/x/jobs/4",
        }
        report = enrich.blocked_report(results, urls)
        self.assertEqual(report["reasons"], {"http_403": 2, "jd_thin": 1})
        self.assertEqual(report["families"], {"myworkdayjobs.com": 1, "employer_site": 1, "linkedin": 1})
        self.assertNotIn("acme", str(report))


class _FallbackOnceTests(unittest.TestCase):
    def test_empty_pages_get_one_browser_fetch_then_are_marked_and_skipped(self):
        rows = [
            (1, "https://a.example/j/1", "PM", "ats", None),
            (2, "https://b.example/j/2", "PM", "ats", enrich.TRIED_REASON),
        ]
        results = [
            (1, {"outcome": "blocked", "reason": "description_empty"}),
            (2, {"outcome": "blocked", "reason": enrich.TRIED_REASON}),
        ]
        counts = {"outcome": {"blocked": 2}}
        asked = []
        with (
            mock.patch.object(enrich.store, "connect", FakeConn),
            mock.patch.object(enrich.usage, "reserve", lambda c, n: n),
            mock.patch.object(enrich.tinyfish, "fetch_many", lambda urls, **kw: asked.extend(urls) or ({}, [])),
        ):
            enrich._fallback(results, rows, counts)
        self.assertEqual(asked, ["https://a.example/j/1"])  # the already-tried page was not sent again
        self.assertEqual(results[0][1]["reason"], enrich.TRIED_REASON)
        self.assertEqual(counts["fallback_attempted"], 1)


class _EmbeddedDataTests(unittest.TestCase):
    def test_a_shell_page_with_the_posting_in_next_data_is_read(self):
        body = (
            "Responsibilities: build pipelines and own data quality. You will need experience with SQL and Python skills. "
            * 5
        )
        page = (
            '<html><title>Senior Data Engineer | Acme</title><body><div id="root"></div>'
            '<script id="__NEXT_DATA__" type="application/json">{"props": {"job": {"description": "'
            + body
            + '"}}}</script></body></html>'
        )
        result = enrich.parse_html("https://careers.example.com/j/1", "Senior Data Engineer", page)
        self.assertEqual((result["outcome"], result["source_kind"]), ("ready", "next_data"))


class _LinkedInGuestPageTests(unittest.TestCase):
    def test_the_description_is_the_employers_text_not_the_sign_in_page(self):
        from tests.jobs.test_jd import LINKEDIN_PAGE

        body = LINKEDIN_PAGE.replace(
            "<ul><li>10 years of program delivery</li></ul>",
            "<ul><li>10 years of program delivery</li></ul>"
            + "<p>Experience with program governance and risk. </p>" * 8,
        )
        result = enrich.parse_html(
            "https://www.linkedin.com/jobs/view/4443205698", "Principal Technical Program Manager", body
        )
        self.assertEqual((result["outcome"], result["source_kind"]), ("ready", "page_text"))
        text = result["description"]["full_text"]
        self.assertIn("Own the program plan", text)
        self.assertNotIn("Password", text)
        self.assertNotIn("Join or sign in", text)

    def test_a_guest_page_with_an_empty_description_is_not_made_ready_by_its_sign_in_text(self):
        page = (
            '<html><head><title>Principal Technical Program Manager | Oracle | LinkedIn</title></head><body><h1>Principal Technical Program Manager</h1>'
            '<p>Join or sign in to find your next job. Email or phone. Password. Sign in. New to LinkedIn? Join now. By clicking Continue to join or sign in, '
            'you agree to the User Agreement, Privacy Policy and Cookie Policy.</p><div class="show-more-less-html__markup"></div></body></html>'
        )
        result = enrich.parse_html(
            "https://www.linkedin.com/jobs/view/4443205698", "Principal Technical Program Manager", page
        )
        self.assertEqual((result["outcome"], result.get("reason")), ("blocked", "description_empty"))


class _FreshnessAuthority(unittest.TestCase):
    """The lane policy is the only freshness authority: enrich consults it, it never carries its own day count."""

    def desc(self):
        from lifeos.jobs import jd

        return jd.describe(LONG, is_html=True)

    def test_scale_up_keeps_a_20_day_old_job_us_remote_does_not(self):
        from datetime import timedelta
        from lifeos.jobs import enrich

        posted = enrich._now().date() - timedelta(days=20)
        scale = enrich.finish("Program Manager", self.desc(), "Program Manager", posted, "ats_api", None, "Scale-Up")
        us = enrich.finish("Program Manager", self.desc(), "Program Manager", posted, "ats_api", None, "Newsletter")
        self.assertEqual((scale["outcome"], us["outcome"]), ("ready", "stale"))
        old = enrich.finish(
            "Program Manager",
            self.desc(),
            "Program Manager",
            enrich._now().date() - timedelta(days=45),
            "ats_api",
            None,
            "Scale-Up",
        )
        self.assertEqual(old["outcome"], "stale")  # 30 days for Scale-Up

    def test_an_employer_board_job_is_stale_by_age_in_us_remote_and_scale_up_only(self):
        """US Remote 14 days, Scale-Up 30"""
        from datetime import timedelta

        today = clock.date_ct(enrich._now())  # the stage's own Central day, not the UTC date
        read = lambda lane, days: enrich.finish(
            "Program Manager",
            self.desc(),
            "Program Manager",
            today - timedelta(days=days),
            "ats_api",
            None,
            lane,
            False,
            True,
        )["outcome"]
        self.assertEqual(
            [read("US Remote", 14), read("US Remote", 15), read("Newsletter", 15)], ["ready", "stale", "stale"]
        )
        self.assertEqual([read("Scale-Up", 30), read("Scale-Up", 31)], ["ready", "stale"])
        self.assertEqual(read("Skilled Worker", 90), "ready")
        undated = enrich.finish(
            "Program Manager", self.desc(), "Program Manager", None, "ats_api", None, "US Remote", False, True
        )
        self.assertEqual(undated["outcome"], "ready")  # no posting date: never bounced on age

    def test_a_thin_page_on_a_scale_up_sponsors_own_board_is_ready_for_review_and_nothing_else_is_let_through(self):
        """Every other lane and every aggregator still holds a thin page (jd_thin)."""
        from lifeos.jobs import enrich, jd

        thin = jd.describe("<p>" + "We are hiring a project lead to join our team. " * 6 + "</p>", is_html=True)
        self.assertGreaterEqual(len(thin["full_text"]), 200)
        ready = enrich.finish(
            "Program Manager", thin, "Program Manager", None, "ats_api", None, "Scale-Up", False, True
        )
        self.assertEqual(ready["outcome"], "ready")
        for lane, first_party in (("Scale-Up", False), ("Newsletter", True), ("US Remote", True)):
            held = enrich.finish(
                "Program Manager", thin, "Program Manager", None, "ats_api", None, lane, False, first_party
            )
            self.assertEqual((held["outcome"], held["reason"]), ("blocked", "jd_thin"), (lane, first_party))
        empty = jd.describe("<p>Short.</p>", is_html=True)
        self.assertEqual(
            enrich.finish("Program Manager", empty, "Program Manager", None, "ats_api", None, "Scale-Up", False, True)[
                "reason"
            ],
            "description_empty",
        )  # an empty page is still not a role

    def test_no_module_outside_lanes_defines_its_own_freshness_number(self):
        import re
        from pathlib import Path

        root = Path(__file__).resolve().parents[2] / "lifeos"
        bad = [
            str(p.relative_to(root))
            for p in root.rglob("*.py")
            if p.name != "lanes.py"
            and re.search(r"^(MAX_AGE_DAYS|MAX_AGE|FRESH\w*DAYS)\s*=\s*\d+", p.read_text(), re.M)
        ]
        self.assertEqual(bad, [])


class _DiceEasyApply(unittest.TestCase):
    def test_a_dice_page_with_the_easy_apply_marker_is_flagged(self):
        html = job_html(enrich._now().date().isoformat()) + "<button>Easy Apply</button>"
        with mock.patch.object(enrich, "fetch", return_value=Page(200, html)):
            got = enrich.read_page(
                "https://www.dice.com/job-detail/00000000-0000-0000-0000-000000001033", "Senior Data Engineer"
            )
            plain = enrich.read_page("https://careers.example.com/j/1", "Senior Data Engineer")
        self.assertEqual((got["outcome"], got.get("apply_kind")), ("ready", "easy_apply"))
        self.assertNotIn("apply_kind", plain)


class _MismatchTests(unittest.TestCase):
    """A rejected link must be counted by reason, producer and site, and must cost an attempt so it cannot bounce
    forever.
    """

    def test_mismatch_report_counts_reason_producer_family_and_repeats_without_content(self):
        results = [
            (1, {"outcome": "mismatch", "reason": "jd_listing"}),
            (2, {"outcome": "mismatch"}),
            (3, {"outcome": "ready"}),
            (4, {"outcome": "mismatch", "reason": "jd_listing"}),
        ]
        urls = {
            1: "https://boards.example.com/a/1",
            2: "https://jobs.example.com/b/2",
            3: "https://x.example.com/3",
            4: "https://boards.example.com/a/4",
        }
        out = enrich.mismatch_report(
            results, urls, {1: "lensa", 2: "linkedin-alerts", 4: "lensa"}, {1: "jd_listing", 2: None, 4: None}
        )
        self.assertEqual(out["reasons"], {"jd_listing": 2, "title": 1})
        self.assertEqual(out["by_source"], {"lensa": 2, "linkedin-alerts": 1})
        self.assertEqual(out["repeat"], 1)
        self.assertNotIn("example.com/a", json.dumps(out))

    def test_a_mismatch_is_an_attempt_and_parks_on_hold_at_the_cap(self):
        from lifeos.platform import limits

        seen = []
        conn = FakeConn(handler=lambda sql, args, cursor: seen.append((sql, args)))
        enrich.save(conn, 7, {"outcome": "mismatch", "reason": "jd_listing"})
        sql, args = seen[-1]
        self.assertIn("resolve_attempts=resolve_attempts+1", sql)
        self.assertIn("IF(resolve_attempts+1>=%s, 'HOLD', 'NEW')", sql)
        self.assertEqual((args[0], args[1], args[3]), (limits.RESOLVE_MAX_ATTEMPTS, "jd_listing", 7))


class _TitleProofTests(unittest.TestCase):
    """A link whose shape cannot vouch for it (resolver accepted it on provenance) must be proven by the page's own
    title.
    """

    AMBIGUOUS_URL = "https://careers-acme.icims.com/jobs/intro"  # no id anywhere: no_job_id

    def _read(self, html, proof="unproven", url=None):
        with mock.patch.object(enrich, "fetch", return_value=Page(200, html)):
            return enrich.read_page(url or self.AMBIGUOUS_URL, "Senior Data Engineer", None, proof)

    def _page(self, page_title, body="x"):
        today = enrich._now().date().isoformat()
        return (
            f"<html><head><title>{page_title}</title><script type='application/ld+json'>"
            '{"@type":"JobPosting","title":"%s","datePosted":"%s","description":"%s"}'
            "</script></head><body>%s</body></html>"
        ) % (page_title, today, LONG.replace('"', "'"), body)

    def test_the_right_title_proves_it_and_marks_the_job(self):
        result = self._read(self._page("Senior Data Engineer"))
        self.assertEqual((result["outcome"], result.get("proof")), ("ready", "title"))

    def test_a_portal_page_whose_body_lists_the_title_is_not_proof(self):
        body = "Open roles: Senior Data Engineer, Account Manager, Nurse, Welder, Driver"
        result = self._read(self._page("Careers at Acme", body))
        self.assertEqual(result["outcome"], "mismatch")

    def test_a_login_wall_is_not_proof(self):
        self.assertNotEqual(
            self._read("<html><head><title>Sign in</title></head><body>Please sign in to continue</body></html>")[
                "outcome"
            ],
            "ready",
        )

    def test_without_provenance_the_shape_still_refuses_before_any_fetch(self):
        with mock.patch.object(enrich, "fetch", side_effect=AssertionError("must not fetch")):
            self.assertEqual(
                enrich.read_page(self.AMBIGUOUS_URL, "Senior Data Engineer", None, None),
                {"outcome": "mismatch", "reason": "no_job_id"},
            )

    def test_a_bare_root_is_refused_even_with_provenance(self):
        with mock.patch.object(enrich, "fetch", side_effect=AssertionError("must not fetch")):
            self.assertEqual(
                enrich.read_page("https://careers-acme.icims.com/", "Senior Data Engineer", None, "unproven")["reason"],
                "root",
            )

    def test_a_sound_link_is_not_made_strict(self):
        result = self._read(
            self._page("Software Engineer Data Platform Senior"),
            proof="unproven",
            url="https://careers.example.com/j/1",
        )
        self.assertNotIn("proof", result)  # shape is fine: the ordinary lenient check applies

    def test_the_rendered_fallback_keeps_the_strict_proof(self):
        self.assertTrue(enrich._strict(1, {1: (self.AMBIGUOUS_URL, "T")}, {1}))
        self.assertFalse(enrich._strict(2, {2: (self.AMBIGUOUS_URL, "T")}, {1}))
        self.assertFalse(enrich._strict(1, {1: ("https://careers.example.com/j/1", "T")}, {1}))


class _OneBadPageTests(unittest.TestCase):
    def test_a_page_that_raises_is_blocked_and_the_rest_of_the_batch_still_runs(self):
        rows = [
            (1, "https://a.example.com/jobs/111111", "Senior Engineer", "ats", None, "US Remote", "web:a", None),
            (2, "https://b.example.com/jobs/222222", "Senior Engineer", "ats", None, "US Remote", "web:b", None),
        ]

        def handler(sql, args, cursor):
            if sql.startswith("SELECT id, final_apply_url"):
                cursor.fetchall = lambda: rows

        seen = []

        def read(url, *a):
            seen.append(url)
            if "a.example" in url:
                raise ValueError("boom")
            return {"outcome": "closed"}

        with (
            mock.patch.object(enrich.store, "connect", return_value=FakeConn(handler=handler)),
            mock.patch.object(enrich.store, "ensure_schema"),
            mock.patch.object(enrich, "read_page", side_effect=read),
        ):
            counts = enrich.run(10, False)
        self.assertEqual(len(seen), 2)
        self.assertEqual(counts["outcome"], {"blocked": 1, "closed": 1})


class _DrainPassTests(unittest.TestCase):
    """the drain pass never spends the TinyFish Fetch day cap and leaves a page that needs that fallback untouched for
    the hourly pass.
    """

    def _run(self, drain):
        rows = [
            (1, "https://a.example.com/jobs/111111", "Senior Engineer", "ats", None, "US Remote", "web:a", None),
            (2, "https://b.example.com/jobs/222222", "Senior Engineer", "ats", None, "US Remote", "web:b", None),
        ]

        def handler(sql, args, cursor):
            if sql.startswith("SELECT id, final_apply_url"):
                cursor.fetchall = lambda: rows

        saved, fallback = [], []

        def read(url, *a):
            return {"outcome": "blocked", "reason": "http_403"} if "a.example" in url else {"outcome": "closed"}

        with (
            mock.patch.object(enrich.store, "connect", return_value=FakeConn(handler=handler)),
            mock.patch.object(enrich.store, "ensure_schema"),
            mock.patch.object(enrich, "relink_first_party", return_value=0),
            mock.patch.object(enrich, "read_page", side_effect=read),
            mock.patch.object(enrich, "_fallback", side_effect=lambda *a, **k: fallback.append(1)),
            mock.patch.object(enrich, "save", side_effect=lambda c, job_id, r: saved.append(job_id)),
        ):
            counts = enrich.run(10, True, drain=drain)
        return counts, saved, fallback

    def test_the_drain_skips_the_fallback_and_saves_only_what_it_read(self):
        counts, saved, fallback = self._run(True)
        self.assertEqual((saved, fallback, counts["left_for_hourly"]), ([2], [], 1))

    def test_a_page_the_fallback_reads_keeps_the_link_it_was_read_from(self):
        rows = [(1, "https://a.example.com/jobs/111111", "Senior Engineer", "ats", None, "US Remote", "web:a", None)]

        def handler(sql, args, cursor):
            if sql.startswith("SELECT id, final_apply_url"):
                cursor.fetchall = lambda: rows

        def fallback(results, *a, **k):
            results[0] = (
                1,
                {"outcome": "ready", "posted": None, "description": {"full_text": "x"}, "source_kind": "page_text"},
            )

        saved = {}
        with (
            mock.patch.object(enrich.store, "connect", return_value=FakeConn(handler=handler)),
            mock.patch.object(enrich.store, "ensure_schema"),
            mock.patch.object(enrich, "relink_first_party", return_value=0),
            mock.patch.object(enrich, "read_page", return_value={"outcome": "blocked", "reason": "jd_thin"}),
            mock.patch.object(enrich, "_fallback", side_effect=fallback),
            mock.patch.object(enrich, "save", side_effect=lambda c, job_id, r: saved.update({job_id: r})),
        ):
            enrich.run(10, True)
        self.assertEqual(saved[1]["final_url"], "https://a.example.com/jobs/111111")

    def test_the_hourly_pass_still_uses_the_fallback_and_saves_every_row(self):
        counts, saved, fallback = self._run(False)
        self.assertEqual((saved, fallback), ([1, 2], [1]))
        self.assertNotIn("left_for_hourly", counts)


class _EmployerFromThePageTests(unittest.TestCase):
    HTML = (
        '<html><title>Senior Program Manager</title><script type="application/ld+json">{"@type":"JobPosting","title":"Senior Program Manager",'
        '"hiringOrganization":{"@type":"Organization","name":"Acme Robotics, Inc."},"datePosted":"%s","description":"%s"}</script></html>'
    )

    def test_the_posting_names_its_employer_and_a_board_host_is_replaced_only_when_it_looks_like_one(self):
        import re
        from datetime import date

        text = (
            "<p>Responsibilities: lead delivery of the program and own stakeholder communication. Requirements: 8+ years of program management experience, strong skills.</p>"
            * 4
        )
        page = self.HTML % (date.today().isoformat(), text.replace('"', "'"))
        result = enrich.parse_html("https://x.example/jobs/1", "Senior Program Manager", page)
        self.assertEqual(result["outcome"], "ready")
        self.assertEqual(result["company"], "Acme Robotics, Inc.")
        for board in (
            "Edtech Com",
            "Showbizjobs Com",
            "Nomadjob Com",
            "Foundationccc Wd1 Myworkdayjobs Com",
            "Edtechjobs Io",
        ):
            self.assertTrue(re.search(enrich.BOARD_HOST_COMPANY, board, re.I), board)
        for real in ("Stripe", "Acme Robotics, Inc.", "ServiceNow", "Community Health"):
            self.assertFalse(re.search(enrich.BOARD_HOST_COMPANY, real, re.I), real)


class _LocationFromThePageTests(unittest.TestCase):
    """a board that states no place is read off the job page's own JSON-LD."""

    def page(self, location):
        today = enrich._now().date().isoformat()
        return (
            "<html><head><title>Senior Data Engineer</title><script type='application/ld+json'>"
            '{"@type":"JobPosting","title":"Senior Data Engineer","datePosted":"%s","description":"%s","jobLocation":%s}'
            "</script></head><body>x</body></html>"
        ) % (today, LONG.replace('"', "'"), location)

    def test_the_posting_location_is_carried_in_the_result(self):
        for raw, expected in (
            ('{"@type":"Place","address":{"addressLocality":"London","addressCountry":"GB"}}', "London, GB"),
            (
                '[{"address":{"addressLocality":"London"}},{"address":{"addressLocality":"Leeds","addressCountry":{"name":"United Kingdom"}}}]',
                "London | Leeds, United Kingdom",
            ),
            ('{"address":"London, UK"}', "London, UK"),
        ):
            result = enrich.parse_html("https://careers.example.com/j/1", "Senior Data Engineer", self.page(raw))
            self.assertEqual((result["outcome"], result.get("location")), ("ready", expected), raw)

    def test_no_location_in_the_page_adds_nothing(self):
        today = enrich._now().date().isoformat()
        html = job_html(today)
        self.assertNotIn("location", enrich.parse_html("https://careers.example.com/j/1", "Senior Data Engineer", html))

    def test_a_stored_place_is_never_overwritten(self):
        class Cur:
            def __init__(self):
                self.sql, self.rowcount = [], 0

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def execute(self, sql, params=()):
                sql % tuple("x" for _ in params)
                self.sql.append(sql)

            def fetchone(self):
                return None  # no stored row to compare with

        Conn = shared.ConnWithCursor

        cur = Cur()
        result = {
            "outcome": "ready",
            "description": {
                "full_text": "t" * 300,
                "summary": "s",
                "responsibilities": "",
                "requirements": "",
                "qualifications": "",
                "fingerprint": "f",
            },
            "source_kind": "jsonld",
            "location": "London, GB",
            "posted": None,
            "final_url": "https://x",
        }
        enrich.save(Conn(cur), 5, result)
        update = next(s for s in cur.sql if "SET location_text" in s)
        self.assertIn("location_text IS NULL OR location_text=''", update)


class _ThinBoardFeedTests(unittest.TestCase):
    """a short one is reviewed from its link, never held."""

    def setUp(self):
        patcher = mock.patch.object(enrich, "_now", return_value=datetime(2026, 10, 22, 12, 0))
        patcher.start()
        self.addCleanup(patcher.stop)

    SHORT = (
        "<p>" + "Senior Data Engineer on the platform team in New York, building our data stack. " * 3 + "</p>"
    )  # 200-400 characters: thin, not empty

    def test_a_thin_board_feed_is_not_held(self):
        api = {"title": "Senior Data Engineer", "html": self.SHORT, "posted": "2026-10-20"}
        with mock.patch.object(enrich, "_api_job", return_value=api):
            on_board = enrich.read_page(
                "https://boards.greenhouse.io/acme/jobs/7654321", "Senior Data Engineer", board=("greenhouse", "acme")
            )
            elsewhere = enrich.read_page("https://boards.greenhouse.io/acme/jobs/7654321", "Senior Data Engineer")
        self.assertEqual(on_board["outcome"], "ready")
        self.assertEqual(elsewhere, {"outcome": "blocked", "reason": "jd_thin", "source_kind": "ats_api"})

    def test_a_thin_employer_page_stays_held_even_for_a_board_job(self):
        html = (
            "<html><title>Senior Data Engineer</title><body>" + "<p>" + "Loading careers. " * 30 + "</p></body></html>"
        )
        with (
            mock.patch.object(enrich, "_api_job", return_value=None),
            mock.patch.object(enrich, "fetch", return_value=Page(200, html)),
        ):
            got = enrich.read_page(
                "https://acme.example/careers/jobs/12345678", "Senior Data Engineer", board=("greenhouse", "acme")
            )
        self.assertEqual(got["reason"], "jd_thin")

    def test_the_lane_rule_and_the_audit_know_the_board_sources(self):
        from lifeos.jobs import audit, lanes

        for source in ("web:su-acme", "web:gh-acme", "web:lv-acme", "web:ab-acme"):
            self.assertTrue(lanes.thin_review_source(source))
        for source in ("web:adobe", "linkedin-search", None):
            self.assertFalse(lanes.thin_review_source(source))
        self.assertIsNone(
            audit.judge(
                "https://boards.greenhouse.io/acme/jobs/7654321", "Senior Data Engineer, New York.", thin_ok=True
            )
        )


GUEST_FRAGMENT = (
    '<section class="top-card-layout"><a href="https://www.linkedin.com/jobs/view/4443205698"><h2 class="top-card-layout__title font-sans">'
    'Senior Data Engineer</h2></a><a class="topcard__org-name-link">Acme</a></section>'
    '<div class="show-more-less-html__markup">' + LONG + '</div>'
)


class _LinkedInPageAfterMismatchTests(unittest.TestCase):
    """a LinkedIn row whose employer link fails the title match takes its own LinkedIn posting instead of looping back to
    the same link.
    """

    EMPLOYER = "https://careers.example.com/jobs/senior-data-engineer-1234567"
    POSTING = "https://www.linkedin.com/jobs/view/4443205698"

    def setUp(self):
        from tests.jobs.fakes_jobsdb import JobsDB  # noqa: PLC0415

        self.db, self.fetched = JobsDB(), []
        self.addCleanup(self.db.raw.close)

    def add(self, job_id, source, final, kind="ats"):
        self.db.raw.execute(
            "INSERT INTO v7_jobs (id, dedupe_key, status, source, lane, title, source_url, final_apply_url, apply_kind, first_seen, last_seen, updated_at) "
            "VALUES (?, ?, 'RESOLVED', ?, 'US Remote', 'Senior Data Engineer', ?, ?, ?, '2026-10-30 00:00:00', '2026-10-30 00:00:00', '2026-10-30 00:00:00')",
            (
                job_id,
                "k%d" % job_id,
                source,
                self.POSTING if job_id == 1 else self.POSTING.replace("98", "11"),
                final,
                kind,
            ),
        )

    def fetch(self, url, **kw):
        self.fetched.append(url)
        if "linkedin.com" in url:
            return Page(200, GUEST_FRAGMENT)
        return Page(200, "<html><head><title>Sign in | Careers</title></head><body>" + LONG + "</body></html>")

    def enrich(self):
        with (
            mock.patch.object(enrich.store, "connect", return_value=self.db),
            mock.patch.object(enrich.store, "ensure_schema"),
            mock.patch.object(enrich, "fetch", self.fetch),
            mock.patch.object(enrich.usage, "reserve", lambda c, n: 0),
        ):
            return enrich.run(10, True)

    def row(self, job_id):
        return self.db.raw.execute(
            "SELECT status, final_apply_url, apply_kind, resolve_attempts, unresolved_reason FROM v7_jobs WHERE id=?",
            (job_id,),
        ).fetchone()

    def test_an_employer_link_that_fails_the_match_switches_to_the_linkedin_posting_which_then_proves_the_role(self):
        self.add(1, "linkedin-search", self.EMPLOYER)
        counts = self.enrich()
        self.assertEqual(counts["linkedin_page"], 1)
        self.assertEqual(self.row(1), ("RESOLVED", self.POSTING, "aggregator", 0, None))
        self.enrich()
        self.assertEqual(self.row(1)[:3], ("READY", self.POSTING, "aggregator"))
        self.assertTrue(
            self.fetched[-1].startswith("https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/4443205698")
        )

    def test_a_row_already_on_its_linkedin_posting_that_mismatches_keeps_todays_path(self):
        self.add(1, "linkedin-alerts", self.POSTING, kind="aggregator")
        with mock.patch.object(enrich.jd, "linkedin_title", return_value="Warehouse Associate"):
            counts = self.enrich()
        self.assertEqual(counts["linkedin_page"], 0)
        self.assertEqual(self.row(1), ("NEW", None, None, 1, "link_mismatch"))

    def test_only_linkedin_rows_switch_and_a_wrong_page_of_another_kind_keeps_its_reason(self):
        self.add(1, "jobright", self.EMPLOYER)
        self.add(2, "linkedin-search", "https://careers.example.com/jobs/listing", kind="ats")
        with mock.patch.object(
            enrich, "read_page", side_effect=[{"outcome": "mismatch"}, {"outcome": "mismatch", "reason": "jd_listing"}]
        ):
            counts = self.enrich()
        self.assertEqual(counts["linkedin_page"], 0)
        self.assertEqual(self.row(1)[0], "NEW")
        self.assertEqual(self.row(2)[::4], ("NEW", "jd_listing"))


class _LinkedInGuestTitleTests(unittest.TestCase):
    def test_the_guest_fragment_names_the_role_in_its_top_card(self):
        result = enrich.parse_html(
            "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/4443205698",
            "Senior Data Engineer",
            GUEST_FRAGMENT,
            strict=True,
        )
        self.assertEqual(result["outcome"], "ready")
        self.assertEqual(enrich.jd.linkedin_title(GUEST_FRAGMENT), "Senior Data Engineer")
        self.assertIsNone(enrich.jd.linkedin_title("<html><title>x</title></html>"))
        self.assertEqual(
            enrich.parse_html(
                "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/1",
                "Payroll Clerk",
                GUEST_FRAGMENT,
                strict=True,
            )["outcome"],
            "mismatch",
        )


class _TitleNormalisationTests(unittest.TestCase):
    CASES = [  # (wanted, found title, strict, ok)
        ("Technical Product Manager (TPM)", "Technical Product Manager", True, True),
        ("SAP S4HANA Finance Lead", "SAP S/4HANA Finance Lead", True, True),
        ("SAP S/4HANA Finance Lead", "SAP S4HANA Finance Lead", True, True),
        ("SAP S 4HANA Architect", "SAP S/4HANA Architect | Acme", True, True),
        ("Senior Data Engineer (Remote)", "Senior Data Engineer", True, True),
        (
            "Technical Product Manager (TPM)",
            "Technical Program Coordinator",
            True,
            False,
        ),  # a different role still fails
        ("SAP S/4HANA Finance Lead", "Oracle Finance Lead", True, False),
        ("Technical Product Manager (TPM)", "Sign in | Careers", True, False),
        ("(TPM)", "TPM", True, True),
        ("Staff Software Engineer", "Staff Software Engineer", False, True),
        ("Staff Software Engineer", "Registered Nurse", False, False),
    ]

    def test_title_ok_table(self):
        for want, found, strict, ok in self.CASES:
            with self.subTest(want=want, found=found):
                self.assertEqual(enrich._title_ok(want, found, strict=strict), ok)
