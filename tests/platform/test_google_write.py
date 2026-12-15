"""(synthetic) Gmail drafts and labels, Drive files and Calendar events for two named accounts, with a fake Google."""

import hashlib
import io
import json
import re
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest import mock

from lifeos.platform import google_read as GR
from lifeos.platform import google_write as W

ROOT = Path(__file__).resolve().parents[2]
CREDS = {"client_id": "cid", "client_secret": "csecret-xxxxxxxx", "refresh_token": "rtoken-xxxxxxxx"}
OWNERS = {"at-personal": "alice@example.com", "at-bytalos": "bob@example.com"}
SYNTH = {
    "personal": hashlib.sha256(b"alice@example.com").hexdigest(),
    "bytalos": hashlib.sha256(b"bob@example.com").hexdigest(),
}
THREE = " ".join(sorted(W.WRITE_SCOPES))
START, END = "2026-12-02T09:00:00-06:00", "2026-12-02T10:00:00-06:00"


def setUpModule():
    patcher = mock.patch.dict(GR.OWNER_SHA256, SYNTH)
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


class Raw(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeGoogle:
    """A stateful opener: Gmail drafts and labels, Drive files and Calendar events, recording every request.
    `fail_next` makes the next mutating call to a path containing the text raise an ambiguous 500 (after applying it when
    `apply` is true, the case where Google did the write but the reply was lost)."""

    def __init__(self, scope=THREE, revoked=False):
        self.requests, self.scope, self.revoked = [], scope, revoked
        self.events, self.files, self.drafts, self.labels = {}, {}, {}, {}
        self.fail_next, self.apply, self.n = None, False, 0
        self.user_labels = {"Work": "Label_1", "Later": "Label_2"}

    def __call__(self, request, timeout=None):
        method, url = request.get_method(), request.full_url
        self.requests.append((method, url, dict(request.header_items()), request.data))
        parts = urllib.parse.urlparse(url)
        path, query = parts.path, urllib.parse.parse_qs(parts.query)
        if url == GR.TOKEN_URL:
            if self.revoked:
                raise urllib.error.HTTPError(url, 400, "bad", {}, io.BytesIO(b'{"error":"invalid_grant"}'))
            refresh = urllib.parse.parse_qs(request.data.decode())["refresh_token"][0]
            return self.ok({"access_token": "at-" + refresh, "scope": self.scope})
        who = request.get_header("Authorization", "").split(" ")[-1]
        data = (
            json.loads(request.data)
            if request.data and request.get_header("Content-type", "").startswith("application/json")
            else None
        )
        if path.endswith("/profile"):
            return self.ok({"emailAddress": OWNERS.get(who, "stranger@example.com")})
        mutating = method != "GET"
        if mutating and self.fail_next and self.fail_next in path:
            self.fail_next, lost = None, True
            if self.apply:
                self.apply = False
                self.handle(method, path, query, data, request)
            raise urllib.error.HTTPError(url, 500, "boom", {}, io.BytesIO(b"{}"))
        return self.handle(method, path, query, data, request)

    def ok(self, body):
        return Raw(json.dumps(body).encode())

    def handle(self, method, path, query, data, request):
        if path.endswith("/labels"):
            return self.ok(
                {
                    "labels": [{"id": "INBOX", "name": "INBOX", "type": "system"}]
                    + [{"id": i, "name": n, "type": "user"} for n, i in self.user_labels.items()]
                }
            )
        if path.endswith("/drafts") and method == "POST":
            self.n += 1
            draft = {"id": f"draft{self.n:04d}", "message": {"id": f"msg{self.n:05d}", "labelIds": ["DRAFT"]}}
            self.drafts[draft["id"]] = draft
            return self.ok(draft)
        if "/drafts/" in path:
            return self.ok(self.drafts[path.rsplit("/", 1)[1]])
        if path.endswith("/modify"):
            mid = path.split("/")[-2]
            for d in self.drafts.values():
                if d["message"]["id"] == mid:
                    labels = set(d["message"]["labelIds"]) | set(data.get("addLabelIds", []))
                    d["message"]["labelIds"] = sorted(labels - set(data.get("removeLabelIds", [])))
                    return self.ok({"id": mid})
            raise urllib.error.HTTPError(path, 404, "no", {}, io.BytesIO(b"{}"))
        if "/messages/" in path:
            mid = path.rsplit("/", 1)[1]
            for d in self.drafts.values():
                if d["message"]["id"] == mid:
                    return self.ok({"id": mid, "labelIds": d["message"]["labelIds"]})
            raise urllib.error.HTTPError(path, 404, "no", {}, io.BytesIO(b"{}"))
        if path.startswith("/upload/drive") and method == "POST":
            body = request.data.decode()
            meta = json.loads(body.split("\r\n\r\n")[1].split("\r\n--")[0])
            content = body.split("\r\n\r\n", 2)[2].rsplit("\r\n--", 1)[0]
            self.n += 1
            fid = f"file{self.n:05d}"
            self.files[fid] = {
                "id": fid,
                "name": meta["name"],
                "mimeType": meta["mimeType"],
                "size": str(len(content.encode())),
                "appProperties": meta["appProperties"],
                "parents": meta.get("parents"),
                "content": content,
            }
            return self.ok({"id": fid})
        if path.startswith("/upload/drive") and method == "PATCH":
            f = self.files[path.rsplit("/", 1)[1]]
            f["content"], f["size"] = request.data.decode(), str(len(request.data))
            return self.ok({"id": f["id"]})
        if path == "/drive/v3/files":
            marker = re.search(r"value='([0-9a-f]+)'", query["q"][0]).group(1)
            return self.ok(
                {"files": [{"id": f["id"]} for f in self.files.values() if f["appProperties"]["lifeos_req"] == marker]}
            )
        if path.startswith("/drive/v3/files/"):
            fid = path.rsplit("/", 1)[1]
            if fid == "folder001":
                return self.ok({"id": fid, "mimeType": W.FOLDER})
            if fid == "notafolder":
                return self.ok({"id": fid, "mimeType": "text/plain"})
            f = self.files.get(fid)
            if f is None:
                raise urllib.error.HTTPError(path, 404, "no", {}, io.BytesIO(b"{}"))
            if method == "PATCH":
                f["name"] = data["name"]
            return self.ok({k: v for k, v in f.items() if k != "content"})
        if path.endswith("/calendars/primary/events") and method == "POST":
            if data["id"] in self.events:
                raise urllib.error.HTTPError(path, 409, "dup", {}, io.BytesIO(b"{}"))
            self.events[data["id"]] = {**data, "status": "confirmed"}
            return self.ok({"id": data["id"]})
        if "/calendars/primary/events/" in path:
            eid = path.rsplit("/", 1)[1]
            if eid not in self.events:
                raise urllib.error.HTTPError(path, 404, "no", {}, io.BytesIO(b"{}"))
            if method == "PATCH":
                self.events[eid].update(data)
            return self.ok(self.events[eid])
        raise AssertionError((method, path))


def creds_for(account, service):
    return {**CREDS, "refresh_token": account}


def client(**kw):
    fake = FakeGoogle(**kw)
    return W.GoogleWrite(creds_for, fake), fake


def reason(case, *a, **k):
    with case.assertRaises(W.GoogleError) as raised:
        case_call = a[0]
        case_call(*a[1:], **k)
    return raised.exception.reason


def sent(fake):
    return [(m, u) for m, u, h, d in fake.requests if u != GR.TOKEN_URL]


class Gmail(unittest.TestCase):
    def test_a_draft_is_created_labelled_and_read_back_and_never_sent(self):
        c, fake = client()
        out = c.gmail_draft_create("personal", "a@example.com, b@example.com", "Hi", "body text", labels="Work")
        self.assertEqual(
            (out["account"], out["outcome"], out["labels"], out["read_back"]),
            ("personal", "draft_created", ["Work"], "verified"),
        )
        self.assertRegex(out["draft_id"], r"^draft\d+$")
        self.assertEqual(fake.drafts[out["draft_id"]]["message"]["labelIds"], ["DRAFT", "Label_1"])
        self.assertFalse([1 for m, u in sent(fake) if "send" in u])
        raw = [d for m, u, h, d in fake.requests if u.endswith("/drafts")][0]
        self.assertIn(b'"raw"', raw)

    def test_labels_change_only_user_labels(self):
        c, fake = client()
        mid = c.gmail_draft_create("bytalos", "a@example.com", "s", "b")["message_id"]
        self.assertEqual(reason(self, c.gmail_label_modify, "bytalos", mid, add="Work", remove="Work"), "bad_label")
        out = c.gmail_label_modify("bytalos", mid, add="Later")
        self.assertEqual((out["outcome"], out["read_back"]), ("labels_changed", "verified"))
        before = len(fake.requests)
        for name in ("TRASH", "SPAM", "DRAFT", "SENT", "INBOX", "trash"):
            self.assertEqual(reason(self, c.gmail_label_modify, "bytalos", mid, add=name), "label_not_allowed", name)
            self.assertEqual(reason(self, c.gmail_label_modify, "bytalos", mid, remove=name), "label_not_allowed", name)
        self.assertEqual(reason(self, c.gmail_label_modify, "bytalos", mid, add="Nope"), "label_unknown")
        self.assertEqual(reason(self, c.gmail_label_modify, "bytalos", "../x", add="Work"), "bad_id")
        self.assertEqual(reason(self, c.gmail_label_modify, "bytalos", mid), "bad_label")
        modifies = [u for m, u in sent(fake)[before:] if u.endswith("/modify")]
        self.assertEqual(modifies, [])  # none of the refusals changed anything

    def test_bad_recipients_headers_and_secrets_are_refused_before_google(self):
        c, fake = client()
        for to, subject, body, want in (
            ("", "s", "b", "bad_recipient"),
            ("not-an-address", "s", "b", "bad_recipient"),
            ("a@example.com\nBcc: x@example.com", "s", "b", "bad_recipient"),
            ("a@example.com", "s\r\nBcc: x@example.com", "b", "bad_argument"),
            ("a@example.com", "s", "password: hunter2hunter2", "content_has_secret"),
            ("a@example.com", "s", "x" * 20001, "bad_argument"),
            (",".join(f"a{i}@example.com" for i in range(6)), "s", "b", "bad_recipient"),
        ):
            self.assertEqual(reason(self, c.gmail_draft_create, "personal", to, subject, body), want, (to, subject))
        self.assertEqual(fake.requests, [])

    def test_an_ambiguous_draft_failure_is_reported_and_never_retried(self):
        c, fake = client()
        fake.fail_next, fake.apply = "/drafts", True
        self.assertEqual(reason(self, c.gmail_draft_create, "personal", "a@example.com", "s", "b"), "outcome_unknown")
        self.assertEqual(len([1 for m, u in sent(fake) if m == "POST" and u.endswith("/drafts")]), 1)


class Drive(unittest.TestCase):
    def test_a_file_is_created_with_a_marker_and_read_back_and_is_idempotent_on_a_lost_reply(self):
        c, fake = client()
        out = c.drive_file_create(
            "personal", "notes.md", "text/markdown", "# hi", parent_id="folder001", request_id="r1"
        )
        self.assertEqual((out["outcome"], out["read_back"], out["account"]), ("created", "verified", "personal"))
        self.assertEqual(fake.files[out["file_id"]]["parents"], ["folder001"])
        # the same create where Google applied it but the reply was lost: found by the marker, not created again
        c2, fake2 = client()
        fake2.fail_next, fake2.apply = "/upload/", True
        out = c2.drive_file_create("bytalos", "n.txt", "text/plain", "abc")
        self.assertEqual(out["outcome"], "already_created")
        self.assertEqual(len(fake2.files), 1)
        self.assertEqual(len([1 for m, u in sent(fake2) if m == "POST" and "/upload/" in u]), 1)
        # applied=False: not proven either way, so it is reported and not retried
        c3, fake3 = client()
        fake3.fail_next = "/upload/"
        self.assertEqual(
            reason(self, c3.drive_file_create, "personal", "n.txt", "text/plain", "abc"), "outcome_unknown"
        )
        self.assertEqual(len([1 for m, u in sent(fake3) if m == "POST" and "/upload/" in u]), 1)

    def test_bad_inputs_are_refused_before_a_write(self):
        c, fake = client()
        for args, want in (
            (("n", "application/pdf", "x"), "bad_mime_type"),
            (("n", "text/plain", "token=abcdef123456"), "content_has_secret"),
            (("n", "text/plain", "x" * 20001), "bad_argument"),
            (("a\nb", "text/plain", "x"), "bad_argument"),
        ):
            self.assertEqual(reason(self, c.drive_file_create, "personal", *args), want)
        self.assertEqual(
            reason(self, c.drive_file_create, "personal", "n", "text/plain", "x", parent_id="notafolder"), "bad_parent"
        )
        self.assertFalse([1 for m, u in sent(fake) if m == "POST"])

    def test_update_changes_name_and_text_and_refuses_sharing_ownership_and_trash(self):
        c, fake = client()
        fid = c.drive_file_create("personal", "a.txt", "text/plain", "one")["file_id"]
        out = c.drive_file_update("personal", fid, name="b.txt", content="three")
        self.assertEqual((out["outcome"], out["read_back"]), ("updated", "verified"))
        self.assertEqual((fake.files[fid]["name"], fake.files[fid]["content"]), ("b.txt", "three"))
        before = len(fake.requests)
        for extra in (
            {"shared": True},
            {"permissions": []},
            {"trashed": True},
            {"owners": "x"},
            {"parents": "y"},
            {"writersCanShare": True},
        ):
            self.assertEqual(
                reason(self, c.drive_file_update, "personal", fid, name="z", **extra), "field_not_allowed", extra
            )
        self.assertEqual(reason(self, c.drive_file_update, "personal", fid), "nothing_to_update")
        self.assertEqual(len(fake.requests), before)
        fake.files[fid]["mimeType"] = "application/vnd.google-apps.document"
        self.assertEqual(reason(self, c.drive_file_update, "personal", fid, name="q"), "not_editable")
        patches = [u for m, u in sent(fake) if m == "PATCH"]
        self.assertTrue(all("permissions" not in u and "trashed" not in u for u in patches))


class Calendar(unittest.TestCase):
    ARGS = ("personal", "Review", START, END, "America/Chicago")

    def test_an_event_is_created_without_email_and_read_back(self):
        c, fake = client()
        out = c.calendar_event_create(*self.ARGS, description="d", location="Room 1")
        self.assertEqual((out["outcome"], out["read_back"], out["account"]), ("created", "verified", "personal"))
        post = [u for m, u in sent(fake) if m == "POST"][0]
        self.assertIn("sendUpdates=none", post)
        self.assertNotIn("attendees", json.dumps(fake.events[out["event_id"]]))
        self.assertRegex(out["event_id"], r"^lo[0-9a-f]{40}$")

    def test_attendees_are_refused_on_create_and_update_before_google(self):
        c, fake = client()
        for who in ("a@example.com", "a@example.com,b@example.com", "x"):
            self.assertEqual(reason(self, c.calendar_event_create, *self.ARGS, attendees=who), "attendees_refused")
            self.assertEqual(
                reason(self, c.calendar_event_update, "personal", "event0001", attendees=who), "attendees_refused"
            )
        self.assertEqual(fake.requests, [])
        c.calendar_event_create(*self.ARGS, attendees="")  # empty is no attendees

    def test_a_retried_create_cannot_double_create(self):
        c, fake = client()
        first = c.calendar_event_create(*self.ARGS)
        again = c.calendar_event_create(*self.ARGS)  # a plain retry: Google answers 409, the id is read back
        self.assertEqual((again["event_id"], again["outcome"]), (first["event_id"], "already_created"))
        self.assertEqual(len(fake.events), 1)
        other = c.calendar_event_create(*self.ARGS, request_id="second")  # a deliberate second event
        self.assertNotEqual(other["event_id"], first["event_id"])
        # a lost reply after Google applied it
        c2, fake2 = client()
        fake2.fail_next, fake2.apply = "/events", True
        out = c2.calendar_event_create(*self.ARGS)
        self.assertEqual((out["outcome"], len(fake2.events)), ("already_created", 1))
        # a lost reply when nothing was applied: read back finds nothing and the same id is sent once more
        c3, fake3 = client()
        fake3.fail_next = "/events"
        out = c3.calendar_event_create(*self.ARGS)
        self.assertEqual((out["outcome"], len(fake3.events)), ("created", 1))
        self.assertEqual(len([1 for m, u in sent(fake3) if m == "POST"]), 2)

    def test_update_changes_fields_only_and_refuses_events_with_guests_and_empty_updates(self):
        c, fake = client()
        eid = c.calendar_event_create(*self.ARGS)["event_id"]
        out = c.calendar_event_update(
            "personal", eid, summary="Moved", start=START, end=END, timezone="America/Chicago"
        )
        self.assertEqual((out["outcome"], out["read_back"]), ("updated", "verified"))
        self.assertEqual(fake.events[eid]["summary"], "Moved")
        self.assertIn("sendUpdates=none", [u for m, u in sent(fake) if m == "PATCH"][0])
        self.assertEqual(reason(self, c.calendar_event_update, "personal", eid), "nothing_to_update")
        self.assertEqual(reason(self, c.calendar_event_update, "personal", eid, start=START), "bad_window")
        self.assertEqual(
            reason(self, c.calendar_event_update, "personal", eid, status="cancelled"), "field_not_allowed"
        )
        self.assertEqual(reason(self, c.calendar_event_update, "personal", "nope1234", summary="x"), "not_found")
        fake.events[eid]["attendees"] = [{"email": "g@example.com"}]
        self.assertEqual(reason(self, c.calendar_event_update, "personal", eid, summary="x"), "has_attendees")

    def test_bad_times_zones_and_text_are_refused_before_google(self):
        c, fake = client()
        for kw, want in (
            ({"start": "2026-12-02T09:00:00"}, "bad_window"),
            ({"start": END, "end": START}, "bad_window"),
            ({"end": "2027-03-02T10:00:00-06:00"}, "bad_window"),
            ({"timezone": "Mars/Base"}, "bad_timezone"),
            ({"summary": "s\nx"}, "bad_argument"),
            ({"description": "api_key: 0123456789abcdef"}, "content_has_secret"),
        ):
            args = dict(zip(("summary", "start", "end", "timezone"), self.ARGS[1:]))
            args.update(kw)
            self.assertEqual(reason(self, c.calendar_event_create, "personal", **args), want, kw)
        self.assertEqual(fake.requests, [])


class Governance(unittest.TestCase):
    def test_an_omitted_or_unknown_account_is_refused_before_any_http(self):
        c, fake = client()
        for account, want in (
            (None, "account_required"),
            ("", "account_required"),
            ("work", "unknown_account"),
            ("PERSONAL", "unknown_account"),
        ):
            calls = (
                lambda a=account: c.gmail_draft_create(a, "a@example.com", "s", "b"),
                lambda a=account: c.gmail_label_modify(a, "msg00001", add="Work"),
                lambda a=account: c.drive_file_create(a, "n", "text/plain", "x"),
                lambda a=account: c.drive_file_update(a, "file00001", name="x"),
                lambda a=account: c.calendar_event_create(a, "s", START, END, "UTC"),
                lambda a=account: c.calendar_event_update(a, "event0001", summary="x"),
            )
            for call in calls:
                self.assertEqual(reason(self, call), want)
            with self.assertRaises(W.GoogleError):
                W.route("drive_file_create", {"account": account} if account is not None else {}, "personal")
        self.assertEqual(fake.requests, [])

    def test_each_write_uses_only_the_named_accounts_token_and_route_is_a_write_in_the_buzz_service(self):
        used = []

        def creds(account, service):
            used.append((account, service))
            return {**CREDS, "refresh_token": account}

        fake = FakeGoogle()
        c = W.GoogleWrite(creds, fake)
        c.drive_file_create("bytalos", "n", "text/plain", "x")
        c.calendar_event_create("bytalos", "s", START, END, "UTC")
        self.assertEqual(set(used), {("bytalos", "write")})
        self.assertEqual(
            {h.get("Authorization") for m, u, h, d in fake.requests if u != GR.TOKEN_URL}, {"Bearer at-bytalos"}
        )
        self.assertEqual([m for m, u, h, d in fake.requests if u == GR.TOKEN_URL], ["POST"])
        self.assertEqual(
            W.route("gmail_draft_create", {"account": "personal"}, "x"), ("personal", "write", "personal", "buzz")
        )

    def test_a_token_of_the_other_account_a_revoked_consent_and_a_narrow_scope_have_fixed_reasons(self):
        fake = FakeGoogle()
        swapped = W.GoogleWrite(
            lambda a, s: {**CREDS, "refresh_token": "bytalos" if a == "personal" else "personal"}, fake
        )
        self.assertEqual(reason(self, swapped.drive_file_create, "personal", "n", "text/plain", "x"), "wrong_account")
        self.assertFalse([1 for m, u in sent(fake) if m != "GET"])  # nothing was written
        self.assertEqual(
            reason(self, client(revoked=True)[0].drive_file_create, "personal", "n", "text/plain", "x"),
            "consent_revoked",
        )
        for scope in (
            "https://www.googleapis.com/auth/drive",
            " ".join(sorted(W.WRITE_SCOPES)[:2]),
            "https://www.googleapis.com/auth/gmail.readonly",
        ):
            self.assertEqual(
                reason(self, client(scope=scope)[0].drive_file_create, "personal", "n", "text/plain", "x"),
                "scope_missing",
            )
        self.assertEqual(
            reason(
                self,
                W.GoogleWrite(lambda a, s: None, FakeGoogle()).drive_file_create,
                "personal",
                "n",
                "text/plain",
                "x",
            ),
            "not_configured",
        )

    def test_a_send_a_delete_a_trash_a_share_and_a_permission_call_raise_before_any_request(self):
        c, fake = client()
        base = "https://gmail.googleapis.com/gmail/v1/users/me"
        drive, cal = (
            "https://www.googleapis.com/drive/v3/files",
            "https://www.googleapis.com/calendar/v3/calendars/primary/events",
        )
        for method, url, body in (
            ("POST", f"{base}/drafts/send", {"id": "draft0001"}),
            ("POST", f"{base}/messages/send", {"raw": "x"}),
            ("POST", f"{base}/messages/msg00001/trash", None),
            ("POST", f"{base}/messages/batchModify", {"ids": []}),
            ("DELETE", f"{base}/drafts/draft0001", None),
            ("DELETE", f"{base}/messages/msg00001", None),
            ("POST", f"{base}/messages/msg00001/modify", {"addLabelIds": ["TRASH"], "ids": ["x"]}),
            ("DELETE", f"{drive}/file00001", None),
            ("POST", f"{drive}/file00001/permissions", {"role": "reader", "type": "anyone"}),
            ("PATCH", f"{drive}/file00001", {"trashed": True}),
            ("PATCH", f"{drive}/file00001?addParents=x", {"name": "n"}),
            ("PATCH", f"{drive}/file00001", {"name": "n", "permissions": []}),
            ("POST", f"{drive}/file00001/copy", {}),
            ("DELETE", f"{cal}/event0001?sendUpdates=none", None),
            ("POST", f"{cal}/event0001/move?destination=x", None),
            ("POST", f"{cal}?sendUpdates=all", {"id": "event0001", "summary": "s"}),
            ("POST", cal, {"id": "event0001", "summary": "s"}),  # no sendUpdates=none
            (
                "POST",
                f"{cal}?sendUpdates=none",
                {"id": "event0001", "summary": "s", "attendees": [{"email": "a@example.com"}]},
            ),
            ("PATCH", f"{cal}/event0001?sendUpdates=none", {"attendees": [{"email": "a@example.com"}]}),
            ("PATCH", f"{cal}/event0001?sendUpdates=none", {"status": "cancelled"}),
            (
                "POST",
                "https://www.googleapis.com/calendar/v3/calendars/other@example.com/events?sendUpdates=none",
                {"id": "event0001"},
            ),
            ("PUT", f"{drive}/file00001", {"name": "n"}),
            ("POST", "http://gmail.googleapis.com/gmail/v1/users/me/drafts", {"message": {}}),
            ("POST", "https://evil.example.com/gmail/v1/users/me/drafts", {"message": {}}),
        ):
            with self.assertRaises(W.GoogleError, msg=(method, url)) as raised:
                c._send(method, url, body, token="t")
            self.assertEqual(raised.exception.reason, "route_refused", (method, url))
        self.assertEqual(fake.requests, [])  # none of them built a request

    def test_the_allowed_routes_are_exactly_the_narrow_set(self):
        text = (ROOT / "lifeos/platform/google_write.py").read_text()
        code = "\n".join(line.split("#")[0] for line in text.splitlines())
        self.assertEqual(sorted(set(re.findall(r'^\s*\("([A-Z]+)", "', code, re.M))), ["GET", "PATCH", "POST", "PUT"])
        # the one PUT is the Tool Inventory tab's columns B to H, as plain values
        self.assertEqual(
            [r[2] for r in W.ROUTES if r[0] == "PUT"], [rf"/v4/spreadsheets/{W._ID}/values/{W._TAB}B1%3AH[0-9]{{1,2}}"]
        )
        for word in ("/send", "/trash", "permissions", "batchModify", "DELETE", "untrash", "/copy", "/move"):
            self.assertNotIn(word, "\n".join(r[2] for r in W.ROUTES), word)
        self.assertEqual(
            W.WRITE_SCOPES,
            {
                "https://www.googleapis.com/auth/gmail.modify",
                "https://www.googleapis.com/auth/drive",
                "https://www.googleapis.com/auth/calendar.events",
                "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
            },
        )

    def test_no_credential_appears_in_a_result_or_an_error(self):
        c, fake = client()
        out = json.dumps(c.drive_file_create("personal", "n", "text/plain", "x")) + json.dumps(
            c.calendar_event_create("personal", "s", START, END, "UTC")
        )
        for secret in ("at-personal", "rtoken", "csecret"):
            self.assertNotIn(secret, out)
        bad, _ = client(revoked=True)
        try:
            bad.drive_file_create("personal", "n", "text/plain", "x")
        except W.GoogleError as error:
            self.assertNotIn("rtoken", repr(error) + str(error))

    def test_run_dispatches_only_registered_operations(self):
        state = {"creds": creds_for, "opener": FakeGoogle()}
        out = W.run(
            "drive_file_create", {"account": "personal", "name": "n", "mime_type": "text/plain", "content": "x"}, state
        )
        self.assertEqual(out["service"], "drive")
        self.assertEqual(reason(self, W.run, "gmail_send", {"account": "personal"}, state), "unknown_operation")
        self.assertEqual(
            reason(self, W.run, "drive_file_create", {"account": "personal"}, {"creds": None}), "not_configured"
        )
        self.assertEqual(
            set(W.OPS),
            {
                "gmail_draft_create",
                "gmail_label_modify",
                "drive_file_create",
                "drive_file_update",
                "calendar_event_create",
                "calendar_event_update",
            },
        )


if __name__ == "__main__":
    unittest.main()
