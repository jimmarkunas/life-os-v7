from tests.sources.test_interview_evidence import *  # noqa: F403,F405


class Conversion(InterviewEvidenceCase):
    """The pursuits Jim named are converted through the page's own adopt / upgrade path"""

    def go(self, owner, title="SH/FT — Technical Program Manager", facts=None, environ=NAMED):
        return Run(
            parents=(("p1", title),),
            facts=facts or {},
            kids={"p1": ()},
            rows=(),
            roster=[],
            records=[],
            environ=environ,
            owner=owner,
        )()

    def test_an_adopt_line_on_a_named_pursuit_queues_its_conversion_with_a_minted_key(self):
        counts, got = self.go(Ownership.ADOPT)
        ((parent, query),) = got["evidence"]
        self.assertEqual(
            (
                parent.company,
                parent.role,
                query.stable_job_key,
                query.confirmed_round,
                query.ordinal,
                query.interview_date,
            ),
            ("SH/FT", "Technical Program Manager", "recruiter-sh-ft-technical-program-manager", True, None, None),
        )
        self.assertEqual(counts["convert"], {"adopt": 1, "upgrade": 0, "awaiting_adopt_line": 0, "migrate": 0})
        self.assertEqual(counts["failed"], 0)

    def test_a_named_page_without_the_adopt_line_is_counted_and_not_written(self):
        counts, got = self.go(Ownership.HUMAN)
        self.assertEqual((got["evidence"], counts["convert"]["awaiting_adopt_line"], counts["failed"]), ([], 1, 0))

    def test_an_adopt_line_converts_any_page_but_a_page_nobody_named_without_one_is_never_touched(self):
        counts, got = self.go(Ownership.ADOPT, title="Gamma — Program Manager")
        self.assertEqual((len(got["evidence"]), counts["convert"]["adopt"]), (1, 1))  # Jim's own line is the opt-in
        counts, got = self.go(Ownership.HUMAN, title="Gamma — Program Manager")
        self.assertEqual(
            (got["evidence"], counts["convert"]),
            ([], {"adopt": 0, "upgrade": 0, "awaiting_adopt_line": 0, "migrate": 0}),
        )

    def test_a_ui3b_page_is_reported_as_waiting_for_its_own_migration_not_upgraded(self):
        counts, got = Run(
            parents=(("p1", "Gamma — Program Manager"),),
            facts={"p1": None},
            kids={"p1": ()},
            rows=(),
            roster=[],
            records=[],
            tops=NOTES_TOP,
        )()
        self.assertEqual((got["evidence"], counts["why"].get("parent_legacy_layout")), ([], 1))

    def test_a_machine_skeleton_page_is_upgraded_not_reported_as_a_gap(self):
        counts, got = self.go(Ownership.MACHINE, title="Alpha — Senior Manager")
        self.assertEqual(
            (len(got["evidence"]), counts["convert"]["upgrade"], counts["why"].get("parent_legacy_layout")),
            (1, 1, None),
        )


