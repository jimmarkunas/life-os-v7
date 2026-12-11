from tests.jobs.test_enrich import *  # noqa: F403,F405
from tests.jobs.fit.test_backlog import Batch, ENV, Endpoint, T, backlog, cloud, fit_sync, measured, publish


class FirstPartyRelinkTests(unittest.TestCase):
    URL = "https://www.revolut.com/en-GB/careers/position/chief-risk-officer-00000000-0000-0000-0000-000000001034/"

    class Cur:
        def __init__(self, rows):
            self.rows, self.sql, self.rowcount = rows, [], 3

        def execute(self, sql, params=()):
            sql % tuple("x" for _ in params)
            self.sql.append((sql, params))

        def fetchall(self):
            return self.rows

    def test_requeues_a_first_party_link_that_passes_the_link_test(self):
        cur = self.Cur(
            [(7, self.URL), (8, "https://www.revolut.com/"), (9, "https://careers.example.com/careers/product-manager")]
        )
        self.assertEqual(enrich.relink_first_party(cur), 2 + 3 + 3)
        update = [(s, p) for s, p in cur.sql if s.startswith("UPDATE")]
        self.assertEqual(len(update), 4)
        self.assertEqual((update[0][1][0], update[0][1][1]), (self.URL, None))
        self.assertEqual(
            (update[1][1][0], update[1][1][1]), ("https://careers.example.com/careers/product-manager", "unproven")
        )  # an ambiguous shape is proved by the page title
        self.assertIn("status='HOLD' AND final_apply_url IS NOT NULL", update[2][0])
        self.assertIn(enrich.DAILY_SLOT, update[2][0])
        self.assertIn("EXCLUDED_STALE", update[3][0])
        self.assertIn("notion_page_id IS NULL", update[3][0])

    def test_a_stale_employer_board_job_over_its_lanes_age_is_not_revived(self):
        """Skilled Worker and undated ones still return."""
        import datetime as dt
        import sqlite3

        now = dt.datetime(2026, 10, 31, 12, 0)
        cur = self.Cur([])
        enrich.relink_first_party(cur, now=now)
        sql, params = [(s, p) for s, p in cur.sql if "requeued_age" in s][0]
        db = sqlite3.connect(":memory:")
        db.execute(
            "CREATE TABLE v7_jobs (id, status, source, notion_page_id, final_apply_url, lane, posted_date, unresolved_reason, enrich_attempts, updated_at)"
        )
        rows = [
            (1, "US Remote", 14),
            (2, "US Remote", 15),
            (3, "Newsletter", 15),
            (4, "Scale-Up", 30),
            (5, "Scale-Up", 31),
            (6, "Skilled Worker", 90),
            (7, "US Remote", None),
        ]
        for job_id, lane, days in rows:
            posted = None if days is None else (now.date() - dt.timedelta(days=days)).isoformat()
            db.execute(
                "INSERT INTO v7_jobs VALUES (?, 'EXCLUDED_STALE', 'web:acme', NULL, 'https://x/1', ?, ?, NULL, 1, NULL)",
                (job_id, lane, posted),
            )
        db.execute(
            sql.replace("%%", "%").replace("%s", "?"),
            [str(p) if isinstance(p, (dt.date, dt.datetime)) else p for p in params],
        )
        revived = sorted(i for (i,) in db.execute("SELECT id FROM v7_jobs WHERE status='RESOLVED'"))
        self.assertEqual(revived, [1, 4, 6, 7])

    def test_revolut_403_is_retried_as_chrome(self):
        html = job_html("2020-01-01")
        with (
            mock.patch.object(enrich, "fetch", return_value=Page(403, "")),
            mock.patch.object(enrich.impersonate, "fetch", return_value=Page(200, html)) as chrome,
        ):
            result = enrich.read_page(self.URL, "Senior Data Engineer")
        chrome.assert_called_once()
        self.assertEqual(result["outcome"], "stale")

    def test_other_hosts_403_stays_blocked(self):
        with (
            mock.patch.object(enrich, "fetch", return_value=Page(403, "")),
            mock.patch.object(enrich.impersonate, "fetch") as chrome,
        ):
            result = enrich.read_page("https://careers.example.com/j/1", "x")
        chrome.assert_not_called()
        self.assertEqual(result["reason"], "http_403")

    def test_a_first_party_403_is_retried_as_the_announced_bot(self):
        html = job_html(enrich._now().date().isoformat())
        with (
            mock.patch.object(enrich, "fetch", return_value=Page(403, "")),
            mock.patch.object(enrich.egress, "honest", return_value=Page(200, html)) as honest,
        ):
            result = enrich.read_page("https://careers.example.com/j/1", "Senior Data Engineer", first_party=True)
        honest.assert_called_once()
        self.assertEqual(result["outcome"], "ready")

    def test_a_greenhouse_embed_page_is_read_from_the_boards_own_api(self):
        shell = (
            "<html><title>Job openings</title><script src='https://boards.greenhouse.io/embed/job_board/js?for=acme'></script>"
            + "<p>all roles</p>" * 500
        )
        api = {
            "title": "Senior Data Engineer",
            "html": LONG,
            "posted": enrich._now().date().isoformat(),
        }  # a fixed date ages past the US Remote limit
        with (
            mock.patch.object(enrich, "fetch", return_value=Page(200, shell)),
            mock.patch.object(enrich, "_api_job", side_effect=[None, api]) as read,
        ):
            result = enrich.read_page(
                "https://acme.example/job-openings/?gh_jid=4567", "Senior Data Engineer", first_party=True
            )
        read.assert_called_with("https://boards.greenhouse.io/embed/job_app?for=acme&token=4567")
        self.assertEqual(result["outcome"], "ready")
        self.assertIsNone(enrich._greenhouse_embed("https://acme.example/jobs/", shell))

    def test_a_role_on_its_employers_own_board_is_accepted_when_the_page_carries_its_words(self):
        body = LONG.replace('"', "'")
        page = f"<html><head><title>Careers</title></head><body><p>Senior Data Engineer</p>{body}</body></html>"
        other = page.replace("Senior Data Engineer", "Office Manager")
        for strict in (True, False):  # a link that names no job, or one that does
            self.assertEqual(
                enrich.parse_html("https://x.example/careers", "Senior Data Engineer", page, "Scale-Up", strict, True)[
                    "outcome"
                ],
                "ready",
            )
            self.assertEqual(
                enrich.parse_html("https://x.example/careers", "Senior Data Engineer", other, "Scale-Up", strict, True)[
                    "outcome"
                ],
                "mismatch",
            )
        self.assertEqual(
            enrich.parse_html("https://x.example/careers", "Senior Data Engineer", page, "Scale-Up", True, False)[
                "outcome"
            ],
            "mismatch",
        )

    def test_the_board_name_is_read_when_for_is_the_first_query_parameter(self):
        seen = []
        with mock.patch.object(enrich, "fetch", side_effect=lambda url, **k: seen.append(url) or Page(404, "")):
            enrich._api_job("https://boards.greenhouse.io/embed/job_app?for=acme&token=4567")
            enrich._api_job("https://boards.greenhouse.io/embed/job_app?token=4567&for=acme")
        self.assertEqual(seen, ["https://boards-api.greenhouse.io/v1/boards/acme/jobs/4567"] * 2)

    def test_a_heading_that_names_the_role_proves_an_ambiguous_link_on_an_employers_own_page(self):
        body = LONG.replace('"', "'")
        page = f"<html><head><title>Careers</title></head><body><h2>Senior Data Engineer</h2>{body}</body></html>"
        other = page.replace("Senior Data Engineer", "Office Manager")
        loose = enrich.parse_html("https://x.example/careers", "Senior Data Engineer", page, "Scale-Up", True, True)
        self.assertEqual(loose["outcome"], "ready")
        self.assertEqual(
            enrich.parse_html("https://x.example/careers", "Senior Data Engineer", other, "Scale-Up", True, True)[
                "outcome"
            ],
            "mismatch",
        )
        self.assertEqual(
            enrich.parse_html("https://x.example/careers", "Senior Data Engineer", page, "Scale-Up", True, False)[
                "outcome"
            ],
            "mismatch",
        )  # no provenance, no heading proof

    def test_a_hold_after_failed_reads_is_read_again_in_its_own_hour_each_day(self):
        cur = self.Cur([])
        enrich.relink_first_party(cur)
        hold = [
            s for s, _ in cur.sql if s.startswith("UPDATE") and "status='HOLD' AND final_apply_url IS NOT NULL" in s
        ][0]
        self.assertTrue(hold.endswith(enrich.DAILY_SLOT))

    def test_a_mismatch_hold_is_read_again_once_a_day(self):
        cur = self.Cur([(11, "https://careers.example.com/careers/product-manager")])
        enrich.relink_first_party(cur)
        select = cur.sql[0][0]
        self.assertIn("'link_mismatch', 'jd_listing', 'jd_template'", select)
        self.assertIn(enrich.DAILY_SLOT, select)
        self.assertNotIn("updated_at <", select)
        self.assertIn("LEAST(resolve_attempts", [s for s, _ in cur.sql if s.startswith("UPDATE")][0])


