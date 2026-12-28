import io
import json
import os
import sqlite3
import subprocess
import tempfile
import unittest

from lifeos.edge.granola import gran_helper as gh
from lifeos.imessage.alerts_endpoint import GRAN_WAIT
from lifeos.interview import transcript as contract

DOC = "11111111-2222-4333-8444-555555555555"
OTHER = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
SECRET = "SECRET-transcript-words"


def raw_transcript(doc, n=3):
    rows = [
        {
            "id": "u%d" % i,
            "document_id": doc,
            "text": "%s %d" % (SECRET, i),
            "start_timestamp": "2026-10-13T17:%02d:00Z" % (30 + i),
            "end_timestamp": "2026-10-13T17:%02d:30Z" % (30 + i),
            "source": "microphone",
            "is_final": True,
        }
        for i in range(n)
    ]
    return json.dumps({"transcript": rows})


def frame(body):
    data = json.dumps(body).encode()
    return b"gran1 %d\n" % len(data) + data


class Fake:
    """A stand-in for the grans CLI: records every command and answers like it."""

    def __init__(self, signed_in=True, sync_exit=0, hang=False, show_out=None, panels=0):
        self.calls, self.signed_in, self.sync_exit, self.hang, self.show_out = [], signed_in, sync_exit, hang, show_out
        self.panels, self.waits = panels, []  # panels: an exit code, or "hang"

    def __call__(self, argv, capture_output=True, timeout=None, stdin=None):
        self.calls.append(argv[1:])
        self.waits.append(timeout)
        if self.hang:
            raise subprocess.TimeoutExpired(argv, timeout)
        head = argv[1]
        if argv[1:3] == ["sync", "panels"]:
            if self.panels == "hang":
                raise subprocess.TimeoutExpired(argv, timeout)
            return subprocess.CompletedProcess(argv, self.panels, b"", b"")
        if head == "sync":
            return subprocess.CompletedProcess(argv, self.sync_exit, b"", b"boom words that must never be returned")
        if head == "auth":
            return subprocess.CompletedProcess(
                argv, 0 if self.signed_in else 1, b"Signed in.\n" if self.signed_in else b"Not signed in\n", b""
            )
        if head == "show":
            out = self.show_out if self.show_out is not None else raw_transcript(argv[2])
            return subprocess.CompletedProcess(argv, 0, out.encode() if isinstance(out, str) else out, b"")
        raise AssertionError(argv)


