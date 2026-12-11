from tests.interview.test_ui3c import *  # noqa: F403,F405
from tests.hiring.test_hiring import *  # noqa: F403,F405
from tests.edge.ticker.test_ticker import clock


class Layout(unittest.TestCase):
    def test_both_pages_are_the_approved_trees(self):
        current = opportunity(
            (view.Round("r1", 1, None, None),),
            compensation="$90/hr",
            work_mode="Remote",
            apply_url="https://jobs.example.com/1",
        )
        self.assertEqual(notion.outline(notion.as_nodes(template.opportunity_page(current, TODAY))), UI3C)
        self.assertEqual(
            notion.outline(notion.as_nodes(template.round_page(current, RoundQuery(True, None, None, 1), "p", "id"))),
            UI4,
        )

    def test_staged_writes_respect_notion_nesting_and_read_back_identical(self):
        client, page_id = written(opportunity(compensation="$90/hr"))
        self.assertEqual(
            notion.outline(notion.read_tree(client, page_id, [500]))[:-1], UI3C
        )  # + the Interview 1 child page
        self.assertNotIn("PLACEHOLDER", str(client.blocks))
        round_id = notion.write_tree(
            client,
            page_id,
            template.round_page(opportunity(), RoundQuery(True, None, None, 1), page_id, "id"),
            title="Interview 1",
        )
        self.assertEqual(notion.outline(notion.read_tree(client, round_id, [500])), UI4)
        self.assertEqual(
            [b["type"] for b in client.blocks[round_id]], ["toggle", "callout", "column_list"]
        )  # no empty placeholder left
        self.assertIsNotNone(notion.protected_snapshot(client, round_id))

    def test_new_pages_are_created_from_the_full_width_template_then_filled(self):
        client = Sim()
        blocks = create.rendered(opportunity(), tail=None)[0]
        page_id = notion.write_tree(
            client, "active", blocks, title="ExampleCo — Program Manager", template=notion.FULL_WIDTH
        )
        self.assertEqual(client.posts[-1]["template"], {"type": "template_id", "template_id": notion.FULL_WIDTH})
        self.assertNotIn("children", client.posts[-1])  # Notion takes no children with a template
        self.assertEqual(notion.outline(notion.read_tree(client, page_id, [500])), UI3C)
        self.assertEqual(create.finalize(client, page_id, opportunity(), blocks), "readback_ok")

    def test_a_template_that_leaves_an_empty_paragraph_on_top_does_not_break_the_page(self):
        """The 8 PM run: Notion's Full Width template left an empty first paragraph, so the marker was not the first
        block and the page read as not ours.
        """
        for lands in ("before", "after"):
            client = FillerSim(lands)
            blocks = create.rendered(opportunity(), tail=None)[0]
            page_id = notion.write_tree(
                client, "active", blocks, title="ExampleCo — Program Manager", template=notion.FULL_WIDTH
            )
            top = client.blocks[page_id]
            self.assertNotEqual((top[0]["type"], notion.text(top[0])), ("paragraph", ""), lands)
            self.assertEqual(notion.readback(client, page_id, "active", "opportunity"), "readback_ok", lands)
            self.assertEqual(notion.ownership(client, page_id, "opportunity"), notion.Ownership.MACHINE, lands)

    def test_clearing_filler_never_touches_text_or_a_page_that_would_be_left_empty(self):
        client = Sim()
        client.blocks["p"] = [block("", id="e0")]
        self.assertEqual(notion.clear_template_filler(client, "p", [50]), 0)  # the only block stays
        client.blocks["p"] = [block("Jim wrote this", id="t"), block("", id="e")]
        self.assertEqual(notion.clear_template_filler(client, "p", [50]), 0)  # text on top stays
        client.blocks["p"] = [block("", id=f"e{i}") for i in range(4)] + [block("fold", id="fold")]
        self.assertEqual(notion.clear_template_filler(client, "p", [50]), notion.FILLER_MAX)  # bounded
        self.assertEqual([notion.text(b) for b in client.blocks["p"]], ["", "fold"])

    def test_values_come_from_the_view_and_missing_sources_say_so(self):
        current = opportunity(
            (view.Round("r2", 2, "2026-11-02", "Pat Example"), view.Round("r1", 1, "2026-10-01", None)),
            compensation="$90/hr",
            work_mode="Remote",
            apply_url="https://jobs.example.com/1",
            fit_summary="ERP programs",
        )
        with patch.object(create, "today", return_value=TODAY):
            client, page_id = written(current)
        shown = texts(client, page_id)
        for value in (
            "$90/hr (Job Ledger)",
            "Remote (Job Ledger)",
            "ERP programs (LIFE OS fit summary)",
            "Pat Example",
            "2026-11-02 · Calendar event not verified",
            "Prepare for Interview 2 on 2026-11-02.",
            "Original posting ↗",
            "No separately verified contacts",
            "No verified recruiters or coordinators",
            "Mark Complete · unavailable",
            "Employment Type",
            "Not verified",
            "Calendar: not connected to LIFE OS yet",
        ):
            self.assertIn(value, "\n".join(shown))
        for invented in ("ExampleCo Inc", "Rituraj", "Smartsheet", "$58", "QA preview", "sandbox"):
            self.assertNotIn(invented, "\n".join(shown))
        self.assertNotIn("to_do", str(client.blocks))  # no fake completion control

    def test_the_injected_clock_decides_the_action_before_on_and_after_the_interview_date(self):
        current = opportunity((view.Round("r2", 2, "2026-11-02", "Pat Example"),))
        for clock, upcoming in (
            ("2026-10-20", True),
            ("2026-11-02", True),
            ("2026-11-03", False),
        ):  # before, same day, after
            with self.subTest(clock=clock), patch.object(create, "today", return_value=clock):
                shown = "\n".join(texts(*written(current)))
            self.assertEqual("Prepare for Interview 2 on 2026-11-02." in shown, upcoming)
            self.assertEqual("Interview 2 date passed" in shown, not upcoming)
            self.assertIn("Calendar: not connected to LIFE OS yet", shown)  # missing sources still say so

    def test_a_recruiter_lead_page_says_to_reply_or_close_and_any_other_job_keeps_the_degraded_action(self):
        lead = dataclasses.replace(opportunity(), stable_job_key="recruiter-acme-program-manager", ledger="not_linked")
        label, action, due, link, basis = view.primary_action(lead, TODAY)
        self.assertEqual(
            (label, due, basis), ("PRIMARY ACTION", "No verified deadline", "derived from the linked recruiter message")
        )
        self.assertIn("Reply to the recruiter", action)
        self.assertEqual(link, lead.request_url)
        self.assertEqual(view.primary_action(opportunity(), TODAY)[0], "DEGRADED · NO VERIFIED ACTION")

    def test_d15_order_and_no_invented_primary_action(self):
        rounds = (
            view.Round("past", 1, "2026-10-01", None),
            view.Round("pending", 3, None, None),
            view.Round("next", 2, "2026-10-25", None),
            view.Round("later", 4, "2026-11-30", None),
        )
        self.assertEqual([r.page_id for r in view.sort_rounds(rounds, TODAY)], ["next", "later", "pending", "past"])
        self.assertEqual(view.primary_action(opportunity(), TODAY)[0], "DEGRADED · NO VERIFIED ACTION")
        self.assertEqual(
            view.primary_action(opportunity((view.Round("p", 1, None, None),)), TODAY)[1:3],
            ("Confirm a time for Interview 1 with the recruiter.", "No verified deadline"),
        )

    def test_e10_a_round_s_recorded_calendar_state_reaches_the_opportunity_page(self):
        """E10: an accepted invite is shown as source-backed"""
        accepted = opportunity((view.Round("r1", 1, "2026-11-02", None, "accepted"),))
        self.assertEqual(view.stage(accepted, TODAY), ("Interview 1 scheduled", "2026-11-02"))
        self.assertEqual(
            view.primary_action(accepted, TODAY)[1:],
            ("Prepare for Interview 1 on 2026-11-02.", "2026-11-02", None, "from the accepted Calendar invite"),
        )
        shown = "\n".join(texts(*written(accepted)))
        for value in (
            "2026-11-02 · accepted Calendar invite",
            "Calendar: 1 interview(s) linked to a Calendar invite by reference; joining details not verified",
        ):
            self.assertIn(value, shown)
        joined = "\n".join(texts(*written(opportunity((view.Round("r1", 1, "2026-11-02", None, "accepted", True),)))))
        self.assertIn(
            "Calendar: 1 interview(s) linked to a Calendar invite by reference; joining details on 1 accepted round page(s)",
            joined,
        )
        cancelled = opportunity((view.Round("r1", 1, "2026-11-02", None, "cancelled"),))
        self.assertEqual(view.stage(cancelled, TODAY), ("Interview 1 cancelled in Calendar", "Unavailable"))
        label, action, due, link, basis = view.primary_action(cancelled, TODAY)
        self.assertEqual(
            (action, due, link, basis),
            (
                "Ask the recruiter whether Interview 1 moves to a new time.",
                "No verified deadline",
                REQUEST,
                "derived from the cancelled Calendar invite",
            ),
        )
        shown = "\n".join(texts(*written(cancelled)))
        self.assertIn("2026-11-02 · cancelled in Calendar", shown)
        self.assertNotIn("Prepare for Interview 1", shown)
        later = (
            view.Round("r2", 2, "2026-11-09", None, "accepted"),
            view.Round("r1", 1, "2026-11-02", None, "cancelled"),
        )
        self.assertEqual(
            [r.page_id for r in view.sort_rounds(later, TODAY)], ["r2", "r1"]
        )  # a cancelled round never sorts as upcoming
        self.assertEqual(
            view.stage(opportunity(view.sort_rounds(later, TODAY)), TODAY), ("Interview 2 scheduled", "2026-11-09")
        )

    def test_e10_only_a_dated_round_page_s_own_logistics_is_read_and_an_unreadable_one_stays_not_verified(self):
        calls = []

        def fake(client, page_id):
            calls.append(page_id)
            if page_id == "old-layout":
                raise NotionError("INTERVIEW_ROUND_LAYOUT")
            return {
                "dated": ("abc123def456", False, ("https://meet.example.com/x", None)),
                "gone": ("abc123def456", True, ("https://meet.example.com/x", None)),
                "no-ref": (None, False, None),
            }[page_id]

        rounds = (
            view.Round("pending", 1, None, None),
            view.Round("dated", 2, "2026-11-02", None),
            view.Round("gone", 3, "2026-11-09", None),
            view.Round("no-ref", 4, "2026-11-16", None),
            view.Round("old-layout", 5, "2026-11-23", None),
        )
        with patch.object(create, "round_logistics", fake):
            got = view.with_calendar(object(), rounds)
        self.assertEqual([r.calendar for r in got], [None, "accepted", "cancelled", None, None])
        self.assertEqual([r.joining for r in got], [False, True, False, False, False])
        self.assertNotIn("pending", calls)

    def test_e10_recruiter_threads_linked_by_the_exact_request_show_on_the_opportunity_and_unknown_is_degraded(self):
        """E10: Recruiters & Coordinators lists the rows linked by the exact request message"""
        linked = dataclasses.replace(
            opportunity(),
            recruiters=(("Pat Example", "Staffing Example Inc", "https://mail.google.com/mail/u/0/#all/abc"),),
            recruiters_state="linked",
        )
        client, page_id = written(linked)
        shown = "\n".join(texts(client, page_id))
        for value in (
            "Pat Example",
            "Recruiter · Staffing Example Inc",
            "Latest thread ↗",
            "Recruiter email threads: 1 thread(s) linked from the Recruiters database by this job's exact request message",
        ):
            self.assertIn(value, shown)
        self.assertIn("https://mail.google.com/mail/u/0/#all/abc", str(client.blocks))
        self.assertNotIn("No verified recruiters or coordinators", shown)
        unreadable = "\n".join(texts(*written(dataclasses.replace(opportunity(), recruiters_state="unreadable"))))
        self.assertIn("Recruiter email threads: DEGRADED · Recruiters source unreadable this run", unreadable)
        self.assertIn(
            "DEGRADED · Recruiters source unreadable this run", unreadable.split("Recruiters & Coordinators")[1]
        )
        none = "\n".join(texts(*written(dataclasses.replace(opportunity(), recruiters_state="none"))))
        self.assertIn("Recruiter email threads: no Recruiters row for this job's exact request message", none)
        self.assertIn("No verified recruiters or coordinators", none)

    def test_e10_the_submitted_resume_comes_only_from_the_exact_row_s_submitted_resume_field(self):
        client = WritableFake()
        rich = lambda v: {"type": "rich_text", "rich_text": [{"plain_text": v}]}
        files = lambda *f: {"type": "files", "files": list(f)}
        built = {
            "name": "Built.pdf",
            "type": "file",
            "file": {"url": "https://files.example/built", "expiry_time": "2026-10-24T19:00:00Z"},
        }
        sent = {
            "name": "Jim Resume ExampleCo.pdf",
            "type": "file",
            "file": {"url": "https://files.example/sent?sig=1", "expiry_time": "2026-10-24T19:00:00Z"},
        }
        drive = {"name": "Résumé (Drive)", "type": "external", "external": {"url": "https://drive.example/r"}}
        key = {"Stable Job Key": rich("exampleco-pm-1"), "Resume": files(built)}
        cases = (
            ({}, (), "not_connected"),
            ({view.SUBMITTED: rich("x")}, (), "not_connected"),
            ({view.SUBMITTED: files()}, (), "not_recorded"),
            (
                {
                    view.SUBMITTED: files(
                        sent,
                        drive,
                        {"name": " ", "type": "external", "external": {"url": "https://x"}},
                        {"name": "Plain", "type": "external", "external": {"url": "http://insecure"}},
                        {"name": "Typo", "type": "external", "external": {"url": "https://drive.example/a b"}},
                        {"name": "Odd", "type": "external", "external": "https://x"},
                        "not-a-file",
                        {"name": 7},
                    )
                },
                (
                    ("Jim Resume ExampleCo.pdf", None),
                    ("Résumé (Drive)", "https://drive.example/r"),
                    ("Plain", None),
                    ("Typo", None),
                    ("Odd", None),
                ),
                "recorded",
            ),
        )
        for extra, resume, state in cases:
            client.pages["row"] = {"properties": {**key, **extra}}
            facts = view.ledger_facts(client, "row", "exampleco-pm-1")[1]
            self.assertEqual((facts["resume"], facts["resume_state"]), (resume, state), extra)
        recorded = dataclasses.replace(
            opportunity(compensation="$90/hr"),
            resume=(("Jim Resume ExampleCo.pdf", None), ("Résumé (Drive)", "https://drive.example/r")),
            resume_state="recorded",
        )
        client, page_id = written(recorded)
        shown = "\n".join(texts(client, page_id))
        self.assertIn("Submitted résumé — Jim Resume ExampleCo.pdf (Job Ledger)", shown)
        self.assertIn(
            "Submitted résumé and sent materials: 2 submitted résumé file(s) on the exact Job Ledger row", shown
        )
        self.assertLess(
            shown.index("Submitted résumé — Jim Resume"), shown.index("Forms, portal answers and Drive files")
        )
        self.assertIn("https://www.notion.so/row", str(client.blocks))
        self.assertIn("https://drive.example/r", str(client.blocks))
        self.assertNotIn("files.example", str(client.blocks))
        for state, says in (
            ("not_recorded", "not recorded on the Job Ledger row"),
            ("not_connected", "the Job Ledger has no Submitted Résumé field"),
            (None, "unavailable · the exact Job Ledger row is not verified this run"),
        ):
            shown = "\n".join(
                texts(*written(dataclasses.replace(opportunity(compensation="$90/hr"), resume_state=state)))
            )
            self.assertIn(says, shown.split("Materials Sent")[1])
            self.assertNotIn("File link not yet verified", shown)

    def test_e14_the_page_links_manage_on_the_close_screen_only_once_it_exists(self):
        base = "https://close.example.invalid:47443"
        with_page = dataclasses.replace(
            opportunity(compensation="$90/hr"), page_id="a" * 8 + "-" + "b" * 24, close_base=base
        )
        client, page_id = written(with_page)
        self.assertIn(f"{base}/manage?o={'a' * 8}{'b' * 24}", str(client.blocks))
        self.assertIn("Manage ↗", "\n".join(texts(client, page_id)))
        for missing in (dataclasses.replace(with_page, close_base=None), dataclasses.replace(with_page, page_id=None)):
            self.assertNotIn("/manage?", str(written(missing)[0].blocks))

    def test_e10_the_jobs_network_leads_fill_linkedin_contacts_and_unknown_is_degraded(self):
        linked = dataclasses.replace(
            opportunity(compensation="$90/hr"),
            contacts=(("Pat Example", "Former colleague at ExampleCo"),),
            contacts_state="linked",
        )
        shown = "\n".join(texts(*written(linked)))
        self.assertIn("Pat Example", shown.split("LinkedIn Contacts")[1])
        self.assertIn("Former colleague at ExampleCo", shown)
        self.assertIn("LinkedIn contacts: 1 Network lead(s) from the job's Ledger page", shown)
        self.assertNotIn("No separately verified contacts", shown)
        bad = "\n".join(
            texts(*written(dataclasses.replace(opportunity(compensation="$90/hr"), contacts_state="unreadable")))
        )
        self.assertIn("LinkedIn contacts: DEGRADED · Network leads unreadable this run", bad)
        self.assertIn("DEGRADED · Network leads unreadable this run", bad.split("LinkedIn Contacts")[1])
        none = "\n".join(
            texts(*written(dataclasses.replace(opportunity(compensation="$90/hr"), contacts_state="none")))
        )
        self.assertIn("LinkedIn contacts: no Network leads on the job's Ledger page", none)
        unlinked = "\n".join(texts(*written(opportunity())))
        self.assertIn("LinkedIn contacts: not connected (no exact Job Ledger row)", unlinked)

    def test_ledger_facts_only_from_the_exact_row(self):
        client = WritableFake()
        rich = lambda v: {"type": "rich_text", "rich_text": [{"plain_text": v}]}
        client.pages["row"] = {
            "properties": {
                "Stable Job Key": rich("exampleco-pm-1"),
                "Compensation": rich("$90/hr"),
                "Location / Work Mode": rich("Remote"),
                "Apply URL": {"type": "url", "url": "https://jobs.example.com/1"},
            }
        }
        self.assertEqual(view.ledger_facts(client, "row", "exampleco-pm-1")[1]["compensation"], "$90/hr")
        self.assertEqual(view.ledger_facts(client, "row", "other-job"), ("mismatch", {}))
        self.assertEqual(view.ledger_facts(client, "missing", "exampleco-pm-1"), ("unreadable", {}))
        self.assertEqual(view.ledger_facts(client, None, "exampleco-pm-1"), ("not_linked", {}))


