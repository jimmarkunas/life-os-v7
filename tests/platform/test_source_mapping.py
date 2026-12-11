from tests.platform.test_followup_fetchers import *


class Mapping(unittest.TestCase):
    def test_jira_rows_pass_the_normalizer(self):
        client = fake_jira(
            [
                {
                    "issues": [
                        {
                            "key": "LIFE-7",
                            "fields": {"summary": "Sample ticket", "updated": "2026-11-16T14:00:40.594-0600"},
                        }
                    ],
                    "isLast": True,
                }
            ]
        )
        out = delta("jira", client)
        self.assertEqual(
            (out.status, [(i["native_id"], i["link"], i["title"], i["observed_at"]) for i in out.items]),
            ("ok", [("LIFE-7", JIRA_BASE + "/browse/LIFE-7", "Sample ticket", "2026-11-16T20:00:40.594000+00:00")]),
        )
        self.assertEqual(client.calls[0][1][0], "/rest/api/3/search/jql")

    def test_jira_follows_the_page_token(self):
        client = fake_jira(
            [
                {
                    "issues": [{"key": "LIFE-1", "fields": {"updated": "2026-11-16T10:00:00.000+0000"}}],
                    "nextPageToken": "tok",
                    "isLast": False,
                },
                {"issues": [{"key": "LIFE-2", "fields": {"updated": "2026-11-16T11:00:00.000+0000"}}], "isLast": True},
            ]
        )
        rows = run("jira", client)
        self.assertEqual([r["key"] for r in rows], ["LIFE-1", "LIFE-2"])
        self.assertEqual(client.calls[1][1][1]["nextPageToken"], "tok")

    def test_calendar_rows_and_no_attendees_or_description(self):
        client = FakeCal(
            [
                {
                    "id": "ev1",
                    "htmlLink": "https://calendar.example.com/ev1",
                    "updated": "2026-11-16T15:00:00.000Z",
                    "summary": "Planning call",
                    "description": "private notes",
                    "attendees": [{"email": "x@example.com"}],
                }
            ]
        )
        out = delta("calendar", client)
        self.assertEqual((out.status, out.items[0]["native_id"], out.items[0]["title"]), ("ok", "ev1", "Planning call"))
        self.assertNotIn("attendees", repr(run("calendar", client)))
        self.assertNotIn("private notes", repr(run("calendar", client)))

    def test_gmail_uses_metadata_only(self):
        client = make_gmail(
            {
                "m1": {
                    "id": "m1",
                    "internalDate": "1794860000000",
                    "payload": {
                        "headers": [
                            {"name": "Subject", "value": "Sample subject"},
                            {"name": "From", "value": "a@example.com"},
                        ]
                    },
                }
            }
        )
        out = delta("gmail", client)
        self.assertEqual((out.status, out.items[0]["native_id"], out.items[0]["title"]), ("ok", "m1", "Sample subject"))
        self.assertTrue(out.items[0]["link"].startswith("https://mail.google.com/"))
        self.assertNotIn("a@example.com", repr(run("gmail", client)))

    def test_outlook_rows(self):
        client = FakeOutlook(
            [
                {
                    "id": "o1",
                    "webLink": "https://outlook.example.com/o1",
                    "receivedDateTime": "2026-11-16T16:00:00Z",
                    "subject": "Sample",
                }
            ]
        )
        out = delta("outlook", client)
        self.assertEqual((out.status, out.items[0]["native_id"], out.items[0]["title"]), ("ok", "o1", "Sample"))
        self.assertEqual(client.calls[0]["fields"], F.OUTLOOK_FIELDS)

    def test_todoist_rows(self):
        client = FakeTodoist(
            [
                {
                    "id": "t1",
                    "content": "Send the sample summary",
                    "updated_at": "2026-11-16T17:00:00Z",
                    "description": "private",
                }
            ]
        )
        out = delta("todoist", client)
        self.assertEqual(
            (out.status, out.items[0]["native_id"], out.items[0]["title"], out.items[0]["link"]),
            ("ok", "t1", "Send the sample summary", "https://app.todoist.com/app/task/t1"),
        )
        self.assertNotIn("private", repr(run("todoist", client)))

    def test_notion_and_interview_rows_cover_every_shared_page(self):
        client = make_notion(
            [
                page("22222222-2222-2222-2222-222222222222", "2026-11-16T13:00:00.000Z", "Page two"),
                page("11111111-1111-1111-1111-111111111111", "2026-11-16T12:00:00.000Z", "Page one"),
            ],
            size=1,
        )
        out = delta("notion", client)
        self.assertEqual((out.status, sorted(i["title"] for i in out.items)), ("ok", ["Page one", "Page two"]))
        self.assertEqual([(c[0], c[1]) for c in client.calls], [("POST", "/search")] * 2)
        self.assertEqual(client.calls[0][2]["sort"], {"direction": "descending", "timestamp": "last_edited_time"})
        out = delta(
            "interview_os",
            make_notion([page("33333333-3333-3333-3333-333333333333", "2026-11-16T14:00:00.000Z", "Interview page")]),
        )
        self.assertEqual((out.status, out.items[0]["title"]), ("ok", "Interview page"))

    def test_notion_skips_the_integrations_own_edits_and_looks_back_one_day_on_a_first_read(self):
        recent, old = (
            (NOW - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            (NOW - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        )
        client = make_notion(
            [
                page("22222222-2222-2222-2222-222222222222", recent, "Mine", by="person-1"),
                page("33333333-3333-3333-3333-333333333333", recent, "Robot", by="bot-self"),
                page("11111111-1111-1111-1111-111111111111", old, "Two days old", by="person-1"),
            ]
        )
        self.assertEqual([r["title"] for r in run("notion", client)], ["Mine"])
        broken = make_notion([page("22222222-2222-2222-2222-222222222222", recent, "Robot", by="bot-self")])
        broken.call = lambda method, path, body=None: (
            (_ for _ in ()).throw(RuntimeError("no"))
            if method == "GET"
            else SharedNotion.call(broken, method, path, body)
        )
        self.assertEqual(
            [r["title"] for r in run("notion", broken)], ["Robot"]
        )  # an unreadable own id means nothing is skipped

    def test_notion_search_stops_at_the_checkpoint(self):
        client = make_notion(
            [
                page("22222222-2222-2222-2222-222222222222", "2026-11-16T20:30:00.000Z", "New"),
                page("11111111-1111-1111-1111-111111111111", "2026-11-16T10:00:00.000Z", "Old"),
                page("44444444-4444-4444-4444-444444444444", "2026-11-16T09:00:00.000Z", "Older"),
            ],
            size=1,
        )
        rows = run("notion", client, since=NOW - timedelta(hours=1))
        self.assertEqual([r["title"] for r in rows], ["New"])
        self.assertEqual(len(client.calls), 2)  # it did not page past the first older page

    def test_notion_search_is_row_capped_and_bounded(self):
        rows = [
            page(f"{i:08d}-0000-0000-0000-000000000000", "2026-11-16T20:30:00.000Z", "p") for i in range(F.MAX_ROWS + 5)
        ]
        self.assertEqual(len(run("notion", make_notion(rows, size=100))), F.MAX_ROWS + 1)
        endless = make_notion(
            [page("55555555-5555-5555-5555-555555555555", "2026-11-16T20:30:00.000Z", "p")] * (F.MAX_PAGES * 100 + 1),
            size=100,
        )
        self.assertEqual(len(run("notion", endless)), F.MAX_ROWS + 1) if F.MAX_ROWS < F.MAX_PAGES * 100 else None
