from tests.jobs.test_publish import *  # noqa: F403,F405
from tests.jobs.test_lanes import *  # noqa: F403,F405


class PublicationOrderTests(unittest.TestCase):
    """which READY jobs a run publishes first, proved on the production selection SQL (sqlite in MySQL dialect)."""

    NOW = datetime.datetime(2026, 10, 13, 9, 0)

    def setUp(self):
        from tests.jobs.fakes_jobsdb import JobsDB

        self.db = JobsDB()
        self.addCleanup(self.db.raw.close)

    def ready(self, job_id, score, admission="ADMIT", age_days=1, posted_days=None, page=None, described=True):
        first = self.NOW - datetime.timedelta(days=age_days)
        self.db.insert(
            "v7_jobs",
            id=job_id,
            dedupe_key=f"k{job_id}",
            status="READY",
            title="Product Manager",
            company="Acme",
            final_apply_url=f"https://boards.example.com/a/{job_id}",
            first_seen=first,
            last_seen=first,
            updated_at=first,
            posted_date=(self.NOW - datetime.timedelta(days=posted_days)).date() if posted_days is not None else None,
            source="web",
            lane="US Remote",
            notion_page_id=page,
        )
        self.db.insert(
            "v7_job_fit",
            job_id=job_id,
            score=score,
            decision="Go",
            line="fits",
            confidence="high",
            model_version="v3",
            profile_hash="p",
            jd_fingerprint="f",
            scored_at=first,
            admission=admission,
        )
        if described:
            self.db.insert(
                "v7_job_descriptions",
                job_id=job_id,
                source_kind="ats",
                full_text="A real description.",
                fingerprint="f",
                fetched_at=first,
            )

    def pick(self, n, gated=True, hour=1):
        from lifeos.jobs import publish

        rows, known = publish._pick(self.db, n, gated, hour)
        return [row[0] for row in rows]

    def publish(self, ids):
        for job_id in ids:
            self.db.raw.execute(
                "UPDATE v7_jobs SET status='PUBLISHED', notion_page_id=? WHERE id=?", (f"page-{job_id}", job_id)
            )

    def test_the_waiting_counts_show_the_whole_backlog_not_the_run_limit(self):
        for job_id in range(1, 8):
            self.ready(job_id, 80)
        self.ready(8, 70, admission=None)  # READY but not yet scored into ADMIT or REVIEW
        self.ready(9, 85, page="page-9")  # already published
        from lifeos.jobs import publish

        stats = {}
        rows, _ = publish._pick(self.db, 3, True, 1, stats=stats)
        self.assertEqual(len(rows), 3)
        self.assertEqual(stats, {"waiting": 7, "ready_unpublished": 8})
        stats = {}
        publish._pick(self.db, 3, False, 1, stats=stats)
        self.assertEqual(stats, {"waiting": 8, "ready_unpublished": 8})

    def test_a_high_value_new_job_is_served_ahead_of_a_lower_value_older_one(self):
        self.ready(1, 70, age_days=9)  # older, lower value
        self.ready(2, 91, age_days=0)  # new, high value
        self.ready(3, 80, age_days=5)
        self.assertEqual(self.pick(1), [2])
        self.assertEqual(self.pick(3), [2, 3, 1])  # the whole line, strongest first

    def test_review_never_outranks_an_admitted_job_and_missing_evidence_never_lifts_a_job(self):
        self.ready(1, 68, age_days=3)  # admitted, ordinary
        self.ready(2, None, admission="REVIEW", age_days=0)  # review: no score, no posting date
        self.ready(3, 95, admission="REVIEW", age_days=0)
        self.ready(4, 68, age_days=3, posted_days=None)
        self.assertEqual(self.pick(4), [1, 4, 3, 2])

    def test_a_newer_posting_wins_among_equal_scores_and_ties_are_deterministic(self):
        self.ready(1, 80, age_days=6, posted_days=6)
        self.ready(2, 80, age_days=6, posted_days=1)  # same score, fresher posting
        self.ready(3, 80, age_days=6, posted_days=1)  # identical to 2: first surfaced, then id
        self.assertEqual(self.pick(3), [2, 3, 1])
        self.assertEqual(self.pick(3), self.pick(3))

    def test_hard_exclusions_not_ready_published_and_unread_jobs_are_never_selected(self):
        self.ready(1, 99, admission="EXCLUDE")
        self.ready(2, 99, page="page-2")  # already has its page
        self.ready(3, 99, described=False)  # no JD
        self.ready(4, 60, admission="REVIEW")
        self.db.raw.execute("UPDATE v7_jobs SET status='HOLD' WHERE id=4")  # not READY
        self.ready(5, 70)
        self.assertEqual(self.pick(10), [5])
        self.assertEqual(self.pick(0), [])

    def test_an_older_valid_job_is_eventually_served_while_new_strong_jobs_keep_arriving(self):
        n = 4
        for job_id in range(1, 6):
            self.ready(job_id, 69, age_days=20 - job_id)  # five old, low-value, valid jobs
        served, next_id = {}, 10
        for run in range(1, 8):
            for _ in range(n):
                self.ready(next_id, 95, age_days=0)
                next_id += 1
            ids = self.pick(n)
            self.assertEqual(len(ids), n)
            self.publish(ids)
            served.update({job_id: run for job_id in ids if job_id < 6})
        self.assertEqual(sorted(served), [1, 2, 3, 4, 5])  # every old job was served...
        self.assertEqual(served, {1: 1, 2: 2, 3: 3, 4: 4, 5: 5})  # ...

    def test_the_order_holds_for_a_large_backlog(self):
        rows = [
            (
                i,
                "ADMIT" if i % 3 else "REVIEW",
                60 + i % 40,
                None,
                datetime.datetime(2026, 9, 1) + datetime.timedelta(minutes=i),
            )
            for i in range(1, 20001)
        ]
        chosen = publish.order(rows, 60)
        self.assertEqual((len(chosen), len(set(chosen))), (60, 60))
        self.assertEqual(chosen, publish.order(list(reversed(rows)), 60))
        self.assertEqual(chosen[45:], list(range(1, 16)))

    def test_d248_a_quarter_of_the_places_go_first_to_the_strongest_jobs_not_from_a_board_scan(self):
        t0 = datetime.datetime(2026, 10, 24)
        boards = [
            (i, "ADMIT", 95, None, t0 + datetime.timedelta(minutes=i), "web:greenhouse:acme") for i in range(1, 101)
        ]  # a backfill flood, all stronger
        mail = [(1000 + i, "ADMIT", 70 + i, None, t0 + datetime.timedelta(minutes=i), "jobright") for i in range(15)]
        chosen = publish.order(boards + mail, 40)
        self.assertEqual(len(chosen), 40)
        self.assertEqual(
            chosen[:10], [1014, 1013, 1012, 1011, 1010, 1009, 1008, 1007, 1006, 1005]
        )  # the 10 strongest mail jobs, first
        self.assertEqual(chosen[10:30], list(range(1, 21)))  # then the strongest of the rest, as before
        self.assertEqual(len(chosen[30:]), 10)  # 's oldest share is unchanged
        self.assertEqual(chosen, publish.order(list(reversed(boards + mail)), 40))
        self.assertEqual(
            publish.order(boards, 40), publish.order([r[:5] for r in boards], 40)
        )  # no mail waiting: the line is exactly 's
        few = publish.order(boards + mail[:2], 40)
        self.assertEqual(few[:2], [1001, 1000])
        self.assertEqual(len(few), 40)

    def test_small_runs_reserve_a_place_for_the_oldest_one_run_in_four_and_the_normal_line_is_unchanged(self):
        """Limits 1, 2 and 3 have no whole quarter."""
        for n in (1, 2, 3):
            self.db.raw.close()
            self.setUp()
            old = list(range(1, 6))
            for job_id in old:
                self.ready(job_id, 69, age_days=30 - job_id)  # five valid, low-value, old jobs
            served, next_id = {}, 100
            for run in range(1, 41):
                for _ in range(n):
                    self.ready(next_id, 95, age_days=0)
                    next_id += 1
                ids = self.pick(n, hour=run)  # hourly runs on consecutive clock hours
                self.assertEqual(len(ids), n)
                self.publish(ids)
                served.update({job_id: run for job_id in ids if job_id in old and job_id not in served})
                if run % 4:  # no reserved place: the n strongest are published
                    self.assertTrue(all(job_id >= 100 for job_id in ids), (n, run, ids))
            self.assertEqual(sorted(served), old, n)  # every old job was served...
            self.assertEqual([served[j] for j in old], [4, 8, 12, 16, 20], n)  # ...
            self.assertEqual(
                self.db.raw.execute("SELECT COUNT(*) FROM v7_jobs WHERE status='READY' AND id<6").fetchone()[0], 0
            )
        rows = [
            (
                i,
                "ADMIT" if i % 3 else "REVIEW",
                60 + i % 40,
                None,
                datetime.datetime(2026, 9, 1) + datetime.timedelta(minutes=i),
            )
            for i in range(1, 400)
        ]
        for n in (4, 5, 8, 15, 60):
            self.assertEqual(len({tuple(publish.order(rows, n, hour)) for hour in range(8)}), 1, n)
        self.assertEqual(publish.order(rows, 60)[45:], list(range(1, 16)))
        self.assertEqual(publish.order(rows, 0, hour=0), [])

    def test_a_keep_list_role_whose_page_the_audit_trashed_is_published_again_and_nothing_else_is(self):
        """The audit keeps the URL hash of a page it trashes so the role is never published again"""
        from lifeos.jobs import publish
        from lifeos.jobs.identity import url_key

        self.db.insert("v7_ledger_urls", url_hash=publish.SEED_MARKER, source="seed", seen_at=self.NOW)
        for job_id, company, title, page in (
            (1, "Revolut Ltd", "Product Owner (UX)", None),
            (2, "Revolut Ltd", "Product Owner (Crypto)", None),
            (3, "Acme", "Product Owner (UX)", None),
            (4, "Revolut Ltd", "Product Owner (Technical)", "page-4"),
        ):
            self.ready(job_id, 70)
            self.db.raw.execute(
                "UPDATE v7_jobs SET company=?, title=?, status='DUPLICATE', unresolved_reason='in_ledger', notion_page_id=? WHERE id=?",
                (company, title, page, job_id),
            )
            self.db.insert(
                "v7_ledger_urls",
                url_hash=url_key(f"https://boards.example.com/a/{job_id}"),
                source="v7",
                seen_at=self.NOW,
            )
        self.assertEqual(publish.release_kept_in_ledger(self.db), 1)
        states = dict(self.db.raw.execute("SELECT id, status FROM v7_jobs").fetchall())
        self.assertEqual(states, {1: "READY", 2: "DUPLICATE", 3: "DUPLICATE", 4: "DUPLICATE"})
        rows, known = publish._pick(self.db, 10, True, 1)
        self.assertEqual(([r[0] for r in rows], known), ([1], set()))

    def test_a_role_that_is_not_on_the_keep_list_is_still_set_aside_by_its_remembered_url(self):
        from lifeos.jobs import publish
        from lifeos.jobs.identity import url_key

        self.db.insert("v7_ledger_urls", url_hash=publish.SEED_MARKER, source="seed", seen_at=self.NOW)
        self.ready(1, 70)
        self.db.insert(
            "v7_ledger_urls", url_hash=url_key("https://boards.example.com/a/1"), source="v7", seen_at=self.NOW
        )
        rows, known = publish._pick(self.db, 10, True, 1)
        self.assertEqual(([r[0] for r in rows], known), ([1], {1}))

    def test_the_gate_off_keeps_every_ready_job_in_the_line(self):
        self.ready(1, 80, admission="EXCLUDE")  # shadow mode records the decision but does not gate
        self.ready(2, 70)
        self.assertEqual(self.pick(10, gated=False), [2, 1])

    def test_the_real_publish_run_creates_pages_in_priority_order_and_records_each_one(self):
        """The production composition: publish.run -> _pick -> Notion create -> the store writes, over the real SQL."""
        from unittest import mock
        from lifeos.jobs import fit_sync, publish, readback

        self.db.insert(
            "v7_ledger_urls", url_hash=publish.SEED_MARKER, source="seed", seen_at=self.NOW
        )  # the Ledger was read once: no cold-start read
        self.ready(1, 70, age_days=9)
        self.ready(2, 91, age_days=0)
        self.ready(3, 80, age_days=5, admission="REVIEW")
        created = []

        class Client:
            calls = 0
            source = "ledger"

            def __init__(self, environ=None):
                pass

            def call(self, method, path, body=None):
                return {"results": []}

            def create(self, props, blocks):
                created.append(props["Stable Job Key"]["rich_text"][0]["text"]["content"])
                return "page-" + created[-1]

        with (
            mock.patch.object(publish, "Client", Client),
            mock.patch.object(publish.ledger, "verify", return_value=publish.ledger.OK),
            mock.patch.object(publish.store, "connect", return_value=self.db),
            mock.patch.object(publish.store, "ensure_schema"),
            mock.patch.object(fit_sync, "run", return_value={}),
            mock.patch.object(readback, "run", return_value={}),
            mock.patch.object(publish.body, "fill", return_value=0),
            mock.patch.object(publish, "_now", return_value=datetime.datetime(2026, 10, 13, 9, 0)),
        ):
            counts = publish.run(2, True, {"V7_FIT_GATE": "true"})
        self.assertEqual((counts["picked"], counts["created"], counts["failed"]), (2, 2, 0))
        self.assertEqual(counts["picked_not_board"], 2)
        self.assertEqual(created, ["k2", "k1"])
        status = dict(self.db.raw.execute("SELECT id, status FROM v7_jobs").fetchall())
        self.assertEqual(status, {1: "PUBLISHED", 2: "PUBLISHED", 3: "READY"})