class PostedDateAuthority(unittest.TestCase):
    """JOBS-1.1A: the accepted Posting Date follows."""

    TODAY = __import__("datetime").date(2026, 10, 11)
    DESC = {
        "full_text": "t" * 300,
        "summary": "s",
        "responsibilities": "",
        "requirements": "",
        "qualifications": "",
        "fingerprint": "f",
    }

    def saved(self, seed_date, seed_source, posted, outcome="ready", source=None, seed_age=40):
        import sqlite3
        from tests.kit.mysqlite import translate

        raw = sqlite3.connect(":memory:")
        raw.execute(
            "CREATE TABLE v7_jobs (id INTEGER PRIMARY KEY, status TEXT, posted_date TEXT, posted_source TEXT, final_apply_url TEXT, posted_age_days INTEGER,"
            " link_proof TEXT, unresolved_reason TEXT, updated_at TEXT)"
        )
        raw.execute(
            "INSERT INTO v7_jobs (id, status, posted_date, posted_source, posted_age_days) VALUES (7, 'RESOLVED', ?, ?, ?)",
            (seed_date, seed_source, seed_age),
        )

        class Cur:
            rowcount = 0

            def __init__(self):
                self.last = None

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def execute(self, sql, params=()):
                if sql.startswith("SELECT posted_date") or sql.startswith("UPDATE v7_jobs SET status"):
                    self.last = raw.execute(
                        translate(sql), tuple(str(x) if hasattr(x, "isoformat") else x for x in params)
                    )

            def fetchone(self):
                return self.last.fetchone()

        class Conn:
            def cursor(self):
                return Cur()

        result = {
            "outcome": outcome,
            "description": self.DESC,
            "source_kind": "jsonld",
            "posted": posted,
            "final_url": "https://example.com/j/1",
        }
        if source:
            result["posted_source"] = source
        with mock.patch.object(enrich, "_now", return_value=__import__("datetime").datetime(2026, 10, 11, 12, 0)):
            enrich.save(Conn(), 7, result)
        row = raw.execute(
            "SELECT status, posted_date, posted_source, posted_age_days FROM v7_jobs WHERE id=7"
        ).fetchone()
        raw.close()
        return row

    def decision(self, stored_date):
        import datetime as dt
        from lifeos.jobs import lanes

        posted = dt.date.fromisoformat(stored_date) if stored_date else None
        facts = lanes.facts_for(
            85,
            "Program Manager",
            "Remote, US",
            "A fully remote role in the United States.",
            "$150,000 - $170,000",
            posted,
            dt.datetime(2026, 10, 10),
        )
        return lanes.decide_all("US Remote", facts, self.TODAY)[0]

    def day(self, y, m, d):
        return __import__("datetime").date(y, m, d)

    def test_a_later_read_with_no_date_keeps_the_accepted_employer_date_and_the_job_stays_excluded(self):
        status, posted, source, age = self.saved("2026-09-01", "employer", posted=None)
        self.assertEqual((posted, source, age), ("2026-09-01", "employer", 40))
        self.assertEqual(
            (self.decision(posted).status, self.decision(posted).reason), ("EXCLUDE", "older than 14 days")
        )  # US Remote: 14 days

    def test_erasing_the_date_would_have_admitted_the_same_job_as_new(self):
        self.assertEqual(self.decision(None).status, "ADMIT")

    def test_a_job_with_no_date_stays_undated_and_a_date_is_never_invented(self):
        status, posted, source, age = self.saved(None, None, posted=None)
        self.assertEqual((posted, source, age), (None, None, 40))

    def test_a_reposts_later_employer_date_never_replaces_the_original_and_the_job_stays_excluded(self):
        status, posted, source, age = self.saved("2026-09-01", "employer", posted=self.day(2026, 10, 9))
        self.assertEqual((posted, source), ("2026-09-01", "employer"))
        self.assertEqual(age, 40)
        self.assertEqual(
            (self.decision(posted).status, self.decision(posted).reason), ("EXCLUDE", "older than 14 days")
        )
        self.assertEqual(self.decision("2026-10-09").status, "ADMIT")

    def test_the_original_date_wins_between_two_employer_reads_so_an_earlier_date_replaces_a_later_one(self):
        status, posted, source, age = self.saved("2026-10-05", "employer", posted=self.day(2026, 9, 20))
        self.assertEqual((posted, source, age), ("2026-09-20", "employer", 21))
        self.assertEqual(self.decision(posted).status, "EXCLUDE")

    def test_the_same_date_read_again_changes_nothing(self):
        self.assertEqual(
            self.saved("2026-10-05", "employer", posted=self.day(2026, 10, 5))[1:3], ("2026-10-05", "employer")
        )

    def test_a_weaker_source_never_replaces_the_employer_date_even_when_it_is_earlier(self):
        for weak in ("aggregator", "newsletter", "email"):
            with self.subTest(weak):
                status, posted, source, age = self.saved(
                    "2026-10-05", "employer", posted=self.day(2026, 9, 1), source=weak
                )
                self.assertEqual((posted, source), ("2026-10-05", "employer"))
                self.assertEqual(age, 6)

    def test_a_weaker_source_fills_a_missing_date_and_a_stronger_one_later_replaces_it(self):
        status, posted, source, age = self.saved(None, None, posted=self.day(2026, 10, 1), source="aggregator")
        self.assertEqual((posted, source, age), ("2026-10-01", "aggregator", 10))
        status, posted, source, age = self.saved("2026-10-01", "aggregator", posted=self.day(2026, 10, 8))
        self.assertEqual((posted, source), ("2026-10-08", "employer"))

    def test_a_date_stored_before_the_source_was_recorded_counts_as_the_employers(self):
        status, posted, source, age = self.saved("2026-09-01", None, posted=self.day(2026, 10, 9))
        self.assertEqual((posted, source), ("2026-09-01", "employer"))

    def test_the_rule_is_one_pure_function_with_the_d4_order(self):
        d = self.day
        self.assertEqual(enrich.accepted_date(d(2026, 9, 1), "employer", d(2026, 10, 9)), (d(2026, 9, 1), "employer"))
        self.assertEqual(enrich.accepted_date(None, None, None), (None, None))
        self.assertEqual(enrich.accepted_date(d(2026, 9, 1), "employer", None), (d(2026, 9, 1), "employer"))
        self.assertEqual(list(enrich.TRUST), ["employer", "aggregator", "newsletter", "email"])