class CompilerTests(unittest.TestCase):
    def test_an_applied_role_is_a_deterministic_submitted_candidate(self):
        got = compile_([applied("Acme Inc", "Senior Program Manager")])
        self.assertEqual([(r["stage"], r["company"]) for r in got["rows"]], [("Submitted", "Acme Inc")])
        self.assertEqual(got["reasons"], [])
        self.assertEqual(cells(got["rows"][0])[1:3], ["Submitted", "Awaiting response · follow up Oct 9"])

    def test_two_ledger_rows_for_one_company_and_role_are_one_opportunity(self):
        got = compile_(
            [
                applied("Acme", "Senior Program Manager", "2026-10-01"),
                applied("ACME Inc.", "senior program manager", "2026-10-03"),
            ]
        )
        self.assertEqual(len(got["rows"]), 1)

    def test_unique_calendar_evidence_advances_only_the_opportunity_it_names(self):
        got = compile_(
            [applied("Acme", "Senior Program Manager"), applied("Globex", "Program Director")],
            events=[{"id": "e1", "title": "Recruiter screen - Globex", "start": at(2)}],
        )
        stages = {r["company"]: r["stage"] for r in got["rows"]}
        self.assertEqual(stages, {"Acme": "Submitted", "Globex": "Recruiter Screen"})

    def test_a_staffing_partner_in_the_title_does_not_create_a_second_opportunity(self):
        got = compile_(
            [applied("Acme", "Senior Program Manager")],
            events=[{"id": "e1", "title": "Interview: Talentbridge for Acme - Senior Program Manager", "start": at(1)}],
        )
        self.assertEqual([(r["company"], r["stage"]) for r in got["rows"]], [("Acme", "Interviewing")])

    def test_a_title_that_fits_two_roles_at_one_company_is_never_guessed(self):
        got = compile_(
            [applied("Acme", "Senior Program Manager"), applied("Acme", "Data Engineer")],
            events=[{"id": "e1", "title": "Interview with Acme", "start": at(1)}],
        )
        self.assertEqual({r["stage"] for r in got["rows"]}, {"Submitted"})
        self.assertIn("CALENDAR_AMBIGUOUS", got["reasons"])
        narrowed = compile_(
            [applied("Acme", "Senior Program Manager"), applied("Acme", "Data Engineer")],
            events=[{"id": "e1", "title": "Interview with Acme data engineer", "start": at(1)}],
        )
        self.assertEqual(
            {r["role"]: r["stage"] for r in narrowed["rows"]},
            {"Senior Program Manager": "Submitted", "Data Engineer": "Interviewing"},
        )

    def test_an_unsupported_or_unmatched_event_establishes_nothing(self):
        got = compile_(
            [applied("Acme", "Senior Program Manager")],
            events=[
                {"id": "e1", "title": "Lunch with Acme", "start": at(1)},
                {"id": "e2", "title": "Interview with Initech", "start": at(1)},
            ],
        )
        self.assertEqual([r["stage"] for r in got["rows"]], ["Submitted"])
        self.assertEqual((got["unmatched_events"], got["reasons"]), (1, []))

    def test_a_past_event_never_reads_today_tomorrow_or_upcoming_and_is_never_closed(self):
        row = compile_(
            [applied("Acme", "Senior Program Manager")],
            events=[{"id": "e1", "title": "Interview Acme", "start": at(-3)}],
        )["rows"][0]
        text = " ".join(cells(row))
        self.assertIn("held Oct 3", text)
        for word in ("Today", "Tomorrow", "Upcoming", "Rejected", "Closed"):
            self.assertNotIn(word, text)
        later = datetime(2026, 11, 20, 9, 0, tzinfo=CT)
        self.assertNotIn("Upcoming", " ".join(cells(row, later)))
        self.assertNotIn("Closed", " ".join(cells(row, later)))

    def test_a_scheduled_event_reads_today_tomorrow_then_upcoming(self):
        row = {
            "stage": "Interviewing",
            "company": "Acme",
            "role": "R",
            "event_kind": "interview",
            "event_start": at(0, 16),
            "rounds": 0,
            "parent_state": "none",
            "parent": None,
        }
        self.assertIn("Today 4:00 PM CT", cells(row)[2])
        self.assertIn("Tomorrow 10:00 AM CT", cells(dict(row, event_start=at(1, 10)))[2])
        self.assertIn("Upcoming Oct 9, 10:00 AM CT", cells(dict(row, event_start=at(3, 10)))[2])
        self.assertIn("held today", cells(dict(row, event_start=at(0, 9)))[2])

    def test_a_hiring_manager_interview_is_scheduled_until_it_has_happened(self):
        events = [{"id": "e1", "title": "Hiring manager interview - Acme", "start": at(2)}]
        self.assertEqual(
            compile_([applied("Acme", "Senior Program Manager")], events=events)["rows"][0]["stage"], M.HM_SCHEDULED
        )
        later = NOW + timedelta(days=3)
        self.assertEqual(
            C.compile_rows([applied("Acme", "Senior Program Manager")], [], events, None, OK, later)["rows"][0][
                "stage"
            ],
            M.INTERVIEWING,
        )

    def test_a_unique_parent_gives_one_notes_link_and_anything_else_says_needs_notes(self):
        one = compile_(
            [applied("Acme", "Senior Program Manager")],
            [parent("1234abcd-0000-4000-8000-000000000001", "Acme", "Senior Program Manager")],
        )["rows"][0]
        self.assertEqual(
            render.row_cells(one, NOW)[3],
            ("Opportunity Page ↗", "https://www.notion.so/1234abcd000040008000000000000001"),
        )
        none = compile_([applied("Acme", "Senior Program Manager")])["rows"][0]
        self.assertEqual(render.row_cells(none, NOW)[3], ("Needs Notes", None))
        two = compile_(
            [applied("Acme", "Senior Program Manager")],
            [parent("p1", "Acme", "Senior Program Manager"), parent("p2", "Acme Inc", "Senior Program Manager")],
        )
        self.assertEqual(render.row_cells(two["rows"][0], NOW)[3], ("Needs Notes", None))
        self.assertIn("IDENTITY_AMBIGUOUS", two["reasons"])

    def test_a_notes_page_with_rounds_is_interviewing_and_one_without_support_is_not_claimed(self):
        got = compile_(
            [], [parent("p1", "Acme", "Senior Program Manager", rounds=2), parent("p2", "Globex", "Director")]
        )
        self.assertEqual([(r["company"], r["stage"]) for r in got["rows"]], [("Acme", "Interviewing")])
        self.assertEqual((got["unsupported"], got["reasons"]), (1, []))

    def test_a_recruiter_lead_page_is_listed_with_its_own_next_step_and_a_plain_notes_page_still_is_not(self):
        got = compile_(
            [], [dict(parent("p1", "Acme", "Program Manager"), lead=True), parent("p2", "Globex", "Director")]
        )
        self.assertEqual([(r["company"], r["stage"]) for r in got["rows"]], [("Acme", "Recruiter lead")])
        self.assertEqual(got["unsupported"], 1)
        self.assertEqual(render.next_step(got["rows"][0], NOW)[1], "Recruiter outreach · reply, or close it")
        self.assertEqual(
            render.row_cells(got["rows"][0], NOW, "https://close.example.test/?o=x")[3][-1],
            ("Close ↗", "https://close.example.test/?o=x"),
        )

    def test_a_lead_jim_marked_replied_waits_on_the_recruiter_from_the_reply_day(self):
        got = compile_([], [dict(parent("p1", "Acme", "Program Manager"), lead=True, replied="2026-10-05")])
        self.assertEqual((got["rows"][0]["stage"], got["rows"][0]["replied"]), ("Recruiter lead", "2026-10-05"))
        due = (datetime(2026, 10, 5) + timedelta(days=M.AWAIT_DAYS)).strftime("%b %-d")
        self.assertEqual(
            render.next_step(got["rows"][0], NOW)[:2],
            ("🟡", f"Replied Oct 5 · awaiting the recruiter · follow up {due}"),
        )
        later = NOW + timedelta(days=M.AWAIT_DAYS + 1)
        self.assertTrue(
            render.next_step(got["rows"][0], later)[1].startswith(f"Stale · no reply in {M.AWAIT_DAYS + 2} days")
        )

    def test_a_lead_that_becomes_an_application_or_gets_a_round_is_no_longer_a_lead(self):
        applied_lead = compile_(
            [applied("Acme", "Program Manager")], [dict(parent("p1", "Acme", "Program Manager"), lead=True)]
        )
        self.assertEqual(applied_lead["rows"][0]["stage"], "Submitted")
        with_round = compile_([], [dict(parent("p1", "Acme", "Program Manager", rounds=1), lead=True)])
        self.assertEqual(with_round["rows"][0]["stage"], "Interviewing")

    def test_a_notes_page_without_a_company_and_role_title_is_ignored_not_degraded(self):
        got = compile_([applied("Acme", "Senior Program Manager")], [parent("p1", "Babylist", "")])
        self.assertEqual(
            (got["reasons"], got["untitled_pages"], [r["company"] for r in got["rows"]]), ([], 1, ["Acme"])
        )

    def test_prior_state_carries_only_as_degraded_and_never_rolls_a_stage_back(self):
        first = compile_(
            [applied("Acme", "Senior Program Manager")],
            events=[{"id": "e1", "title": "Interview Acme", "start": at(2)}],
        )
        prior = snapshot.build(first, None, NOW)
        down = compile_([applied("Acme", "Senior Program Manager")], prior=prior, ok={**OK, "calendar": False})
        row = down["rows"][0]
        self.assertEqual((row["stage"], row["carried"]), ("Interviewing", True))
        self.assertIn("CALENDAR_UNAVAILABLE", down["reasons"])
        text, table, counts = render.render(down, prior, NOW + timedelta(hours=1))
        self.assertTrue(text.startswith("DEGRADED · Hiring Pipeline Calendar unreadable"))
        self.assertIn("showing last accepted state (10/6 · 2:00 PM CT)", text)
        self.assertIn("(last accepted)", table[0][1][0])
        vanished = compile_([applied("Acme", "Senior Program Manager")], prior=prior)
        self.assertEqual(vanished["rows"][0]["stage"], "Interviewing")
        self.assertIn("EVENT_NOT_ON_CALENDAR", vanished["reasons"])

    def test_an_unreadable_ledger_or_pages_carries_the_whole_prior_state_or_is_unavailable(self):
        prior = snapshot.build(compile_([applied("Acme", "Senior Program Manager")]), None, NOW)
        for down in ({"ledger": False}, {"parents": False}):
            got = compile_([], prior=prior, ok={**OK, **down})
            self.assertEqual([r["company"] for r in got["rows"]], ["Acme"])
            self.assertTrue(got["reasons"])
        none = compile_([], prior=None, ok={**OK, "ledger": False})
        self.assertIsNone(none["rows"])
        text, table, counts = render.render(none, None, NOW)
        self.assertTrue(text.startswith("DEGRADED · Hiring Pipeline unavailable"))
        self.assertIsNone(table)
        self.assertEqual(counts["status"], "unavailable")
        for false_empty in ("none", " 0 ", "No submitted"):
            self.assertNotIn(false_empty, text)

    def test_nothing_computed_with_incomplete_evidence_is_never_a_trustworthy_empty_table(self):
        got = compile_([], ok={**OK, "calendar": False})
        self.assertIsNone(got["rows"])
        complete = compile_([])
        self.assertEqual(complete["rows"], [])
        text, table, _ = render.render(complete, None, NOW)
        self.assertEqual(
            (table, "Updated" in text, bool(re.match(r"\d{1,2}/\d{1,2} · \d{1,2}:\d{2} [AP]M CT", text))),
            ([], False, True),
        )

    def test_the_same_inputs_compile_and_render_identically(self):
        args = (
            [applied("Acme", "Senior Program Manager")],
            [parent("p1", "Acme", "Senior Program Manager")],
            [{"id": "e", "title": "Interview Acme", "start": at(1)}],
        )
        a, b = compile_(*args), compile_(*args)
        self.assertEqual(a, b)
        self.assertEqual(render.render(a, None, NOW), render.render(b, None, NOW))

    def test_submitted_roles_older_than_thirty_days_are_counted_not_dropped_silently(self):
        got = compile_(
            [
                applied("Acme", "Senior Program Manager", "2026-08-01"),
                applied("Globex", "Program Director", "2026-10-01"),
            ]
        )
        text, table, _ = render.render(got, None, NOW)
        self.assertEqual(len(table), 1)
        self.assertIn("1 older submitted not shown", text)