class UiThreeBMigration(InterviewEvidenceCase):
    """A named pursuit's UI 3b page is migrated through the page's own refresh (create.refresh(migrate=True))"""

    KEY = "walmart-r-2612137"

    def go(
        self,
        environ={**ENV, "INTERVIEW_TEST_COMPANIES": "Walmart"},
        legacy=True,
        title="Walmart — Senior Manager, Operations and Implementation",
        rows=None,
    ):
        row = {
            **ROW,
            "company": "Walmart",
            "role": "Senior Manager, Operations and Implementation",
            "stable_job_key": self.KEY,
        }
        return Run(
            parents=(("p1", title),),
            facts={"p1": None},
            legacy={"p1": (self.KEY, URL)} if legacy else {},
            kids={"p1": (child(),)},
            rows=rows if rows is not None else (row,),
            roster=[],
            records=[],
            environ=environ,
            tops=NOTES_TOP,
        )()

    def test_a_named_ui3b_page_queues_its_refresh_from_its_own_key_and_request(self):
        counts, got = self.go()
        ((parent, query),) = got["evidence"]
        self.assertEqual(
            (parent.company, query.stable_job_key, query.source, query.ordinal), ("Walmart", self.KEY, URL, 1)
        )
        self.assertEqual(
            (counts["convert"]["migrate"], counts["why"].get("parent_legacy_layout"), counts["failed"]), (1, None, 0)
        )

    def test_a_ui3b_page_nobody_named_a_page_without_a_readable_key_or_a_missing_ledger_row_is_not_migrated(self):
        counts, got = self.go(title="Gamma — Program Manager")
        self.assertEqual(
            (got["evidence"], counts["convert"]["migrate"], counts["why"].get("parent_legacy_layout")), ([], 0, 1)
        )
        counts, got = self.go(legacy=False)
        self.assertEqual(
            (got["evidence"], counts["convert"]["migrate"], counts["why"].get("parent_legacy_layout")), ([], 0, 1)
        )
        counts, got = self.go(rows=())
        self.assertEqual(got["evidence"], [])
        self.assertEqual(counts["failed"], 1)

    def test_the_stage_passes_migrate_only_for_a_named_pursuit(self):
        import inspect

        self.assertIn(
            "migrate=notion.is_legacy_company(environ, parent_query.company)", inspect.getsource(create.apply)
        )

    def regions(self, key_texts, layout=True, urls=(URL,)):
        run = lambda text, link=None: {
            "plain_text": text,
            "text": {"content": text, **({"link": {"url": link}} if link else {})},
        }
        machine = [
            {"id": "fold", "type": "toggle", "toggle": {"rich_text": []}},
            {
                "id": "cp",
                "type": "callout",
                "has_children": False,
                "callout": {"rich_text": [run("Canonical opportunity parent" if layout else "Something else")]},
            },
            {"id": "req", "type": "paragraph", "paragraph": {"rich_text": [run(ev.REQUEST, u) for u in urls]}},
        ]
        lines = [{"id": "m", "type": "paragraph", "paragraph": {"rich_text": [run(notion.MARKERS["opportunity"])]}}]
        nodes = [{"text": t, "children": []} for t in key_texts]
        return machine, lines, nodes

    def read(self, key_texts, **kw):
        machine, lines, nodes = self.regions(key_texts, **kw)
        with (
            patch.object(create, "machine_region", return_value=(machine, lines, [])),
            patch.object(notion, "region_nodes", return_value=nodes),
        ):
            return ev.legacy_facts(object(), "p1", None)

    def test_the_key_is_read_from_the_page_text_and_two_keys_or_another_layout_are_not_guessed(self):
        self.assertEqual(
            self.read(["Job Ledger: row · requisition R-2612137 / Stable Job Key walmart-r-2612137"]), (self.KEY, URL)
        )
        self.assertEqual(self.read(["Stable Job Key a-1", "Stable Job Key b-2"]), (None, URL))
        self.assertEqual(self.read(["no key here"]), (None, URL))
        self.assertIsNone(self.read(["Stable Job Key a-1"], layout=False))
        self.assertEqual(self.read(["Stable Job Key a-1"], urls=(URL, OTHER)), ("a-1", None))


