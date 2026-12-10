from tests.sources.test_interview_evidence import *  # noqa: F403,F405


class SchedulingRequests(InterviewEvidenceCase):
    """E01a: a scheduling request in mail (a person's or an automated one) for a job Jim applied to becomes Interview 1,
    Scheduling Pending.
    """

    def run_with(self, *records, parents=(), **kw):
        return Run(
            parents=parents, facts={} if not parents else None, kids={}, roster=[APPLIED], records=records, **kw
        )()

    def test_an_automated_request_for_an_applied_job_creates_the_pending_interview_1(self):
        counts, got = self.run_with(mail())
        ((parent, query),) = got["evidence"]
        self.assertEqual((parent.company, parent.role), ("ExampleCo", "Program Manager"))
        self.assertEqual(
            (
                query.interview_date,
                query.ordinal,
                query.source,
                query.stable_job_key,
                query.ledger_page_id,
                query.requisition,
            ),
            (None, 1, "https://example.test/thread/9", "exampleco-r-1", "ledger-1", "12345"),
        )
        self.assertEqual((counts["failed"], counts["requests"]), (0, 1))

    def test_a_person_writing_counts_the_same_and_the_newest_request_wins(self):
        newer = mail(
            url="https://example.test/thread/10",
            sender_name="Pat Example",
            sender_address="pat-example",
            markers={"bulk": False, "auto": False, "noreply": False},
        )
        newer["received"] = "2026-10-21T15:00:00Z"
        _, got = self.run_with(newer, mail())
        self.assertEqual([q.source for _, q in got["evidence"]], ["https://example.test/thread/10"])

    def test_rejections_offers_other_companies_and_other_mail_are_not_requests(self):
        for label, message in (
            ("rejection", mail(body="We will not be moving forward. Unfortunately we cannot schedule an interview.")),
            ("offer", mail(body="We are pleased to offer you the role. Schedule a call to discuss.")),
            (
                "other company",
                mail(
                    subject="Schedule your interview - OtherCorp Analyst",
                    body="Select a time.",
                    sender_name="OtherCorp",
                ),
            ),
            ("newsletter", mail(subject="ExampleCo Program Manager jobs this week", body="Ten new roles.")),
        ):
            counts, got = self.run_with(message)
            self.assertEqual((got["evidence"], counts["failed"]), ([], 0), label)

    def test_a_request_with_no_applied_job_is_left_for_the_lead_path(self):
        counts, got = Run(parents=(), kids={}, roster=[], records=[mail()])()
        self.assertEqual((got["evidence"], counts["failed"]), ([], 0))

    def test_two_applied_rows_the_text_cannot_tell_apart_are_ambiguous_and_nothing_is_written(self):
        twin = {**APPLIED, "id": "ledger-2"}
        counts, got = Run(parents=(), kids={}, roster=[APPLIED, twin], records=[mail()])()
        self.assertEqual((got["evidence"], counts["why"], counts["failed"]), ([], {"request_ambiguous": 1}, 1))

    def test_a_requisition_the_apply_url_does_not_carry_blocks_the_link(self):
        counts, got = self.run_with(mail(body="Select a time. Requisition 99999."))
        self.assertEqual((got["evidence"], counts["why"], counts["failed"]), ([], {"requisition_conflict": 1}, 1))

    def test_a_request_for_a_pursuit_jim_retired_never_brings_back_an_active_page(self):
        counts, got = Run(
            parents=(), retired=["ExampleCo — Program Manager"], kids={}, roster=[APPLIED], records=[mail()]
        )()
        self.assertEqual((got["evidence"], counts["failed"], counts["retired_skipped"]), ([], 0, 1))
        counts, got = Run(parents=(), kids={}, roster=[APPLIED], records=[mail()])()
        self.assertEqual((len(got["evidence"]), counts["retired_skipped"]), (1, 0))
        counts, got = Run(
            retired=["ExampleCo — Program Manager"], roster=[APPLIED], records=[mail()], owner=Ownership.HUMAN
        )()
        self.assertEqual(counts["retired_skipped"], 0)

    def test_a_ledger_row_without_a_stable_job_key_is_not_guessed(self):
        counts, got = Run(parents=(), kids={}, roster=[APPLIED], records=[mail()], ledger=Ledger(key=""))()
        self.assertEqual((got["evidence"], counts["why"]), ([], {"job_key_missing": 1}))

    def test_a_job_that_already_has_a_round_is_not_given_interview_1_again(self):
        same = mail(url=URL)
        counts, got = Run(roster=[APPLIED], records=[same])()
        self.assertEqual((len(got["evidence"]), counts["failed"]), (1, 0))
        counts, got = Run(roster=[APPLIED], records=[mail()])()
        self.assertEqual((counts["why"], counts["failed"]), ({"round_identity_incomplete": 1}, 1))
        self.assertEqual(counts["where"], {"applied_row_other_request": 1})
        self.assertEqual([q.source for _, q in got["evidence"]], [URL])

    def test_a_machine_parent_with_no_round_gets_interview_1(self):
        _, got = Run(kids={"p1": ()}, roster=[APPLIED], records=[mail()])()
        self.assertEqual([q.source for _, q in got["evidence"]], ["https://example.test/thread/9"])

    def test_a_page_for_another_job_key_is_a_conflict(self):
        counts, got = Run(facts={"p1": ("exampleco-r-2", URL)}, roster=[APPLIED], records=[mail()])()
        self.assertEqual(counts["why"].get("identity_conflict"), 1)

    def test_unread_mail_is_degraded_and_never_a_quiet_zero(self):
        with patch.object(ev, "read_mail", return_value=([], 1)):
            counts, _ = Run(parents=(), kids={}, roster=[APPLIED], records=None)()
        self.assertEqual((counts["why"], counts["failed"]), ({"mail_unavailable": 1}, 1))

    def test_an_unreadable_ledger_is_degraded(self):
        counts, got = Run(parents=(), kids={}, roster=RuntimeError("down"), records=[mail()])()
        self.assertEqual((got["evidence"], counts["why"], counts["failed"]), ([], {"ledger_unreadable": 1}, 1))


