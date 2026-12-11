from tests.platform.test_memory_honcho import *  # noqa: F403,F405
from tests.network.test_surface import *  # noqa: F403,F405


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
        self.assertEqual(
            ("amber falcon" in after_correct["answer"], "blue heron" in after_correct["answer"]), (False, True)
        )
        run("memory_revoke", {"workspace": "Personal", "id": new["id"]}, self.h)
        after_revoke = run(
            "memory_ask", {"workspace": "Personal", "question": "What is the launch code?"}, self.h, "claude-chat"
        )
        self.assertNotIn("blue heron", after_revoke["answer"])
        self.assertNotIn("amber falcon", after_revoke["answer"])
        self.assertEqual(after_revoke["considered"], [])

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


class Surface(unittest.TestCase):
    def test_dry_run_reads_but_writes_nothing_and_creates_no_table(self):
        conn, ledger = build(), ledger_for()
        before = ledger.texts("page-1")
        counts = go(conn, ledger)
        self.assertEqual(
            (counts["blocks"], counts["with_leads"], counts["tables_present"], counts["live"]),
            ({"would_created": 1}, 1, False, False),
        )
        self.assertEqual((ledger.texts("page-1"), ledger.writes), (before, []))
        self.assertEqual(
            conn.raw.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE name IN ('v7_network_dismissals','v7_network_aliases')"
            ).fetchone()[0],
            0,
        )

    def test_live_creates_the_tables_and_one_owned_block_and_a_replay_writes_nothing(self):
        conn, ledger = build(), ledger_for()
        before = ledger.texts("page-1")
        counts = go(conn, ledger, live=True)
        self.assertEqual((counts["blocks"], counts["tables_present"]), ({"created": 1}, True))
        texts = ledger.texts("page-1")
        self.assertEqual(texts[:3], before)  # the description region is untouched and first
        self.assertEqual((texts[3], shown(ledger, "page-1")), ("\u2060LinkedIn connections", 2))
        owned = ledger.owned("page-1")
        self.assertTrue(
            owned[0]["type"] == "paragraph" and "v7-net" not in "".join(ledger.texts("page-1"))
        )  # nothing machine-made shows on the page
        self.assertEqual(sum(1 for c in owned if c["type"] == "to_do"), 6)
        ledger.writes.clear()
        again = go(conn, ledger, live=True)
        self.assertEqual((again["blocks"], ledger.writes), ({"unchanged": 1}, []))

    def test_a_dismiss_tick_is_persisted_before_the_block_is_replaced_and_hides_only_that_evidence(self):
        conn, ledger = build(), ledger_for()
        go(conn, ledger, live=True)
        ledger.tick("page-1", "Closed 1:")
        counts = go(conn, ledger, live=True)
        self.assertEqual((counts["ticks_dismiss"], counts["blocks"]), (1, {"replaced": 1}))
        self.assertEqual(
            conn.raw.execute("SELECT job_key, person_id FROM v7_network_dismissals").fetchall(), [(KEY1, 1)]
        )
        self.assertEqual(shown(ledger, "page-1"), 1)
        conn.raw.execute(
            "UPDATE v7_network_positions SET title='VP of Product' WHERE person_id=1"
        )  # new evidence for that person
        go(conn, ledger, live=True)
        self.assertEqual(shown(ledger, "page-1"), 2)  # it returns only because the evidence changed

    def test_a_same_company_tick_becomes_a_learned_alias_that_never_rewrites_the_stored_company(self):
        conn = build(
            people=[(1, "meta platforms", "Meta Platforms Inc", "Director", "CURRENT", "2026-09-20")],
            jobs=[(KEY1, "page-1", "Meta", "Director", "ADMIT")],
        )
        ledger = ledger_for()
        go(conn, ledger, live=True)
        owned = ledger.owned("page-1")
        self.assertTrue(
            any("Same company" in c["to_do"]["rich_text"][1]["plain_text"] for c in owned if c["type"] == "to_do")
        )
        ledger.tick("page-1", "Same company 1:")
        counts = go(conn, ledger, live=True)
        self.assertEqual(counts["ticks_same_company"], 1)
        self.assertEqual(
            conn.raw.execute("SELECT alias_key, company_key FROM v7_network_aliases").fetchall(),
            [("meta platforms", "meta")],
        )
        self.assertEqual(
            conn.raw.execute("SELECT company_key, company_name FROM v7_network_positions").fetchall(),
            [("meta platforms", "Meta Platforms Inc")],
        )  # stored identity unchanged
        self.assertFalse(
            any(
                "Same company" in c["to_do"]["rich_text"][1]["plain_text"]
                for c in ledger.owned("page-1")
                if c["type"] == "to_do"
            )
        )

    def test_a_tick_on_evidence_that_has_since_changed_is_not_carried_over(self):
        conn, ledger = build(), ledger_for()
        go(conn, ledger, live=True)
        conn.raw.execute("UPDATE v7_network_positions SET last_verified='2026-10-01' WHERE person_id=1")
        ledger.tick("page-1", "Closed 1:")
        counts = go(conn, ledger, live=True)
        self.assertEqual((counts["ticks_dismiss"], counts["ticks_stale"]), (0, 1))
        self.assertEqual(conn.raw.execute("SELECT COUNT(*) FROM v7_network_dismissals").fetchone()[0], 0)

    def test_no_leads_removes_an_existing_block_and_never_leaves_a_placeholder(self):
        conn, ledger = build(), ledger_for()
        go(conn, ledger, live=True)
        conn.raw.execute("DELETE FROM v7_network_positions WHERE person_id=1")
        conn.raw.execute("UPDATE v7_network_positions SET company_key='otherco' WHERE person_id=2")
        counts = go(conn, ledger, live=True)
        self.assertEqual(counts["blocks"], {"removed": 1})
        self.assertEqual(ledger.texts("page-1"), ["v7-jd:1 | key=" + KEY1, "Description", "Invented job description."])
        self.assertEqual(go(conn, ledger, live=True)["blocks"], {"none": 1})  # nothing to remove, nothing created

    def test_a_job_that_stops_being_a_target_loses_its_block_and_the_page_budget_serves_targets_first(self):
        jobs = [
            (KEY1, "page-1", "Acme Corp", "Product Director", "ADMIT"),
            (KEY2, "page-2", "Other Co", "Engineer", "REVIEW"),
        ]
        conn, ledger = build(jobs=jobs), ledger_for((KEY1, "page-1"), (KEY2, "page-2"))
        go(conn, ledger, live=True)
        conn.raw.execute("UPDATE v7_job_fit SET admission='REVIEW' WHERE job_id=1")
        counts = go(conn, ledger, live=True)
        self.assertEqual(counts["blocks"], {"removed": 1, "none": 1})
        self.assertEqual(len(ledger.texts("page-1")), 3)
        conn.raw.execute("UPDATE v7_job_fit SET admission='ADMIT' WHERE job_id=1")
        saved, network_surface.DEFAULT_PAGES = network_surface.DEFAULT_PAGES, 1
        try:
            counts = go(conn, ledger, live=True)
        finally:
            network_surface.DEFAULT_PAGES = saved
        self.assertEqual(
            (counts["blocks"], counts["pages_deferred"]), ({"created": 1}, 1)
        )  # the target page was served first

    def test_a_page_that_is_not_the_canonical_ledger_page_is_never_written_and_the_run_is_degraded(self):
        for flags, why in (
            ({"archived": True}, "page_gone"),
            ({"source": "f" * 32}, "wrong_data_source"),
            ({"description": False}, "no_description_marker"),
        ):
            conn, ledger = build(), FakeLedger()
            ledger.add_page("page-1", KEY1, **flags)
            self.assertEqual(degraded(conn, ledger, True), "NETWORK_SURFACE_DEGRADED", flags)
            self.assertEqual(ledger.writes, [], flags)
        conn, ledger = build(), FakeLedger()
        ledger.add_page("page-1", "d" * 64)
        self.assertEqual(degraded(conn, ledger, True), "NETWORK_SURFACE_DEGRADED")
        self.assertEqual(ledger.writes, [])

    def test_a_failed_notion_read_or_readback_is_degraded_never_zero_leads(self):
        conn, ledger = build(), ledger_for()
        ledger.fail_get = True
        self.assertEqual(degraded(conn, ledger, True), "NETWORK_SURFACE_DEGRADED")
        conn, ledger = build(), ledger_for()
        ledger.drop_appends = True
        self.assertEqual(degraded(conn, ledger, True), "NETWORK_SURFACE_DEGRADED")

    def test_only_admitted_jobs_and_resolvable_pursuits_get_blocks_and_unsafe_pursuits_are_counted(self):
        jobs = [
            (KEY1, "page-1", "Acme Corp", "Product Director", "ADMIT"),
            (KEY2, "page-2", "Acme Corp", "Engineer", "REVIEW"),
            (KEY3, "page-3", "Acme Corp", "Analyst", "REVIEW"),
        ]
        conn, ledger = build(jobs=jobs), ledger_for((KEY1, "page-1"), (KEY2, "page-2"), (KEY3, "page-3"))
        save_pipeline(
            conn,
            [
                pipeline_row(
                    "Acme Corp",
                    "Engineer",
                    "Hiring-Manager Interview Scheduled",
                    "hiring_manager",
                    "2026-10-09T15:00:00-05:00",
                ),  # resolves to page-2 (REVIEW but a pursuit)
                pipeline_row("Acme Corp", "Unlisted Role"),  # no Ledger page: no safe surface
                pipeline_row("Elsewhere Ltd", "Engineer"),
            ],
        )
        counts = go(conn, ledger, live=True)
        self.assertEqual((shown(ledger, "page-1"), shown(ledger, "page-2")), (2, 2))
        self.assertEqual(len(ledger.texts("page-3")), 3)  # a plain REVIEW job gets nothing
        self.assertEqual(
            (
                counts["targets_admitted"],
                counts["targets_pursuit_resolved"],
                counts["applied_no_safe_surface"],
                counts["interview_no_safe_surface"],
            ),
            (1, 1, 2, 0),
        )
        self.assertEqual(counts["pursuit_ambiguous"], 0)

    def test_two_ledger_pages_for_one_pursuit_are_ambiguous_and_write_nothing_for_it(self):
        jobs = [(KEY1, "page-1", "Zed Corp", "Engineer", "REVIEW"), (KEY2, "page-2", "Zed Corp", "Engineer", "REVIEW")]
        conn, ledger = (
            build(jobs=jobs, people=[(1, "zed", "Zed Corp", "Engineer", "CURRENT", "2026-09-20")]),
            ledger_for((KEY1, "page-1"), (KEY2, "page-2")),
        )
        save_pipeline(conn, [pipeline_row("Zed Corp", "Engineer")])
        counts = go(conn, ledger, live=True)
        self.assertEqual((counts["pursuit_ambiguous"], counts["applied_no_safe_surface"], ledger.writes), (1, 1, []))

    def test_an_unavailable_pursuit_source_is_degraded_not_silent(self):
        conn, ledger = build(), ledger_for()
        conn.raw.execute("DELETE FROM v7_hiring_pipeline")
        self.assertEqual(degraded(conn, ledger, False), "NETWORK_SURFACE_DEGRADED")  # no snapshot row at all

    def test_dry_without_notion_access_counts_and_live_without_it_fails(self):
        conn = build()
        save_pipeline(conn, [pipeline_row("Acme Corp", "Product Director")])
        counts = network_surface.run(0, False, environ={}, connection=conn, now=NOW, today=TODAY)
        self.assertEqual((counts["pages_unread"], counts["with_leads"]), (1, 1))
        with self.assertRaises(NetworkError) as ctx:
            network_surface.run(0, True, environ={}, connection=conn, now=NOW, today=TODAY)
        self.assertEqual(str(ctx.exception), "NETWORK_SURFACE_CONFIG_MISSING")

    def test_counts_hold_no_name_company_title_link_or_key(self):
        conn, ledger = build(), ledger_for()
        save_pipeline(conn, [pipeline_row("Acme Corp", "Product Director")])
        dump = json.dumps(go(conn, ledger, live=True))
        for text in ("Acme", "Invented", "Director", "person-0", KEY1, "page-1", "linkedin"):
            self.assertNotIn(text, dump)

    def test_the_block_is_the_only_thing_written_and_the_other_blocks_keep_their_ids(self):
        conn, ledger = build(), ledger_for()
        ids = [b["id"] for b in ledger.top("page-1")]
        go(conn, ledger, live=True)
        self.assertEqual([b["id"] for b in ledger.top("page-1")][:3], ids)
        self.assertEqual(set(ledger.writes), {"APPEND", "UPDATE"})  # the block and its cards are appended