class LegacyRounds(InterviewEvidenceCase):
    def test_a_hand_made_round_title_states_its_number_interviewer_and_date(self):
        child = Child("c1", "p1")
        got = notion.legacy_round({"child_page": {"title": "Interview 1: Pat Example (9/10/26)"}}, child)
        self.assertEqual(
            (got.ordinal, got.interviewer, got.interview_date, got.legacy, got.identity_valid),
            (1, "Pat Example", "2026-09-10", True, None),
        )
        two = notion.legacy_round(
            {"child_page": {"title": "Interview 2: Ann Example + Bo Example (09/14/2026)"}}, child
        )
        self.assertEqual((two.ordinal, two.interview_date), (2, "2026-09-14"))
        for title in ("Notes", "Interview: Pat (9/10/26)", "Interview 1: Pat (13/40/26)", "Interview 1 Pat 9/10/26"):
            self.assertEqual(notion.legacy_round({"child_page": {"title": title}}, child), child, title)

    def test_only_a_named_pursuit_reads_titles_and_the_page_is_shown_not_written(self):
        from lifeos.interview import view

        legacy = Child("c1", "p1", "2026-09-10", "Pat Example", 1, None, True)
        self.assertEqual([(r.ordinal, r.date) for r in view.rounds_of(Scan((legacy,), True))], [(1, "2026-09-10")])
        self.assertEqual(
            view.rounds_of(Scan((Child("c2", "p1", "2026-09-10", "Pat Example", 1),), True)), ()
        )  # the same child without the flag is not a round
        self.assertTrue(notion.is_legacy_company(NAMED, "SH/FT") and notion.is_legacy_company(NAMED, "Alpha Group"))
        self.assertFalse(notion.is_legacy_company(NAMED, "Gamma") or notion.is_legacy_company({}, "SH/FT"))
        self.assertEqual(
            view.stage(
                view.Opportunity(
                    "SH/FT", "TPM", "k", None, None, "none", None, "root", rounds=view.rounds_of(Scan((legacy,), True))
                ),
                "2026-10-21",
            )[0],
            "Interview 1 date passed · outcome not verified",
        )


