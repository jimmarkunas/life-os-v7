"""Build résumé on the private Close service: a tailored .docx for one open Job Ledger job, kept in Google Drive or
attached in Notion and shown only after it reads back; recording which build Jim applied with; the Drive client, the
Notion upload and the resume worker's private socket underneath.
"""

import base64
import hashlib
import html
import json
import unittest
import urllib.parse
from unittest import mock

from lifeos.platform import gdrive
from lifeos.platform.notion import notion_files
from lifeos.platform.notion.notion_adapter import NotionError
from lifeos.sources.apps import resume_app
from tests.hiring.lean.ledger import GDRIVE, Ledger, Screen, fields, forms
from tests.kit.http import Response, http_error
from tests.lean import Http, example, props, rows

PID = "0" * 31 + "7"
JOB = example("hiring_resume_job")
DOCX, FILENAME = b"PK\x03\x04" + b"0" * 400, JOB["filename"]
REPLY = {"status": "OK", "filename": FILENAME, "docx": base64.b64encode(DOCX).decode()}
TOKEN_OK = {"access_token": "at", "scope": gdrive.SCOPE}


class Web(Http):
    """Http that also keeps each request as (method, url, headers, body)."""

    def __init__(self, routes=None):
        super().__init__(routes)
        self.sent = []

    def urlopen(self, request, *args, **kwargs):
        self.sent.append((request.get_method(), request.full_url, dict(request.header_items()), request.data))
        return super().urlopen(request, *args, **kwargs)


class Drive(Web):
    """Google Drive over HTTP as the drive scope sees LIFE OS's files: My Drive / LIFE OS / Résumés, uploads kept
    with their checksum, reads and locks. A matching route still answers first; `broken` fails a method with a status.
    """

    def __init__(self, routes=None, broken=None):
        super().__init__(routes)
        self.files, self.broken, self.trashed, self.no_lock = {}, dict(broken or {}), False, False

    def urlopen(self, request, *args, **kwargs):
        url, method = request.full_url, request.get_method()
        if any(fragment in url for fragment in self.routes):
            return super().urlopen(request, *args, **kwargs)
        self.sent.append((method, url, {}, request.data))
        if method in self.broken:
            raise http_error(request, self.broken[method])
        if "oauth2" in url:
            return Response(TOKEN_OK)
        if "in+parents" in url:
            return Response({"files": [{"id": "home-1" if "%27root%27" in url else "folder-1"}]})
        if "/upload/" in url:
            _, meta, data = request.data.split(b"\r\n\r\n", 2)
            fid = f"file-{len(self.files) + 1}-0123456789"
            self.files[fid] = {**json.loads(meta.split(b"\r\n--")[0]), "id": fid, "data": data.rsplit(b"\r\n--", 1)[0]}
            self.files[fid] |= {"md5Checksum": hashlib.md5(self.files[fid]["data"]).hexdigest()}
            self.files[fid] |= {"webViewLink": f"https://docs.google.com/document/d/{fid}/edit?usp=drivesdk"}
            return Response({k: v for k, v in self.files[fid].items() if k != "data"})
        stored = self.files[urllib.parse.unquote(url.split("/files/")[1].split("?")[0])]
        if method == "PATCH" and not self.no_lock:
            stored["contentRestrictions"] = json.loads(request.data)["contentRestrictions"]
        return Response({**{k: v for k, v in stored.items() if k != "data"}, "trashed": self.trashed})

    def locks(self):
        return [url for method, url, *_ in self.sent if method == "PATCH"]


class Job:
    """One open Ledger job page (tests/lean/data/hiring_resume_job.json) and the Build résumé screen over it."""

    def __init__(self, decision=None, sections=True, reply=REPLY, drive=None):
        self.notion, self.asked, self.uploads, self.reply, self.drive = Ledger(), [], [], reply, drive
        self.notion.row(PID, company=JOB["company"], role=JOB["role"], decision=decision)
        extra = {"Location / Work Mode": JOB["location"], "Resume": {"type": "files", "files": []}}
        self.notion.pages[PID]["properties"] |= props(**extra)
        for kind, text in JOB["marker"] + (JOB["sections"] if sections else []) + JOB["tail"]:
            self.notion.block(PID, kind, text)
        self.screen = Screen(self.notion, **({"gdrive": GDRIVE} if drive else {}))

    def __call__(self, method, query=None, form=None):
        real = gdrive.Drive
        with (
            mock.patch.object(resume_app, "ask_worker", lambda payload: self.asked.append(payload) or self.reply),
            mock.patch.object(notion_files, "upload", lambda *a: self.uploads.append(a) or "upload-1"),
            mock.patch.object(gdrive, "Drive", lambda raw: real(raw, self.drive.urlopen)),
        ):
            return self.screen(method, "/resume", query, form)

    def build(self, **over):
        return self("POST", form={**fields(self("GET", {"j": PID})[1]), "step": "build", **over})

    def offered(self):
        """The 'I applied with this résumé' forms the job screen offers."""
        return [f for f in forms(self("GET", {"j": PID})[1]) if "a" in f]

    def record(self, form):
        review = self("POST", form={**form, "step": "submit"})
        assert review[0] == 200, review[1]
        return self("POST", form={**fields(review[1]), "step": "record"})


