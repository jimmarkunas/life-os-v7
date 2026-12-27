"""Build résumé: a .docx kept in Drive or attached in Notion once it reads back, recording it, and what lies under."""

import base64
import hashlib
import json
import unittest
import urllib.parse
from unittest import mock

from lifeos.platform import gdrive
from lifeos.platform.notion import notion_files
from lifeos.platform.notion.notion_adapter import NotionError
from lifeos.sources.apps import resume_app
from tests.hiring.lean.ledger import GDRIVE, Screen, fields, forms, ledger
from tests.kit.http import Response, http_error
from tests.lean import Http, example, props, rows

PID, FID, JOB = "0" * 31 + "7", "file-1-0123456789", example("hiring_resume_job")
DOCX, FILENAME = b"PK\x03\x04" + b"0" * 400, JOB["filename"]
REPLY = {"status": "OK", "filename": FILENAME, "docx": base64.b64encode(DOCX).decode()}
GOOD = {"id": "f1", "md5Checksum": hashlib.md5(DOCX).hexdigest(), "webViewLink": "https://drive.google.com/f1"}


class Drive(Http):  # My Drive / LIFE OS / Résumés: uploads with their checksum, reads, locks; routes answer first
    def __init__(self, routes=None, broken=None):
        super().__init__({"oauth2": {"access_token": "at", "scope": gdrive.SCOPE}, **(routes or {})})
        self.sent, self.files, self.broken, self.trashed, self.no_lock = [], {}, broken or {}, False, False

    def urlopen(self, request, *args, **kwargs):
        url, method, data = request.full_url, request.get_method(), request.data
        self.sent.append((method, url, dict(request.header_items()), data))
        if any(fragment in url for fragment in self.routes):
            return super().urlopen(request)
        if method in self.broken:
            raise http_error(request, self.broken[method])
        if "in+parents" in url:
            return Response({"files": [{"id": "home-1" if "%27root%27" in url else "folder-1"}]})
        if "/upload/" in url:
            _, meta, body = data.split(b"\r\n\r\n", 2)
            body, link = body.rsplit(b"\r\n--", 1)[0], f"https://docs.google.com/document/d/{FID}/edit"
            self.files[FID] = {**json.loads(meta.split(b"\r\n--")[0]), "id": FID, "webViewLink": link}
            self.files[FID]["md5Checksum"] = hashlib.md5(body).hexdigest()
        elif method == "PATCH" and not self.no_lock:
            self.files[FID]["contentRestrictions"] = json.loads(data)["contentRestrictions"]
        return Response({**self.files[FID], "trashed": self.trashed})