class LeadCorrelation(InterviewEvidenceCase):
    """Each lead carries its own message and ATS link through the live loop"""

    A = "https://boards.greenhouse.io/alphaco/jobs/1111111"
    B = "https://jobs.lever.co/betaco/22222222-2222-2222-2222-222222222222"
    C = "https://boards.greenhouse.io/gammaco/jobs/3333333"

    def messages(self):
        return [
            outreach(
                role="Alpha Role",
                client="AlphaCo",
                url="https://example.test/m/a",
                received="2026-10-18T10:00:00Z",
                extra=f"Apply: {self.A}",
            ),
            outreach(
                role="Beta Role",
                client="BetaCo",
                url="https://example.test/m/b",
                received="2026-10-19T10:00:00Z",
                extra=f"Apply: {self.B}",
            ),
            outreach(
                role="Gamma Role",
                client="GammaCo",
                url="https://example.test/m/c",
                received="2026-10-20T10:00:00Z",
                extra=f"Apply: {self.C}",
            ),
        ]

    def go(self, records, **extra):
        calls = []
        with patch.object(
            ev,
            "lead_job",
            side_effect=lambda company, role, link, message, now: (
                calls.append((company, role, link, message["url"])) or True
            ),
        ):
            counts, got = Run(parents=(), kids={}, roster=[], records=records, environ=LIVE, writer=Writer(), **extra)()
        return calls, counts, got

    def test_distinct_leads_with_different_ats_links_each_get_exactly_their_own(self):
        calls, counts, got = self.go(self.messages())
        self.assertEqual(
            sorted(calls),
            sorted(
                [
                    ("AlphaCo", "Alpha Role", self.A, "https://example.test/m/a"),
                    ("BetaCo", "Beta Role", self.B, "https://example.test/m/b"),
                    ("GammaCo", "Gamma Role", self.C, "https://example.test/m/c"),
                ]
            ),
        )
        self.assertEqual((counts["lead_jobs"], len(got["evidence"])), (3, 3))
        self.assertEqual(
            sorted(q.source for _, q in got["evidence"]),
            ["https://example.test/m/a", "https://example.test/m/b", "https://example.test/m/c"],
        )

    def test_the_newest_message_in_the_mailbox_does_not_lend_its_link_to_an_older_lead(self):
        newest = outreach(
            role="Delta Role",
            client="DeltaCo",
            url="https://example.test/m/d",
            received="2026-10-21T10:00:00Z",
            extra="https://boards.greenhouse.io/deltaco/jobs/4444444",
        )
        older = self.messages()[0]
        calls, _, _ = self.go([older, newest])
        self.assertIn(("AlphaCo", "Alpha Role", self.A, "https://example.test/m/a"), calls)
        self.assertNotIn(
            ("AlphaCo", "Alpha Role", "https://boards.greenhouse.io/deltaco/jobs/4444444", "https://example.test/m/d"),
            calls,
        )
        self.assertEqual(len([c for c in calls if c[0] == "AlphaCo"]), 1)

    def test_a_linkless_lead_never_borrows_a_link_from_another_message(self):
        linkless = outreach(
            role="Epsilon Role",
            client="EpsilonCo",
            url="https://example.test/m/e",
            received="2026-10-17T10:00:00Z",
            extra=REQ_TEXT,
        )
        writer = Writer()
        with patch.object(ev, "lead_job", return_value=True) as job:
            counts, got = Run(
                parents=(),
                kids={},
                roster=[],
                rows=(),
                records=[linkless, self.messages()[2]],
                environ=LIVE,
                writer=writer,
            )()
        self.assertEqual(job.call_count, 1)  # only the lead that has its own link
        self.assertEqual((len(writer.created), counts["lead_rows"], counts["lead_jobs"]), (1, 1, 1))
        self.assertEqual(writer.created[0]["Apply URL"]["url"], "https://example.test/m/e")

    def test_two_different_links_for_one_company_and_role_are_one_pursuit_and_one_page(self):
        first = outreach(
            role="Alpha Role",
            client="AlphaCo",
            url="https://example.test/m/a1",
            received="2026-10-18T10:00:00Z",
            extra=self.A,
        )
        second = outreach(
            role="Alpha Role",
            client="AlphaCo",
            url="https://example.test/m/a2",
            received="2026-10-19T10:00:00Z",
            extra=self.B,
        )
        calls, counts, got = self.go([first, second])
        self.assertEqual((len(calls), len(got["evidence"]), counts["failed"]), (1, 1, 0))
        self.assertEqual(calls[0][2:], (self.B, "https://example.test/m/a2"))  # the newest message's own link

    def test_leads_stay_off_until_the_second_switch_is_on_even_when_the_writer_is_live(self):
        with patch.object(ev, "lead_job", return_value=True) as job:
            counts, got = Run(
                parents=(),
                kids={},
                roster=[],
                records=self.messages(),
                environ={**ENV, "INTERVIEW_OS_WRITER": "v7"},
                writer=Writer(),
            )()
        self.assertEqual((job.call_count, got["evidence"], counts["lead_jobs"], counts["lead_rows"]), (0, [], 0, 0))
        self.assertEqual(counts["leads"], 3)
        with patch.object(ev, "lead_job", return_value=True) as job:
            counts, got = Run(
                parents=(), kids={}, roster=[], records=self.messages(), environ=ENV, live=False, writer=Writer()
            )()
        self.assertEqual((job.call_count, len(got["evidence"])), (0, 3))  # a dry run plans them and writes none

    def test_the_result_is_counts_only_with_a_ready_page_a_lead_a_conversion_and_a_request_in_one_run(self):
        records = [*self.messages(), mail()]
        counts, _ = Run(records=records, roster=[APPLIED], environ=LIVE, writer=Writer())()
        counts_only(counts)
        text = json.dumps(counts)
        for private in (
            "ExampleCo",
            "AlphaCo",
            "Program Manager",
            "Alpha Role",
            "greenhouse",
            "example.test",
            "Pat Example",
        ):
            self.assertNotIn(private, text)
        self.assertIsInstance(counts["lead_rows"], int)  # the old collision made this the Ledger's own rows


class StageClock(InterviewEvidenceCase):
    """Live run 39551231241: the mail read took minutes, the write stage inherited the clock started before it, and all
    four queued conversions failed.
    """

    def test_the_write_stage_gets_a_clock_started_after_the_mail_has_been_read(self):
        order = []
        real = ev.RunContext.start
        with (
            patch.object(ev.RunContext, "start", side_effect=lambda *a, **k: order.append("clock") or real(*a, **k)),
            patch.object(ev, "read_mail", side_effect=lambda *a, **k: order.append("mail") or ([], 0)),
        ):
            counts, got = Run(records=None, roster=[])()
        self.assertEqual(order, ["clock", "mail", "clock"])
        self.assertEqual(got["context"].timeout_seconds, ev.STAGE_SECONDS)
        self.assertGreater(got["context"].remaining_seconds(), ev.STAGE_SECONDS - 5)
        self.assertEqual(ev.STAGE_SECONDS, 720)


