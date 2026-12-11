from tests.recruiters.test_recruiters import *


class StageTests(unittest.TestCase):
    def test_dry_run_writes_nothing_and_counts_only(self):
        notion = FakeRecruiters()
        counts = run([signed()], notion)
        self.assertEqual((counts["would_create"], counts["created"], notion.writes), (1, 0, []))
        self.assertEqual((counts["direct_human"], counts["needs_review"]), (1, 0))
        self.assertNotIn("Pat", json.dumps(counts))

    def test_live_creates_one_row_with_read_back_and_replay_does_not_duplicate(self):
        notion = FakeRecruiters()
        counts = run([signed()], notion, live=True)
        self.assertEqual((counts["created"], counts["failed"], len(notion.pages)), (1, 0, 1))
        row = store.read(notion.pages[0])
        self.assertEqual(
            (
                row["person"],
                row["company"],
                row["week_ending"],
                row["done"],
                row["active"],
                row["needs_review"],
                row["what"],
                row["medium"],
            ),
            ("Pat Example", "Acme Staffing", "2026-10-11", False, True, True, row["what"], "Email"),
        )
        self.assertTrue(row["what"].startswith("Reply to their message"))  # never blank
        self.assertEqual(
            row["first_contact"], row["last_contact"]
        )  # set once, from the message the row is created from
        again = run([signed()], notion, live=True)
        self.assertEqual((again["created"], again["existing"], len(notion.pages)), (0, 1, 1))

    def test_a_later_message_updates_last_contact_not_a_duplicate(self):
        notion = FakeRecruiters(
            [
                page(
                    "Pat Example",
                    "Acme Staffing",
                    role="Data Engineer",
                    last="2026-10-06T15:00:00+00:00",
                    what="wants a call",
                    review=False,
                )
            ]
        )
        counts = run([signed(received="2026-10-08T09:00:00+00:00")], notion, live=True)
        self.assertEqual((counts["updated"], counts["created"], len(notion.pages)), (1, 0, 1))
        row = store.read(notion.pages[0])
        self.assertEqual(
            (row["last_contact"], row["what"], row["done"]), ("2026-10-08T09:00:00+00:00", "wants a call", False)
        )
        self.assertEqual(row["first_contact"], "")
        self.assertTrue(all("First Contact" not in props for _, props in notion.writes))

    def test_an_older_message_changes_nothing(self):
        notion = FakeRecruiters(
            [page("Pat Example", "Acme Staffing", role="Data Engineer", last="2026-10-09T15:00:00+00:00")]
        )
        counts = run([signed(received="2026-10-07T09:00:00+00:00")], notion, live=True)
        self.assertEqual((counts["existing"], notion.writes), (1, []))

    def test_a_later_week_creates_a_new_row(self):
        notion = FakeRecruiters(
            [
                page(
                    "Pat Example",
                    "Acme Staffing",
                    role="Data Engineer",
                    week="2026-10-04",
                    last="2026-09-30T15:00:00+00:00",
                )
            ]
        )
        counts = run([signed()], notion, live=True)
        self.assertEqual((counts["created"], len(notion.pages)), (1, 2))

    def test_done_is_preserved_and_never_reopened(self):
        notion = FakeRecruiters(
            [
                page(
                    "Pat Example",
                    "Acme Staffing",
                    role="Data Engineer",
                    done=True,
                    active=False,
                    what="Jim called back",
                )
            ]
        )
        counts = run([signed(received="2026-10-08T09:00:00+00:00")], notion, live=True)
        self.assertEqual((counts["done_kept"], counts["updated"], counts["created"], notion.writes), (1, 0, 0, []))
        row = store.read(notion.pages[0])
        self.assertEqual((row["done"], row["active"], row["what"]), (True, False, "Jim called back"))

    def test_a_blank_what_they_want_is_filled_from_a_clear_request_and_a_human_value_stays(self):
        body = (
            SIGNED.replace("for a client.", "on behalf of Initech, who is hiring.")
            + "\nWould you be open to a quick call this week?\n"
        )
        notion = FakeRecruiters(
            [page("Pat Example", "Acme Staffing", role="Data Engineer", client="Human Client", what="x")]
        )
        counts = run([mail(body=body, received="2026-10-08T09:00:00+00:00")], notion, live=True)
        row = store.read(notion.pages[0])
        self.assertEqual((counts["updated"], row["client"], row["what"]), (1, "Human Client", "x"))
        self.assertTrue(all("What they want" not in props for _, props in notion.writes))
        blank = FakeRecruiters([page("Pat Example", "Acme Staffing", role="Data Engineer", what="")])
        run([mail(body=body, received="2026-10-08T09:00:00+00:00")], blank, live=True)
        self.assertEqual(store.read(blank.pages[0])["what"], "Schedule a call about Data Engineer opportunity.")

    def test_duplicate_notion_rows_fail_closed(self):
        notion = FakeRecruiters(
            [
                page("Pat Example", "Acme Staffing", role="Data Engineer", pid="a"),
                page("pat example", "acme staffing", role="data engineer", pid="b"),
            ]
        )
        counts = run([signed()], notion, live=True)
        self.assertEqual((counts["ambiguous"], counts["created"], counts["updated"], notion.writes), (1, 0, 0, []))

    def test_a_create_without_authoritative_read_back_is_a_failure(self):
        notion = FakeRecruiters(drop_writes=True)
        counts = failed_run(lambda: run([signed()], notion, live=True))
        self.assertEqual((counts["created"], counts["failed"]), (0, 1))

    def test_a_notion_query_failure_creates_nothing(self):
        notion = FakeRecruiters(fail_query=True)
        with self.assertRaises(store.RecruitersError):
            run([signed()], notion, live=True)
        self.assertEqual(notion.writes, [])

    def test_unknown_schema_means_no_mutation(self):
        notion = FakeRecruiters()
        notion.call = lambda method, path, body=None: {"properties": {"Recruiter": {"type": "title"}}}
        with self.assertRaises(store.RecruitersError):
            run([signed()], notion, live=True)
        self.assertEqual(notion.writes, [])

    def test_missing_secrets_still_reports_a_dry_run_and_refuses_live(self):
        counts = stage.run(
            0, False, environ={}, gmail=ReadOnlyGmail([signed()]), outlook_accounts=[], now=NOW, chores=False
        )
        self.assertEqual((counts["notion"], counts["direct_human"], counts["would_create"]), ("unavailable", 1, 0))
        with self.assertRaises(store.RecruitersError):
            stage.run(0, True, environ={}, gmail=ReadOnlyGmail([signed()]), outlook_accounts=[], now=NOW, chores=False)

    def test_an_incomplete_source_is_degraded_and_nothing_is_written(self):
        notion = FakeRecruiters()
        broken = ReadOnlyGmail([signed()])
        broken.list_ids_complete = lambda *a, **k: (_ for _ in ()).throw(
            platform_mail.GmailError("GMAIL_LISTING_INCOMPLETE")
        )
        with (
            self.assertRaises(store.RecruitersError),
            contextlib.redirect_stdout(io.StringIO()),
        ):  # the degraded run prints its counts line
            stage.run(0, True, environ={}, gmail=broken, outlook_accounts=[], notion=notion, now=NOW, chores=False)
        self.assertEqual(notion.writes, [])

    def test_gmail_and_outlook_are_both_read_without_mutation_and_spam_is_included(self):
        outlook = ReadOnlyOutlook(
            inbox=[
                {
                    "id": "o1",
                    "receivedDateTime": "2026-10-07T15:00:00Z",
                    "from": {"emailAddress": {"name": "Lee Outlook", "address": "lee@example.com"}},
                    "subject": "Opportunity",
                    "body": {"content": SIGNED.replace("Pat Example", "Lee Outlook")},
                    "webLink": "https://mail.example.com/o/1",
                    "internetMessageHeaders": [],
                }
            ],
            junk=[],
        )
        gmail = ReadOnlyGmail([signed(folder="JUNK")])
        notion = FakeRecruiters()
        counts = stage.run(
            0, True, environ={}, gmail=gmail, outlook_accounts=[("work", outlook)], notion=notion, now=NOW, chores=False
        )
        self.assertEqual((counts["messages"], counts["created"], counts["outlook_accounts"]), (2, 2, 1))
        self.assertTrue(gmail.calls[0][1])  # spam listed
        self.assertEqual(outlook.calls, ["inbox", "junkemail"])

    def test_needs_review_rows_are_flagged_on_the_existing_property(self):
        notion = FakeRecruiters()
        run([mail(body="Hi,\n\nI'm a recruiter. Interested?\n\nPat\n")], notion, live=True)
        self.assertEqual(
            [(store.read(p)["person"], store.read(p)["company"], store.read(p)["needs_review"]) for p in notion.pages],
            [("Pat Example", "", True)],
        )  # no company in the source: review, never a guess