def built(**drive):
    job = Job(drive=Drive(**drive))
    assert job.build()[0] == 200
    job.notion.log.clear()
    return job, job.offered()[0]


class Build(unittest.TestCase):
    def test_a_closed_job_or_one_without_its_description_runs_nothing(self):
        self.assertIn("JOB_CLOSED", Job(decision="Rejected")("GET", {"j": PID})[1])
        job = Job(sections=False)
        status, body = job.build()
        self.assertEqual(status, 409)
        self.assertIn("JD_MISSING", body)
        self.assertEqual(job.asked, [])

    def test_a_worker_refusal_is_named_and_nothing_is_attached(self):
        def check(words, reply):
            job = Job(reply=reply)
            status, body = job.build()
            self.assertIn(status, (409, 500))
            self.assertIn(words, html.unescape(body))
            self.assertEqual((job.uploads, job.notion.writes()), ([], []))

        rows(
            self,
            [
                ("50% reserve", {"status": "QUOTA_RESERVE"}),
                ("NUMBER_NOT_IN_EVIDENCE", {"status": "REJECTED", "codes": ["NUMBER_NOT_IN_EVIDENCE@summary:37"]}),
                ("WORKER_UNAVAILABLE", {"status": "WORKER_UNAVAILABLE"}),
            ],
            check,
        )

    def test_a_malformed_reply_is_never_attached(self):
        def check(case, reply):
            job = Job(reply={**REPLY, **reply})
            self.assertEqual(job.build()[0], 500)
            self.assertEqual(job.uploads, [])

        rows(
            self,
            [
                ("off-contract name", {"filename": "resume.docx"}),
                ("not a docx", {"docx": base64.b64encode(b"not a docx").decode()}),
                ("not base64", {"docx": "%%%"}),
            ],
            check,
        )

    def test_success_is_shown_only_after_the_attachment_is_read_back(self):
        def check(case, lost):
            job = Job()
            job.notion.lose.add(lost)
            status, body = job.build()
            self.assertEqual(status, 500)
            self.assertIn("not read back", body)

        rows(self, [("file block lost", "/children"), ("Resume column lost", "/pages/")], check)

    def test_a_drive_failure_is_a_fixed_code_and_nothing_reaches_notion(self):
        job = Job(drive=Drive({"in+parents": (403, "")}))
        status, body = job.build()
        self.assertEqual(status, 500)
        self.assertIn("DEGRADED · GDRIVE_HTTP_403", body)
        self.assertEqual((job.notion.writes(), job.uploads), ([], []))