class Window(InterviewEvidenceCase):
    def test_a_longer_mail_window_is_for_a_dry_run_only_and_never_beyond_90_days(self):
        for asked, live, want in (
            ("", False, 14),
            ("60", False, 60),
            ("60", True, 14),
            ("5", False, 14),
            ("500", False, 90),
            ("abc", False, 14),
            ("-3", False, 14),
        ):
            self.assertEqual(ev.window({"INTERVIEW_MAIL_DAYS": asked}, live), want, (asked, live))
        self.assertEqual(ev.window({}, False), 14)


class Pursuits(InterviewEvidenceCase):
    """M1: a verified scheduling request for a V7 pursuit page that has no Applied Ledger row becomes that page's
    Interview 1, Scheduling Pending.
    """

    def test_a_request_for_a_keyed_pursuit_page_is_its_interview_1_scheduling_pending(self):
        counts, got = Run(
            parents=(("p1", "ExampleCo — Program Manager"),), kids={"p1": ()}, roster=[], records=[mail()]
        )()
        ((parent, query),) = got["evidence"]
        self.assertEqual(
            (parent.company, parent.role, query.ordinal, query.interview_date, query.source, query.stable_job_key),
            ("ExampleCo", "Program Manager", 1, None, "https://example.test/thread/9", "exampleco-r-1"),
        )
        self.assertEqual((counts["requests"], counts["pursuit_requests"], counts["failed"]), (0, 1, 0))
        counts_only(counts)

    def test_the_one_request_for_a_lead_page_whose_link_is_the_outreach_becomes_its_interview_1_request(self):
        lead = {"p1": ("recruiter-exampleco-777777", "https://example.test/thread/5")}
        rows = ({**ROW, "stable_job_key": "recruiter-exampleco-777777"},)
        request = mail(body="Please select a time for a call. Requisition 777777.")
        counts, got = Run(facts=lead, rows=rows, roster=[], records=[outreach(extra="Requisition 777777."), request])()
        self.assertEqual((counts["failed"], counts.get("where", {})), (0, {}))
        self.assertEqual(
            [q.source for _, q in got["evidence"]], [request["url"]]
        )  # the refresh links the request on the opportunity
        other = mail(
            subject="Schedule your interview - ExampleCo Program Manager (2)",
            body="Please select a time for a call.",
            url="https://example.test/thread/7",
        )
        counts, _ = Run(
            facts={"p1": ("recruiter-exampleco-777777", other["url"])}, rows=rows, roster=[], records=[other, request]
        )()
        self.assertEqual(counts["where"], {"pursuit_other_request": 1})

    def test_a_request_naming_another_requisition_than_the_pursuits_key_is_a_conflict(self):
        keyed = {"p1": ("recruiter-exampleco-777777", URL)}
        rows = ({**ROW, "stable_job_key": "recruiter-exampleco-777777"},)
        counts, got = Run(
            facts=keyed,
            kids={"p1": ()},
            rows=rows,
            roster=[],
            records=[mail(body="Please select a time for a call. Requisition 999999.")],
        )()
        self.assertEqual(
            (
                [e for e in got["evidence"] if not e[1].refresh_only],
                counts["why"].get("requisition_conflict"),
                counts["where"],
            ),
            ([], 1, {"pursuit_requisition": 1}),
        )
        self.assertEqual([e[1].refresh_only for e in got["evidence"]], [True])
        counts, got = Run(
            facts=keyed,
            kids={"p1": ()},
            rows=rows,
            roster=[],
            records=[mail(body="Please select a time for a call. Requisition 777777.")],
        )()
        self.assertEqual([e[1].refresh_only for e in got["evidence"]], [False])

    def test_the_replay_and_a_second_request_for_a_pursuit_that_already_has_its_round_write_nothing(self):
        same = Run(
            parents=(("p1", "ExampleCo — Program Manager"),),
            facts={"p1": ("exampleco-r-1", "https://example.test/thread/9")},
            kids={"p1": (child(),)},
            roster=[],
            records=[mail()],
        )
        counts, got = same()
        self.assertEqual(
            ([e for e in got["evidence"] if e[1].ordinal is None], counts["failed"]), ([], 0)
        )  # the round exists and names this same message
        other = Run(
            parents=(("p1", "ExampleCo — Program Manager"),), kids={"p1": (child(),)}, roster=[], records=[mail()]
        )  # the page's request link is another message
        counts, got = other()
        self.assertEqual(
            ([e for e in got["evidence"] if e[1].ordinal is None], counts["why"].get("round_identity_incomplete")),
            ([], 1),
        )
        self.assertEqual(counts["where"], {"pursuit_other_request": 1})

    def test_a_request_for_a_page_without_a_key_is_counted_and_never_guessed(self):
        counts, got = Run(
            parents=(("p1", "ExampleCo — Program Manager"),),
            facts={"p1": None},
            kids={"p1": ()},
            roster=[],
            records=[mail()],
            tops=NOTES_TOP,
        )()
        self.assertEqual((got["evidence"], counts["pursuit_requests"]), ([], 0))
        self.assertEqual(sorted(counts["lead_requests"].values()), [1])
        self.assertTrue(all(len(label) == 6 for label in counts["lead_requests"]))  # a short hash, never a name

    def test_a_request_naming_another_company_never_lands_on_this_page(self):
        other = mail(
            subject="Schedule your interview - OtherCo Program Manager",
            body="Please select a time for a call.",
            sender_name="Talent Team",
        )
        counts, got = Run(
            parents=(("p1", "ExampleCo — Program Manager"),), kids={"p1": ()}, roster=[], records=[other]
        )()
        self.assertEqual(([e for e in got["evidence"] if not e[1].refresh_only], counts["pursuit_requests"]), ([], 0))
        self.assertEqual([(e[0].company, e[1].refresh_only) for e in got["evidence"]], [("ExampleCo", True)])

    def test_a_pursuit_that_is_also_an_applied_row_is_one_job_not_two(self):
        counts, got = Run(
            parents=(("p1", "ExampleCo — Program Manager"),), kids={"p1": ()}, roster=[APPLIED], records=[mail()]
        )()
        self.assertEqual((counts["lead_requests"], counts["requests"], counts["why"]), ({}, 1, {}))
        self.assertEqual(len(got["evidence"]), 1)