class Leads(InterviewEvidenceCase):
    """E01b: every recruiter outreach that names a role is a lead"""

    def test_a_recruiters_first_message_names_a_client_a_role_and_a_minted_key(self):
        self.assertEqual(
            ev.lead_of(outreach()), ("ExampleCo", "Program Manager", None, None, "https://example.test/thread/5")
        )  # no requisition, no posting: no key, never the role
        company, role, req, key, _ = ev.lead_of(outreach(extra="Requisition 123456."))
        self.assertEqual((req, key), ("123456", "recruiter-exampleco-123456"))
        self.assertEqual(ev.lead_of(outreach(client=""))[0], "Staffing Example Inc")

    def test_no_role_an_automated_sender_or_no_company_is_not_a_lead(self):
        noreply = {
            **outreach(),
            "markers": {"bulk": False, "auto": True, "noreply": True},
            "sender_address": "no-reply.example",
        }
        bulk = {**outreach(), "markers": {"bulk": True, "auto": False, "noreply": False}}
        norole = {
            **outreach(),
            "subject": "Hello",
            "body": "Hi Jim,\n\nI'm a senior recruiter at Staffing Example Inc. Are you open to a call?\n\nPat Example\nSenior Recruiter\nStaffing Example Inc\n",
        }
        for label, message in (("automated", noreply), ("bulk", bulk), ("no role", norole)):
            self.assertIsNone(ev.lead_of(message), label)

    def test_the_first_message_queues_a_parent_with_no_round_and_the_minted_key(self):
        counts, got = Run(parents=(), kids={}, roster=[], rows=(), records=[outreach(extra=REQ_TEXT)])()
        ((parent, query),) = got["evidence"]
        self.assertEqual((parent.company, parent.role), ("ExampleCo", "Program Manager"))
        self.assertEqual(
            (query.stable_job_key, query.source, query.ledger_page_id, query.interview_date),
            (REQ_KEY, "https://example.test/thread/5", None, None),
        )
        self.assertEqual((counts["leads"], counts["failed"]), (1, 0))

    def test_an_existing_active_or_retired_page_or_an_applied_job_is_never_a_second_lead(self):
        for label, run in (
            ("active page", Run(roster=[], records=[outreach()])),
            (
                "retired page",
                Run(parents=(), retired=["ExampleCo — Program Manager"], kids={}, roster=[], records=[outreach()]),
            ),
            ("applied job", Run(parents=(), kids={}, roster=[APPLIED], records=[outreach()])),
        ):
            counts, got = run()
            self.assertEqual(counts["leads"], 0, label)
            self.assertEqual(
                [q.source for _, q in got["evidence"] if q.source == "https://example.test/thread/5"], [], label
            )

    def test_one_job_from_two_messages_is_one_lead_and_a_burst_is_capped_newest_first(self):
        twice = [
            outreach(url="https://example.test/thread/1", received="2026-10-19T10:00:00Z", extra=REQ_TEXT),
            outreach(url="https://example.test/thread/2", received="2026-10-20T10:00:00Z", extra=REQ_TEXT),
        ]
        _, got = Run(parents=(), kids={}, roster=[], rows=(), records=twice)()
        self.assertEqual([q.source for _, q in got["evidence"]], ["https://example.test/thread/2"])
        many = [
            outreach(
                role=f"Role Number {n}",
                client=f"Client{chr(65 + n)} Corp",
                url=f"https://example.test/m/{n}",
                received=f"2026-10-{10 + n}T10:00:00Z",
                extra=f"Requisition 10000{n}.",
            )
            for n in range(8)
        ]
        counts, got = Run(parents=(), kids={}, roster=[], rows=(), records=many)()
        self.assertEqual((counts["leads"], len(got["evidence"])), (8, ev.LEADS_PER_RUN))
        self.assertEqual(
            [q.source for _, q in got["evidence"]][:2], ["https://example.test/m/7", "https://example.test/m/6"]
        )

    def test_an_incomplete_pipeline_scan_creates_no_lead(self):
        run = Run(parents=(), kids={}, roster=[], records=[outreach()])
        with (
            patch.object(notion, "parent_scan", return_value=Scan((), False)),
            patch.object(ev.stage, "run", return_value={"blocked": 0, "why": {}}),
        ):
            counts = ev.run(
                20,
                True,
                environ=ENV,
                client=object(),
                calendar=Calendar(),
                ledger=Ledger(),
                records=run.records,
                ledger_rows=lambda c: [],
            )
        self.assertEqual(counts["leads"], 0)