class EnrichmentTests(unittest.TestCase):
    """an existing row made from THIS message that only lacks company / role / request is enriched under the same page"""

    SRC = "https://mail.google.com/mail/u/0/#all/t1"
    OTHER = "https://mail.google.com/mail/u/0/#all/t-earlier"

    def test_a_blank_row_from_the_same_message_is_enriched_in_place_and_a_replay_changes_nothing(self):
        notion = FakeRecruiters(
            [page("Riley Sample", pid="page-riley", last="2026-10-07T15:00:00+00:00", review=True, url=self.SRC)]
        )
        counts = run([opportunity(received="2026-10-07T15:00:00+00:00")], notion, live=True)
        self.assertEqual((counts["updated"], counts["created"], counts["failed"], len(notion.pages)), (1, 0, 0, 1))
        row = store.read(notion.pages[0])
        self.assertEqual(
            (
                row["page_id"],
                row["company"],
                row["role"],
                row["what"],
                row["done"],
                row["active"],
                row["needs_review"],
                row["source_url"],
            ),
            ("page-riley", "NW", "Technical Project Manager", WANT, False, True, True, self.SRC),
        )  # Needs review is the human's to clear
        self.assertEqual(sorted(notion.writes[0][1]), ["Company", "Role", "What they want"])
        again = run([opportunity(received="2026-10-07T15:00:00+00:00")], notion, live=True)
        self.assertEqual(
            (again["updated"], again["created"], again["existing"], len(notion.writes), len(notion.pages)),
            (0, 0, 1, 1, 1),
        )

    def test_another_message_from_the_same_recruiter_and_week_is_never_merged_into_the_row(self):
        earlier = page("Riley Sample", pid="earlier", url=self.OTHER, last="2026-10-06T10:00:00+00:00", review=True)
        notion = FakeRecruiters([earlier])
        counts = run([opportunity(received="2026-10-07T15:00:00+00:00")], notion, live=True)
        self.assertEqual((counts["created"], counts["updated"], counts["existing"], len(notion.pages)), (1, 0, 0, 2))
        original = store.read(notion.pages[0])
        self.assertEqual(
            (
                original["page_id"],
                original["company"],
                original["role"],
                original["what"],
                original["source_url"],
                original["last_contact"],
            ),
            ("earlier", "", "", "", self.OTHER, "2026-10-06T10:00:00+00:00"),
        )  # untouched, original link kept
        self.assertEqual([kind for kind, _ in notion.writes], ["create"])
        created = store.read(notion.pages[1])
        self.assertEqual(
            (created["company"], created["role"], created["source_url"]), ("NW", "Technical Project Manager", self.SRC)
        )

    def test_a_missing_source_link_on_either_side_never_enriches(self):
        candidate = {
            "week_ending": "2026-10-11",
            "person": "Riley Sample",
            "company": "NW",
            "role": "Technical Project Manager",
            "client": "",
            "medium": "Email",
            "what": WANT,
            "last_contact": "2026-10-07T15:00:00+00:00",
            "source_url": self.SRC,
            "needs_review": False,
        }
        for row_url, cand_url in ((None, self.SRC), (self.SRC, ""), (None, "")):
            rows = [store.read(page("Riley Sample", pid="p", url=row_url))]
            self.assertEqual(store.plan(rows, {**candidate, "source_url": cand_url})[0], "create", (row_url, cand_url))
        notion = FakeRecruiters([page("Riley Sample", pid="p", url=None)])
        counts = run([opportunity()], notion, live=True)
        self.assertEqual(
            (counts["created"], counts["updated"], len(notion.pages), store.read(notion.pages[0])["company"]),
            (1, 0, 2, ""),
        )

    def test_a_stored_role_and_a_blank_candidate_role_from_the_same_message_never_create(self):
        candidate = {
            "week_ending": "2026-10-11",
            "person": "Riley Sample",
            "company": "NW",
            "role": "",
            "client": "",
            "medium": "Email",
            "what": "",
            "last_contact": "2026-10-07T15:00:00+00:00",
            "source_url": self.SRC,
            "needs_review": False,
        }
        stored = page("Riley Sample", company="NW", role="Senior Product Manager", what="Reply", url=self.SRC, pid="p")
        self.assertEqual(store.plan([store.read(stored)], candidate)[0], "existing")
        no_link = {**candidate, "source_url": ""}  # no Source URL: the key stays the fallback, as before
        self.assertEqual(store.plan([store.read(stored)], no_link)[0], "create")
        other_link = {**candidate, "source_url": self.OTHER, "role": "Senior Product Manager"}
        self.assertEqual(store.plan([store.read(stored)], other_link)[0], "existing")  # same key, other link
        notion = FakeRecruiters([stored])
        for day in range(3):  # three daily scans of the same email
            counts = run([opportunity(received="2026-10-07T15:00:00+00:00")], notion, live=True)
            self.assertEqual((counts["created"], counts["failed"], len(notion.pages)), (0, 0, 1), day)

    def test_the_source_url_match_finds_the_row_in_any_week_and_never_reopens_done(self):
        week_earlier = page(
            "Riley Sample", role="Senior Product Manager", week="2026-10-04", what="Reply", url=self.SRC
        )
        notion = FakeRecruiters([week_earlier])
        counts = run([opportunity(received="2026-10-07T15:00:00+00:00")], notion, live=True)
        self.assertEqual((counts["created"], counts["failed"], len(notion.pages)), (0, 0, 1))
        done = FakeRecruiters(
            [
                page(
                    "Riley Sample",
                    role="Senior Product Manager",
                    week="2026-10-04",
                    done=True,
                    active=False,
                    url=self.SRC,
                )
            ]
        )
        counts = run([opportunity(received="2026-10-07T15:00:00+00:00")], done, live=True)
        self.assertEqual((counts["done_kept"], counts["created"], done.writes), (1, 0, []))

    def test_a_nonblank_what_they_want_company_or_role_is_never_replaced(self):
        notion = FakeRecruiters(
            [page("Riley Sample", company="NW", role="", what="Jim: call back Friday", pid="p", url=self.SRC)]
        )
        run([opportunity()], notion, live=True)
        row = store.read(notion.pages[0])
        self.assertEqual(
            (row["company"], row["role"], row["what"]), ("NW", "Technical Project Manager", "Jim: call back Friday")
        )
        self.assertEqual(sorted(notion.writes[0][1]), ["Role"])
        different = FakeRecruiters([page("Riley Sample", company="Other Corp", role="", pid="q", url=self.SRC)])
        counts = run([opportunity()], different, live=True)
        self.assertEqual(
            (counts["created"], counts["updated"], len(different.pages)), (0, 1, 1)
        )  # the same message is the same row: a stored company is never replaced, and nothing is created
        self.assertEqual(store.read(different.pages[0])["company"], "Other Corp")

    def test_an_existing_row_under_the_corrected_key_wins_over_a_blank_row(self):
        notion = FakeRecruiters(
            [
                page("Riley Sample", pid="blank", url=self.SRC),
                page(
                    "Riley Sample",
                    "NW",
                    "Technical Project Manager",
                    what=WANT,
                    pid="full",
                    last="2026-10-12T15:00:00+00:00",
                    url=self.SRC,
                ),
            ]
        )
        counts = run([opportunity(received="2026-10-07T15:00:00+00:00")], notion, live=True)
        self.assertEqual((counts["existing"], counts["updated"], counts["created"], notion.writes), (1, 0, 0, []))

    def test_two_competing_matches_for_the_same_message_are_ambiguous_and_unchanged(self):
        notion = FakeRecruiters(
            [
                page("Riley Sample", pid="a", url=self.SRC),
                page("Riley Sample", role="Other", pid="b", url=self.SRC),
                page("riley sample", pid="c", url=self.SRC),
            ]
        )
        before = [store.read(p) for p in notion.pages]
        counts = run([opportunity()], notion, live=True)
        self.assertEqual((counts["ambiguous"], counts["created"], counts["updated"], notion.writes), (1, 0, 0, []))
        self.assertEqual([store.read(p) for p in notion.pages], before)
        mixed = FakeRecruiters(
            [page("Riley Sample", pid="a", url=self.SRC), page("Riley Sample", pid="b", url=self.OTHER)]
        )
        counts = run([opportunity()], mixed, live=True)
        self.assertEqual(
            (
                counts["updated"],
                counts["ambiguous"],
                store.read(mixed.pages[0])["company"],
                store.read(mixed.pages[1])["company"],
            ),
            (1, 0, "NW", ""),
        )

    def test_a_done_row_from_the_same_message_is_kept_and_a_done_row_from_another_is_not_touched(self):
        notion = FakeRecruiters([page("Riley Sample", done=True, active=False, pid="done", url=self.SRC)])
        counts = run([opportunity()], notion, live=True)
        self.assertEqual(
            (counts["done_kept"], counts["created"], counts["updated"], notion.writes, len(notion.pages)),
            (1, 0, 0, [], 1),
        )
        other = FakeRecruiters(
            [page("Riley Sample", done=True, active=False, what="Jim called", pid="done2", url=self.OTHER)]
        )
        counts = run([opportunity()], other, live=True)
        row = store.read(other.pages[0])
        self.assertEqual(
            (
                counts["done_kept"],
                counts["created"],
                len(other.pages),
                row["done"],
                row["what"],
                row["company"],
                row["source_url"],
            ),
            (0, 1, 2, True, "Jim called", "", self.OTHER),
        )

    def test_a_new_row_carries_the_request_and_is_read_back(self):
        notion = FakeRecruiters()
        counts = run([opportunity()], notion, live=True)
        row = store.read(notion.pages[0])
        self.assertEqual(
            (counts["created"], counts["failed"], row["company"], row["role"], row["what"], row["needs_review"]),
            (1, 0, "NW", "Technical Project Manager", WANT, False),
        )
        self.assertEqual(run([opportunity()], notion, live=True)["existing"], 1)

    def test_a_write_that_does_not_read_back_is_a_failure_and_changes_no_state(self):
        notion = FakeRecruiters([page("Riley Sample", pid="p", url=self.SRC)], drop_writes=True)
        counts = failed_run(lambda: run([opportunity()], notion, live=True))
        self.assertEqual((counts["updated"], counts["failed"]), (0, 1))


