from tests.jobs.test_publish import *  # noqa: F403,F405
from tests.jobs.test_lanes import *  # noqa: F403,F405
from tests.jobs.test_tick import *  # noqa: F403,F405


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


class SideBySide(unittest.TestCase):
    """consecutive independent stages run as threads of the one process when TICK_CONCURRENCY=on"""

    def gate(self):
        import threading

        state = {"now": 0, "max": 0, "lock": threading.Lock(), "log": []}

        def stage(name, pause=0.05, error=None, result=0):
            def run(limit, live):
                import time

                with state["lock"]:
                    state["now"] += 1
                    state["max"] = max(state["max"], state["now"])
                    state["log"].append(("start", name))
                try:
                    time.sleep(pause)
                    if error:
                        raise error
                    return result
                finally:
                    with state["lock"]:
                        state["now"] -= 1
                        state["log"].append(("end", name))

            return run

        return state, stage

    def run_tick(self, plan, stages, **conc):
        import io
        from contextlib import redirect_stderr, redirect_stdout

        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            result = tick.tick(
                False,
                plan=plan,
                stages=stages,
                concurrency={"caps": {"linkedin": 1, "tinyfish": 1, "ats": 8}, "parallel": 4, **conc},
            )
        return result, out.getvalue()

    def test_concurrency_is_always_on_and_a_bad_cap_falls_back_to_the_safe_default(self):
        """approval 5: the TICK_CONCURRENCY switch is gone"""
        for environ in ({}, {"TICK_CONCURRENCY": "off"}, {"TICK_CONCURRENCY": ""}):
            self.assertEqual(
                tick.concurrency_from_env(environ),
                {"caps": {"linkedin": 1, "tinyfish": 1, "jobright": 1, "dice": 1, "ats": 8}, "parallel": 4},
                environ,
            )
        odd = tick.concurrency_from_env(
            {
                "TICK_CAP_LINKEDIN": "0",
                "TICK_CAP_TINYFISH": "99",
                "TICK_CAP_ATS": "x",
                "TICK_CAP_DICE": "3",
                "TICK_MAX_PARALLEL": "2",
            }
        )
        self.assertEqual(
            (
                odd["caps"]["linkedin"],
                odd["caps"]["tinyfish"],
                odd["caps"]["ats"],
                odd["caps"]["dice"],
                odd["parallel"],
            ),
            (1, 1, 8, 3, 2),
        )  # junk never raises a cap

    def test_stages_of_one_group_run_side_by_side_and_a_service_cap_of_one_keeps_two_stages_in_turn(self):
        state, stage = self.gate()
        plan = (
            Step("a", 20, group="G", providers=("jobright",)),
            Step("b", 20, group="G", providers=("dice",)),
            Step("c", 20, group="G", providers=("ats",)),
        )
        result, _ = self.run_tick(plan, {n: stage(n) for n in "abc"}, caps={"jobright": 1, "dice": 1, "ats": 8})
        self.assertEqual((result, state["max"]), ({"a": "ok", "b": "ok", "c": "ok"}, 3))
        state, stage = self.gate()
        plan = (
            Step("a", 20, group="G", providers=("linkedin",)),
            Step("b", 20, group="G", providers=("linkedin",)),
            Step("c", 20, group="G"),
        )
        result, _ = self.run_tick(plan, {n: stage(n) for n in "abc"})
        self.assertEqual(
            (result, state["max"]), ({"a": "ok", "b": "ok", "c": "ok"}, 2)
        )  # a and b share LinkedIn (cap 1): never both

    def test_an_early_step_starts_with_the_run_overlaps_the_fast_path_and_is_done_before_what_followed_its_group(self):
        """`boards` starts at the beginning in its own thread"""
        import threading

        log, lock = [], threading.Lock()
        seen = {
            "fast_done": threading.Event(),
            "boards_started": threading.Event(),
            "boards_saw_fast": [],
            "fast_saw_boards": [],
        }

        def note(event, name):
            with lock:
                log.append((event, name))

        def fast(limit, live):
            note("start", "fast")
            seen["fast_saw_boards"].append(seen["boards_started"].wait(5))
            seen["fast_done"].set()
            note("end", "fast")
            return 0

        def boards(limit, live):
            note("start", "boards")
            seen["boards_started"].set()
            seen["boards_saw_fast"].append(seen["fast_done"].wait(5))
            note("end", "boards")
            return {"ok": 1}

        def other(limit, live):
            note("start", "other")
            note("end", "other")
            return 0

        def after(limit, live):
            note("start", "after")
            note("end", "after")
            return 0

        plan = (
            Step("fast", 20),
            Step("boards", 20, bulk=True, group="B", providers=("ats",), early=True),
            Step("other", 20, bulk=True, group="B", providers=("ats",)),
            Step("after", 20),
        )
        result, _ = self.run_tick(plan, {"fast": fast, "boards": boards, "other": other, "after": after})
        self.assertEqual(
            result, {"fast": "ok", "boards": "ok", "other": "ok", "after": "ok"}
        )  # the same results, in plan order
        self.assertEqual(
            (seen["boards_saw_fast"], seen["fast_saw_boards"]), ([True], [True])
        )  # each was running while the other ran: they overlap
        self.assertLess(
            log.index(("start", "boards")), log.index(("end", "fast"))
        )  # it started before the fast path ended
        self.assertLess(log.index(("end", "boards")), log.index(("start", "after")))
        self.assertLess(
            log.index(("start", "other")), log.index(("start", "after"))
        )  # and the rest of the group still runs before it

    def test_an_early_step_keeps_its_own_outcome_timings_and_budget_and_a_failure_is_one_red_stage(self):
        for error, expected in ((None, "ok"), (RuntimeError("x"), "failed")):

            def boards(limit, live, error=error):
                if error:
                    raise error
                return {"ok": 1}

            plan = (
                Step("fast", 20),
                Step("boards", 20, bulk=True, group="B", providers=("ats",), early=True),
                Step("after", 20),
            )
            seen = []
            result, _ = self.run_tick(
                plan,
                {
                    "fast": lambda limit, live: 0,
                    "boards": boards,
                    "after": lambda limit, live, seen=seen: seen.append(limit) or 0,
                },
            )
            self.assertEqual(
                result, {"fast": "ok", "boards": expected, "after": "ok"}
            )  # a failing early step never stops the next stage
            self.assertEqual(seen, [40])

    def test_an_early_step_with_until_overlaps_the_fast_path_and_is_waited_for_just_before_the_step_it_names(self):
        import threading

        log, lock, gate = [], threading.Lock(), threading.Event()

        def note(event, name):
            with lock:
                log.append((event, name))

        def slow(limit, live):
            note("start", "slow")
            gate.wait(5)
            note("end", "slow")
            return {"ok": 1}

        def publish(limit, live):
            note("start", "publish")
            gate.set()  # the slow early step only ends after publish has started: they overlap
            note("end", "publish")
            return 0

        def enrich(limit, live):
            note("start", "enrich")
            return 0

        plan = (
            Step("slow", 20, group="A", providers=("ats",), early=True, until="enrich"),
            Step("quick", 20, group="A"),
            Step("publish", 20),
            Step("enrich", 20),
        )
        stages = {"slow": slow, "quick": lambda limit, live: 0, "publish": publish, "enrich": enrich}
        result, _ = self.run_tick(plan, stages)
        self.assertEqual(result, {"slow": "ok", "quick": "ok", "publish": "ok", "enrich": "ok"})
        self.assertLess(log.index(("start", "publish")), log.index(("end", "slow")))  # publish no longer waits for it
        self.assertLess(log.index(("end", "slow")), log.index(("start", "enrich")))  # enrich always does

    def test_boards_tick_overlaps_publish_but_enrich_and_every_other_stage_keeps_its_place(self):
        """Jim, Nov 28 2026: publish may start before boards-tick ends; enrich waits for it. The drain pass publishes later."""
        names = [s.name for s in tick.PLAN]
        step = next(s for s in tick.PLAN if s.name == "boards-tick")
        self.assertEqual((step.early, step.until, step.group), (True, "enrich", "A"))
        self.assertLess(names.index("boards-tick"), names.index("audit-ready"))
        self.assertLess(names.index("publish"), names.index("enrich"))
        self.assertLess(
            names.index("finalize"), names.index("drain-publish")
        )  # the drain pass still publishes what it left
        self.assertEqual(
            names,
            [
                "canon-rules-drift",
                "resolve-jobright",
                "resolve-linkedin",
                "linkedin-search",
                "resolve-dice",
                "web",
                "boards-tick",
                "audit-ready",
                "publish",
                "enrich",
                "fit",
                "audit-fresh",
                "publish-fresh",
                "audit",
                "expire-holds",
                "finalize",
                "web-scale-up",
                "web-titlewatch",
                "discover-jobs",
                "sponsors",
                "boards-backfill",
                "agent-rules-groom",
                "drain-audit-ready",
                "drain-publish",
                "drain-enrich",
                "drain-fit",
            ],
        )  # the stage order, before and after: unchanged; only when boards-tick is waited for changed

    def test_an_until_step_that_is_never_reached_is_still_joined_at_the_end_of_the_run(self):
        plan = (Step("slow", 20, group="A", early=True, until="gone"), Step("quick", 20, group="A"), Step("last", 20))
        result, _ = self.run_tick(plan, {n: (lambda limit, live: 0) for n in ("slow", "quick", "last")})
        self.assertEqual(result, {"slow": "ok", "quick": "ok", "last": "ok"})

    def test_early_changes_nothing_when_concurrency_is_off_and_the_real_plan_has_one_early_step(self):
        calls = []
        plan = (Step("fast", 20), Step("boards", 20, bulk=True, group="B", early=True), Step("after", 20))
        stages = {n: (lambda limit, live, n=n: calls.append(n) or 0) for n in ("fast", "boards", "after")}
        tick.tick(False, plan=plan, stages=stages)  # concurrency=None: the old sequential order
        self.assertEqual(calls, ["fast", "boards", "after"])
        self.assertEqual([s.name for s in tick.PLAN if s.early], ["boards-tick", "web-titlewatch", "discover-jobs"])

    def test_the_stage_thread_limit_is_honoured(self):
        state, stage = self.gate()
        plan = tuple(Step(n, 20, group="G") for n in "abcd")
        self.run_tick(plan, {n: stage(n) for n in "abcd"}, parallel=2)
        self.assertEqual(state["max"], 2)

    def test_a_stage_that_fails_is_one_red_stage_and_the_others_finish(self):
        state, stage = self.gate()
        plan = (Step("a", 20, group="G"), Step("b", 20, group="G"), Step("c", 20, group="G"))
        result, out = self.run_tick(plan, {"a": stage("a", error=RuntimeError("x")), "b": stage("b"), "c": stage("c")})
        self.assertEqual(result, {"a": "failed", "b": "ok", "c": "ok"})
        self.assertEqual(
            sorted(line.split(":")[0] for line in out.splitlines() if line.startswith("stage ")),
            ["stage a", "stage b", "stage c"],
        )

    def test_a_stage_over_its_own_budget_is_stopped_and_counted_while_the_others_carry_on(self):
        import time

        state, stage = self.gate()

        def stuck(limit, live):
            while True:
                time.sleep(0.01)

        plan = (Step("slow", 1, group="G"), Step("b", 20, group="G"))
        began = time.monotonic()
        result, _ = self.run_tick(plan, {"slow": stuck, "b": stage("b", pause=0.1)})
        self.assertEqual(result, {"slow": "timeout", "b": "ok"})
        self.assertLess(time.monotonic() - began, 5)

    def test_the_results_equal_a_sequential_run_and_the_order_between_groups_and_plain_steps_is_kept(self):
        state, stage = self.gate()
        plan = (
            Step("a1", 20, group="A"),
            Step("a2", 20, group="A"),
            Step("plain", 20),
            Step("b1", 20, group="B"),
            Step("b2", 20, group="B"),
        )
        stages = {n: stage(n, result=0) for n in ("a1", "a2", "plain", "b1", "b2")}
        concurrent, _ = self.run_tick(plan, stages)
        import io
        from contextlib import redirect_stdout

        with redirect_stdout(io.StringIO()):
            sequential = tick.tick(False, plan=plan, stages=stages)
        self.assertEqual(concurrent, sequential)
        self.assertEqual(
            list(concurrent), ["a1", "a2", "plain", "b1", "b2"]
        )  # plan order, whatever order they finished in
        first = state["log"][:10]
        starts = [n for kind, n in first if kind == "start"]
        self.assertEqual(starts[2], "plain")  # plain starts only after both A stages ended
        self.assertTrue({("end", "a1"), ("end", "a2")} <= set(first[:5]))

    def test_a_bulk_group_stage_is_skipped_when_the_run_has_no_time_left(self):
        state, stage = self.gate()
        plan = (Step("b1", 20, bulk=True, group="B"), Step("b2", 20, bulk=True, group="B"))
        import io
        from contextlib import redirect_stdout

        with redirect_stdout(io.StringIO()):
            result = tick.tick(
                False,
                plan=plan,
                stages={"b1": stage("b1"), "b2": stage("b2")},
                budget=30,
                concurrency={"caps": {}, "parallel": 4},
            )
        self.assertEqual(result, {"b1": "skipped", "b2": "skipped"})

    def test_off_means_the_old_sequential_path_even_for_grouped_steps(self):
        state, stage = self.gate()
        plan = (Step("a", 20, group="G"), Step("b", 20, group="G"))
        import io
        from contextlib import redirect_stdout

        with redirect_stdout(io.StringIO()):
            tick.tick(False, plan=plan, stages={"a": stage("a"), "b": stage("b")})
        self.assertEqual(state["max"], 1)

    def test_the_real_plan_groups_only_the_independent_stages_and_keeps_publish_after_the_inputs(self):
        names = [s.name for s in tick.PLAN]
        group = lambda g: [s.name for s in tick.PLAN if s.group == g]  # noqa: E731
        self.assertEqual({s.group for s in tick.PLAN} - {""}, {"A", "B"})
        caps = tick.concurrency_from_env({})["caps"]
        self.assertEqual(
            {p for s in tick.PLAN for p in s.providers} - set(caps), set()
        )  # every outside service a step names has a cap
        for g in ("A", "B"):  # a group is one unbroken run of the plan
            where = [names.index(n) for n in group(g)]
            self.assertEqual(where, list(range(where[0], where[0] + len(where))))
        for name in (
            "audit-ready",
            "publish",
            "enrich",
            "fit",
            "publish-fresh",
            "audit",
            "finalize",
            "agent-rules-groom",
            "drain-publish",
            "drain-enrich",
            "drain-fit",
        ):
            self.assertEqual(next(s for s in tick.PLAN if s.name == name).group, "")
        self.assertEqual(next(s for s in tick.PLAN if s.name == "discover-jobs").providers, ("tinyfish", "linkedin"))
        for pair in (("resolve-linkedin", "linkedin-search"),):
            self.assertTrue(all("linkedin" in next(s for s in tick.PLAN if s.name == n).providers for n in pair))