class LeadRows(InterviewEvidenceCase):
    """E01b: a lead is a Job Ledger row (Visible Lane Recruiter, Admitted, not Applied), written and read back before its
    page, once per Stable Job Key.
    """

    def go(self, writer, live=True, rows=(), extra=None):
        return Run(
            parents=(),
            kids={},
            roster=[],
            rows=rows,
            records=[outreach(extra=REQ_TEXT if extra is None else extra)],
            environ=LIVE if live else ENV,
            writer=writer,
        )()

    def test_a_live_run_writes_the_ledger_row_then_queues_the_page(self):
        writer = Writer()
        counts, got = self.go(writer)
        (row,) = writer.created
        self.assertEqual(
            (
                row["Visible Lane"]["select"]["name"],
                row["Admission Status"]["select"]["name"],
                row["Stable Job Key"]["rich_text"][0]["text"]["content"],
            ),
            ("Recruiter", "Admitted", REQ_KEY),
        )
        self.assertNotIn("Applied", row)
        self.assertEqual((counts["lead_rows"], len(got["evidence"]), counts["failed"]), (1, 1, 0))

    def test_a_dry_run_writes_no_row(self):
        writer = Writer()
        counts, _ = self.go(writer, live=False)
        self.assertEqual((writer.created, counts["lead_rows"], counts["leads"]), ([], 0, 1))

    def test_a_row_that_exists_is_not_created_again_but_its_page_is_still_queued(self):
        writer = Writer(held=1)
        counts, got = self.go(writer)
        self.assertEqual((writer.created, counts["lead_rows"], len(got["evidence"])), ([], 0, 1))

    def test_a_failed_wrong_target_or_unreadable_row_creates_no_page_and_is_degraded(self):
        from tests.jobs.fakes_jobsdb import claim_store

        for label, writer in (
            ("create failed", Writer(fail=True)),
            ("not the Ledger", Writer(target=False)),
            ("read-back differs", Writer(lane="Scale-up")),
        ):
            _db, stop = claim_store()
            self.addCleanup(stop)
            counts, got = self.go(writer)
            self.assertEqual(
                (got["evidence"], counts["why"].get("lead_row_failed"), counts["failed"] > 0), ([], 1, True), label
            )

    def test_two_rows_for_one_key_are_refused(self):
        counts, got = self.go(Writer(held=2))
        self.assertEqual((got["evidence"], counts["why"].get("lead_row_failed")), ([], 1))