class BoardApiTests(unittest.TestCase):
    """Lever and Greenhouse-listed jobs among them were read short."""

    def setUp(self):
        patcher = mock.patch.object(enrich, "_now", return_value=datetime(2026, 10, 22, 12, 0))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_lever_job_is_read_whole_not_just_its_opening(self):
        data = {
            "text": "Senior Data Engineer",
            "createdAt": 1792454400000,
            "description": "<p>We build data tools.</p>",
            "descriptionPlain": "We build data tools.",
            "additional": "<p>Benefits: health cover.</p>",
            "lists": [
                {
                    "text": "What you will do",
                    "content": "<li>" + "Own the pipelines and the warehouse. " * 12 + "</li>",
                },
                {"text": "Requirements", "content": "<li>Five years of experience with SQL and Python.</li>"},
            ],
        }
        with mock.patch.object(enrich, "fetch", return_value=Page(200, json.dumps(data))):
            api = enrich._api_job("https://jobs.lever.co/acme/00000000-0000-0000-0000-000000001035")
            got = enrich.read_page(
                "https://jobs.lever.co/acme/00000000-0000-0000-0000-000000001035", "Senior Data Engineer"
            )
        self.assertNotIn("plain", api)
        for part in (
            "We build data tools",
            "What you will do",
            "Own the pipelines",
            "Requirements",
            "Five years",
            "Benefits",
        ):
            self.assertIn(part, got["description"]["full_text"])
        self.assertEqual(got["outcome"], "ready")

    def test_greenhouse_content_is_unescaped_before_it_is_read(self):
        data = {
            "title": "Senior Data Engineer",
            "first_published": "2026-10-20",
            "content": "&lt;p&gt;About the role&lt;/p&gt;",
        }
        with mock.patch.object(enrich, "fetch", return_value=Page(200, json.dumps(data))):
            api = enrich._api_job("https://boards.greenhouse.io/acme/jobs/4567")
        self.assertEqual(api["html"], "<p>About the role</p>")

    def test_a_board_job_linked_to_the_employers_site_is_read_from_the_boards_api(self):
        api = {"title": "Senior Data Engineer", "html": LONG, "posted": "2026-10-20"}
        with (
            mock.patch.object(
                enrich, "_api_job", side_effect=lambda u: api if "boards.greenhouse.io/acme/jobs/7654321" in u else None
            ) as read,
            mock.patch.object(enrich, "fetch") as page,
        ):
            got = enrich.read_page(
                "https://acme.example/careers/?gh_jid=7654321",
                "Senior Data Engineer",
                first_party=True,
                board=("greenhouse", "acme"),
            )
        page.assert_not_called()  # no JavaScript shell read at all
        read.assert_called_with("https://boards.greenhouse.io/acme/jobs/7654321")
        self.assertEqual(got["outcome"], "ready")

    def test_a_board_api_that_does_not_know_the_id_falls_back_to_the_page(self):
        html = job_html("2026-10-20")
        with (
            mock.patch.object(
                enrich, "_api_job", side_effect=lambda u: {"closed": True} if "greenhouse" in u else None
            ),
            mock.patch.object(enrich, "fetch", return_value=Page(200, html)),
        ):
            got = enrich.read_page(
                "https://acme.example/careers/position/7654321",
                "Senior Data Engineer",
                first_party=True,
                board=("greenhouse", "acme"),
            )
        self.assertEqual(got["outcome"], "ready")

    def test_board_urls_by_kind(self):
        self.assertEqual(
            enrich.board_job_url(("greenhouse", "acme"), "https://acme.example/jobs?gh_jid=4567123"),
            "https://boards.greenhouse.io/acme/jobs/4567123",
        )
        self.assertEqual(
            enrich.board_job_url(("greenhouse", "acme"), "https://acme.example/careers/position/7654321/"),
            "https://boards.greenhouse.io/acme/jobs/7654321",
        )
        self.assertIsNone(enrich.board_job_url(("greenhouse", "acme"), "https://acme.example/careers/data-engineer"))
        uid = "00000000-0000-0000-0000-000000001035"
        self.assertEqual(
            enrich.board_job_url(("lever", "acme"), f"https://acme.example/jobs/{uid}/apply"),
            f"https://jobs.lever.co/acme/{uid}",
        )
        self.assertEqual(
            enrich.board_job_url(("ashby", "acme"), f"https://acme.example/careers?ashby_jid={uid}"),
            f"https://jobs.ashbyhq.com/acme/{uid}",
        )

    def test_the_source_names_its_board(self):
        self.assertEqual(enrich.board_of("web:gh-digitalocean98"), ("greenhouse", "digitalocean98"))
        self.assertIsNone(enrich.board_of("linkedin-search"))
        self.assertIsNone(enrich.board_of("web:no-such-board-here"))

    def test_the_run_passes_each_jobs_board(self):
        seen = []
        rows = [
            (
                1,
                "https://acme.example/careers/?gh_jid=7654321",
                "Senior Data Engineer",
                "ats",
                None,
                "US Remote",
                "web:gh-digitalocean98",
                None,
            )
        ]
        conn = mock.MagicMock()
        conn.__enter__.return_value = conn
        conn.cursor.return_value.__enter__.return_value.fetchall.return_value = rows
        with (
            mock.patch.object(enrich.store, "connect", return_value=conn),
            mock.patch.object(enrich.store, "ensure_schema"),
            mock.patch.object(enrich, "read_page", side_effect=lambda *a: seen.append(a[-1]) or {"outcome": "closed"}),
        ):
            enrich.run(10, live=False, drain=True)
        self.assertEqual(seen, [("greenhouse", "digitalocean98")])


