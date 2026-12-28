"""(synthetic): read-only Gmail, Drive and Calendar for two named accounts, with a fake Google."""

import base64
import hashlib
import io
import json
import re
import unittest
import urllib.error
from unittest import mock
import urllib.parse
from pathlib import Path

from lifeos.platform import google_read as G
from tests.platform.test_drive_text import xlsx

ROOT = Path(__file__).resolve().parents[2]
CREDS = {"client_id": "cid", "client_secret": "csecret-xxxxxxxx", "refresh_token": "rtoken-xxxxxxxx"}
OWNERS = {"at-personal": "alice@example.com", "at-bytalos": "bob@example.com"}
SYNTHETIC_OWNER_SHA256 = {
    "personal": hashlib.sha256(b"alice@example.com").hexdigest(),
    "bytalos": hashlib.sha256(b"bob@example.com").hexdigest(),
}


def setUpModule():
    patcher = mock.patch.dict(G.OWNER_SHA256, SYNTHETIC_OWNER_SHA256)  # the shipped hashes are the real accounts'
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


EVENTS = [
    {
        "id": "ev1",
        "summary": "Standup",
        "status": "confirmed",
        "start": {"dateTime": "2026-12-01T09:00:00-06:00"},
        "end": {"dateTime": "2026-12-01T09:30:00-06:00"},
        "location": "Room 1",
        "organizer": {"email": "Boss@Example.COM"},
        "attendees": [
            {"email": "x@example.com", "displayName": "Alex Example"},
            {"email": "self@example.com", "displayName": "Calendar Owner", "self": True},
            {"email": "y@example.com", "displayName": "Sam Sample"},
        ],
        "description": "agenda api_key: 0123456789abcdef " + "d" * 5000,
    },
    {"id": "ev2", "summary": "Holiday", "start": {"date": "2026-12-25"}, "end": {"date": "2026-12-26"}},
]
T0, T1 = "2026-12-01T00:00:00Z", "2026-12-08T00:00:00-06:00"