class LeadRequisition(InterviewEvidenceCase):
    """a recruiter lead with no posting link creates a Ledger row only from the employer's requisition"""

    def go(self, records, rows=(), writer=None):
        writer = writer or Writer()
        counts, got = Run(parents=(), kids={}, roster=[], rows=rows, records=records, environ=LIVE, writer=writer)()
        return writer, counts, got

    def test_no_requisition_is_review_with_no_row_no_page_and_no_failure(self):
        writer, counts, got = self.go([outreach()])
        self.assertEqual((writer.created, got["evidence"], counts["lead_rows"]), ([], [], 0))
        self.assertEqual((counts["lead_review"], counts["failed"], counts["leads"]), ({"requisition_missing": 1}, 0, 1))

    def test_an_exact_requisition_is_one_row_and_its_replay_writes_nothing_more(self):
        writer, counts, got = self.go([outreach(extra=REQ_TEXT)])
        self.assertEqual(
            (len(writer.created), counts["lead_rows"], [q.stable_job_key for _, q in got["evidence"]]),
            (1, 1, [REQ_KEY]),
        )
        replay, counts, got = self.go([outreach(extra=REQ_TEXT)], writer=Writer(held=1))
        self.assertEqual((replay.created, counts["lead_rows"], len(got["evidence"]), counts["failed"]), ([], 0, 1, 0))

    def test_two_requisitions_at_one_company_are_two_jobs_and_never_merged(self):
        a = outreach(
            role="Alpha Role",
            url="https://example.test/m/1",
            received="2026-10-18T10:00:00Z",
            extra="Requisition 111111.",
        )
        b = outreach(
            role="Beta Role",
            url="https://example.test/m/2",
            received="2026-10-19T10:00:00Z",
            extra="Requisition 222222.",
        )
        writer, counts, got = self.go([a, b])
        self.assertEqual(
            sorted(r["Stable Job Key"]["rich_text"][0]["text"]["content"] for r in writer.created),
            ["recruiter-exampleco-111111", "recruiter-exampleco-222222"],
        )
        same_title = [a, {**b, "subject": a["subject"], "body": a["body"].replace("111111", "222222")}]
        writer, counts, got = self.go(same_title)
        self.assertEqual(
            (writer.created, got["evidence"], counts["lead_review"]), ([], [], {"requisition_ambiguous": 1})
        )

    def test_an_existing_row_holding_the_requisition_key_is_reused_not_created_again(self):
        held = {**ROW, "stable_job_key": REQ_KEY}
        writer, counts, got = self.go([outreach(extra=REQ_TEXT)], rows=(held,), writer=Writer(held=1))
        self.assertEqual(
            (writer.created, [q.stable_job_key for _, q in got["evidence"]], counts["failed"]), ([], [REQ_KEY], 0)
        )

    def test_a_row_for_the_same_title_under_another_key_is_an_identity_conflict_and_nothing_is_written(self):
        writer, counts, got = self.go([outreach(extra=REQ_TEXT)], rows=(ROW,))
        self.assertEqual(
            (writer.created, got["evidence"], counts["why"].get("identity_conflict"), counts["where"]),
            ([], [], 1, {"lead_requisition": 1}),
        )

    def test_an_unreadable_ledger_is_degraded_and_writes_nothing(self):
        writer, counts, got = self.go([outreach(extra=REQ_TEXT)], rows=RuntimeError("down"))
        self.assertEqual(
            (writer.created, got["evidence"], counts["why"].get("ledger_unreadable"), counts["failed"] > 0),
            ([], [], 1, True),
        )

    def test_a_posting_link_still_names_the_job_with_no_requisition(self):
        with patch.object(ev, "lead_job", return_value=True) as job:
            writer, counts, got = self.go([outreach(extra=POSTING)])
        self.assertEqual((job.call_count, writer.created, counts["lead_review"]), (1, [], {}))