class TargetedPilot(Batch):
    """Jim names one preapproved Ledger page"""

    PAGE = "00000000-0000-0000-0000-000000000008".replace(
        "3ed3c5a0", "0a0b0c0d"
    )  # an invented id in the Ledger's dashed form

    def env(self, page):
        return {**ENV, "V7_CLOUD_FIT_BACKLOG_PAGE": page}

    def test_the_named_page_is_asked_even_when_others_rank_higher_and_only_once(self):
        self.titled(1, "Program Manager A", score=99, status="PUBLISHED", page="page-1")
        self.titled(2, "Program Manager B", score=75, status="PUBLISHED", page=self.PAGE)
        self.db.raw.execute("UPDATE v7_jobs SET fit_synced_at=? WHERE id IN (1, 2)", (T,))
        endpoint = Endpoint(measured)
        counts = self.batch(5, endpoint, environ=self.env(self.PAGE.replace("-", "").upper()))
        self.assertEqual(self.asked(endpoint), ["Program Manager B"])
        self.assertEqual(
            (
                counts["backlog_calls_allowed"],
                counts["backlog_targeted"],
                counts["cloud_calls"],
                counts["cloud_promoted"],
            ),
            (1, 1, 1, 1),
        )
        self.assertEqual((self.status(1), self.status(2)), (None, "CANARY"))
        self.assertNotIn(self.PAGE.replace("-", ""), json.dumps(counts))  # the id never reaches the log

    def test_a_target_the_batch_would_not_ask_is_refused_with_no_call_and_nothing_else_is_asked(self):
        self.titled(1, "Program Manager A", status="PUBLISHED", page="page-1")
        self.titled(2, "Program Manager B", status="PUBLISHED", page=self.PAGE)
        self.db.raw.execute("UPDATE v7_job_fit SET cloud_status='HELD' WHERE job_id=2")  # already asked
        for page, why in ((self.PAGE, "ASKED_HELD"), ("f" * 32, "NOT_IN_STORE")):  # asked before
            endpoint = Endpoint(measured)
            counts = self.batch(5, endpoint, environ=self.env(page))
            self.assertEqual(
                (counts["cloud_fit"], counts["backlog_target_reason"], endpoint.sent, self.status(1)),
                ("DEGRADED(BACKLOG_TARGET_NOT_ELIGIBLE)", why, [], None),
            )

    def test_the_refusal_names_the_first_predicate_the_target_fails(self):
        self.titled(1, "Program Manager A", status="PUBLISHED", page=self.PAGE)
        for change, why in (
            ("UPDATE v7_job_descriptions SET source_kind='title_only' WHERE job_id=1", "SOURCE_TITLE_ONLY"),
            ("UPDATE v7_job_fit SET exclusion='private' WHERE job_id=1", "EXCLUDED"),
            ("UPDATE v7_job_fit SET admission='EXCLUDE' WHERE job_id=1", "ADMISSION_EXCLUDE"),
            ("UPDATE v7_jobs SET status='CLOSED' WHERE id=1", "STATUS_CLOSED"),
        ):
            self.db.raw.execute(change)
            counts = self.batch(5, Endpoint(measured), environ=self.env(self.PAGE))
            self.assertEqual((counts["cloud_calls"], counts["backlog_target_reason"]), (0, why), change)
        self.assertEqual(cloud.target_reason([("PUBLISHED", "ADMIT", 1, 0, None, "ats_api")] * 2), "AMBIGUOUS")
        self.assertEqual(cloud.target_reason([("PUBLISHED", None, 1, 1, None, None)]), "NOT_SCORED")

    def test_a_malformed_target_is_refused_before_any_store_pick(self):
        self.titled(1, "Program Manager A", status="PUBLISHED", page="page-1")
        for page in ("not-a-page", "g" * 32, "1" * 31):
            endpoint = Endpoint(measured)
            counts = self.batch(5, endpoint, environ=self.env(page))
            self.assertEqual(
                (counts["cloud_fit"], counts["failed"], endpoint.sent), ("DEGRADED(BACKLOG_TARGET_INVALID)", 1, [])
            )

    def test_an_applied_target_page_uses_no_call(self):
        self.titled(1, "Program Manager A", status="PUBLISHED", page=self.PAGE)
        endpoint = Endpoint(measured)
        counts = self.batch(
            5,
            endpoint,
            environ=self.env(self.PAGE),
            ledger=lambda client, page_id, company, title, opportunities=(): backlog.guard.APPLIED,
        )
        self.assertEqual((endpoint.sent, counts["cloud_calls"], self.status(1)), ([], 0, None))

    def test_without_a_target_the_ranked_backlog_is_unchanged(self):
        self.titled(1, "Program Manager A", score=75)
        self.titled(2, "Program Manager B", score=95)
        endpoint = Endpoint(measured)
        self.batch(1, endpoint, environ={**ENV, "V7_CLOUD_FIT_BACKLOG_PAGE": ""})
        self.assertEqual(self.asked(endpoint), ["Program Manager B"])