class FakeGoogle:
    """An opener that answers like Google for the four reads and records every request."""

    def __init__(
        self,
        revoked=False,
        scope="https://www.googleapis.com/auth/gmail.readonly https://www.googleapis.com/auth/drive.readonly "
        "https://www.googleapis.com/auth/calendar.readonly",
    ):
        self.requests, self.revoked, self.scope = [], revoked, scope

    def __call__(self, request, timeout=None):
        self.requests.append((request.get_method(), request.full_url, dict(request.header_items())))
        url = request.full_url
        if url == G.TOKEN_URL:
            if self.revoked:
                raise urllib.error.HTTPError(url, 400, "bad", {}, io.BytesIO(b'{"error":"invalid_grant"}'))
            refresh = urllib.parse.parse_qs(request.data.decode())["refresh_token"][0]
            return self._reply({"access_token": "at-" + refresh, "scope": self.scope})
        if url in G.WHO.values():
            email = OWNERS.get(request.get_header("Authorization", "").split(" ")[-1], "stranger@example.com")
            if "calendar" in url:
                return self._reply({"id": email})  # the primary calendar's id is the account's address
            return self._reply({"emailAddress": email} if "gmail" in url else {"user": {"emailAddress": email}})
        if "/calendarList?" in url:
            return self._reply(
                {
                    "items": [
                        {
                            "id": "alice@example.com",
                            "summary": "Alice",
                            "primary": True,
                            "accessRole": "owner",
                            "timeZone": "America/Chicago",
                        }
                    ]
                }
            )
        if "/events?" in url:
            return self._reply({"items": EVENTS, "nextPageToken": "more"})
        if "/messages?" in url:
            if "q=latest" in url:  # the older message is listed first
                return self._reply(
                    {
                        "messages": [
                            {"id": "msg111111", "threadId": "thr222222"},
                            {"id": "msg333333", "threadId": "thr444444"},
                        ]
                    }
                )
            return self._reply({"messages": [{"id": "msg111111", "threadId": "thr222222"}]})
        if "/messages/" in url:
            if "format=minimal" in url:  # the older id is listed first, the newer date belongs to the second
                dates = {"msg111111": "1796083200000", "msg333333": "1796169600000"}
                mid = url.split("/messages/")[1].split("?")[0]
                return self._reply({"id": mid, "internalDate": dates[mid]})
            if "format=metadata" in url:
                return self._reply(
                    {
                        "id": "msg111111",
                        "threadId": "thr222222",
                        "internalDate": "1796083200000",
                        "snippet": "must not escape",
                        "payload": {
                            "headers": [
                                {"name": "From", "value": "Alex Example <alex@example.com>"},
                                {"name": "To", "value": "Sam Sample <sam@example.com>"},
                                {"name": "Subject", "value": "must not escape"},
                            ],
                            "body": {"data": "must not escape"},
                        },
                    }
                )
            body = base64.urlsafe_b64encode(b"hello body").decode()
            return self._reply(
                {
                    "id": "msg111111",
                    "threadId": "thr222222",
                    "snippet": "hello",
                    "payload": {
                        "headers": [{"name": "Subject", "value": "S"}, {"name": "X-Other", "value": "no"}],
                        "mimeType": "multipart/alternative",
                        "parts": [
                            {"mimeType": "text/html", "body": {"data": body}},
                            {"mimeType": "text/plain", "body": {"data": body}},
                        ],
                    },
                }
            )
        if "spreadsheetml" in url:
            tabs = {"One": [["id", "note"], ["S-1", "see S-2"]], "Two": [["id", "note"], ["S-2", "two lines"]]}
            tabs["Three"] = [["password: made-up-1"]]
            return self._raw(xlsx(tabs))
        if "/export?" in url:
            return self._raw(b"doc text")
        if "alt=media" in url:
            return self._raw(b"plain file")
        if "/files?" in url:
            return self._reply(
                {
                    "files": [
                        {
                            "id": "file111111",
                            "name": "n",
                            "mimeType": "text/plain",
                            "modifiedTime": "2026-11-01T00:00:00Z",
                            "webViewLink": "https://drive.example/file111111",
                        }
                    ]
                }
            )
        if "/files/" in url:
            return self._reply(
                {
                    "id": "file111111",
                    "name": "n",
                    "mimeType": "application/vnd.google-apps.document"
                    if "doc" in url
                    else G.GOOGLE_SHEET
                    if "sheet" in url
                    else "text/plain",
                    "modifiedTime": "2026-11-01T00:00:00Z",
                    "webViewLink": "https://drive.example/file111111",
                }
            )
        raise AssertionError(url)

    @staticmethod
    def _raw(body):
        class R(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        return R(body)

    def _reply(self, body):
        return self._raw(json.dumps(body).encode())


def creds_for(account, service):
    return {**CREDS, "refresh_token": account}


def google(**kw):
    fake = FakeGoogle(**kw)
    return G.Google(creds_for, fake), fake


class Reads(unittest.TestCase):
    def test_gmail_headers_uses_only_bounded_from_to_metadata_and_returns_no_body_fields(self):
        client, fake = google()
        out = client.gmail_headers("personal", "2026-12-01", 250)
        self.assertEqual(
            out,
            {
                "account": "personal",
                "service": "gmail",
                "results": [
                    {
                        "id": "msg111111",
                        "thread_id": "thr222222",
                        "internal_date": "1796083200000",
                        "from": "Alex Example <alex@example.com>",
                        "to": "Sam Sample <sam@example.com>",
                    }
                ],
                "truncated": False,
                "next_page_token": None,
            },
        )
        listing = urllib.parse.parse_qs(urllib.parse.urlparse(fake.requests[-2][1]).query)
        message = urllib.parse.parse_qs(urllib.parse.urlparse(fake.requests[-1][1]).query)
        self.assertEqual(listing["q"], ["after:2026/12/01"])
        self.assertEqual(listing["maxResults"], ["100"])
        self.assertEqual(message["format"], ["metadata"])
        self.assertEqual(message["metadataHeaders"], ["From", "To"])
        self.assertEqual(message["fields"], ["id,threadId,internalDate,payload(headers(name,value))"])
        self.assertNotIn("body", out)
        self.assertNotIn("snippet", out)

    def test_gmail_headers_refuses_bytalos_and_invalid_dates_before_any_request(self):
        client, fake = google()
        for account, after, reason in (
            ("bytalos", "2026-12-01", "unknown_account"),
            ("personal", "bad", "bad_date"),
            ("personal", "2026-13-01", "bad_date"),
        ):
            with self.assertRaises(G.GoogleError) as caught:
                client.gmail_headers(account, after)
            self.assertEqual(caught.exception.reason, reason)
        self.assertEqual(fake.requests, [])

    def test_gmail_headers_takes_an_optional_before_day_and_refuses_a_bad_one_before_any_request(self):
        client, fake = google()
        client.gmail_headers("personal", "2026-01-01", before="2026-03-05")
        listing = urllib.parse.parse_qs(urllib.parse.urlparse(fake.requests[-2][1]).query)
        self.assertEqual(listing["q"], ["after:2026/01/01 before:2026/03/05"])
        client, fake = google()
        for bad in ("soon", "2026-13-01", 5):
            with self.assertRaises(G.GoogleError) as caught:
                client.gmail_headers("personal", "2026-01-01", before=bad)
            self.assertEqual(caught.exception.reason, "bad_date")
        self.assertEqual(fake.requests, [])

    def test_gmail_headers_passes_an_opaque_page_token_through_url_encoding(self):
        client, fake = google()
        client.gmail_headers("personal", "2025-12-15", page_token="next/+ token")
        listing = urllib.parse.parse_qs(urllib.parse.urlparse(fake.requests[-2][1]).query)
        self.assertEqual(listing["pageToken"], ["next/+ token"])

    def test_each_tool_returns_the_account_and_ids_and_trims_text(self):
        client, fake = google()
        out = client.gmail_search("personal", "latest")
        self.assertEqual(out["account"], "personal")
        self.assertEqual(
            [(r["id"], r["internal_date"]) for r in out["results"]],
            [("msg333333", "1796169600000"), ("msg111111", "1796083200000")],
        )  # sorted by internal date, newest first, whatever order Google listed them in
        self.assertEqual(out["order"], "internal_date_newest_first")
        self.assertEqual(out["results"][0]["date_ct"], "Dec 1, 2026, 6:00 PM CT")
        self.assertEqual(
            client.gmail_search("personal", "from:x")["results"][0]["id"], "msg111111"
        )  # one hit stays one hit
        mail = client.gmail_read("bytalos", "msg111111")
        self.assertEqual(
            (mail["account"], mail["id"], mail["headers"], mail["text"]),
            ("bytalos", "msg111111", {"subject": "S"}, "hello body"),
        )  # plain text, not the html part
        found = client.drive_search("personal", "it's a test")
        self.assertEqual((found["results"][0]["id"], found["results"][0]["account"]), ("file111111", "personal"))
        self.assertEqual(found["results"][0]["web_view_link"], "https://drive.example/file111111")
        self.assertIn("it%5C%27s", fake.requests[-1][1])  # a quote in the query is escaped, not injected
        drive = client.drive_read("bytalos", "file111111")
        self.assertEqual((drive["text"], drive["web_view_link"]), ("plain file", "https://drive.example/file111111"))
        self.assertEqual(
            client.drive_read("bytalos", "docfile111")["text"], "doc text"
        )  # a Google Doc is exported as plain text
        big = G.Google(creds_for, FakeGoogle()).drive_read("personal", "file111111")
        self.assertFalse(big["truncated"])

    def test_a_sheet_reads_every_tab_and_gives_a_question_its_row_without_the_private_lines(self):
        client, fake = google()
        whole = client.drive_read("personal", "sheet11111")
        self.assertIn("[One, row 2] S-1 | see S-2\n[Two, header] id | note", whole["text"])
        self.assertNotIn("made-up-1", str(whole))
        self.assertEqual((whole["private_lines_left_out"], whole["text_note"]), (1, None))
        asked = client.drive_read("personal", "sheet11111", "S-2", "What does S-2 say?")
        self.assertEqual(asked["text"].split("\n")[:2], ["[Two, header] id | note", "[Two, row 2] S-2 | two lines"])
        none = client.drive_read("personal", "sheet11111", None, "Who repairs bicycles?")
        self.assertEqual((none["text"], none["text_note"]), ("", "no_matching_text"))
        self.assertTrue(all(method == "GET" for method, url, _ in fake.requests if "/files/" in url))

    def test_every_google_request_is_a_get_except_the_one_token_exchange(self):
        client, fake = google()
        client.gmail_search("personal", "q")
        client.gmail_read("personal", "msg111111")
        client.drive_search("personal", "q")
        client.drive_read("personal", "file111111")
        methods = {(m, url == G.TOKEN_URL) for m, url, _ in fake.requests}
        self.assertEqual(methods, {("GET", False), ("POST", True)})
        self.assertTrue(
            all(h.get("Authorization", "").startswith("Bearer ") for m, u, h in fake.requests if m == "GET")
        )

    def test_there_is_no_send_modify_delete_label_upload_or_share_route_in_the_source(self):
        text = (ROOT / "lifeos/platform/google_read.py").read_text()
        code = "\n".join(line.split("#")[0] for line in text.splitlines())
        for word in (
            "/send",
            "/modify",
            "/trash",
            "/delete",
            "batchModify",
            "labels",
            "/upload",
            "permissions",
            "method=\"PUT\"",
            "method=\"DELETE\"",
            "method=\"PATCH\"",
        ):
            self.assertNotIn(word, code, word)
        self.assertEqual(sorted(set(re.findall(r"method=\"([A-Z]+)\"", code))), ["GET", "POST"])
        self.assertEqual(
            set(G.SCOPE.values()),
            {
                "https://www.googleapis.com/auth/gmail.readonly",
                "https://www.googleapis.com/auth/drive.readonly",
                "https://www.googleapis.com/auth/calendar.readonly",
            },
        )  # what is ASKED for is read-only

    def test_an_omitted_or_unknown_account_is_refused_before_google_is_called(self):
        client, fake = google()
        for account, reason in (
            (None, "account_required"),
            ("", "account_required"),
            ("work", "unknown_account"),
            ("PERSONAL", "unknown_account"),
            (["personal"], "account_required"),
        ):  # a list is not an account name
            for call in (
                lambda a=account: client.gmail_search(a, "q"),
                lambda a=account: client.drive_read(a, "file111111"),
            ):
                with self.assertRaises(G.GoogleError) as raised:
                    call()
                self.assertEqual(raised.exception.reason, reason, account)
        self.assertEqual(fake.requests, [])

    def test_a_token_with_a_wider_read_capable_scope_is_used_for_reads_only(self):
        for scope in (
            "https://www.googleapis.com/auth/gmail.modify",
            "https://mail.google.com/",
            "https://www.googleapis.com/auth/gmail.readonly https://www.googleapis.com/auth/userinfo.email",
        ):
            client, fake = google(scope=scope)
            self.assertEqual(client.gmail_search("personal", "q")["account"], "personal")
            self.assertEqual({m for m, u, h in fake.requests if u != G.TOKEN_URL}, {"GET"})
        client, _ = google(scope="https://www.googleapis.com/auth/drive")
        self.assertEqual(client.drive_search("personal", "q")["account"], "personal")

    def test_a_sign_in_is_kept_between_calls_and_dropped_when_the_credential_changes_or_google_refuses_it(self):
        fake, given = FakeGoogle(), {"client_id": "cid", "client_secret": "s" * 10, "refresh_token": "personal"}
        state = {"creds": lambda account, service: dict(given), "opener": lambda *a, **k: ask(*a, **k)}
        signed_in = lambda: sum(url == G.TOKEN_URL for _, url, _ in fake.requests)
        ask, search = fake, lambda: G.run("drive_search", {"account": "personal", "query": "q"}, state)
        with mock.patch.dict(G.OWNER_SHA256, SYNTHETIC_OWNER_SHA256):
            search(), search()
            self.assertEqual(signed_in(), 1)
            given["client_secret"] = "t" * 10  # another credential stands behind it: never the old token
            search()
            self.assertEqual(signed_in(), 2)

            def refuses(request, timeout=None):
                raise urllib.error.HTTPError(request.full_url, 401, "no", {}, io.BytesIO(b"{}"))

            ask = refuses
            with self.assertRaisesRegex(G.GoogleError, "consent_revoked"):
                search()
            ask = fake
            search()
            self.assertEqual(signed_in(), 3)
            with mock.patch.object(G.time, "monotonic", return_value=G.time.monotonic() + G.TOKEN_SECONDS + 1):
                search()
            self.assertEqual(signed_in(), 4)

    def test_a_revoked_consent_a_narrow_scope_and_no_credential_have_fixed_reasons(self):
        for client, reason in (
            (google(revoked=True)[0], "consent_revoked"),
            (google(scope="https://www.googleapis.com/auth/gmail.compose")[0], "scope_missing"),
            (G.Google(lambda a, s: None, FakeGoogle()), "not_configured"),
        ):
            with self.assertRaises(G.GoogleError) as raised:
                client.gmail_search("personal", "q")
            self.assertEqual(raised.exception.reason, reason)

    def test_a_token_that_belongs_to_another_mailbox_is_wrong_account_and_no_data_is_read(self):
        fake = FakeGoogle()
        swapped = G.Google(
            lambda account, service: {**CREDS, "refresh_token": "bytalos" if account == "personal" else "personal"},
            fake,
        )
        for call in (
            lambda: swapped.gmail_search("personal", "q"),
            lambda: swapped.drive_read("bytalos", "file111111"),
        ):
            with self.assertRaises(G.GoogleError) as raised:
                call()
            self.assertEqual(raised.exception.reason, "wrong_account")
        self.assertFalse([u for m, u, h in fake.requests if "/messages" in u or "/files" in u])
        stranger = G.Google(lambda a, s: {**CREDS, "refresh_token": "nobody"}, FakeGoogle())
        with self.assertRaises(G.GoogleError) as raised:
            stranger.drive_search("personal", "q")
        self.assertEqual(raised.exception.reason, "wrong_account")

    def test_a_secret_in_a_body_is_refused_and_ids_are_validated(self):
        client, fake = google()
        with self.assertRaises(G.GoogleError) as raised:
            client.gmail_read("personal", "../x")
        self.assertEqual(raised.exception.reason, "bad_id")
        self.assertEqual(G._clean({"text": "short"})["truncated"], False)
        out = G._clean(
            {
                "text": "see https://x.example/a?token=abcdef123456 and password = hunter2hunter2",
                "snippet": "api_key: 0123456789abcdef",
                "headers": {"subject": "ok"},
            }
        )
        self.assertEqual((out["redacted"], out["headers"]), (3, {"subject": "ok"}))
        self.assertFalse(G.SECRET.search(json.dumps(out)))
        self.assertNotIn("hunter2", json.dumps(out))

    def test_the_token_never_appears_in_an_error_or_a_result(self):
        client, _ = google(revoked=True)
        try:
            client.drive_search("personal", "q")
        except G.GoogleError as error:
            self.assertNotIn("rtoken", repr(error) + str(error))
        ok, _ = google()
        self.assertNotIn("at-personal", json.dumps(ok.gmail_search("personal", "q")))


class Calendar(unittest.TestCase):
    def test_calendar_list_and_events_return_only_the_named_account_and_reduced_fields(self):
        client, fake = google()
        listed = client.calendar_list("bytalos")
        self.assertEqual((listed["account"], listed["service"]), ("bytalos", "calendar"))
        self.assertEqual(listed["results"][0]["id"], "alice@example.com")
        out = client.calendar_events("personal", T0, T1)
        self.assertEqual((out["account"], out["calendar_id"], out["has_more"]), ("personal", "primary", True))
        first, second = out["results"]
        self.assertEqual(
            (first["id"], first["summary"], first["start"], first["location"], first["status"]),
            ("ev1", "Standup", "2026-12-01T09:00:00-06:00", "Room 1", "confirmed"),
        )
        self.assertEqual((first["organizer_domain"], first["attendee_count"]), ("example.com", 3))
        self.assertNotIn("x@example.com", json.dumps(out))  # an attendee address never leaves
        self.assertNotIn("boss@", json.dumps(out).lower())  # nor the organizer's local part
        self.assertEqual(
            (second["start"], second["organizer_domain"], second["attendee_count"]), ("2026-12-25", None, 0)
        )
        self.assertEqual((first["start_ct"], first["end_ct"]), ("Dec 1, 2026, 9:00 AM CT", "Dec 1, 2026, 9:30 AM CT"))
        self.assertEqual(second["start_ct"], "Dec 25, 2026 (all day CT)")
        url = [u for m, u, h in fake.requests if "/events?" in u][0]
        query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        self.assertEqual(
            (query["timeMin"], query["timeMax"], query["maxResults"]),
            (["2026-12-01T00:00:00Z"], ["2026-12-08T06:00:00Z"], ["25"]),
        )  # the offset time is normalised to UTC
        self.assertIn("/calendars/primary/events?", url)
        self.assertIn("next_page_token", out)

    def test_calendar_attendee_identities_are_returned_only_for_the_graph_refresh_client(self):
        fake = FakeGoogle()
        state = {
            "creds": creds_for,
            "opener": fake,
            "now": lambda: G.datetime.datetime(2026, 12, 15, 22, 30, tzinfo=G.datetime.timezone.utc),
        }
        args = {"account": "personal", "time_min": T0, "time_max": T1}
        ordinary = G.run("calendar_events", args, state)
        graph = G.run("calendar_events", {**args, "_client": "graph-refresh"}, state)
        self.assertEqual((ordinary["fetched_at"], ordinary["freshness"]), ("Dec 15 2026, 4:30 PM CT", "fresh"))
        self.assertEqual(ordinary["results"][0]["start_ct"], "Dec 1, 2026, 9:00 AM CT")
        self.assertNotIn("attendees", ordinary["results"][0])
        self.assertEqual(
            graph["results"][0]["attendees"],
            [
                {"name": "Alex Example", "email": "x@example.com"},
                {"name": "Sam Sample", "email": "y@example.com"},
            ],
        )
        self.assertEqual(set(graph["results"][0]), {"id", "start", "end", "start_ct", "end_ct", "attendees"})
        self.assertNotIn("description", json.dumps(graph))
        self.assertNotIn("summary", json.dumps(graph))
        url = [u for m, u, h in fake.requests if "/events?" in u][-1]
        fields = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["fields"][0]
        self.assertNotIn("description", fields)
        self.assertNotIn("summary", fields)
        self.assertNotIn("self@example.com", json.dumps(graph))

    def test_the_graph_loader_gets_one_work_calendar_and_one_drive_file(self):
        fake = FakeGoogle()
        state = {"creds": creds_for, "opener": fake}
        args = {"account": "bytalos", "time_min": T0, "time_max": T1, "_client": "graph-refresh"}
        first = G.run("calendar_events", args, state)["results"][0]
        self.assertTrue("summary" in first and first["attendees"])
        with self.assertRaises(G.GoogleError):
            G.run("calendar_events", {**args, "calendar_id": "other@example.com"}, state)
        search = {"account": "personal", "query": "made-up", "_client": "graph-refresh"}
        self.assertTrue(G.run("drive_search", {**search, "_client": "claude-chat"}, state)["results"])
        self.assertEqual(G.run("drive_search", search, state)["results"], [])

    def test_calendar_events_passes_an_opaque_page_token_to_google(self):
        client, fake = google()
        client.calendar_events("personal", T0, T1, page_token="next-page")
        url = [u for m, u, h in fake.requests if "/events?" in u][0]
        self.assertEqual(urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["pageToken"], ["next-page"])

    def test_the_description_is_trimmed_and_scrubbed(self):
        client, _ = google()
        first = client.calendar_events("personal", T0, T1)["results"][0]
        self.assertEqual(first["description_truncated"], True)
        self.assertLessEqual(len(first["description"]), G.MAX_TEXT)
        out = client.calendar_events("personal", T0, T1)
        self.assertIn("[redacted]", first["description"])
        self.assertEqual(out["redacted"], 1)
        self.assertFalse(G.SECRET.search(json.dumps(out)))

    def test_a_calendar_id_is_validated_and_quoted_and_the_limit_is_capped(self):
        client, fake = google()
        client.calendar_events("personal", T0, T1, calendar_id="c_abc+def.x", limit=999)
        url = [u for m, u, h in fake.requests if "/events?" in u][0]
        self.assertIn("/calendars/c_abc%2Bdef.x/events?", url)
        self.assertIn("maxResults=25", url)
        for bad in ("a/b", "../x", "", "x" * 300, "a b", None, ["primary"]):
            with self.assertRaises(G.GoogleError) as raised:
                client.calendar_events("personal", T0, T1, calendar_id=bad)
            self.assertEqual(raised.exception.reason, "bad_id", bad)

    def test_the_window_is_required_ordered_zoned_and_at_most_62_days(self):
        client, fake = google()
        for low, high in (
            (None, T1),
            (T0, None),
            ("2026-12-01", T1),  # no time
            ("2026-12-01T00:00:00", T1),  # no offset
            ("tomorrow", T1),
            (T1, T0),  # reversed
            (T0, T0),  # empty
            (T0, "2027-03-01T00:00:00Z"),  # over 62 days
            (T0, 5),
        ):
            with self.assertRaises(G.GoogleError) as raised:
                client.calendar_events("personal", low, high)
            self.assertEqual(raised.exception.reason, "bad_window", (low, high))
        client.calendar_events("personal", T0, "2027-01-31T00:00:00Z")  # exactly 61 days: allowed
        self.assertEqual(len([u for m, u, h in fake.requests if "/events?" in u]), 1)  # the bad ones sent nothing

    def test_an_omitted_or_unknown_account_is_refused_before_any_http_for_calendar(self):
        client, fake = google()
        for account, reason in ((None, "account_required"), ("", "account_required"), ("work", "unknown_account")):
            for call in (
                lambda a=account: client.calendar_list(a),
                lambda a=account: client.calendar_events(a, T0, T1),
            ):
                with self.assertRaises(G.GoogleError) as raised:
                    call()
                self.assertEqual(raised.exception.reason, reason)
        self.assertEqual(fake.requests, [])
        for args in ({}, {"account": "work"}):
            with self.assertRaises(G.GoogleError):
                G.route("calendar_list", args, "personal")

    def test_only_get_is_sent_and_the_other_accounts_credential_is_never_used(self):
        used = []

        def creds(account, service):
            used.append((account, service))
            return {**CREDS, "refresh_token": account}

        fake = FakeGoogle()
        client = G.Google(creds, fake)
        client.calendar_list("personal")
        client.calendar_events("personal", T0, T1)
        self.assertEqual(set(used), {("personal", "calendar")})
        self.assertEqual({m for m, u, h in fake.requests if u != G.TOKEN_URL}, {"GET"})
        self.assertEqual([m for m, u, h in fake.requests if u == G.TOKEN_URL], ["POST"])  # one exchange, cached
        tokens = {h.get("Authorization") for m, u, h in fake.requests if m == "GET"}
        self.assertEqual(tokens, {"Bearer at-personal"})
        client.calendar_events("bytalos", T0, T1)
        self.assertEqual(set(used), {("personal", "calendar"), ("bytalos", "calendar")})

    def test_a_calendar_token_that_belongs_to_the_other_account_is_wrong_account_and_no_events_are_read(self):
        fake = FakeGoogle()
        swapped = G.Google(
            lambda account, service: {**CREDS, "refresh_token": "personal" if account == "bytalos" else "bytalos"}, fake
        )
        for call in (lambda: swapped.calendar_list("personal"), lambda: swapped.calendar_events("bytalos", T0, T1)):
            with self.assertRaises(G.GoogleError) as raised:
                call()
            self.assertEqual(raised.exception.reason, "wrong_account")
        self.assertFalse([u for m, u, h in fake.requests if "/events" in u or "calendarList" in u])

    def test_a_missing_credential_and_a_narrow_scope_have_fixed_reasons_and_the_env_names_are_the_calendar_ones(self):
        with self.assertRaises(G.GoogleError) as raised:
            G.Google(lambda a, s: None, FakeGoogle()).calendar_list("personal")
        self.assertEqual(raised.exception.reason, "not_configured")
        with self.assertRaises(G.GoogleError) as raised:
            google(scope="https://www.googleapis.com/auth/gmail.compose")[0].calendar_events("personal", T0, T1)
        self.assertEqual(raised.exception.reason, "scope_missing")
        creds = G.creds_from_env(
            {
                "GOOGLE_READ_CLIENT_ID": "c",
                "GOOGLE_READ_CLIENT_SECRET": "s",
                "GOOGLE_RW_PERSONAL_REFRESH": "rp",
                "GOOGLE_RW_BYTALOS_REFRESH": "rb",
            }
        )
        self.assertEqual(creds("personal", "calendar")["refresh_token"], "rp")
        self.assertEqual(creds("bytalos", "calendar")["refresh_token"], "rb")
        self.assertEqual(creds("personal", "write")["refresh_token"], "rp")  # the one combined token serves writes too
        self.assertIsNone(creds("personal", "gmail"))
        with self.assertRaises(G.GoogleError):  # the combined token's scope list is read by the Calendar reads
            google(scope="https://www.googleapis.com/auth/drive")[0].calendar_events("personal", T0, T1)
        google(scope="https://www.googleapis.com/auth/calendar.events")[0].calendar_events("personal", T0, T1)

    def test_the_operations_are_registered_read_only_and_routed_by_account(self):
        self.assertEqual({"calendar_list", "calendar_events"} <= set(G.OPS), True)
        self.assertEqual(
            set(G.OPS["calendar_events"][1]), {"account", "time_min", "time_max", "calendar_id", "limit", "page_token"}
        )
        self.assertEqual(
            G.route("calendar_events", {"account": "bytalos"}, "personal"), ("bytalos", "read", "bytalos", "buzz")
        )
        text = (ROOT / "lifeos/platform/google_read.py").read_text()
        self.assertNotIn("/events/", text)  # no single-event, insert, update or delete route
        self.assertNotIn("calendars.insert", text)


if __name__ == "__main__":
    unittest.main()
