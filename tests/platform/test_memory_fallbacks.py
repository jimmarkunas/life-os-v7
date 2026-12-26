from tests.platform.test_memory_honcho import *
from lifeos.platform import memory_honcho as _memory_honcho  # noqa: F401  named here so the test picker sees what this file tests


class Memory(unittest.TestCase):
    def setUp(self):
        self.h = FakeHoncho()
        self.fact = run("memory_store", {"workspace": "Personal", "text": OLD, "source": "uat-note-1"}, self.h)

    def test_store_returns_provenance_and_labels_memory(self):
        f = self.fact
        self.assertEqual(
            (f["label"], f["source"], f["client"], f["workspace"]),
            ("memory", "uat-note-1", "hermes-librarian", "Personal"),
        )
        self.assertTrue(
            f["id"] and f["stored_at_ct"].endswith(("-06:00", "-05:00"))
        )  # a stable id and a Central-time stamp
        self.assertIn("canonical source wins", f["notice"])

    def test_every_granted_client_stores_and_another_client_recalls_it_with_the_writers_label(self):
        for writer, reader in zip(CLIENTS, CLIENTS[1:] + CLIENTS[:1]):
            stored = run(
                "memory_store",
                {
                    "workspace": "Personal",
                    "text": f"Synthetic fact from {writer}: zebra{writer.replace('-', '')}.",
                    "source": "uat",
                },
                self.h,
                writer,
            )
            seen = run(
                "memory_recall", {"workspace": "Personal", "query": f"zebra{writer.replace('-', '')}"}, self.h, reader
            )
            self.assertEqual(
                [(i["id"], i["client"]) for i in seen["items"]], [(stored["id"], writer)], (writer, reader)
            )

    def test_recall_by_another_client_shows_provenance_and_the_canonical_rule(self):
        out = run(
            "memory_recall",
            {"workspace": "Personal", "query": "launch code", "canonical_ref": "jira:LIFE-868"},
            self.h,
            "openclaw",
        )
        item = out["items"][0]
        self.assertEqual(
            (item["id"], item["text"], item["client"], item["source"], item["label"], item["status"]),
            (self.fact["id"], OLD, "hermes-librarian", "uat-note-1", "memory", "active"),
        )
        self.assertEqual(out["label"], "memory")
        self.assertIn("canonical wins", out["canonical"]["rule"])
        self.assertEqual(out["canonical"]["ref"], "jira:LIFE-868")

    def test_correct_suppresses_the_old_text_keeps_a_metadata_marker_and_only_the_correction_is_current(self):
        new = run(
            "memory_correct",
            {"workspace": "Personal", "id": self.fact["id"], "text": NEW, "source": "uat-note-2"},
            self.h,
            "openclaw",
        )
        self.assertEqual(
            (new["supersedes"], new["old_text_deleted"], new["old_text_suppressed"]), (self.fact["id"], False, True)
        )
        out = run("memory_recall", {"workspace": "Personal", "query": "launch code"}, self.h, "openclaw")
        self.assertEqual([i["text"] for i in out["items"]], [NEW])
        self.assertNotIn("amber falcon", json.dumps(self.h.mine()))  # gone from the memory peer
        self.assertIn("amber falcon", json.dumps(self.h.mine(mh.QUARANTINE)))  # kept for an approved purge only
        hist = run(
            "memory_recall", {"workspace": "Personal", "query": "launch code", "include_history": "true"}, self.h
        )
        by = {i["id"]: i for i in hist["items"]}
        self.assertEqual(
            (
                by[self.fact["id"]]["status"],
                by[self.fact["id"]]["superseded_by"],
                by[self.fact["id"]]["text"],
                by[self.fact["id"]]["client"],
            ),
            ("superseded", new["id"], None, "openclaw"),
        )
        self.assertEqual(by[new["id"]]["supersedes"], self.fact["id"])

    def test_revoke_suppresses_the_text_hides_the_item_keeps_a_metadata_record_and_never_deletes_on_its_own(self):
        out = run("memory_revoke", {"workspace": "Personal", "id": self.fact["id"]}, self.h, "duet-chat")
        self.assertEqual((out["status"], out["text_deleted"], out["suppressed"]), ("revoked", False, True))
        self.assertEqual(run("memory_recall", {"workspace": "Personal", "query": "launch code"}, self.h)["items"], [])
        hist = run(
            "memory_recall", {"workspace": "Personal", "query": "launch code", "include_history": "true"}, self.h
        )
        self.assertEqual(
            [(i["status"], i["text"], i["client"]) for i in hist["items"]], [("revoked", None, "duet-chat")]
        )
        self.assertEqual(len(self.h.mine()), 1)  # the fact left the memory peer
        marker = json.loads(self.h.mine()[0]["content"])
        self.assertEqual(
            (marker["kind"], marker["of"], marker["why"], marker["client"]),
            ("tombstone", self.fact["id"], "revoked", "duet-chat"),
        )
        self.assertNotIn("text", marker)
        self.assertNotIn("amber falcon", json.dumps(self.h.mine()))
        held = [json.loads(r["content"]) for r in self.h.mine(mh.QUARANTINE)]
        self.assertEqual([(q["kind"], q["of"], q["why"]) for q in held], [("quarantined", self.fact["id"], "revoked")])

    def test_a_restart_does_not_bring_a_revoked_or_superseded_item_back(self):
        new = run(
            "memory_correct", {"workspace": "Personal", "id": self.fact["id"], "text": NEW, "source": "s"}, self.h
        )
        run("memory_revoke", {"workspace": "Personal", "id": new["id"]}, self.h)
        restarted = FakeHoncho()  # a new process over the same stored rows: nothing is held in process memory
        restarted.rows, restarted.made = list(self.h.rows), self.h.made
        out = run("memory_recall", {"workspace": "Personal", "query": "launch code heron falcon"}, restarted)
        self.assertEqual(out["items"], [])
        ask = run("memory_ask", {"workspace": "Personal", "question": "launch code?"}, restarted, "claude-chat")
        self.assertNotIn("heron", ask["answer"])
        self.assertNotIn("falcon", ask["answer"])

    def test_an_after_a_revoke_or_a_correction_does_not_contain_the_old_text(self):
        before = run(
            "memory_ask", {"workspace": "Personal", "question": "What is the launch code?"}, self.h, "claude-chat"
        )
        self.assertIn("amber falcon", before["answer"])  # while it is stored, the ask knows it
        new = run(
            "memory_correct",
            {"workspace": "Personal", "id": self.fact["id"], "text": NEW, "source": "uat-note-2"},
            self.h,
        )
        after_correct = run(
            "memory_ask", {"workspace": "Personal", "question": "What is the launch code?"}, self.h, "claude-chat"
        )
        said = json.dumps(after_correct)  # the recall answer: the current memory, word for word, never generated text
        self.assertEqual(("amber falcon" in said, "blue heron" in said), (False, True))
        self.assertFalse(after_correct["generated"])
        run("memory_revoke", {"workspace": "Personal", "id": new["id"]}, self.h)
        after_revoke = run(
            "memory_ask", {"workspace": "Personal", "question": "What is the launch code?"}, self.h, "claude-chat"
        )
        self.assertNotIn("blue heron", json.dumps(after_revoke))
        self.assertNotIn("amber falcon", json.dumps(after_revoke))
        self.assertEqual(after_revoke["items"], [])

    def test_a_revoke_without_its_quarantine_copy_is_not_done_and_ask_serves_no_generated_text_until_it_is(self):
        self.h.fail_quarantine = True
        self.assertEqual(
            refused(self, "memory_revoke", {"workspace": "Personal", "id": self.fact["id"]}, self.h).reason,
            "memory_unavailable",
        )
        self.h.chat = lambda ws, question, level: "Jim said: " + OLD  # the old text is still on the service's side
        ask = lambda: run("memory_ask", {"workspace": "Personal", "question": "Bicycle?"}, self.h)
        out = ask()
        self.assertEqual((out["generated"], "amber falcon" in json.dumps(out)), (False, False))
        self.h.fail_quarantine = False
        run("memory_revoke", {"workspace": "Personal", "id": self.fact["id"]}, self.h)  # the retry finishes it
        self.assertEqual(ask()["label"], "memory-derived")

    def test_a_revoked_or_superseded_item_cannot_be_changed_again_and_an_unknown_id_is_not_found(self):
        run("memory_revoke", {"workspace": "Personal", "id": self.fact["id"]}, self.h)
        for op, extra in (("memory_revoke", {}), ("memory_correct", {"text": "x", "source": "s"})):
            self.assertEqual(
                refused(self, op, {"workspace": "Personal", "id": self.fact["id"], **extra}, self.h).reason,
                "memory_not_found",
            )
        self.assertEqual(
            refused(self, "memory_revoke", {"workspace": "Personal", "id": "nope"}, self.h).reason, "memory_not_found"
        )

    def test_a_revoke_whose_move_failed_hid_the_item_and_a_second_revoke_finishes_the_move(self):
        self.h.fail_delete = True
        self.assertEqual(
            refused(self, "memory_revoke", {"workspace": "Personal", "id": self.fact["id"]}, self.h).reason,
            "memory_unavailable",
        )
        self.assertEqual(run("memory_recall", {"workspace": "Personal", "query": "launch code"}, self.h)["items"], [])
        self.h.fail_delete = False
        self.assertEqual(
            run("memory_revoke", {"workspace": "Personal", "id": self.fact["id"]}, self.h)["status"], "revoked"
        )
        self.assertNotIn("amber falcon", json.dumps(self.h.mine()))
        self.assertEqual(len([r for r in self.h.rows if "tombstone" in r["content"]]), 1)  # one marker, not two
        self.assertEqual(len(self.h.mine(mh.QUARANTINE)), 1)  # one quarantine copy, not two

    def test_a_marker_or_a_non_memory_row_is_never_a_fact(self):
        self.h.rows.append({"id": "x1", "content": "plain text, not an envelope launch code"})
        out = run("memory_recall", {"workspace": "Personal", "query": "launch code"}, self.h)
        self.assertEqual([i["id"] for i in out["items"]], [self.fact["id"]])
        self.assertEqual(
            refused(self, "memory_revoke", {"workspace": "Personal", "id": "x1"}, self.h).reason, "memory_not_found"
        )  # not a stored memory

    def test_the_service_down_fails_safely_with_one_fixed_code_and_never_a_guess(self):
        self.h.down = True
        for op, args in (
            ("memory_store", {"text": "t", "source": "s"}),
            ("memory_recall", {"query": "launch"}),
            ("memory_revoke", {"id": "c1"}),
            ("memory_ask", {"question": "q"}),
        ):
            self.assertEqual(
                refused(self, op, {"workspace": "Personal", **args}, self.h).reason, "memory_unavailable", op
            )

    def test_no_client_workspace_or_bad_text_is_refused_with_a_fixed_code(self):
        for args, h, code in (
            ({"workspace": "Personal", "query": "x"}, None, "memory_not_configured"),
            ({"workspace": "Bytalos", "text": "t", "source": "s"}, FakeHoncho(), "unknown_workspace"),
            ({"workspace": "TGP", "text": "t", "source": "s"}, FakeHoncho(), "unknown_workspace"),
            ({"workspace": "Personal", "text": "", "source": "s"}, FakeHoncho(), "invalid_argument"),
            ({"workspace": "Personal", "text": "x" * 2001, "source": "s"}, FakeHoncho(), "invalid_argument"),
            ({"workspace": "Bytalos", "question": "q"}, FakeHoncho(), "unknown_workspace"),
        ):
            op = "memory_recall" if "query" in args else "memory_ask" if "question" in args else "memory_store"
            self.assertEqual(refused(self, op, args, h).reason, code, args)

    def test_the_client_comes_from_the_dispatch_never_from_a_caller_value(self):
        out = mh.run(
            "memory_store",
            {"workspace": "Personal", "text": "t", "source": "s", "_client": "claimed-by-dispatch"},
            state(FakeHoncho()),
        )
        self.assertEqual(out["client"], "claimed-by-dispatch")  # the dispatch injects it after the argument check
        self.assertNotIn("_client", {k for _, params in (v for v in mh.OPS.values()) for k in params} | set())

    def test_honcho_client_maps_http_and_network_failures_to_fixed_codes_and_chat_needs_an_answer(self):
        import io
        import urllib.error

        def opener_404(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 404, "x", {}, io.BytesIO(b""))

        def opener_down(req, timeout=None):
            raise urllib.error.URLError("refused")

        def opener_refused_by_the_meter(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 500, "x", {}, io.BytesIO(b""))

        for opener, code in (
            (opener_404, "memory_not_found"),
            (opener_down, "memory_unavailable"),
            (opener_refused_by_the_meter, "memory_unavailable"),
        ):
            with self.assertRaises(mh.MemoryError_) as raised:
                mh.Honcho("http://127.0.0.1:1", "tok", opener).call("/v3/x", {})
            self.assertEqual(raised.exception.reason, code)

        class Reply:
            def __init__(self, body):
                self.body = body

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return self.body

        seen = []

        def opener_chat(req, timeout=None):
            seen.append((req.get_method(), req.full_url.split(":1")[1], json.loads(req.data)))
            return Reply(b'{"content": "an answer"}')

        self.assertEqual(mh.Honcho("http://127.0.0.1:1", "tok", opener_chat).chat("personal", "q?", "low"), "an answer")
        self.assertEqual(
            seen,
            [
                (
                    "POST",
                    "/v3/workspaces/personal/peers/lifeos-memory/chat",
                    {"query": "q?", "reasoning_level": "low", "stream": False},
                )
            ],
        )
        with self.assertRaises(mh.MemoryError_):
            mh.Honcho("http://127.0.0.1:1", "tok", lambda req, timeout=None: Reply(b"{}")).chat(
                "personal", "q?", "minimal"
            )
        deleted = []
        mh.Honcho(
            "http://127.0.0.1:1",
            "tok",
            lambda req, timeout=None: deleted.append((req.get_method(), req.full_url.split(":1")[1])) or Reply(b""),
        ).delete("personal", "abc")
        self.assertEqual(deleted, [("DELETE", "/v3/workspaces/personal/conclusions/abc")])

    def test_client_from_env_needs_the_token(self):
        self.assertIsNone(mh.client_from_env({}))
        self.assertIsNone(mh.client_from_env({"HONCHO_MEMORY_TOKEN": "  "}))
        self.assertEqual(mh.client_from_env({"HONCHO_MEMORY_TOKEN": "t"}).base, "http://127.0.0.1:8000")