class ContradictoryWorkMode(unittest.TestCase):
    """M3 review: a mandatory attendance requirement wins over any remote cue it contradicts"""

    def mode(self, text, where="Remote - US"):
        from lifeos.jobs import lanes

        return lanes.work_mode_evidence(where, "Technical Program Manager", text)

    def test_a_required_attendance_beats_a_remote_place_a_remote_statement_and_a_remote_tag(self):
        self.assertEqual(self.mode("You must work onsite at our Chicago office."), ("onsite", "must work onsite"))
        self.assertEqual(self.mode("This is a hybrid role: 3 days a week in the office."), ("hybrid", "hybrid role"))
        self.assertEqual(
            self.mode("This is a fully remote role. You must work onsite at our Chicago office.", "Chicago, IL"),
            ("onsite", "must work onsite"),
        )
        self.assertEqual(
            self.mode("#LI-Remote You must work onsite at our Chicago office.", "Chicago, IL"),
            ("onsite", "must work onsite"),
        )
        self.assertEqual(
            self.mode("Remote work is not available for this role."), ("onsite", "Remote work is not available")
        )

    def test_a_recruiters_hybrid_or_onsite_tag_beats_a_remote_place(self):
        self.assertEqual(self.mode("Great team. #LI-Hybrid"), ("hybrid", "#LI-Hybrid"))
        self.assertEqual(self.mode("Great team. #LI-Onsite"), ("onsite", "#LI-Onsite"))
        self.assertEqual(self.mode("Fully remote. #LI-Remote", "Chicago, IL"), ("remote", None))

    def test_negated_optional_occasional_and_conditional_attendance_keeps_the_remote_place(self):
        for text in (
            "There is no onsite requirement.",
            "You will be expected to be onsite for quarterly planning.",
            "You will need to work in the office occasionally.",
            "You may need to be onsite at customer sites.",
            "If you live within 50 miles of our Chicago office, you will need to be in the office two days a week.",
            "If you live near Chicago, you must work onsite 2 days a week. Otherwise this role is fully remote.",
            "Our office is not required; we offer onsite 3 days a week for those who want it.",
            "You have the option to work in the office 2 days a week.",
            "This is not a hybrid role.  #li-remote",
        ):
            with self.subTest(text=text):
                self.assertEqual(self.mode(text), ("remote", None))

    def test_the_same_qualifiers_leave_an_unstated_place_presumed_not_verified(self):
        for text in (
            "You will need to work in the office occasionally.",
            "If you are local, you are expected to be onsite 2 days a week.",
        ):
            with self.subTest(text=text):
                self.assertEqual(self.mode(text, "Seattle, WA"), ("unknown", None))

    def test_remote_offered_alongside_hybrid_stays_remote_and_a_hybrid_place_beats_a_remote_claim(self):
        self.assertEqual(self.mode("", "Remote or Hybrid - Chicago, IL"), ("remote", None))
        self.assertEqual(self.mode("This is a fully remote role.", "Hybrid - Austin, TX"), ("hybrid", "Hybrid"))

    def test_a_contradicted_remote_place_is_excluded_by_the_lane_with_the_employers_words(self):
        from lifeos.jobs import lanes

        mode, words = self.mode("You must work onsite at our Chicago office.")
        decision = qualify(US, us(work_mode=mode, work_evidence=words), TODAY)
        self.assertEqual(
            (decision.status, decision.reason), (EXCLUDE, 'not remote: onsite required ("must work onsite")')
        )
        self.assertEqual(lanes.detect_work_mode("Remote - US", "", "Great team. #LI-Hybrid"), "hybrid")