class Helper(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.db = os.path.join(self.dir, "grans.db")
        db = sqlite3.connect(self.db)
        db.executescript("""create table documents(id text primary key, created_at text, deleted_at text, google_calendar_event_json text, title text, notes_markdown text, notes_plain text, summary text);
            create table document_people(document_id text, email text, full_name text);
            create table transcript_utterances(id text primary key, document_id text, text text);
            create table panels(id text primary key, document_id text, content_markdown text, created_at text, deleted_at text);
            create table chunks(id integer primary key, document_id text, text text);
            create table embeddings(chunk_id integer, vector blob);
            create table transcript_sync_log(document_id text, status text);
            create table panel_sync_log(document_id text, status text);
            create table events(id text primary key, summary text);""")
        db.execute(
            "insert into documents (id, created_at, deleted_at, google_calendar_event_json, title) values (?,?,?,?,?)",
            (
                DOC,
                "2026-10-13T17:31:00Z",
                None,
                json.dumps({"id": "evt-1", "start": {"dateTime": "2026-10-13T12:30:00-05:00"}}),
                "Follow up sync",
            ),
        )
        db.execute(
            "insert into documents (id, created_at, deleted_at, google_calendar_event_json, title) values (?,?,?,?,?)",
            (OTHER, "2026-10-20T15:00:00Z", None, None, None),
        )
        db.execute(
            "insert into documents (id, created_at, deleted_at, google_calendar_event_json, title) values (?,?,?,?,?)",
            ("deleted-doc-0001", "2026-10-01T15:00:00Z", "2026-10-02T00:00:00Z", None, "gone"),
        )
        db.executemany(
            "insert into document_people values (?,?,?)",
            [(DOC, "attendee@example.com", "A"), (DOC, None, "Named Only"), (DOC, None, None)],
        )
        for doc in (DOC, OTHER):
            db.executemany(
                "insert into transcript_utterances values (?,?,?)",
                [("%s-%d" % (doc[:4], i), doc, "t") for i in range(3)],
            )
        db.execute(
            "update documents set notes_markdown=?, summary=? where id=?",
            ("NOTES-md " + "n" * 70_000, "SUMMARY-text", DOC),
        )
        db.execute("insert into panels values ('p1', ?, 'PANEL-text', '2026-10-13', null)", (OTHER,))
        for doc in (DOC, OTHER):
            db.execute("insert into chunks (document_id, text) values (?, 'c')", (doc,))
            db.execute("insert into embeddings values ((select max(id) from chunks), x'00')")
            db.execute("insert into transcript_sync_log values (?, 'done')", (doc,))
            db.execute("insert into panel_sync_log values (?, 'done')", (doc,))
        db.executemany("insert into events values (?, 's')", [("evt-1",), ("evt-2",)])
        db.commit()
        db.close()

    def count(self, table, column, doc):
        db = sqlite3.connect(self.db)
        n = db.execute("select count(*) from %s where %s=?" % (table, column), (doc,)).fetchone()[0]
        db.close()
        return n

    def call(self, body, fake=None, raw=None, clock=None):
        fake = fake or Fake()
        out = io.BytesIO()
        gh.main(
            io.BytesIO(raw if raw is not None else frame(body)),
            out,
            gh.Context(run=fake, grans="/g", db=self.db, contract=contract, **({"clock": clock} if clock else {})),
        )
        head, _, rest = out.getvalue().partition(b"\n")
        self.assertEqual(head, b"gran1 %d" % len(rest))
        return json.loads(rest), fake

    def utterances(self, doc):
        db = sqlite3.connect(self.db)
        n = db.execute("select count(*) from transcript_utterances where document_id=?", (doc,)).fetchone()[0]
        db.close()
        return n

    def test_sync_runs_documents_then_transcripts_then_recent_panels_and_reports_counts_from_the_database(self):
        reply, fake = self.call({"op": "sync", "nonce": "n1"})
        self.assertEqual(fake.calls, [["sync", "documents"], ["sync", "transcripts"], gh.PANELS])
        self.assertEqual(
            reply,
            {
                "ok": True,
                "code": "OK",
                "nonce": "n1",
                "documents": 2,
                "transcripts": 2,
                "panels": "ok",
                "summaries": 2,  # one in the document, one as a panel; the deleted meeting is not counted
                "exit": 0,
            },
        )

    def test_a_failed_slow_or_late_panels_sync_never_fails_the_sync_and_the_whole_sync_stays_in_its_budget(self):
        for panels, flag in ((1, "failed"), ("hang", "timeout")):
            fake = Fake(panels=panels)  # every call takes its whole limit: the slowest a sync can be
            reply, _ = self.call({"op": "sync", "nonce": "n"}, fake, clock=lambda f=fake: sum(f.waits))
            self.assertEqual((reply["ok"], reply["panels"], reply["documents"]), (True, flag, 2))
            self.assertEqual(fake.waits, [35, 35, 6])
            self.assertLessEqual(sum(fake.waits) + 5, GRAN_WAIT)  # 5 s left for the final database counts
        fake, started = Fake(), []
        late = lambda: started.append(1) or (sum(fake.waits) + 4 if len(started) > 1 else 0)  # noqa: E731
        reply, _ = self.call({"op": "sync", "nonce": "n"}, fake, clock=late)  # 4 s went elsewhere first
        self.assertEqual((reply["ok"], reply["panels"], fake.waits), (True, "skipped", [35, 35]))

    def test_a_failed_sync_is_a_fixed_code_and_never_the_cli_output(self):
        reply, _ = self.call({"op": "sync", "nonce": "n"}, Fake(sync_exit=1))
        self.assertEqual((reply["ok"], reply["code"]), (False, "GRAN_SYNC_FAILED"))
        self.assertNotIn("boom", json.dumps(reply))

    def test_a_failed_sync_while_signed_out_is_auth_expired(self):
        self.assertEqual(
            self.call({"op": "sync", "nonce": "n"}, Fake(sync_exit=1, signed_in=False))[0]["code"], "GRAN_AUTH_EXPIRED"
        )

    def test_a_hung_cli_is_a_timeout(self):
        self.assertEqual(self.call({"op": "sync", "nonce": "n"}, Fake(hang=True))[0]["code"], "GRAN_TIMEOUT")

    def test_list_returns_id_start_title_attendees_for_live_meetings_only(self):
        reply, fake = self.call({"op": "list", "nonce": "n"})
        self.assertEqual(fake.calls, [])  # read from the database
        ids = [m["id"] for m in reply["meetings"]]
        self.assertEqual(ids, [DOC, OTHER])  # oldest first
        self.assertEqual(
            reply["meetings"][0]["start"], "2026-10-13T12:30:00-05:00"
        )  # the calendar start wins over created_at
        self.assertEqual(reply["meetings"][0]["attendees"], ["attendee@example.com", "Named Only"])
        self.assertEqual(reply["meetings"][1]["start"], "2026-10-20T15:00:00Z")  # no calendar event: created_at

    def test_show_returns_the_cli_json_verbatim(self):
        reply, fake = self.call({"op": "show", "id": DOC, "nonce": "n"})
        self.assertEqual(fake.calls, [["show", DOC, "--transcript", "--json", "--no-color"]])
        self.assertEqual(reply["json"], raw_transcript(DOC))

    def test_show_carries_notes_and_summary_cut_at_the_limit_and_falls_back_to_panels(self):
        reply, _ = self.call({"op": "show", "id": DOC, "nonce": "n"})
        self.assertEqual(len(reply["notes"]), gh.MAX_TEXT)
        self.assertTrue(reply["notes"].startswith("NOTES-md"))
        self.assertEqual(reply["summary"], "SUMMARY-text")
        other, _ = self.call({"op": "show", "id": OTHER, "nonce": "n"})
        self.assertEqual(
            (other["notes"], other["summary"]), ("", "PANEL-text")
        )  # no summary column: the meeting's panels

    def test_list_announces_what_this_helper_can_do(self):
        self.assertEqual(self.call({"op": "list", "nonce": "n"})[0]["caps"], ["notes", "purge_all"])

    def test_whole_meeting_purge_removes_everything_for_that_meeting_only_and_is_idempotent(self):
        want = contract.normalize_granz(DOC, raw_transcript(DOC)).source_content_sha256
        reply, _ = self.call({"op": "purge", "id": DOC, "content_sha256": want, "scope": "all", "nonce": "n"})
        self.assertEqual((reply["ok"], reply["scope"]), (True, "all"))
        self.assertGreaterEqual(reply["purged"], 1)
        for table, column in (
            ("documents", "id"),
            ("transcript_utterances", "document_id"),
            ("chunks", "document_id"),
            ("document_people", "document_id"),
            ("transcript_sync_log", "document_id"),
            ("panel_sync_log", "document_id"),
        ):
            self.assertEqual(self.count(table, column, DOC), 0, table)
            if table != "document_people":  # (the other meeting has no attendees)
                self.assertGreater(self.count(table, column, OTHER), 0, table)  # the other meeting is untouched
        self.assertEqual(self.count("events", "id", "evt-1"), 0)
        self.assertEqual(self.count("events", "id", "evt-2"), 1)
        db = sqlite3.connect(self.db)
        self.assertEqual(
            db.execute("select count(*) from embeddings").fetchone()[0], 1
        )  # only the other meeting's vector remains
        db.close()
        again, _ = self.call({"op": "purge", "id": DOC, "content_sha256": want, "scope": "all", "nonce": "n"})
        self.assertEqual((again["ok"], again["purged"], again["scope"]), (True, 0, "all"))

    def test_whole_meeting_purge_with_the_wrong_hash_deletes_nothing(self):
        reply, _ = self.call({"op": "purge", "id": DOC, "content_sha256": "0" * 64, "scope": "all", "nonce": "n"})
        self.assertEqual((reply["ok"], reply["code"]), (False, "GRAN_HASH_MISMATCH"))
        self.assertEqual((self.count("documents", "id", DOC), self.utterances(DOC)), (1, 3))

    def test_purge_without_scope_keeps_the_old_behaviour_and_any_other_scope_is_refused(self):
        want = contract.normalize_granz(DOC, raw_transcript(DOC)).source_content_sha256
        refused, fake = self.call({"op": "purge", "id": DOC, "content_sha256": want, "scope": "some", "nonce": "n"})
        self.assertEqual(refused["code"], "GRAN_BAD_FRAME")
        self.assertEqual(fake.calls, [])
        old, _ = self.call({"op": "purge", "id": DOC, "content_sha256": want, "nonce": "n"})
        self.assertNotIn("scope", old)
        self.assertEqual((self.count("documents", "id", DOC), self.utterances(DOC)), (1, 0))  # utterances only

    def test_show_of_an_unknown_or_deleted_meeting_is_not_found(self):
        for doc in ("99999999-9999-4999-8999-999999999999", "deleted-doc-0001"):
            self.assertEqual(self.call({"op": "show", "id": doc, "nonce": "n"})[0]["code"], "GRAN_NOT_FOUND")

    def test_a_failed_show_of_a_meeting_with_no_transcript_says_so(self):
        db = sqlite3.connect(self.db)
        db.execute("delete from transcript_utterances where document_id=?", (DOC,))
        db.commit()
        db.close()

        def run(argv, **_):
            return subprocess.CompletedProcess(argv, int(argv[1] == "show"), b"Signed in.", b"")

        for doc, code in ((DOC, "GRAN_NO_TRANSCRIPT"), (OTHER, "GRAN_SYNC_FAILED")):
            self.assertEqual(self.call({"op": "show", "id": doc, "nonce": "n"}, run)[0]["code"], code)

    def test_show_over_the_contract_limit_is_oversize(self):
        reply, _ = self.call({"op": "show", "id": DOC, "nonce": "n"}, Fake(show_out=b"x" * (gh.MAX_SHOW + 1)))
        self.assertEqual(reply["code"], "GRAN_OVERSIZE")

    def test_purge_deletes_only_that_meetings_utterances_when_the_hash_matches(self):
        want = contract.normalize_granz(DOC, raw_transcript(DOC)).source_content_sha256
        reply, _ = self.call({"op": "purge", "id": DOC, "content_sha256": want, "nonce": "n"})
        self.assertEqual(reply, {"ok": True, "code": "OK", "nonce": "n", "purged": 1})
        self.assertEqual((self.utterances(DOC), self.utterances(OTHER)), (0, 3))
        again, _ = self.call({"op": "purge", "id": DOC, "content_sha256": want, "nonce": "n"})
        self.assertEqual(again["purged"], 0)  # nothing left, never an error

    def test_purge_with_the_wrong_hash_deletes_nothing(self):
        reply, _ = self.call({"op": "purge", "id": DOC, "content_sha256": "0" * 64, "nonce": "n"})
        self.assertEqual((reply["ok"], reply["code"]), (False, "GRAN_HASH_MISMATCH"))
        self.assertEqual(self.utterances(DOC), 3)

    def test_purge_of_a_transcript_that_fails_the_contract_returns_the_contract_code_and_deletes_nothing(self):
        reply, _ = self.call(
            {"op": "purge", "id": DOC, "content_sha256": "0" * 64, "nonce": "n"}, Fake(show_out="not json")
        )
        self.assertEqual(reply["code"], "TRANSCRIPT_INVALID_JSON")
        self.assertEqual(self.utterances(DOC), 3)

    def test_bad_frames_and_ops_are_fixed_codes(self):
        cases = [
            ({"op": "show", "nonce": "n"}, "GRAN_BAD_FRAME"),  # no id
            ({"op": "show", "id": "../../etc/passwd", "nonce": "n"}, "GRAN_BAD_FRAME"),
            ({"op": "show", "id": DOC + "; id", "nonce": "n"}, "GRAN_BAD_FRAME"),
            ({"op": "purge", "id": DOC, "content_sha256": "ABC", "nonce": "n"}, "GRAN_BAD_FRAME"),
            ({"op": "purge", "id": DOC, "nonce": "n"}, "GRAN_BAD_FRAME"),
            ({"op": "delete", "nonce": "n"}, "GRAN_BAD_OP"),
            ({"nonce": "n"}, "GRAN_BAD_OP"),
            ({"op": "list"}, "GRAN_BAD_FRAME"),  # no nonce
            ({"op": "list", "nonce": "x" * 65}, "GRAN_BAD_FRAME"),
        ]
        for body, code in cases:
            reply, fake = self.call(body)
            self.assertEqual((reply["ok"], reply["code"]), (False, code), body)
            self.assertEqual(fake.calls, [], body)  # nothing was run
        for raw in (
            b"",
            b"gran1 5\nabc",
            b"gran1 0\n",
            b"gran1 4097\n",
            b"gran2 2\n{}",
            b"gran1 2\n[]",
            b"gran1 7\nnot json",
            b"gran1 a\n{}",
            b"gran1 01\n{}",
        ):
            reply, fake = self.call(None, raw=raw)
            self.assertEqual(reply["code"], "GRAN_BAD_FRAME", raw)

    def test_the_gateway_listener_limits_the_helper_to_list_and_show(self):
        os.environ["GRAN_ALLOWED_OPS"] = "list,show"
        try:
            for body in (
                {"op": "sync", "nonce": "n"},
                {"op": "purge", "id": DOC, "content_sha256": "a" * 64, "nonce": "n"},
            ):
                reply, fake = self.call(body)
                self.assertEqual((reply["ok"], reply["code"]), (False, "GRAN_BAD_OP"), body)
                self.assertEqual(fake.calls, [], body)
            reply, _ = self.call({"op": "list", "nonce": "n"})
            self.assertTrue(reply["ok"])
        finally:
            del os.environ["GRAN_ALLOWED_OPS"]

    def test_every_reply_code_is_registered(self):
        from lifeos.platform import codes

        for code in (
            "GRAN_BAD_FRAME",
            "GRAN_BAD_OP",
            "GRAN_NOT_FOUND",
            "GRAN_SYNC_FAILED",
            "GRAN_AUTH_EXPIRED",
            "GRAN_TIMEOUT",
            "GRAN_OVERSIZE",
            "GRAN_HASH_MISMATCH",
        ):
            self.assertIn(code, codes.CODES)


if __name__ == "__main__":
    unittest.main()