class Corrections(unittest.TestCase):
    """PR 205 review: the explicit page limit, a recoverable replacement, decisions validated against every candidate,
    and exact alias read-back.
    """

    def test_an_explicit_limit_of_one_reads_and_writes_at_most_one_page(self):
        jobs = [
            (KEY1, "page-1", "Acme Corp", "Product Director", "ADMIT"),
            (KEY2, "page-2", "Acme Corp", "Engineer", "ADMIT"),
        ]
        conn, ledger = build(jobs=jobs), ledger_for((KEY1, "page-1"), (KEY2, "page-2"))
        counts = go(conn, ledger, live=True, limit=1)
        self.assertEqual(
            (counts["pages_read"], counts["pages_deferred"], ledger.writes), (1, 1, ["APPEND"] * 5 + ["UPDATE"])
        )
        self.assertEqual((owned_count(ledger, "page-1"), owned_count(ledger, "page-2")), (1, 0))
        self.assertEqual(go(conn, ledger, limit=5)["pages_read"], 2)  # a larger explicit limit reads more

    def test_hourly_rotation_reaches_every_page_without_stored_state(self):
        from datetime import timedelta

        jobs = [
            (KEY1, "page-1", "Acme Corp", "Product Director", "ADMIT"),
            (KEY2, "page-2", "Acme Corp", "Engineer", "ADMIT"),
            (KEY3, "page-3", "Acme Corp", "Analyst", "ADMIT"),
            ("e" * 64, "page-4", "Nowhere Ltd", "Engineer", "REVIEW"),
        ]
        conn = build(jobs=jobs)
        ledger = ledger_for((KEY1, "page-1"), (KEY2, "page-2"), (KEY3, "page-3"), ("e" * 64, "page-4"))
        for hour in range(4):
            network_surface.run(
                2, True, environ=SKIP_OFF, connection=conn, client=ledger, now=NOW + timedelta(hours=hour), today=TODAY
            )
        self.assertEqual([owned_count(ledger, f"page-{n}") for n in (1, 2, 3)], [1, 1, 1])
        self.assertEqual(owned_count(ledger, "page-4"), 0)

    def test_a_failed_append_leaves_the_previously_accepted_block_untouched(self):
        conn, ledger = build(), ledger_for()
        go(conn, ledger, live=True)
        before = ledger.texts("page-1")
        conn.raw.execute("UPDATE v7_network_positions SET title='VP of Product' WHERE person_id=1")
        ledger.drop_appends = True
        self.assertEqual(degraded(conn, ledger, True), "NETWORK_SURFACE_DEGRADED")
        self.assertEqual(
            (ledger.texts("page-1"), "DELETE" in ledger.writes), (before, False)
        )  # the old block is still there

    def test_an_interrupted_retirement_leaves_the_old_block_visible_and_the_retry_converges(self):
        conn, ledger = build(), ledger_for()
        go(conn, ledger, live=True)
        old = ledger.texts("page-1")[3]
        conn.raw.execute("UPDATE v7_network_positions SET title='VP of Product' WHERE person_id=1")
        ledger.fail_delete = True
        self.assertEqual(degraded(conn, ledger, True), "NETWORK_SURFACE_DEGRADED")
        self.assertEqual(owned_count(ledger), 2)
        self.assertEqual(ledger.texts("page-1")[3], old)
        ledger.fail_delete = False
        counts = go(conn, ledger, live=True)
        self.assertEqual((counts["blocks"], owned_count(ledger)), ({"converged": 1}, 1))
        self.assertEqual(go(conn, ledger, live=True)["blocks"], {"unchanged": 1})  # and it stays converged

    def test_duplicate_owned_blocks_are_never_left_accumulating(self):
        conn, ledger = build(), ledger_for()
        go(conn, ledger, live=True)
        ledger.drop_appends = False
        ledger.call_once(
            "PATCH",
            "/blocks/page-1/children",
            {
                "children": [
                    surface.build_block(network_surface._leads("Acme Corp", "Product Director", *self.state(conn))[0])
                ]
            },
        )
        self.assertEqual(owned_count(ledger), 2)
        self.assertEqual(go(conn, ledger, live=True)["blocks"], {"converged": 1})
        self.assertEqual(owned_count(ledger), 1)

    def state(self, conn):
        return state_for(conn)

    def test_a_failed_removal_is_degraded_and_the_block_remains_for_the_retry(self):
        conn, ledger = build(), ledger_for()
        go(conn, ledger, live=True)
        conn.raw.execute("DELETE FROM v7_network_positions")
        conn.raw.execute(
            "INSERT INTO v7_network_positions (person_id, company_key, company_name, title, position_state, first_observed, last_observed, last_verified, source_kind, source_ref,"
            " source_observed_at, material_hash) VALUES (1,'otherco','Other','x','CURRENT','2026-09-07','2026-09-07','2026-09-20','X','r','2026-09-07','zz')"
        )
        ledger.fail_delete = True
        self.assertEqual(degraded(conn, ledger, True), "NETWORK_SURFACE_DEGRADED")
        self.assertEqual(owned_count(ledger), 1)
        ledger.fail_delete = False
        self.assertEqual(go(conn, ledger, live=True)["blocks"], {"removed": 1})

    def test_a_dismissed_lead_pushed_out_of_the_top_five_keeps_its_decision_and_stays_suppressed(self):
        people = [(1, "acme", "Acme Corp", "Director", "CURRENT", "2026-09-20")] + [
            (10 + i, "acme", "Acme Corp", "Engineer", "CURRENT", "2026-09-01") for i in range(4)
        ]
        conn, ledger = build(people=people), ledger_for()
        go(conn, ledger, live=True)
        self.assertEqual(shown(ledger, "page-1"), 5)
        ledger.tick("page-1", "Closed 1:")  # Jim dismisses person 1
        for i in range(6):
            conn.raw.execute(
                "INSERT OR IGNORE INTO v7_network_people (id, person_key, url_key, display_name, first_seen, last_observed, status, history_coverage) VALUES (?,?,?,?,?,?,'ACTIVE','SEED_ONLY')",
                (
                    50 + i,
                    f"k{50 + i}",
                    f"person-{50 + i:05d}",
                    f"Invented Person{50 + i}",
                    "2026-09-07 00:00:00",
                    "2026-09-07",
                ),
            )
            conn.raw.execute(
                "INSERT INTO v7_network_positions (person_id, company_key, company_name, title, position_state, first_observed, last_observed, last_verified, source_kind, source_ref,"
                " source_observed_at, material_hash) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    50 + i,
                    "acme",
                    "Acme Corp",
                    "Product Director",
                    "CURRENT",
                    "2026-09-07",
                    "2026-09-07",
                    "2026-10-05",
                    "X",
                    "r",
                    "2026-09-07",
                    f"n{i}",
                ),
            )
        counts = go(conn, ledger, live=True)
        self.assertEqual(counts["ticks_dismiss"], 1)
        self.assertEqual(conn.raw.execute("SELECT person_id FROM v7_network_dismissals").fetchall(), [(1,)])
        conn.raw.execute("DELETE FROM v7_network_positions WHERE person_id >= 50")
        go(conn, ledger, live=True)
        refs = [
            unquote(c["to_do"]["rich_text"][0]["href"].rsplit("/lifeos/", 1)[-1])
            for c in ledger.owned("page-1")
            if c["type"] == "to_do"
        ]
        self.assertFalse(any(r.startswith("Dismiss 1:") for r in refs))

    def test_a_conflicting_alias_confirmation_fails_closed_and_changes_nothing(self):
        conn = build(
            people=[(1, "meta platforms", "Meta Platforms Inc", "Director", "CURRENT", "2026-09-20")],
            jobs=[(KEY1, "page-1", "Meta", "Director", "ADMIT")],
        )
        ledger = ledger_for()
        go(conn, ledger, live=True)
        conn.raw.execute(
            "INSERT INTO v7_network_aliases (alias_key, company_key, confirmed_at) VALUES ('meta platforms', 'somethingelse', '2026-10-01 00:00:00')"
        )
        ledger.tick("page-1", "Same company 1:")
        before = ledger.texts("page-1")
        self.assertEqual(degraded(conn, ledger, True), "NETWORK_SURFACE_DEGRADED")
        self.assertEqual(
            conn.raw.execute("SELECT alias_key, company_key FROM v7_network_aliases").fetchall(),
            [("meta platforms", "somethingelse")],
        )
        self.assertEqual(ledger.texts("page-1"), before)
        with self.assertRaises(NetworkError) as ctx:
            store.save_decisions(conn, [], [("meta platforms", "meta")])
        self.assertEqual(str(ctx.exception), "NETWORK_ALIAS_CONFLICT")
        store.save_decisions(conn, [], [("meta platforms", "somethingelse")])  # an identical confirmation is idempotent