class Facts(InterviewEvidenceCase):
    def regions(self, request_links, renders=1):
        run = lambda text, link=None: {
            "plain_text": text,
            "text": {"content": text, **({"link": {"url": link}} if link else {})},
        }
        callout = {
            "id": "k",
            "type": "callout",
            "callout": {"rich_text": [run(ev.REQUEST, link) for link in request_links]},
        }
        lines = [{"id": "m", "type": "paragraph", "paragraph": {"rich_text": [run(notion.MARKERS["opportunity"])]}}] + [
            {
                "id": f"r{i}",
                "type": "paragraph",
                "paragraph": {"rich_text": [run("v7-render:1;job=exampleco-r-1;source=0123456789abcdef;page=pending")]},
            }
            for i in range(renders)
        ]
        return [callout], lines

    def read(self, request_links, renders=1):
        with patch.object(create, "machine_region", return_value=(*self.regions(request_links, renders), [])):
            return ev.facts(object(), "p1", None)

    def test_the_page_names_its_job_and_its_one_request_message(self):
        self.assertEqual(self.read([URL]), ("exampleco-r-1", URL))

    def test_no_request_link_two_different_ones_or_two_render_lines_are_not_guessed(self):
        self.assertEqual(self.read([]), ("exampleco-r-1", None))
        self.assertEqual(self.read([URL, OTHER]), ("exampleco-r-1", None))
        self.assertEqual(self.read([URL], renders=2), None)
        self.assertEqual(self.read(["http://example.test/x"]), ("exampleco-r-1", None))