class ActionStateTests(unittest.TestCase):
    """Needs Action on a new contact or a new reply, a follow-up two business days after Waiting, and Needs Action again
    when it comes due.
    """

    ROW = dict(person="Pat Example", company="Acme Staffing", role="Data Engineer", last="2026-10-06T15:00:00+00:00")

    def test_a_new_contact_starts_needs_action_and_is_read_back(self):
        notion = FakeRecruiters()
        run([signed()], notion, live=True)
        self.assertEqual(store.read(notion.pages[0])["action"], "Needs Action")

    def test_a_new_reply_reopens_waiting_and_blank_but_never_completed_dismissed_or_done(self):
        for before in ("Waiting", None, "Needs Action"):
            with self.subTest(before=before):
                notion = FakeRecruiters(
                    [page(**self.ROW, action=before, follow_up="2026-10-20" if before == "Waiting" else None)]
                )
                counts = run([signed(received="2026-10-08T09:00:00+00:00")], notion, live=True)
                row = store.read(notion.pages[0])
                self.assertEqual((counts["updated"], counts["failed"], row["action"]), (1, 0, "Needs Action"))
                if before == "Waiting":
                    self.assertEqual(row["follow_up"], "2026-10-20")  # the human's date is kept
        for before in ("Completed", "Dismissed"):  # history: zero writes and the full row unchanged
            with self.subTest(before=before):
                notion = FakeRecruiters([page(**self.ROW, action=before)])  # newer message
                prior = store.read(notion.pages[0])
                counts = run([signed(received="2026-10-08T09:00:00+00:00")], notion, live=True)
                self.assertEqual((counts["updated"], counts["created"], counts["failed"], notion.writes), (0, 0, 0, []))
                self.assertEqual(store.read(notion.pages[0]), prior)
        notion = FakeRecruiters([page(**self.ROW, done=True, active=False, action="Waiting", follow_up="2026-10-01")])
        counts = run([signed(received="2026-10-08T09:00:00+00:00")], notion, live=True)
        self.assertEqual((counts["done_kept"], notion.writes), (1, []))

    def test_an_older_message_does_not_reopen(self):
        notion = FakeRecruiters(
            [page(**dict(self.ROW, last="2026-10-09T15:00:00+00:00"), action="Waiting", follow_up="2026-10-20")]
        )
        run([signed(received="2026-10-07T09:00:00+00:00")], notion, live=True)
        self.assertEqual((store.read(notion.pages[0])["action"], notion.writes), ("Waiting", []))

    def test_waiting_without_a_date_gets_two_business_days_and_replay_is_stable(self):
        notion = FakeRecruiters([page(**self.ROW, action="Waiting")])
        counts = run([], notion, live=True)
        row = store.read(notion.pages[0])
        self.assertEqual(
            (counts["waiting"], counts["scheduled"], counts["failed"], row["action"], row["follow_up"]),
            (1, 1, 0, "Waiting", "2026-10-12"),
        )
        again = run([], notion, live=True)
        self.assertEqual((again["scheduled"], again["reopened_due"], len(notion.writes)), (0, 0, 1))

    def test_a_due_follow_up_returns_to_needs_action_and_a_future_one_waits(self):
        notion = FakeRecruiters(
            [
                page(**self.ROW, action="Waiting", follow_up="2026-10-08", pid="due"),
                page(**dict(self.ROW, person="Sam Sample"), action="Waiting", follow_up="2026-10-09", pid="later"),
            ]
        )
        counts = run([], notion, live=True)
        rows = {p["id"]: store.read(p) for p in notion.pages}
        self.assertEqual(
            (counts["reopened_due"], rows["due"]["action"], rows["due"]["follow_up"], rows["later"]["action"]),
            (1, "Needs Action", "2026-10-08", "Waiting"),
        )

    def test_an_inactive_waiting_row_is_never_scheduled_or_reopened(self):
        notion = FakeRecruiters(
            [
                page(**self.ROW, active=False, action="Waiting", pid="blank"),
                page(
                    **dict(self.ROW, person="Sam Sample"),
                    active=False,
                    action="Waiting",
                    follow_up="2026-10-01",
                    pid="due",
                ),
            ]
        )
        prior = [store.read(p) for p in notion.pages]
        counts = run([], notion, live=True)
        self.assertEqual(
            (counts["waiting"], counts["would_schedule"], counts["would_reopen_due"], notion.writes), (2, 0, 0, [])
        )
        self.assertEqual([store.read(p) for p in notion.pages], prior)

    def test_dry_run_counts_follow_ups_and_writes_nothing(self):
        notion = FakeRecruiters(
            [
                page(**self.ROW, action="Waiting"),
                page(**dict(self.ROW, person="Sam Sample"), action="Waiting", follow_up="2026-10-01"),
            ]
        )
        counts = run([], notion)
        self.assertEqual((counts["would_schedule"], counts["would_reopen_due"], notion.writes), (1, 1, []))

    def test_a_lost_follow_up_write_is_a_failure(self):
        notion = FakeRecruiters([page(**self.ROW, action="Waiting")], drop_writes=True)
        counts = failed_run(lambda: run([], notion, live=True))
        self.assertEqual((counts["scheduled"], counts["failed"]), (0, 1))

    def test_business_days_skip_the_weekend(self):
        from datetime import date

        self.assertEqual(store.add_business_days(date(2026, 10, 8), 2), date(2026, 10, 12))  # Thu -> Mon
        self.assertEqual(store.add_business_days(date(2026, 10, 10), 2), date(2026, 10, 13))  # Sat -> Tue