class BuildResume(unittest.TestCase):
    def open(self, decision=None, sections=True, reply=REPLY, drive=None, lose=()):
        self.notion = ledger((PID, {"company": JOB["company"], "role": JOB["role"], "decision": decision}))
        self.notion.pages[PID]["properties"] |= props(**{"Location / Work Mode": JOB["location"]}, Resume={"files": []})
        for kind, text in JOB["marker"] + (JOB["sections"] if sections else []) + JOB["tail"]:
            self.notion.block(PID, kind, text)
        self.notion.lose, self.asked, self.uploads, self.drive = set(lose), [], [], drive
        self.screen = Screen(self.notion, web=drive, **({"gdrive": GDRIVE} if drive else {}))
        self.enterContext(mock.patch.object(resume_app, "ask_worker", lambda p: self.asked.append(p) or reply))
        self.enterContext(mock.patch.object(notion_files, "upload", lambda *a: self.uploads.append(a) or "upload-1"))

    def go(self, method="GET", **form):
        return self.screen(method, "/resume", {"j": PID}, form)

    def test_a_build_is_shown_only_once_it_reads_back_and_any_refusal_attaches_nothing(self):
        def check(case, setup, status, text, asked, attached):
            self.open(**setup)
            got = self.go() if case == "closed" else self.go("POST", **fields(self.go()[1]), step="build")
            self.assertEqual((got[0], text in got[1], len(self.asked)), (status, True, asked), got[1])
            self.assertEqual((bool(self.uploads), bool(self.notion.writes())), (attached, attached))

        evidence = {"status": "REJECTED", "codes": ["NUMBER_NOT_IN_EVIDENCE@s:3"]}
        cases = [
            ("closed", {"decision": "Rejected"}, 409, "JOB_CLOSED", 0, False),
            ("no description", {"sections": False}, 409, "JD_MISSING", 0, False),
            ("quota", {"reply": {"status": "QUOTA_RESERVE"}}, 409, "50% reserve", 1, False),
            ("unproven number", {"reply": evidence}, 409, "NUMBER_NOT_IN_EVIDENCE", 1, False),
            ("worker down", {"reply": {"status": "WORKER_UNAVAILABLE"}}, 500, "WORKER_UNAVAILABLE", 1, False),
            ("off-contract name", {"reply": {**REPLY, "filename": "resume.docx"}}, 500, "", 1, False),
            ("not a docx", {"reply": {**REPLY, "docx": base64.b64encode(b"x").decode()}}, 500, "", 1, False),
            ("not base64", {"reply": {**REPLY, "docx": "%%%"}}, 500, "", 1, False),
            ("file block lost", {"lose": {"/children"}}, 500, "not read back", 1, True),
            ("Resume column lost", {"lose": {"/pages/"}}, 500, "not read back", 1, True),
            ("drive refused", {"drive": Drive({"in+parents": (403, "")})}, 500, "DEGRADED · GDRIVE_HTTP_403", 1, False),
        ]
        rows(self, cases, check)

    def test_recording_the_build_applied_with_locks_it_once_and_only_while_it_is_this_jobs_untouched_file(self):
        def check(case, change, status, text, writes, locks):
            self.open(drive=Drive())
            self.assertEqual(self.go("POST", **fields(self.go()[1]), step="build")[0], 200)
            self.form, _ = next(f for f in forms(self.go()[1]) if "a" in f), self.notion.log.clear()
            change()
            got = self.go("POST", **self.form, step="record")
            sent = (got[0], len(self.notion.writes()), [m for m, *_ in self.drive.sent].count("PATCH"))
            self.assertEqual(sent, (status, writes, locks), got[1])
            self.assertRegex(got[1], f"(?s)^(?!.*cannot be built).*{text}")

        def replay():
            review = self.go("POST", **self.form, step="submit")[1]
            self.assertEqual(self.go("POST", **fields(review), step="record")[0], 200)

        set_ = lambda target, **values: lambda: target().update(values)  # noqa: E731

        other = {"type": "files", "files": [{"type": "external", "external": {"url": "https://x"}, "name": "O.docx"}]}
        file, page = lambda: self.drive.files[FID], lambda: self.notion.pages[PID]  # noqa: E731
        props_, app = lambda: page()["properties"], lambda: file()["appProperties"]  # noqa: E731
        broken, fail = lambda: self.drive.broken, lambda: self.notion.fail  # noqa: E731
        link = lambda: next(b for b in self.notion.blocks.values() if b["type"] == "file")  # noqa: E731
        cases = [
            ("replay", replay, 200, "already recorded as submitted", 1, 1),
            ("another file", set_(props_, **{resume_app.SUBMITTED_COLUMN: other}), 409, "already recorded", 0, 0),
            ("another job", set_(app, job="f" * 32), 409, "not a résumé built for this job", 0, 0),
            ("no credential", lambda: self.screen.secrets.pop("gdrive"), 409, "Drive is not connected", 0, 0),
            ("trashed", lambda: setattr(self.drive, "trashed", True), 409, "", 0, 0),
            ("renamed", set_(file, name="Other.docx"), 409, "", 0, 0),
            ("unlinked", set_(link, in_trash=True), 409, "", 0, 0),
            ("lock not kept", lambda: setattr(self.drive, "no_lock", True), 500, "not read back", 1, 1),
            ("column lost", lambda: self.notion.lose.add("/pages/"), 500, "not read back", 1, 1),
            ("lock fails", set_(broken, PATCH=503), 500, "again is safe.*DEGRADED · GDRIVE_HTTP_503", 0, 1),
            ("notion fails", set_(fail, **{"/pages/": "NOTION_HTTP_502"}), 500, "NOTION_HTTP_502", 1, 1),
            ("archived", set_(page, archived=True), 409, "cannot be recorded for this job here", 0, 0),
        ]
        rows(self, cases, check)

    def test_the_folder_upload_and_lock_requests_drive_receives(self):
        home = {"%27root%27": {"files": [{"id": "home-1"}]}, "%27home-1%27": [{"files": []}, {"files": [{"id": "f9"}]}]}
        lock = {"/files/f1": {"contentRestrictions": [{"readOnly": True}]}, "fields=id": {"id": "f9"}}
        web = Drive(home | {"/upload/": GOOD} | lock)
        drive = gdrive.Drive(GDRIVE, web.urlopen)
        self.assertEqual((drive.folder(), drive.folder()), ("f9", "f9"))  # found or created inside LIFE OS, once
        (_, url, headers, body), home, search, made, _, again = web.sent
        auth = (url, "Authorization" in headers, b"refresh_token=rtoken" in body, home[2]["Authorization"])
        self.assertEqual(auth, (gdrive.TOKEN_URL, False, True, "Bearer at"))
        self.assertIn("name%3D%27LIFE+OS%27+and+%27root%27+in+parents", home[1])  # the LIFE OS folder atop My Drive
        self.assertIn("%27home-1%27+in+parents", search[1])
        self.assertIn(urllib.parse.quote_plus("name='Re\u0301sume\u0301s'"), search[1])
        folder = {"name": "Résumés", "mimeType": gdrive.FOLDER_MIME, "parents": ["home-1"]}
        self.assertEqual((json.loads(made[3]), again[0]), ({**folder, "appProperties": {"lifeos": "resumes"}}, "GET"))
        self.assertEqual(drive.upload("f9", FILENAME, DOCX, resume_app.DOCX, {"lifeos": "resume"})["id"], "f1")
        _, url, headers, body = web.sent[-1]
        self.assertTrue(url.startswith(gdrive.UPLOAD + "?uploadType=multipart") and b'"parents": ["f9"]' in body)
        self.assertTrue(headers["Content-type"].startswith("multipart/related; boundary=lifeos-") and DOCX in body)
        self.assertNotIn(b"google-apps.document", body)  # never converted to a Google Doc
        self.assertTrue(gdrive.locked(drive.lock("f1", "Sent")))
        self.assertEqual(json.loads(web.sent[-1][3]), {"contentRestrictions": [{"readOnly": True, "reason": "Sent"}]})
        self.assertFalse(gdrive.locked({"contentRestrictions": [{"readOnly": False}]}))

    def test_drive_and_notion_upload_failures_are_fixed_codes_before_anything_is_made(self):
        def check(code, routes, call, sent):
            web = Drive(routes)
            with self.assertRaises((gdrive.DriveError, NotionError)) as caught:
                call(web) if call else gdrive.Drive(GDRIVE, web.urlopen).folder()
            self.assertEqual((str(caught.exception), [m for m, *_ in web.sent]), (code, sent))

        get = lambda web: gdrive.Drive(GDRIVE, web.urlopen).get("f1")  # noqa: E731
        put = lambda web: gdrive.Drive(GDRIVE, web.urlopen).upload("f9", FILENAME, DOCX, "x/y", {})  # noqa: E731
        notion = lambda web: notion_files.upload("tok", FILENAME, DOCX, "x/y", opener=web.urlopen)  # noqa: E731
        narrow = {"access_token": "at", "scope": "https://www.googleapis.com/auth/drive.file"}  # the pre-"full" grant
        two, pending = {"files": [{"id": 1}, {"id": 2}]}, {"/send": {"status": "pending"}, "/file_uploads": {"id": "u"}}
        cases = [
            ("GDRIVE_LIFE_OS_FOLDER_MISSING", {"%27root%27": {"files": []}}, None, ["POST", "GET"]),
            ("GDRIVE_LIFE_OS_FOLDER_AMBIGUOUS", {"%27root%27": two}, None, ["POST", "GET"]),
            ("GDRIVE_SCOPE_NARROW", {"oauth2": narrow}, None, ["POST"]),
            ("GDRIVE_HTTP_403", {"oauth2": (403, "")}, get, ["POST"]),
            ("GDRIVE_NETWORK", {"oauth2": OSError("down")}, get, ["POST"]),
            ("GDRIVE_TOKEN_REFUSED", {"oauth2": {}}, get, ["POST"]),
            ("GDRIVE_UPLOAD_UNVERIFIED", {"/upload/": {**GOOD, "md5Checksum": "0" * 32}}, put, ["POST", "POST"]),
            ("GDRIVE_UPLOAD_UNVERIFIED", {"/upload/": {**GOOD, "webViewLink": "http://x"}}, put, ["POST", "POST"]),
            ("NOTION_UPLOAD_INCOMPLETE", pending, notion, ["POST", "POST"]),
            ("NOTION_UPLOAD_NOT_CREATED", {"/file_uploads": {}}, notion, ["POST"]),
            ("NOTION_UPLOAD_HTTP_403", {"/file_uploads": (403, "")}, notion, ["POST"]),
            ("NOTION_UPLOAD_NETWORK", {"/file_uploads": OSError()}, notion, ["POST"]),
            ("NOTION_UPLOAD_SIZE", {}, lambda web: notion_files.upload("tok", FILENAME, b"", "x"), []),
        ]
        rows(self, cases, check)

    def test_one_json_line_each_way_over_the_private_socket(self):
        with mock.patch.object(resume_app.socket, "socket") as made:  # no real socket: the one the worker listens on
            (sock := made.return_value.__enter__.return_value).recv.side_effect = [b'{"status": "OK"}\n']
            reply = resume_app.ask_worker({"job": {"company": "Acme"}}, path="/run/w.sock", wait=5)
        sent = [made.call_args_list, sock.connect.call_args_list, sock.sendall.call_args_list]
        unix = mock.call(resume_app.socket.AF_UNIX, resume_app.socket.SOCK_STREAM)
        want = [[unix], [mock.call("/run/w.sock")], [mock.call(b'{"job": {"company": "Acme"}}\n')]]
        self.assertEqual((reply, sent), ({"status": "OK"}, want))