class Applied(unittest.TestCase):
    def test_a_replay_writes_nothing_and_a_different_recorded_file_is_refused(self):
        job, form = built()
        self.assertEqual(job.record(form)[0], 200)
        again = job("POST", form={**form, "step": "record"})
        self.assertIn("already recorded as submitted", again[1])
        self.assertEqual((len(job.notion.writes()), len(job.drive.locks())), (1, 1))
        other = {"type": "external", "external": {"url": "https://x"}, "name": "Other.docx"}
        job.notion.pages[PID]["properties"][resume_app.SUBMITTED_COLUMN] = {"type": "files", "files": [other]}
        status, body = job("POST", form={**form, "step": "record"})
        self.assertEqual(status, 409)
        self.assertIn("already recorded", body)
        self.assertEqual(len(job.drive.locks()), 1)

    def test_a_file_not_built_for_this_job_or_no_drive_credential_records_nothing(self):
        job, form = built()
        stored = job.drive.files["file-1-0123456789"]
        stored["appProperties"]["job"] = "f" * 32
        status, body = job("POST", form={**form, "step": "record"})
        self.assertEqual(status, 409)
        self.assertIn("not a résumé built for this job", body)
        stored["appProperties"]["job"] = PID
        del job.screen.secrets["gdrive"]
        status, body = job("POST", form={**form, "step": "record"})
        self.assertEqual(status, 409)
        self.assertIn("Google Drive is not connected", body)
        self.assertEqual((job.notion.writes(), job.drive.locks()), ([], []))

    def test_a_trashed_renamed_or_unlinked_build_records_nothing(self):
        def check(case, change):
            job, form = built()
            change(job)
            self.assertEqual(job("POST", form={**form, "step": "record"})[0], 409)
            self.assertEqual((job.notion.writes(), job.drive.locks()), ([], []))

        def unlink(job):
            link = next(b for b in job.notion.blocks.values() if b["type"] == "file")
            link["in_trash"] = True

        rows(
            self,
            [
                ("trashed", lambda job: setattr(job.drive, "trashed", True)),
                ("renamed", lambda job: job.drive.files["file-1-0123456789"].update(name="Other.docx")),
                ("unlinked", unlink),
            ],
            check,
        )

    def test_success_only_after_the_lock_and_the_column_read_back(self):
        def check(case, change):
            job, form = built()
            change(job)
            status, body = job("POST", form={**form, "step": "record"})
            self.assertEqual(status, 500)
            self.assertIn("not read back", body)

        rows(
            self,
            [
                ("lock not kept", lambda job: setattr(job.drive, "no_lock", True)),
                ("column lost", lambda job: job.notion.lose.add("/pages/")),
            ],
            check,
        )

    def test_a_drive_or_notion_failure_while_recording_is_a_fixed_code_and_says_retry_is_safe(self):
        job, form = built()
        job.drive.broken["PATCH"] = 503
        status, body = job("POST", form={**form, "step": "record"})
        self.assertEqual(status, 500)
        self.assertIn("DEGRADED · GDRIVE_HTTP_503", body)
        self.assertIn("trying again is safe", body)
        self.assertEqual(job.notion.writes(), [])
        job, form = built()
        job.notion.fail = {"/pages/": "NOTION_HTTP_502"}
        status, body = job("POST", form={**form, "step": "record"})
        self.assertEqual(status, 500)
        self.assertIn("NOTION_HTTP_502", body)
        self.assertEqual(len(job.drive.locks()), 1)

    def test_a_refused_read_while_recording_names_the_record_step_not_a_build(self):
        job, form = built()
        job.notion.pages[PID]["archived"] = True
        status, body = job("POST", form={**form, "step": "record"})
        self.assertEqual(status, 409)
        self.assertIn("A submitted résumé cannot be recorded for this job here", body)
        self.assertNotIn("cannot be built", body)