class Exceptions(InterviewEvidenceCase):
    """Naming test pursuits never lengthens a live tick's mail read (run 907 hit the 20 minute job limit at 60 days)."""

    NOW = ev.datetime(2026, 10, 21, 12, tzinfo=ev.TZ)

    def test_naming_pursuits_does_not_widen_a_live_or_dry_read_beyond_14_days(self):
        named = {"INTERVIEW_TEST_COMPANIES": "Alpha, Beta"}
        self.assertEqual((ev.window(named, True), ev.window(named, False), ev.window({}, True)), (14, 14, 14))
        self.assertEqual(
            (
                ev.window({**named, "INTERVIEW_MAIL_DAYS": "60"}, False),
                ev.window({**named, "INTERVIEW_MAIL_DAYS": "60"}, True),
            ),
            (60, 14),
        )

    def test_a_linkedin_sender_headline_names_the_employer(self):
        body = "You have a new message\n\nPat Example (Senior Recruiter at Example Corp | Hiring)\n(https://example.test/in/pat)\n\nThis email was intended for Jim (Engineer at Elsewhere)\n"
        self.assertEqual(ev.headline_company({"body": body}), "Example Corp")
        self.assertEqual(
            ev.headline_company({"body": body.replace("Senior Recruiter at Example Corp | Hiring", "Recruiter")}), ""
        )  # the footer describes Jim, never the sender


class LinkLeads(InterviewEvidenceCase):
    """E01b: a recruiter's public posting link is a real job."""

    def message(self, *links):
        return outreach(extra=" ".join(links))

    def test_exactly_one_public_ats_posting_is_the_job_and_its_key_is_the_one_jobs_os_gives_that_link(self):
        from lifeos.jobs import identity

        self.assertEqual(ev.posting_link(self.message(POSTING)), POSTING)
        self.assertEqual(ev.lead_of(self.message(POSTING))[3], identity.url_hash(POSTING))
        for label, links in (
            ("two postings", (POSTING, "https://boards.greenhouse.io/exampleco/jobs/7654321")),
            ("not an ATS", ("https://www.example.com/jobs/1",)),
            ("a listing, not one vacancy", ("https://boards.greenhouse.io/exampleco",)),
            ("no link", ()),
        ):
            self.assertIsNone(ev.posting_link(self.message(*links)), label)
        self.assertIsNone(ev.lead_of(self.message())[3])  # no posting and no requisition: no key

    def test_a_new_lead_job_is_inserted_resolved_in_the_recruiter_lane_at_its_own_link(self):
        cursor = Cursor()
        self.assertTrue(
            ev.lead_job(
                "ExampleCo",
                "Program Manager",
                POSTING,
                outreach(),
                ev.datetime(2026, 10, 21, 12, tzinfo=ev.TZ),
                connect=lambda: cursor,
            )
        )
        insert = next(args for kind, args in cursor.sql if kind == "INSERT")
        update = cursor.sql[-1]
        self.assertIn("RESOLVED", insert)
        self.assertTrue({"Recruiter", "recruiter", "Recruiter outreach"} <= set(insert))
        self.assertEqual((update[0], update[1][0]), ("UPDATE", POSTING))
        again = Cursor(new=False)
        self.assertFalse(
            ev.lead_job(
                "ExampleCo",
                "Program Manager",
                POSTING,
                outreach(),
                ev.datetime(2026, 10, 21, tzinfo=ev.TZ),
                connect=lambda: again,
            )
        )
        self.assertEqual([kind for kind, _ in again.sql if kind == "UPDATE"], ["UPDATE"])

    def test_a_live_run_sends_a_link_lead_to_jobs_os_and_a_linkless_one_to_a_direct_row(self):
        writer = Writer()
        with patch.object(ev, "lead_job", return_value=True) as job:
            counts, got = Run(
                parents=(), kids={}, roster=[], records=[outreach(extra=POSTING)], environ=LIVE, writer=writer
            )()
        self.assertEqual(
            (job.call_count, writer.created, counts["lead_jobs"], counts["lead_rows"], len(got["evidence"])),
            (1, [], 1, 0, 1),
        )
        with patch.object(ev, "lead_job", return_value=True) as job:
            counts, _ = Run(
                parents=(), kids={}, roster=[], rows=(), records=[outreach(extra=REQ_TEXT)], environ=LIVE, writer=writer
            )()
        self.assertEqual((job.call_count, len(writer.created), counts["lead_rows"]), (0, 1, 1))

    def test_a_job_store_failure_is_degraded_and_creates_no_page(self):
        with patch.object(ev, "lead_job", side_effect=RuntimeError("db")):
            counts, got = Run(
                parents=(), kids={}, roster=[], records=[outreach(extra=POSTING)], environ=LIVE, writer=Writer()
            )()
        self.assertEqual((got["evidence"], counts["why"].get("lead_row_failed")), ([], 1))