class Registered(InterviewEvidenceCase):
    def test_the_interview_stage_is_this_path_and_the_manual_ones_are_untouched(self):
        with patch.object(ev, "run", return_value={"failed": 0}) as run:
            self.assertEqual(STAGES["interview"](7, False), {"failed": 0})
        run.assert_called_once_with(7, False)
        self.assertEqual(STAGES["interview-acceptance"].target, ("lifeos.interview.acceptance", "run"))
        self.assertEqual(STAGES["interview-probe"].target, ("lifeos.interview.stage", "probe"))


class NetworkContacts(InterviewEvidenceCase):
    """E10: an opportunity's LinkedIn contacts are its job page's own Network Leads (the exact Ledger row linked), read
    only.
    """

    def test_each_requests_job_page_leads_are_carried_and_read_once(self):
        from lifeos.interview.models import ParentQuery, RoundQuery

        reads = []

        def leads(client, pid, limit):
            reads.append((pid, limit))
            return [{"name": "Pat Example", "reason": "Former colleague at ExampleCo"}] if pid == "row-1" else []

        evidence = [
            (ParentQuery("ExampleCo", "Program Manager"), RoundQuery(True, ledger_page_id="row-1")),
            (ParentQuery("ExampleCo", "Program Manager"), RoundQuery(True, ordinal=2, ledger_page_id="row-1")),
            (ParentQuery("Other Co", "Analyst"), RoundQuery(True, ledger_page_id="row-2")),
            (ParentQuery("No Row", "Analyst"), RoundQuery(True)),
        ]
        with patch("lifeos.network.surface.leads_on_page", side_effect=leads):
            out, failed = ev.network_contacts(object(), evidence)
        self.assertFalse(failed)
        self.assertEqual(reads, [("row-1", ev.CONTACTS_SHOWN), ("row-2", ev.CONTACTS_SHOWN)])  # one read per job page
        self.assertEqual(
            [(q.contacts, q.contacts_state) for _, q in out],
            [((("Pat Example", "Former colleague at ExampleCo"),), "linked")] * 2 + [((), "none"), ((), None)],
        )

    def test_an_unreadable_page_is_unreadable_and_flagged_never_none(self):
        from lifeos.interview.models import ParentQuery, RoundQuery
        from lifeos.platform.notion.notion_adapter import NotionError

        evidence = [(ParentQuery("ExampleCo", "Program Manager"), RoundQuery(True, ledger_page_id="row-1"))]
        with patch("lifeos.network.surface.leads_on_page", side_effect=NotionError("X")):
            out, failed = ev.network_contacts(object(), evidence)
        self.assertTrue(failed)
        self.assertEqual((out[0][1].contacts, out[0][1].contacts_state), ((), "unreadable"))

    def test_past_its_own_time_budget_the_rest_are_unreadable_not_none(self):
        from lifeos.interview.models import ParentQuery, RoundQuery

        class Spent:
            def expired(self):
                return True

        evidence = [(ParentQuery("ExampleCo", "Program Manager"), RoundQuery(True, ledger_page_id="row-1"))]
        with patch("lifeos.network.surface.leads_on_page", side_effect=AssertionError("must not read")):
            out, failed = ev.network_contacts(object(), evidence, context=Spent())
        self.assertTrue(failed)
        self.assertEqual(out[0][1].contacts_state, "unreadable")

    def test_an_unverified_ledger_row_never_shows_its_leads(self):
        from lifeos.interview import view
        from lifeos.interview.models import ParentQuery, RoundQuery

        q = RoundQuery(
            True,
            ledger_page_id="row-1",
            stable_job_key="exampleco-pm-1",
            contacts=(("Pat Example", "colleague"),),
            contacts_state="linked",
        )
        with patch.object(view, "ledger_facts", return_value=("mismatch", {})):
            o = view.opportunity(object(), ParentQuery("ExampleCo", "Program Manager"), q, "root")
        self.assertEqual((o.contacts, o.contacts_state), ((), None))