class PublishedJobs(Batch):
    def test_an_admitted_published_job_gets_the_cloud_fit_through_fit_sync_and_no_human_field_is_written(self):
        self.titled(1, "Program Manager A", status="PUBLISHED", page="page-1")
        self.db.raw.execute("UPDATE v7_jobs SET fit_synced_at=? WHERE id=1", (T,))
        counts = self.batch(5, Endpoint(measured))
        self.assertEqual(counts["cloud_promoted"], 1)
        score, line, admission, status = self.row(1, ("score", "line", "admission", "cloud_status"))
        self.assertEqual((score, admission, status), (90, "ADMIT", "CANARY"))
        self.assertTrue(line.startswith("Cloud Fit 90% (gpt-6-luna): "))
        self.assertEqual(
            self.db.raw.execute("SELECT status, notion_page_id FROM v7_jobs WHERE id=1").fetchone(),
            ("PUBLISHED", "page-1"),
        )
        self.assertEqual(counts["ledger_pages_pending"], 0)
        with mock.patch.object(fit_sync.store, "connect", return_value=self.db):
            again = fit_sync.run(mock.Mock(), live=True, gated=True)
        self.assertEqual(again["due"], 0)

    def test_a_backlog_only_dispatch_updates_the_existing_ledger_page_itself_with_machine_fields_only(self):
        """Review of #350: the publish step (which runs fit_sync) does not run on a cloud_backlog-only dispatch"""
        self.titled(1, "Program Manager A", status="PUBLISHED", page="page-1")
        self.titled(2, "Program Manager B", score=70)
        self.db.raw.execute("UPDATE v7_jobs SET fit_synced_at=? WHERE id=1", (T,))
        counts = self.batch(5, Endpoint(measured))
        self.assertEqual(
            (
                counts["cloud_fit"],
                counts["cloud_promoted"],
                counts["ledger_pages_promoted"],
                counts["ledger_pages_pending"],
                counts["failed"],
            ),
            ("OK", 2, 1, 0, 0),
        )
        patches = [c.args for c in self.client.call.call_args_list if c.args[0] == "PATCH"]
        self.assertEqual([(m, p) for m, p, _ in patches], [("PATCH", "/pages/page-1")])  # exactly the one existing page
        props = patches[0][2]["properties"]
        self.assertEqual(props["LIFE OS Fit"], {"number": 90})
        self.assertTrue(
            props["Why It Fits"]["rich_text"][0]["text"]["content"].startswith("Cloud Fit 90% (gpt-6-luna): ")
        )
        self.assertEqual(props["Admission Status"], {"select": {"name": "Admitted"}})
        self.assertFalse(
            {"Applied", "Applied On", "Saturn Decision", "Job"} & set(props)
        )  # human state and the title are never written
        self.assertFalse(
            [
                c
                for c in self.client.call.call_args_list
                if c.args[0] in ("POST", "DELETE") and not c.args[1].endswith("/query")
            ]
            or any("in_trash" in (c.args[2] if len(c.args) > 2 else {}) for c in self.client.call.call_args_list)
        )
        synced, scored = self.db.raw.execute(
            "SELECT j.fit_synced_at, f.scored_at FROM v7_jobs j JOIN v7_job_fit f ON f.job_id = j.id WHERE j.id = 1"
        ).fetchone()
        self.assertGreaterEqual(str(synced), str(scored))

    def test_a_page_the_sync_could_not_write_is_a_named_failure_and_the_score_is_kept(self):
        from lifeos.platform.notion.notion_adapter import NotionError

        self.titled(1, "Program Manager A", status="PUBLISHED", page="page-1")
        with mock.patch.object(
            backlog.fit_sync,
            "run",
            side_effect=lambda client, live, gated=False, limit=150: {"due": 1, "synced": 0, "failed": 1},
        ):
            counts = self.batch(5, Endpoint(measured))
        self.assertEqual(
            (counts["cloud_fit"], counts["ledger_pages_pending"], counts["failed"]),
            ("DEGRADED(LEDGER_SYNC_INCOMPLETE)", 1, 1),
        )
        self.assertEqual(
            self.row(1, ("score", "cloud_status")), (90, "CANARY")
        )  # kept: the next sync (any tick) retries the page
        self.assertTrue(NotionError)

    def test_a_published_job_the_cloud_excludes_is_promoted_and_the_gated_audit_removes_its_page(self):
        """Jim: the cloud verdict is final."""
        self.titled(1, "Program Manager A", status="PUBLISHED", page="page-1")
        counts = self.batch(5, Endpoint(lambda d: measured(d, score=41)))
        self.assertEqual(counts["cloud_promoted"], 1)
        self.assertNotIn("cloud_held", counts)
        score, line, admission, status = self.row(1, ("score", "line", "admission", "cloud_status"))
        self.assertEqual((score, admission, status), (41, "EXCLUDE", "CANARY"))
        self.assertTrue(line.startswith("Cloud Fit 41% (gpt-6-luna): "))
        synced = [
            c.args[2]["properties"] for c in self.client.call.call_args_list if c.args[:2] == ("PATCH", "/pages/page-1")
        ]
        self.assertEqual([p["Admission Status"]["select"]["name"] for p in synced], ["Excluded"])
        audited, trashed = self.audit()
        self.assertEqual((trashed, audited["excluded_cleared"]), (["/pages/page-1"], 1))
        self.assertEqual(
            self.db.raw.execute("SELECT status, notion_page_id, unresolved_reason FROM v7_jobs WHERE id=1").fetchone(),
            ("EXCLUDED_FIT", None, "excluded_fit"),
        )

    def test_a_page_a_human_may_be_pursuing_keeps_its_page_after_a_cloud_exclusion(self):
        self.titled(1, "Program Manager A", status="PUBLISHED", page="page-1")
        self.batch(5, Endpoint(lambda d: measured(d, score=41)))
        audited, trashed = self.audit(lambda client, page_id, company, title, opportunities=(): "saturn_decision")
        self.assertEqual((trashed, audited["protected"]), ([], {"saturn_decision": 1}))
        self.assertEqual(
            self.db.raw.execute("SELECT status, notion_page_id FROM v7_jobs WHERE id=1").fetchone(),
            ("PUBLISHED", "page-1"),
        )

    def test_applied_or_unreadable_ledger_pages_use_no_call_and_stay_askable(self):
        self.titled(1, "Program Manager A", status="PUBLISHED", page="page-1")
        self.titled(2, "Program Manager B", status="PUBLISHED", page="page-2", score=70)
        self.titled(3, "Program Manager C", score=60)
        held = {"page-1": "applied", "page-2": "unreadable"}
        endpoint = Endpoint(measured)
        counts = self.batch(
            5, endpoint, ledger=lambda client, page_id, company, title, opportunities=(): held.get(page_id)
        )
        self.assertEqual(self.asked(endpoint), ["Program Manager C"])
        self.assertEqual(counts["cloud_skip_reasons"], {"LEDGER_APPLIED": 1, "LEDGER_UNREADABLE": 1})
        self.assertEqual((self.status(1), self.status(2)), (None, None))
        self.assertEqual(counts["remaining_after"]["published_admit"], 2)

    def test_excluded_and_already_scored_jobs_are_never_picked(self):
        self.titled(1, "Program Manager A", status="EXCLUDED_FIT", admission="EXCLUDE")
        self.titled(2, "Program Manager B", admission="EXCLUDE")
        self.titled(3, "Program Manager C", exclusion="junior")
        self.titled(4, "Program Manager D", cloud_status="CANARY")
        endpoint = Endpoint(measured)
        counts = self.batch(5, endpoint)
        self.assertEqual((endpoint.sent, counts["cloud_calls"]), ([], 0))
        self.assertEqual(self.db.raw.execute("SELECT status FROM v7_jobs WHERE id=1").fetchone()[0], "EXCLUDED_FIT")

    def test_a_published_unadmitted_cloud_result_is_never_republished(self):
        self.titled(1, "Program Manager A", status="PUBLISHED", page="page-1")
        self.batch(5, Endpoint(lambda d: measured(d, score=41)))
        with mock.patch.object(publish, "_now", return_value=T):
            rows, _ = publish._pick(self.db, 10, gated=True)
        self.assertEqual(rows, [])