class ActiveTableTests(unittest.TestCase):
    """Slice 1: the accepted Active Opportunities table, from existing data only."""

    def test_the_accepted_table_renders_attention_first_then_by_due_date(self):
        parents = [parent("1234abcd-0000-4000-8000-000000000001", "Globex", "Director", rounds=1)]
        found = {
            C._key("Hooli", "Program Manager"): {
                "kind": "REJECTED",
                "received": "2026-10-05T12:00:00+00:00",
                "match": "role",
            }
        }
        got = C.compile_rows(
            [
                applied("Acme", "Senior Program Manager"),
                applied("Initech", "PM", "2026-09-20"),
                applied("Hooli", "Program Manager", "2026-09-25"),
                applied("Globex", "Director"),
            ],
            parents,
            [{"id": "e1", "title": "Interview Globex", "start": at(1, 10)}],
            None,
            OK,
            NOW,
            outcomes=found,
        )
        _, table, _ = render.render(got, None, NOW)
        self.assertEqual(
            [[t for t, _ in row] for row in table],
            [
                [
                    "Hooli — Program Manager",
                    "Submitted",
                    "Rejection email received Oct 5 · confirm (Applied stays as history)",
                    "Needs Notes",
                ],
                ["Initech — PM", "Submitted", "Stale · no response in 16 days · follow up (due Sep 27)", "Needs Notes"],
                ["Acme — Senior Program Manager", "Submitted", "Awaiting response · follow up Oct 9", "Needs Notes"],
                [
                    "Globex — Director",
                    "Interviewing",
                    "Prepare for the interview · Tomorrow 10:00 AM CT",
                    "Opportunity Page ↗",
                ],
            ],
        )
        self.assertEqual(table[3][3][1], "https://www.notion.so/1234abcd000040008000000000000001")

    def test_missing_stale_or_unverified_evidence_never_becomes_a_due_date_or_a_green_dot(self):
        base = {
            "stage": "Submitted",
            "company": "Acme",
            "role": "R",
            "applied_on": None,
            "event_start": None,
            "parent": None,
            "parent_state": "none",
            "rounds": 0,
        }
        self.assertEqual(cells(base)[0::2], ["Acme — R", "Awaiting response"])
        self.assertEqual(
            cells(dict(base, stage="Interviewing", rounds=2))[0::2],
            ["Acme — R", "Awaiting next step · 2 round(s) logged in Notes"],
        )
        carried = dict(base, stage="Interviewing", event_kind="interview", event_start=at(2), carried=True)
        self.assertEqual(cells(carried)[:2], ["Acme — R", "Interviewing (last accepted)"])
        self.assertEqual(cells(dict(carried, carried=False))[0], "Acme — R")

    def test_the_status_dot_still_sorts_and_classifies_every_row_but_is_never_printed_beside_the_name(self):
        base = {
            "stage": "Submitted",
            "company": "Acme",
            "role": "R",
            "applied_on": "2026-09-20",
            "event_start": None,
            "parent": None,
            "parent_state": "none",
            "rounds": 0,
        }
        rows = {
            "red": dict(base),
            "yellow": dict(base, applied_on="2026-10-10"),
            "green": dict(base, stage="Interviewing", event_kind="interview", event_start=at(1, 10)),
        }
        self.assertEqual(
            {k: render.next_step(r, NOW)[0] for k, r in rows.items()},
            {"red": render.RED, "yellow": render.YELLOW, "green": render.GREEN},
        )
        for r in rows.values():
            name = cells(r)[0]
            self.assertEqual(name, "Acme — R")
            self.assertFalse(any(dot in str(cells(r)) for dot in (render.RED, render.YELLOW, render.GREEN)))

    def test_a_possible_or_confirmed_offer_is_a_next_action_not_a_stage(self):
        row = {
            "stage": "Interviewing",
            "company": "Acme",
            "role": "R",
            "event_kind": "interview",
            "event_start": at(-3),
            "parent": None,
            "parent_state": "none",
            "rounds": 0,
        }
        for match, said in (
            ("role", "Offer email received Oct 5 · review and respond"),
            ("company", "Possible offer email received Oct 5 · review and respond"),
        ):
            got = cells(dict(row, outcome={"kind": "OFFER", "received": "2026-10-05T12:00:00+00:00", "match": match}))
            self.assertEqual((got[0], got[1], got[2]), ("Acme — R", "Interviewing", said))
