from tests.sources.test_interview_evidence import *  # noqa: F403,F405


class SentMailFailure(InterviewEvidenceCase):
    """a thread Gmail says is not found stays unreadable (the page says DEGRADED)"""

    GMAIL_URL = "https://mail.google.com/mail/u/0/#all/18c0ffee12345678"

    @staticmethod
    def gmail(message):
        class G:
            def thread_sent(self, thread):
                raise GmailError(message)

        return G()

    @staticmethod
    def exit_code(counts):
        out, err = io.StringIO(), io.StringIO()
        with (
            patch.dict(run.STAGES, {"interview": lambda limit, live: counts}),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            return run.main(["interview", "--live"]), out.getvalue(), err.getvalue()

    def counts(self, message):
        counts, got = Run(facts={"p1": ("exampleco-r-1", self.GMAIL_URL)}, gmail=self.gmail(message))()
        self.assertEqual(
            [q.sent_mail_state for _, q in got["evidence"]], ["unreadable"]
        )  # the page still reads DEGRADED
        self.assertEqual(counts["why"]["sent_mail_unreadable"], 1)  # and the counts line still says so
        return counts

    def test_gmail_errors_have_their_expected_failure_and_exit_counts(self):
        cases = (
            (
                "GET https://gmail.googleapis.com/gmail/v1/users/me/threads -> HTTP 404 notFound",
                0,
                {"sent_mail_unreadable": 1},
                0,
                True,
            ),
            (
                "GET https://gmail.googleapis.com/gmail/v1/users/me/threads -> HTTP 429 rateLimitExceeded",
                1,
                {},
                1,
                False,
            ),
            ("GET x -> HTTP 503 ", 1, {}, 1, False),
            ("GMAIL_THREAD_INCOMPLETE", 1, {}, 1, False),
            ("POST https://oauth2.googleapis.com/token -> HTTP 400 ", 1, {}, 1, False),
            ("GET x -> HTTP 403 forbidden", 1, {}, 1, False),
        )
        for message, failed, permanent, exit_code, check_output in cases:
            with self.subTest(message=message):
                counts = self.counts(message)
                self.assertEqual((counts["failed"], counts["permanent"]), (failed, permanent), message)
                code, out, err = self.exit_code(counts)
                if check_output:
                    self.assertEqual(
                        (code, out, err),
                        (exit_code, "interview: " + json.dumps(counts, sort_keys=True) + "\n", ""),
                    )
                else:
                    self.assertEqual(code, exit_code, message)

    def test_a_thread_unreadable_for_another_cause_is_failed_twice_then_permanent_and_resets(self):
        """a new unreadable thread fails its first runs"""
        store, flaky = DailyCounts(), "GET https://gmail.googleapis.com/gmail/v1/users/me/threads -> HTTP 503 "
        seen = []
        for run_number in (1, 2, 3, 4):
            counts, _ = Run(
                facts={"p1": ("exampleco-r-1", self.GMAIL_URL)}, gmail=self.gmail(flaky), connect=store, environ=LIVE
            )()
            seen.append((counts["failed"], counts["permanent"], counts["sent_mail_runs"], self.exit_code(counts)[0]))
            self.assertEqual(counts["sent_mail_causes"], {"http_503": 1}, run_number)
        self.assertEqual(
            seen,
            [
                (1, {}, 1, 1),
                (1, {}, 2, 1),
                (0, {"sent_mail_unreadable": 1}, 3, 0),
                (0, {"sent_mail_unreadable": 1}, 4, 0),
            ],
        )

        class Fine:
            def thread_sent(self, thread):
                return []

        counts, _ = Run(facts={"p1": ("exampleco-r-1", self.GMAIL_URL)}, gmail=Fine(), connect=store, environ=LIVE)()
        self.assertEqual((counts["failed"], counts["permanent"], "sent_mail_causes" in counts), (0, {}, False))
        counts, _ = Run(
            facts={"p1": ("exampleco-r-1", self.GMAIL_URL)}, gmail=self.gmail(flaky), connect=store, environ=LIVE
        )()
        self.assertEqual((counts["failed"], counts["sent_mail_runs"]), (1, 1))

    def test_the_cause_is_a_fixed_code_and_carries_no_thread_id_or_message_text(self):
        for message, cause in (
            (
                "GET https://gmail.googleapis.com/gmail/v1/users/me/threads/18c0ffee12345678 -> HTTP 429 rateLimitExceeded",
                "http_429",
            ),
            ("GMAIL_THREAD_INCOMPLETE", "gmail_thread_incomplete"),
            ("a private sentence the error carried", "other"),
        ):
            counts, _ = Run(
                facts={"p1": ("exampleco-r-1", self.GMAIL_URL)}, gmail=self.gmail(message), connect=DailyCounts()
            )()
            self.assertEqual(counts["sent_mail_causes"], {cause: 1}, message)
            printed = json.dumps(counts)
            for private in ("18c0ffee", "private", "sentence", "mail.google.com"):
                self.assertNotIn(private, printed)

    def test_a_dry_run_keeps_no_streak_and_a_store_that_is_down_never_makes_a_thread_permanent(self):
        store, flaky = DailyCounts(), "GET x -> HTTP 503 "
        for _ in range(4):
            counts, _ = Run(
                facts={"p1": ("exampleco-r-1", self.GMAIL_URL)}, gmail=self.gmail(flaky), live=False, connect=store
            )()
            self.assertEqual((counts["failed"], counts["sent_mail_runs"]), (1, 1))
        self.assertEqual(store.rows, {})
        for _ in range(4):
            counts, _ = Run(
                facts={"p1": ("exampleco-r-1", self.GMAIL_URL)},
                gmail=self.gmail(flaky),
                connect=DailyCounts(down=True),
                environ=LIVE,
            )()
            self.assertEqual((counts["failed"], counts["permanent"], counts["streak_store"]), (1, {}, "unavailable"))

    def test_a_missing_thread_is_permanent_at_once_and_two_threads_are_counted_alone(self):
        class Mixed:
            def thread_sent(self, thread):
                raise GmailError("GET x -> HTTP 404 notFound" if thread.startswith("18") else "GET x -> HTTP 503 ")

        urls = (
            "https://mail.google.com/mail/u/0/#all/18c0ffee12345678",
            "https://mail.google.com/mail/u/0/#all/29c0ffee12345678",
        )
        counts, _ = Run(
            parents=(("p1", "ExampleCo — Program Manager"), ("p2", "OtherCo — Analyst")),
            facts={"p1": ("exampleco-r-1", urls[0]), "p2": ("otherco-a-1", urls[1])},
            kids={"p1": (child(),), "p2": (child("c2"),)},
            rows=(
                ROW,
                {
                    **ROW,
                    "page_id": "ledger-2",
                    "company": "OtherCo",
                    "role": "Analyst",
                    "stable_job_key": "otherco-a-1",
                },
            ),
            gmail=Mixed(),
            connect=DailyCounts(),
        )()
        self.assertEqual(
            (counts["failed"], counts["permanent"], counts["sent_mail_causes"]),
            (1, {"sent_mail_unreadable": 1}, {"http_404": 1, "http_503": 1}),
        )

    def test_a_request_for_a_page_jim_wrote_is_counted_on_its_own_and_exits_0(self):
        """`human_page` is a state only Jim changes"""
        counts, _ = Run(stage_counts={"blocked": 1, "blocked_why": {"human_page": 1}, "why": {"human_page": 1}})()
        self.assertEqual((counts["failed"], counts["permanent"]), (0, {"human_page": 1}))
        self.assertEqual(self.exit_code(counts)[0], 0)
        counts, _ = Run(
            stage_counts={
                "blocked": 2,
                "blocked_why": {"human_page": 1, "machine_region_edited": 1},
                "why": {"human_page": 1, "machine_region_edited": 1},
            }
        )()
        self.assertEqual(
            (counts["failed"], counts["permanent"], counts["blocked_why"]),
            (1, {"human_page": 1}, {"human_page": 1, "machine_region_edited": 1}),
        )

    def test_a_blocked_page_still_counts_as_failed(self):
        """A page whose structure is not recognisable (machine_region_edited) shows nothing on the page or card (only the
        log's counts), so it stays a failure.
        """
        counts, _ = Run(stage_counts={"blocked": 1, "why": {"machine_region_edited": 1}})()
        self.assertEqual((counts["failed"], counts["permanent"]), (1, {}))

    def test_a_repaired_page_is_counted_on_its_own_and_exits_0(self):
        counts, _ = Run(
            stage_counts={"blocked": 0, "repaired_edits": 2, "why": {"round_rescheduled": 1, "parent_refreshed": 1}}
        )()
        self.assertEqual((counts["failed"], counts["repaired_edits"]), (0, 2))
        self.assertEqual(self.exit_code(counts)[0], 0)


class Ordinal(InterviewEvidenceCase):
    def test_only_an_explicit_single_round_number_counts(self):
        for title, want in (
            ("ExampleCo Interview 2", 2),
            ("Round 3 - ExampleCo", 3),
            ("ExampleCo 2nd interview", 2),
            ("ExampleCo interview", None),
            ("Interview 2 and Round 3", None),
            ("Interview 2026", None),
            ("", None),
            (None, None),
        ):
            self.assertEqual(ev.ordinal(title), want, title)


class Refresh(InterviewEvidenceCase):
    def test_an_existing_scheduling_pending_page_is_refreshed_from_its_own_facts(self):
        counts, got = Run()()
        ((parent, query),) = got["evidence"]
        self.assertEqual((parent.company, parent.role), ("ExampleCo", "Program Manager"))
        self.assertEqual(
            (query.interview_date, query.ordinal, query.source, query.stable_job_key, query.ledger_page_id),
            (None, 1, URL, "exampleco-r-1", "ledger-1"),
        )
        self.assertEqual(counts["failed"], 0)

    def test_a_dated_round_keeps_the_job_and_the_request_the_progression_drops(self):
        _, got = Run(kids={"p1": (child("c2", "2026-10-01", "Pat Example", 2),)})()
        ((_, query),) = got["evidence"]
        self.assertEqual(
            (query.interview_date, query.interviewer, query.ordinal, query.stable_job_key, query.source),
            ("2026-10-01", "Pat Example", 2, "exampleco-r-1", URL),
        )

    def test_nothing_is_written_without_jims_switch(self):
        self.assertFalse(Run()()[1]["live"])
        self.assertFalse(Run(environ={**ENV, "INTERVIEW_OS_WRITER": "on"})()[1]["live"])
        self.assertTrue(Run(environ={**ENV, "INTERVIEW_OS_WRITER": "v7"})()[1]["live"])
        self.assertFalse(Run(environ={**ENV, "INTERVIEW_OS_WRITER": "v7"}, live=False)()[1]["live"])

    def test_wrong_or_missing_evidence_fails_that_page_visibly_and_writes_nothing(self):
        for label, run in (
            ("no request message", Run(facts={"p1": ("exampleco-r-1", None)})),
            ("ledger has another job", Run(rows=({**ROW, "stable_job_key": "exampleco-r-9"},))),
            ("ledger empty", Run(rows=())),
            ("page names no job", Run(facts={"p1": (None, URL)})),
        ):
            counts, got = run()
            self.assertEqual(got["evidence"], [], label)
            self.assertEqual(counts["failed"], 1, label)

    def test_a_ui3b_page_waiting_for_migration_is_degraded_not_a_quiet_success(self):
        counts, got = Run(facts={"p1": None}, tops=NOTES_TOP)()
        self.assertEqual((got["evidence"], counts["failed"], counts["why"]), ([], 1, {"parent_legacy_layout": 1}))

    def test_one_gap_does_not_stop_another_valid_page(self):
        run = Run(
            parents=(("p1", "ExampleCo — Program Manager"), ("p2", "OtherCo — Analyst")),
            facts={"p1": ("exampleco-r-1", URL), "p2": ("otherco-r-1", None)},
            kids={"p1": (child(),), "p2": (child("c9"),)},
            rows=(
                ROW,
                {
                    **ROW,
                    "page_id": "ledger-2",
                    "company": "OtherCo",
                    "role": "Analyst",
                    "stable_job_key": "otherco-r-1",
                },
            ),
        )
        counts, got = run()
        self.assertEqual([p.company for p, _ in got["evidence"]], ["ExampleCo"])
        self.assertEqual(counts["failed"], 1)


class CalendarRounds(InterviewEvidenceCase):
    def test_an_event_that_states_its_round_adds_that_round_before_the_refresh(self):
        counts, got = Run(calendar=Calendar(event("ExampleCo Program Manager Interview 2")))()
        (_, new), (_, refresh) = got["evidence"]
        self.assertEqual(
            (new.interview_date, new.ordinal, new.interviewer, new.stable_job_key, new.source),
            ("2026-10-28", 2, None, "exampleco-r-1", URL),
        )
        self.assertEqual((refresh.interview_date, refresh.ordinal), (None, 1))
        self.assertEqual(counts["failed"], 0)

    def test_an_event_without_a_round_number_is_incomplete_and_never_numbered_from_the_pages(self):
        counts, got = Run(
            kids={"p1": (child("c1", "2026-10-01", "Pat Example", 1),)},
            calendar=Calendar(event("ExampleCo Program Manager Interview")),
        )()
        self.assertEqual(len(got["evidence"]), 1)  # only the refresh of the existing page
        self.assertEqual((counts["why"], counts["failed"]), ({"round_identity_incomplete": 1}, 1))
        self.assertEqual(counts["where"], {"calendar_event_no_ordinal": 1})

    def test_an_invite_for_the_pending_interview_1_dates_that_same_page(self):
        for title in ("ExampleCo Program Manager Interview", "ExampleCo Program Manager Interview 1"):
            counts, got = Run(calendar=Calendar(event(title)))()
            (_, confirm), (_, refresh) = got["evidence"]
            self.assertEqual(
                (confirm.explicit_child_page_id, confirm.interview_date, confirm.ordinal, confirm.stable_job_key),
                ("c1", "2026-10-28", 1, "exampleco-r-1"),
                title,
            )
            self.assertEqual((refresh.interview_date, counts["failed"]), (None, 0), title)

    def test_a_confirm_carries_the_events_reference_never_its_id(self):
        _, got = Run(calendar=Calendar(event("ExampleCo Program Manager Interview")))()
        confirm = got["evidence"][0][1]
        self.assertEqual(confirm.calendar_ref, ev.reference("ExampleCo Program Manager Interview"))
        self.assertNotIn("ExampleCo", confirm.calendar_ref)

    def moved(self, *events, recorded=None):
        dated = {"p1": (child("c2", "2026-10-21", None, 1),)}
        with patch.object(
            create,
            "round_calendar",
            return_value=recorded or (ev.reference("ExampleCo Program Manager Interview"), False),
        ):
            return Run(kids=dated, calendar=Calendar(*events))()

    def test_the_same_event_at_a_new_time_reschedules_its_own_round(self):
        counts, got = self.moved(event("ExampleCo Program Manager Interview"))
        (_, move), _ = got["evidence"]
        self.assertEqual(
            (move.explicit_child_page_id, move.interview_date, move.ordinal, move.cancelled, counts["failed"]),
            ("c2", "2026-10-28", 1, False, 0),
        )

    def test_another_event_at_a_new_time_never_moves_a_round(self):
        counts, got = self.moved(event("ExampleCo Program Manager Interview 1"), recorded=("ffffffffffff", False))
        self.assertEqual((len(got["evidence"]), counts["why"]), (1, {"round_conflict": 1}))

    def test_a_cancelled_event_cancels_only_the_round_that_recorded_it(self):
        gone = {
            **event("ExampleCo Program Manager Interview", start="2026-10-21T10:00:00-05:00"),
            "status": "cancelled",
        }
        counts, got = self.moved(gone)
        (_, cancel), _ = got["evidence"]
        self.assertEqual(
            (cancel.explicit_child_page_id, cancel.interview_date, cancel.cancelled, counts["failed"]),
            ("c2", "2026-10-21", True, 0),
        )
        counts, got = self.moved(gone, recorded=("ffffffffffff", False))
        self.assertEqual((len(got["evidence"]), counts["failed"]), (1, 0))  # someone else's cancelled event: nothing
        counts, got = self.moved(gone, recorded=(ev.reference("ExampleCo Program Manager Interview"), True))
        self.assertEqual(len(got["evidence"]), 1)  # already cancelled: no second write queued

    def test_two_accepted_times_for_one_pending_round_choose_neither(self):
        counts, got = Run(
            calendar=Calendar(
                event("ExampleCo Program Manager Interview"),
                event("ExampleCo Program Manager Interview", start="2026-10-30T10:00:00-05:00"),
            )
        )()
        self.assertEqual(len(got["evidence"]), 1)  # only the refresh
        self.assertEqual(
            (counts["why"], counts["where"], counts["failed"]),
            ({"calendar_event_ambiguous": 1}, {"calendar_event_pending_round": 1}, 1),
        )

    def test_an_unnumbered_event_for_a_round_page_that_exists_adds_nothing_and_is_not_a_failure(self):
        counts, got = Run(
            kids={"p1": (child("c2", "2026-10-28", "Pat Example", 2),)},
            calendar=Calendar(event("ExampleCo Program Manager Interview")),
        )()
        self.assertEqual((len(got["evidence"]), counts["failed"], counts["why"]), (1, 0, {}))

    def test_an_unreadable_round_list_is_reported_before_any_number_is_looked_for(self):
        counts, _ = Run(complete=False, calendar=Calendar(event("ExampleCo Program Manager Interview")))()
        self.assertIn("child_scan_incomplete", counts["why"])
        self.assertNotIn("round_identity_incomplete", counts["why"])

    def test_the_same_round_number_on_another_date_conflicts_and_creates_nothing(self):
        counts, got = Run(
            kids={"p1": (child("c2", "2026-10-01", "Pat Example", 2),)},
            calendar=Calendar(event("ExampleCo Program Manager Interview 2")),
        )()
        self.assertEqual(len(got["evidence"]), 1)
        self.assertEqual((counts["why"], counts["failed"]), ({"round_conflict": 1}, 1))

    def test_an_event_for_a_round_page_that_exists_adds_nothing(self):
        counts, got = Run(
            kids={"p1": (child("c2", "2026-10-28", None, 2),)},
            calendar=Calendar(event("ExampleCo Program Manager Interview 2")),
        )()
        self.assertEqual((len(got["evidence"]), counts["failed"]), (1, 0))

    def test_events_that_are_not_interviews_or_not_this_job_or_not_accepted_are_ignored(self):
        declined = event(
            "ExampleCo Program Manager Interview 3", attendees=[{"self": True, "responseStatus": "declined"}]
        )
        cancelled = {**event("ExampleCo Program Manager Interview 4"), "status": "cancelled"}
        counts, got = Run(
            calendar=Calendar(
                event("ExampleCo Program Manager recruiter screen call"),
                event("Unrelated Corp Interview 2"),
                declined,
                cancelled,
            )
        )()
        self.assertEqual((len(got["evidence"]), counts["failed"], counts["why"]), (1, 0, {}))

    def test_an_unreadable_calendar_is_reported_and_the_refresh_still_runs(self):
        class Broken:
            def list_events(self, *_):
                raise RuntimeError("down")

            def request(self, *_):
                raise RuntimeError("down")

        counts, got = Run(calendar=Broken())()
        self.assertEqual((len(got["evidence"]), counts["why"], counts["failed"]), (1, {"calendar_unavailable": 1}, 1))