class DriveClient(unittest.TestCase):
    def drive(self, **routes):
        web = Web({"oauth2": {"access_token": "at"}, **routes})
        return gdrive.Drive(GDRIVE, web.urlopen), web

    def test_the_folder_is_my_drive_life_os_resumes_found_or_created_inside_it_once(self):
        drive, web = self.drive(
            oauth2=TOKEN_OK,
            **{
                "%27root%27": {"files": [{"id": "home-1"}]},
                "%27home-1%27": [{"files": []}, {"files": [{"id": "folder-9"}]}],
                "fields=id": {"id": "folder-9"},
            },
        )
        self.assertEqual((drive.folder(), drive.folder()), ("folder-9", "folder-9"))
        token, home, search, made, _, again = web.sent
        self.assertEqual(token[1], gdrive.TOKEN_URL)
        self.assertNotIn("Authorization", token[2])
        self.assertIn(b"refresh_token=rtoken", token[3])
        self.assertIn("name%3D%27LIFE+OS%27+and+%27root%27+in+parents", home[1])  # the LIFE OS folder atop My Drive
        self.assertIn("%27home-1%27+in+parents", search[1])
        self.assertIn(urllib.parse.quote_plus("name='Re\u0301sume\u0301s'"), search[1])
        self.assertEqual(home[2]["Authorization"], "Bearer at")
        self.assertEqual(
            json.loads(made[3]),
            {
                "name": "Résumés",
                "mimeType": gdrive.FOLDER_MIME,
                "parents": ["home-1"],
                "appProperties": {"lifeos": "resumes"},
            },
        )
        self.assertEqual(again[0], "GET")

    def test_no_or_two_life_os_folders_or_a_narrow_grant_are_refused_before_anything_is_made(self):
        def check(code, homes):
            drive, web = self.drive(**{"%27root%27": {"files": homes}})
            with self.assertRaises(gdrive.DriveError) as caught:
                drive.folder()
            self.assertEqual(str(caught.exception), code)
            self.assertEqual([m for m, *_ in web.sent], ["POST", "GET"])  # the token, one search, nothing created

        rows(
            self,
            [("GDRIVE_LIFE_OS_FOLDER_MISSING", []), ("GDRIVE_LIFE_OS_FOLDER_AMBIGUOUS", [{"id": "a"}, {"id": "b"}])],
            check,
        )
        narrow = {"access_token": "at", "scope": "https://www.googleapis.com/auth/drive.file"}
        with self.assertRaises(gdrive.DriveError) as caught:
            self.drive(oauth2=narrow)[0].folder()
        self.assertEqual(str(caught.exception), "GDRIVE_SCOPE_NARROW")  # the pre-"full" grant: rerun the sign-in

    def test_an_upload_is_the_docx_itself_and_its_checksum_must_match(self):
        good = {"id": "f1", "md5Checksum": hashlib.md5(DOCX).hexdigest(), "webViewLink": "https://drive.google.com/f1"}
        drive, web = self.drive(**{"/upload/": good})
        self.assertEqual(drive.upload("folder-9", FILENAME, DOCX, resume_app.DOCX, {"lifeos": "resume"})["id"], "f1")
        _, url, headers, body = web.sent[1]
        self.assertTrue(url.startswith(gdrive.UPLOAD + "?uploadType=multipart"))
        self.assertTrue(headers["Content-type"].startswith("multipart/related; boundary=lifeos-"))
        self.assertIn(DOCX, body)
        self.assertIn(b'"parents": ["folder-9"]', body)
        self.assertNotIn(b"google-apps.document", body)  # never converted to a Google Doc

        def unverified(case, wrong):
            with self.assertRaises(gdrive.DriveError) as caught:
                self.drive(**{"/upload/": {**good, **wrong}})[0].upload("folder-9", FILENAME, DOCX, resume_app.DOCX, {})
            self.assertEqual(str(caught.exception), "GDRIVE_UPLOAD_UNVERIFIED")

        rows(
            self,
            [("checksum", {"md5Checksum": "0" * 32}), ("plain http link", {"webViewLink": "http://x"})],
            unverified,
        )

    def test_http_and_network_failures_are_fixed_codes(self):
        def check(code, token_reply):
            with self.assertRaises(gdrive.DriveError) as caught:
                self.drive(oauth2=token_reply)[0].get("f1")
            self.assertEqual(str(caught.exception), code)

        rows(
            self,
            [("GDRIVE_HTTP_403", (403, "")), ("GDRIVE_NETWORK", OSError("down")), ("GDRIVE_TOKEN_REFUSED", {})],
            check,
        )

    def test_lock_sets_a_read_only_restriction(self):
        drive, web = self.drive(**{"/files/f1": {"id": "f1", "contentRestrictions": [{"readOnly": True}]}})
        self.assertTrue(gdrive.locked(drive.lock("f1", "Submitted with an application")))
        self.assertEqual(
            json.loads(web.sent[1][3]),
            {"contentRestrictions": [{"readOnly": True, "reason": "Submitted with an application"}]},
        )
        self.assertFalse(gdrive.locked({"contentRestrictions": [{"readOnly": False}]}))


class NotionUpload(unittest.TestCase):
    def test_failures_are_fixed_codes(self):
        def check(code, routes):
            with self.assertRaises(NotionError) as caught:
                notion_files.upload("tok", FILENAME, DOCX, "application/x-test", opener=Http(routes).urlopen)
            self.assertEqual(str(caught.exception), code)

        rows(
            self,
            [
                ("NOTION_UPLOAD_INCOMPLETE", {"/send": {"status": "pending"}, "/file_uploads": {"id": "up-1"}}),
                ("NOTION_UPLOAD_NOT_CREATED", {"/file_uploads": {}}),
                ("NOTION_UPLOAD_HTTP_403", {"/file_uploads": (403, "")}),
                ("NOTION_UPLOAD_NETWORK", {"/file_uploads": OSError()}),
            ],
            check,
        )
        with self.assertRaises(NotionError):
            notion_files.upload("tok", FILENAME, b"", "x")


class Worker(unittest.TestCase):
    def test_one_json_line_each_way_over_the_private_socket(self):
        sent, replies = [], [json.dumps({"status": "OK", "filename": FILENAME}).encode() + b"\n", b""]

        class Socket:
            def __init__(self, family, kind):
                self.address = (family, kind)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def settimeout(self, seconds):
                pass

            def connect(self, path):
                sent.append(("connect", self.address, path))

            def sendall(self, data):
                sent.append(("send", data))

            def recv(self, size):
                return replies.pop(0)

        with mock.patch.object(resume_app.socket, "socket", Socket):
            reply = resume_app.ask_worker({"job": {"company": "Acme"}}, path="/run/test/worker.sock", wait=5)
        self.assertEqual(reply["status"], "OK")
        family = (resume_app.socket.AF_UNIX, resume_app.socket.SOCK_STREAM)
        self.assertEqual(
            sent, [("connect", family, "/run/test/worker.sock"), ("send", b'{"job": {"company": "Acme"}}\n')]
        )


if __name__ == "__main__":
    unittest.main()
