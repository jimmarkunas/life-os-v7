from tests.platform.test_orchestrator import *  # noqa: F403,F405
from tests.sources.web.test_boards import *  # noqa: F403,F405


class OneWindowPerTicket(unittest.TestCase):
    """(Jim, Dec 2 2026): a window name never starts a new window. The Mac delivers into a named window that is idle or finished (or
    on this ticket) and refuses `window_busy` for one still working on another ticket; only a program starts a window. Every caller gets the
    same `answer`: delivered, started_new_window or refused <reason>."""

    class Mac:
        def __init__(self, reply):
            self.start_reply, self.started = reply, []

        def sessions(self):
            return {
                "sessions": [
                    {
                        "agent": "orca-cc1",
                        "ticket": "LIFE-5",
                        "surface": "orca",
                        "key": "k",
                        "id": "321",
                        "started": "x",
                        "screen": "working",
                    }
                ]
            }

        def start(self, agent, ticket, key, text, surface=None, window=None):
            self.started.append((agent, ticket, surface, window))
            return dict(self.start_reply)

        def reply(self, agent, key, window=None):
            return {"state": "replied", "text": "ok"}

    OFFLINE = Gate(data={"delivered": False, "state": "not_delivered", "reason": "agent_offline"})

    def run_with(self, reply, **extra):
        mac = self.Mac(reply)
        gate = Gate(data={"delivered": False, "state": "not_delivered", "reason": "agent_offline"})
        return O.run("agent_dispatch", {**ARGS, **extra}, state(gate=gate, mac=mac)), mac

    def test_a_finished_window_on_another_ticket_takes_the_task_by_name_and_nothing_new_starts(self):
        out, mac = self.run_with(
            {"state": "delivered", "surface": "orca", "id": "321", "via": "orca", "confirmed": True}
        )
        self.assertEqual(mac.started, [("orca-cc1", "LIFE-987", None, None)])  # the name itself, never a program
        self.assertEqual((out["answer"], out["delivered"]), ("delivered", True))
        self.assertNotIn("started", out)

    def test_a_concord_that_refuses_the_prompt_hands_the_task_to_the_mac(self):
        mac = self.Mac({"state": "delivered", "surface": "orca", "id": "321", "via": "orca", "confirmed": True})
        gate = Gate(reply={"ok": False, "reason": "concord_refused"})
        out = O.run("agent_dispatch", ARGS, state(gate=gate, mac=mac))
        self.assertEqual((out["answer"], out["concord_failed"]), ("delivered", "concord_refused"))
        self.assertEqual(len(mac.started), 1)

    def test_a_window_still_working_on_another_ticket_is_refused_window_busy_never_replaced(self):
        out, mac = self.run_with({"state": "refused", "reason": "window_busy"})
        self.assertEqual(len(mac.started), 1)
        self.assertEqual((out["answer"], out["state"], out["delivered"]), ("refused window_busy", "failed", False))

    def test_codex_in_vs_code_is_delivered_through_its_ipc_and_confirmed(self):
        out, _ = self.run_with(
            {"state": "delivered", "surface": "vscode", "id": "75143", "via": "codex_ipc", "confirmed": True},
            agent="vsc-cx1",
        )
        self.assertEqual((out["answer"], out["via"]), ("delivered", "codex_ipc"))

    def idle_mac(self, reply, screen="idle"):
        mac = self.Mac(reply)
        mac.sessions = lambda: {
            "sessions": [
                {
                    "agent": "vsc-cc1",
                    "ticket": "LIFE-1",
                    "surface": "vscode",
                    "key": "k",
                    "id": "25037",
                    "screen": screen,
                }
            ]
        }
        return mac

    DELIVERED = {"state": "delivered", "surface": "vscode", "id": "25037", "via": "claude_ipc", "confirmed": True}

    def live(self, reply, screen="idle", replies=("replied",), clock=None):
        mac = self.idle_mac(reply, screen=screen)
        answers = list(replies)
        mac.reply = lambda agent, key, window=None: {"state": answers.pop(0) if len(answers) > 1 else answers[0]}
        return mac

    def go(self, mac, gate=None, key="idem-live", **st):
        ticks = iter(range(0, 10000, 3))
        stt = state(gate=gate or Gate(data={"delivered": True, "state": "message_only", "agent": "vsc-cc1"}), mac=mac)
        stt.update({"clock": lambda: next(ticks), "sleep": lambda s: None, **st})
        return O.run("agent_dispatch", {**ARGS, "agent": "vsc-cc1", "idempotency_key": key}, stt), stt

    def test_an_idle_live_window_answers_started_only_when_the_tag_shows_and_the_reply_says_so_and_concord_is_never_asked(
        self,
    ):
        for concord in (
            {"state": "queued_pull", "reason": "queued_for_pull"},
            {"delivered": True, "state": "message_only"},
        ):
            mac = self.live(self.DELIVERED)
            out, stt = self.go(mac, Gate(data=concord))
            self.assertEqual((out["answer"], out["state"], out["delivered"]), ("started", "started", True))
            self.assertEqual(len(mac.started), 1)
            self.assertNotIn("agent_dispatch", [c[0] for c in stt["gateway"].calls])  # a queue is never the final route

    def test_no_working_or_replied_within_30_seconds_is_failed_not_confirmed_and_an_unseen_tag_too(self):
        mac = self.live(self.DELIVERED, replies=("no_reply_yet",))
        out, _ = self.go(mac)
        self.assertEqual((out["answer"], out["delivered"]), ("failed:not_confirmed", False))
        unseen = self.live({**self.DELIVERED, "confirmed": False})
        out, _ = self.go(unseen)
        self.assertEqual(out["answer"], "failed:not_confirmed")

    def test_the_same_key_twice_types_once_and_answers_the_first_result_again(self):
        mac = self.live(self.DELIVERED)
        st = state(gate=Gate(), mac=mac)
        first = O.run("agent_dispatch", {**ARGS, "agent": "vsc-cc1", "idempotency_key": "idem-twice"}, st)
        again = O.run("agent_dispatch", {**ARGS, "agent": "vsc-cc1", "idempotency_key": "idem-twice"}, st)
        self.assertEqual(
            (len(mac.started), first["answer"], again["answer"], again["repeat"]), (1, "started", "started", True)
        )

    def test_a_window_mid_turn_is_held_with_nothing_typed_then_delivered_once_at_its_next_idle_moment(self):
        mac = self.live(self.DELIVERED, screen="working")
        later = []
        out, stt = self.go(mac, spawn=later.append)
        self.assertEqual((out["answer"], out["delivered"], mac.started), ("held_until_idle", False, []))
        screens = iter(["working", "working", "idle"])
        mac.sessions = lambda: {
            "sessions": [
                {"agent": "vsc-cc1", "surface": "vscode", "id": "25037", "screen": next(screens), "state": "x"}
            ]
        }
        later[0]()  # the orchestrator's own wait runs: still working twice, then idle
        self.assertEqual(len(mac.started), 1)
        self.assertEqual((out["answer"], out["held_then"]), ("started", True))
        again = O.run("agent_dispatch", {**ARGS, "agent": "vsc-cc1", "idempotency_key": "idem-live"}, stt)
        self.assertEqual((len(mac.started), again["repeat"]), (1, True))

    def test_a_held_message_is_kept_on_the_mac_not_in_a_thread_and_agent_reply_reports_held_then_failed_with_its_reason(
        self,
    ):
        mac = self.live(self.DELIVERED, screen="working")
        kept = []
        mac.hold = lambda *a: kept.append(a) or {"state": "held"}
        later = []
        out, stt = self.go(mac, spawn=later.append)
        self.assertEqual((out["answer"], out["held_on"], later, len(kept)), ("held_until_idle", "mac", [], 1))
        for said, expect in (
            ({"state": "held"}, {"state": "held_until_idle"}),
            ({"state": "failed_window_not_promptable"}, {"state": "failed", "reason": "window_not_promptable"}),
        ):
            mac.reply = lambda *a, said=said: said
            got = O._reply({"agent": "vsc-cc1", "dispatch_key": "idem-live"}, stt)
            self.assertEqual({k: got[k] for k in expect}, expect)

    def test_a_refusal_the_mac_gives_a_live_window_is_refused_with_its_reason_and_a_busy_one_is_held(self):
        mac = self.live({"state": "refused", "reason": "window_not_promptable"})
        out, _ = self.go(mac)
        self.assertEqual(out["answer"], "refused:window_not_promptable")
        mac = self.live({"state": "refused", "reason": "window_busy"})
        out, _ = self.go(mac, spawn=lambda f: None)
        self.assertEqual(out["answer"], "held_until_idle")

    def test_only_a_program_starts_a_new_window(self):
        mac = self.Mac({"state": "started", "surface": "orca", "agent": "orca-cc2"})
        mac.sessions = lambda: {
            "sessions": [
                {
                    "agent": "orca-cc2",
                    "ticket": "LIFE-987",
                    "surface": "orca",
                    "key": "idem-1",
                    "id": "9",
                    "started": "x",
                    "screen": "working",
                }
            ]
        }
        out = O.run("agent_dispatch", {**ARGS, "agent": "claude"}, state(mac=mac))
        self.assertEqual((out["answer"], out["window"]), ("started_new_window", "orca-cc2"))
        # Dec 3 2026: the answer says exactly what opened, a terminal tab and not a chat, and that working is not yet confirmed
        self.assertEqual(
            out["say"],
            "Opened an Orca terminal tab (not a chat) for ORCA-CC2 on LIFE-987. Receiver proof: its working state.",
        )
        self.assertNotIn("chat)", out["say"].replace("(not a chat)", ""))

    def test_a_readable_idle_window_is_not_receiver_proof(self):
        mac = self.Mac({})
        mac.sessions = lambda: {"sessions": [{"agent": "ORCA-CC2", "ticket": "LIFE-987", "screen": "idle"}]}
        st = state(mac=mac)
        self.assertFalse(O._live_and_readable("orca-cc2", "LIFE-987", st))
        mac.sessions = lambda: {"sessions": [{"agent": "ORCA-CC2", "ticket": "LIFE-987", "screen": "working"}]}
        self.assertTrue(O._live_and_readable("orca-cc2", "LIFE-987", st))

    def test_concord_delivery_and_every_refusal_share_the_one_answer_shape(self):
        out = O.run("agent_dispatch", ARGS, state())
        self.assertEqual(out["answer"], "delivered")
        for given, want in (
            (
                {"delivered": False, "not_delivered": "agent_offline", "waiting_for_jim": "VS Code: Enter"},
                "started_new_window",
            ),
            (
                {"delivered": False, "not_delivered": "agent_offline", "start_refused": "window_not_promptable"},
                "refused window_not_promptable",
            ),
            ({"delivered": False, "start_unconfirmed": "orca-cc2"}, "refused start_unconfirmed"),
        ):
            self.assertEqual(O._one_state(dict(given))["answer"], want, given)
        refused = O._one_state({"delivered": False, "start_unconfirmed": "orca-cc2", "ticket": "LIFE-5"})
        self.assertEqual(refused["say"], "Not started: start_unconfirmed. Nothing is running for LIFE-5.")

    # Dec 7 2026, 7:28 PM CT: two parallel dispatches by window name ran past the 25 s Mac call; the Mac had delivered into the
    # existing windows, and the answer said started_new_window / "Opened a VS Code Claude tab". A window name answers delivered or refused.
    TIMEOUT = {"state": "failed", "reason": "ssh_timeout"}

    def named(self, mac_reply, rows, **extra):
        mac = self.Mac(mac_reply)
        mac.sessions = lambda: {"sessions": rows}
        return O.run(
            "agent_dispatch", {**ARGS, "idempotency_key": "idem-2", **extra}, state(gate=self.OFFLINE, mac=mac)
        )

    def row(self, agent="vsc-cc1", key="idem-2", surface="vscode", ticket="LIFE-987"):
        return {"agent": agent, "ticket": ticket, "surface": surface, "key": key, "id": "91580", "started": "x"}

    def test_a_timeout_after_the_mac_delivered_into_the_named_window_answers_delivered_never_opened(self):
        out = self.named(self.TIMEOUT, [self.row()], agent="vsc-cc1")
        self.assertEqual((out["answer"], out["state"], out["delivered"]), ("started", "started", True))
        self.assertNotIn("Opened", out["say"])

    def test_a_timeout_with_no_row_on_that_window_is_refused_not_started(self):
        for rows in ([], [self.row(agent="vsc-cx1")], [self.row(key="other")]):
            out = self.named(self.TIMEOUT, rows, agent="vsc-cc1")
            live = rows == [self.row(key="other")]  # a live window: the contract answers failed:not_confirmed
            want = ("failed:not_confirmed", "failed") if live else ("refused start_unconfirmed", "start_unconfirmed")
            self.assertEqual((out["answer"], out["state"]), want, rows)

    def test_a_window_name_can_never_answer_started_even_if_the_mac_says_started(self):
        out = self.named({"state": "started", "surface": "vscode", "agent": "vsc-cc1"}, [self.row()], agent="vsc-cc1")
        self.assertEqual(out["answer"], "failed:not_confirmed")
        self.assertNotIn("Opened", out["say"])
        again = O._one_state({"agent": "vsc-cc1", "started": True, "delivered": True, "state": "started"})
        self.assertEqual(again["answer"], "refused start_unconfirmed")

    def test_every_window_condition_answers_delivered_or_refused_never_started(self):
        delivered = {"state": "delivered", "surface": "vscode", "id": "91580", "via": "socket", "confirmed": True}
        cases = (  # idle, finished, working on this ticket: delivered; busy, gone, stale id after a restart: refused
            (delivered, "delivered"),
            ({"state": "refused", "reason": "window_busy"}, "refused window_busy"),
            ({"state": "refused", "reason": "window_not_promptable"}, "refused window_not_promptable"),
            ({"state": "failed", "reason": "none_live_window"}, "refused none_live_window"),
            ({"state": "failed", "reason": "window_not_registered"}, "refused window_not_registered"),
        )
        for window in (None, "91580", "11111"):
            for reply, want in cases:
                extra = {"agent": "vsc-cc1", **({"window": window} if window else {})}
                mac = self.Mac(reply)
                out = O.run("agent_dispatch", {**ARGS, **extra}, state(gate=self.OFFLINE, mac=mac))
                self.assertEqual(out["answer"], want, (window, reply))
                self.assertNotEqual(out["answer"], "started_new_window")

    def test_a_program_after_a_timeout_still_starts_and_says_so(self):
        out = self.named(
            self.TIMEOUT, [{**self.row(agent="orca-cc2", surface="orca"), "screen": "working"}], agent="claude"
        )
        self.assertEqual((out["answer"], out["window"]), ("started_new_window", "orca-cc2"))


class ChangedDescription(unittest.TestCase):
    """an unchanged posting costs nothing"""

    BODY = (
        "We are hiring a Technical Program Manager to lead cross-functional programs across engineering, product and operations. "
        "You will own roadmaps, manage dependencies, run planning cycles and report to executives. Requirements: 7 years of program management experience, "
        "strong communication, experience with cloud platforms and agile delivery. This is a fully remote role open to candidates in the United States. "
    )

    def board(self, content):
        listing = dict(job(7, "Technical Program Manager"), content=content, posted=None)
        return lister.Listing(lister.COMPLETE, [listing])

    def pass_(self, db, day, content):
        from unittest import mock

        with mock.patch.object(run.store, "connect", return_value=db), mock.patch.object(run.store, "ensure_schema"):
            return boards.run(
                600,
                True,
                NOW + timedelta(days=day),
                lambda s: self.board(content),
                None,
                [{**SOURCES[0], "id": "gh-desc", "slug": "desc"}],
            )

    def stored(self, db):
        return db.raw.execute(
            "SELECT j.id, j.status, d.fingerprint FROM v7_jobs j JOIN v7_job_descriptions d ON d.job_id = j.id"
        ).fetchall()

    def test_an_unchanged_posting_rewrites_nothing_and_a_changed_one_rewrites_once(self):
        from tests.jobs.fakes_jobsdb import JobsDB

        db = JobsDB()
        first = self.pass_(db, 0, self.BODY)
        self.assertEqual(first["jd_reread"], 0)
        ((job_id, status, fp1),) = self.stored(db)
        again = self.pass_(db, 2, self.BODY)
        self.assertEqual((again["jd_reread"], again["fit_rescore_due"]), (0, 0))
        changed = self.pass_(
            db, 4, self.BODY + "New: the role now also owns the data platform migration and vendor management. " * 3
        )
        self.assertEqual((changed["jd_reread"], changed["fit_rescore_due"], changed["changed"]), (1, 1, 1))
        ((_, status2, fp2),) = self.stored(db)
        self.assertNotEqual(fp1, fp2)
        self.assertEqual(status2, status)  # no status is written by the refresh

    def test_the_fit_stage_picks_the_job_up_because_its_stored_fingerprint_no_longer_matches_its_score(self):
        from tests.jobs.fakes_jobsdb import JobsDB

        db = JobsDB()
        self.pass_(db, 0, self.BODY)
        ((job_id, _, fp1),) = self.stored(db)
        db.raw.execute(
            "INSERT INTO v7_job_fit (job_id, score, decision, line, confidence, model_version, profile_hash, jd_fingerprint, scored_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (job_id, 80, "GO", "x", "high", "6", "p", fp1, "2026-10-01 00:00:00"),
        )
        self.pass_(db, 2, self.BODY)
        self.assertEqual(
            db.raw.execute(
                "SELECT COUNT(*) FROM v7_job_descriptions d JOIN v7_job_fit f ON f.job_id = d.job_id WHERE f.jd_fingerprint <> d.fingerprint"
            ).fetchone()[0],
            0,
        )
        self.pass_(
            db,
            4,
            self.BODY
            + "Changed duties: lead the migration of the data platform and manage vendors across three regions. " * 3,
        )
        self.assertEqual(
            db.raw.execute(
                "SELECT COUNT(*) FROM v7_job_descriptions d JOIN v7_job_fit f ON f.job_id = d.job_id WHERE f.jd_fingerprint <> d.fingerprint"
            ).fetchone()[0],
            1,
        )

    def test_a_published_job_keeps_its_status_and_notion_link_when_its_description_changes(self):
        from tests.jobs.fakes_jobsdb import JobsDB

        db = JobsDB()
        self.pass_(db, 0, self.BODY)
        ((job_id, _, _),) = self.stored(db)
        db.raw.execute(
            "UPDATE v7_jobs SET status='PUBLISHED', notion_page_id='page-1', final_apply_url='https://example.com/apply' WHERE id=?",
            (job_id,),
        )
        self.pass_(
            db,
            4,
            self.BODY
            + "Duties changed: the role now also covers vendor management and budget ownership for the programs. " * 3,
        )
        row = db.raw.execute(
            "SELECT status, notion_page_id, final_apply_url FROM v7_jobs WHERE id=?", (job_id,)
        ).fetchone()
        self.assertEqual(row, ("PUBLISHED", "page-1", "https://example.com/apply"))

    def test_a_description_that_fails_the_new_job_checks_is_not_stored(self):
        from tests.jobs.fakes_jobsdb import JobsDB

        db = JobsDB()
        self.pass_(db, 0, self.BODY)
        ((_, _, fp1),) = self.stored(db)
        got = self.pass_(db, 4, "too short")
        self.assertEqual(got["jd_reread"], 0)
        self.assertEqual(self.stored(db)[0][2], fp1)

    def test_a_failed_read_changes_nothing(self):
        from unittest import mock
        from tests.jobs.fakes_jobsdb import JobsDB

        db = JobsDB()
        self.pass_(db, 0, self.BODY)
        before = self.stored(db)
        with mock.patch.object(run.store, "connect", return_value=db), mock.patch.object(run.store, "ensure_schema"):
            got = boards.run(
                600,
                True,
                NOW + timedelta(days=4),
                lambda s: lister.Listing(lister.FAILED, reason="network"),
                None,
                [{**SOURCES[0], "id": "gh-desc", "slug": "desc"}],
            )
        self.assertEqual((got["failed"], got["jd_reread"]), (1, 0))
        self.assertEqual(self.stored(db), before)


class Preview(unittest.TestCase):
    """The acceptance preview reads the same sample, scores kept jobs with the shared Fit, and writes nothing."""

    def test_every_lane_reason_has_a_fixed_public_code(self):
        from lifeos.jobs import lanes

        cases = {
            f"Fit 55 below {lanes.REVIEW_FLOOR}": "fit_below_review_floor",
            f"Fit 70 below {lanes.FIT_FLOOR}": "fit_below_admit_floor",
            f"Fit 70.5 below {lanes.FIT_FLOOR} (on Jim's keep list)": "fit_below_admit_floor_keep_list",
            f"Fit 65 below {lanes.NEAR_MISS_FLOOR} and market unresolved": "fit_below_near_miss_with_open_question",
            "not remote: hybrid required": "not_remote_hybrid_required",
            "not remote: onsite required": "not_remote_onsite_required",
            "remote assumed": "remote_assumed",
            "Fit unscorable": "fit_unscorable",
            "vacancy closed": "vacancy_closed",
            "explicit pay below $120,000": "pay_below_floor",
            "posting date unresolved": "posting_date_unresolved",
            "posting date in the future": "posting_date_future",
            "older than 30 days": "older_than_max_age",
            "market unresolved": "market_unresolved",
            "market UK is not US": "market_mismatch",
            "market not shown to be UK": "market_not_shown",
            "geography unresolved": "geography_unresolved",
            "geography does not qualify": "geography_not_qualifying",
            "not in London": "not_in_london",
            "Skilled Worker route negative": "route_negative",
            "Skilled Worker route unresolved": "route_unresolved",
            "lane disabled": "lane_disabled",
            lanes.TITLE_ONLY_REASON: "title_only",
            None: "none",
            "": "none",
        }
        for reason, code in cases.items():
            with self.subTest(reason=reason):
                self.assertEqual(lanes.public_reason(reason), code)

    def test_a_public_reason_never_copies_a_private_rule_a_quote_or_unknown_text(self):
        private = {
            "excluded: acme-recruiting-rule": "excluded_private_rule",
            'not remote: hybrid required ("3 days a week in our Chicago office")': "not_remote_hybrid_required",
            'not remote: onsite required ("must work onsite")': "not_remote_onsite_required",
            "Fit 71 below 72 because of profile capability secret-alpha": "other",
            "Traceback: KeyError 'FIT_PROFILE_JSON'": "other",
            "remote assumed; profile: secret-alpha": "other",
            "Fit 71 below 99": "fit_below_floor",
            "not remote: hybrid required, see secret-alpha": "other",
        }
        for reason, code in private.items():
            with self.subTest(reason=reason):
                got = lanes.public_reason(reason)
                self.assertEqual(got, code)
                self.assertIn(
                    got, {c for _, c in lanes.PUBLIC_REASONS} | {"none", "other"}
                )  # only enumerated codes ever leave
                for word in ("acme", "Chicago", "secret", "Traceback", "must work"):
                    self.assertNotIn(word.casefold(), got.casefold())

    def test_the_acceptance_cuts_sit_around_the_fit_floor(self):
        got = [boards.acceptance_band(s) for s in (None, 0, 59.9, 60, 69, 69.5, 70, 71.9, 72, 100)]
        self.assertEqual(
            got, ["unscored", "lt60", "lt60", "60_69", "60_69", "60_69", "70_71", "70_71", "72_up", "72_up"]
        )

    def test_counts_every_stage_and_writes_nothing(self):
        from tests.jobs.fakes_jobsdb import JobsDB
        from lifeos.jobs import identity

        db = JobsDB()
        known = "https://boards.greenhouse.io/x/jobs/2"
        db.insert(
            "v7_jobs",
            dedupe_key=identity.url_hash(known),
            status="PUBLISHED",
            title="TPM",
            company="A",
            source="web:x",
            source_url=known,
            first_seen=NOW,
            last_seen=NOW,
            updated_at=NOW,
            lane="US Remote",
            notion_page_id="p1",
        )
        listing = lister.Listing(
            lister.COMPLETE,
            [
                job(1, "Senior Technical Program Manager"),
                job(2, "Technical Program Manager"),
                job(3, "Staff Software Engineer"),
            ],
        )
        env = {
            "FIT_PROFILE_JSON": '{"years": 15, "capabilities": [{"id": "a", "label": "A", "class": "direct", "terms": ["alpha"]}], "scope": {"team_size": 10}}'
        }
        before = db.raw.execute("SELECT COUNT(*) FROM v7_jobs").fetchone()[0]
        got = boards.preview(3, False, env, lambda s: listing, connection=db)
        self.assertEqual(
            (got["boards"], got["kept"], got["fit_evaluated"], got["already_held"], got["already_published"]),
            (3, 2, 2, 1, 1),
        )
        self.assertEqual(sum(got["decision"].values()), 2)
        self.assertEqual(got["screen"]["title_other_profession_engineer"], 3)
        self.assertEqual(sum(got["fit_band"].values()), 2)
        self.assertEqual(list(got["by_evidence"]), ["remote_in_location"])  # decisions split by remote stated / assumed
        self.assertEqual(
            sum(v for k, v in got["by_evidence"]["remote_in_location"].items() if not k.startswith("fit_")), 2
        )
        self.assertEqual(db.raw.execute("SELECT COUNT(*) FROM v7_jobs").fetchone()[0], before)


class Window(unittest.TestCase):
    """one board window."""

    ENV = {
        "BOARDS_SLOT_CT": "1:00 AM CT",
        "BOARDS_MODE": "window",
        "BOARDS_LATE_REASON": "",
        "BOARDS_SLOT": "2026-10-17T06:00:00Z",
    }

    def waiting(self, hours):
        repo = MemRepo()
        repo.state = {s["id"]: {"due_at": NOW - timedelta(hours=h), "failures": 0} for s, h in zip(SEED, hours)}
        return repo

    def test_the_receipt_counts_due_processed_deferred_failed_and_the_age_of_the_backlog(self):
        repo = self.waiting((9, 7, 5, 3, 1))
        got = boards.run(
            3,
            True,
            NOW,
            lambda s: (
                lister.Listing(lister.FAILED, reason="rate_limited_429")
                if s["id"] == "gh-s1"
                else lister.Listing(lister.COMPLETE, [])
            ),
            repo,
            SEED,
            self.ENV,
        )
        r = got["receipt"]
        self.assertEqual((r["due"], r["processed"], r["deferred"], r["failed"]), (5, 3, 2, 1))
        self.assertEqual((r["backlog_age_hours"], r["oldest_deferred_hours"]), (9.0, 3.0))
        self.assertEqual(r["carry_forward"], {"boards": 2, "oldest_overdue_hours": 3.0, "next_window": "7:00 AM CT"})
        self.assertEqual(
            r["provider_limit_hits"], {"rate_limited_429": 1, "skipped_after_rate_limit_429": 0, "total": 1}
        )
        self.assertEqual((r["freshness_ceiling_hours"], r["carry_within_ceiling"]), (6, True))
        self.assertEqual(
            (r["window"], r["mode"], r["late_reason"], r["cap"]), ("1:00 AM CT", "window", "", limits.BOARDS_PER_RUN)
        )
        self.assertTrue(r["started"].endswith("CT") and r["finished"].endswith("CT"))
        self.assertEqual(r["timing"]["boards"], 3)
        self.assertIn("Save s per board (p50, p95)", boards.receipt_markdown(r))

    def test_the_counts_say_where_the_time_went_reading_waiting_and_saving(self):
        got = boards.run(5, True, NOW, quiet, self.waiting((9, 7, 5, 3, 1)), SEED, self.ENV)
        t = got["timing"]
        self.assertEqual(t["boards"], 5)
        for key in ("wall_s", "waiting_for_reads_s", "saving_s"):
            self.assertGreaterEqual(t[key], 0)
        self.assertEqual(len(t["read_s_p50_p95"]), 2)
        self.assertEqual(len(t["save_s_p50_p95"]), 2)

    def test_a_window_reads_at_most_the_window_cap_and_a_catch_up_the_larger_one_oldest_due_first(self):
        many = [{**SEED[0], "id": f"gh-m{i:04d}", "slug": f"m{i}"} for i in range(3000)]
        repo = MemRepo()
        repo.state = {s["id"]: {"due_at": NOW - timedelta(minutes=3000 - i), "failures": 0} for i, s in enumerate(many)}
        window = boards.run(5000, False, NOW, quiet, repo, many, self.ENV)
        self.assertEqual(
            (window["receipt"]["processed"], window["receipt"]["deferred"], window["receipt"]["cap"]),
            (limits.BOARDS_PER_RUN, 3000 - limits.BOARDS_PER_RUN, 1800),
        )
        catchup = boards.run(5000, False, NOW, quiet, repo, many, {**self.ENV, "BOARDS_MODE": "catchup"})
        self.assertEqual(
            (catchup["receipt"]["processed"], catchup["receipt"]["deferred"], catchup["receipt"]["cap"]),
            (limits.BOARDS_CATCHUP_PER_RUN, 3000 - limits.BOARDS_CATCHUP_PER_RUN, 2900),
        )
        self.assertEqual(catchup["slowest"] is not None, True)

    def test_leftovers_come_first_in_the_next_window_and_nothing_due_is_lost(self):
        repo = self.waiting((9, 7, 5, 3, 1))
        seen = []

        def read(source):
            seen.append(source["id"])
            return lister.Listing(lister.COMPLETE, [])

        boards.run(3, True, NOW, read, repo, SEED, self.ENV)  # an interrupted window: 3 of 5 read
        self.assertEqual(sorted(seen), ["gh-s0", "gh-s1", "gh-s2"])
        del seen[:]
        later = boards.run(1800, True, NOW, read, repo, SEED, self.ENV)
        self.assertEqual(sorted(seen), ["gh-s3", "gh-s4"])
        self.assertEqual((later["receipt"]["due"], later["receipt"]["deferred"]), (2, 0))

    def test_the_soft_deadline_stops_new_reads_keeps_what_was_read_and_still_writes_the_receipt(self):
        repo = self.waiting((9, 7, 5, 3, 1))
        ticks = iter([0, 0, 0, 100, 100, 100, 100, 100])
        got = boards.run(
            1800, True, NOW, quiet, repo, SEED, {**self.ENV, "BOARDS_DEADLINE_MINUTES": "1"}, clock=lambda: next(ticks)
        )
        self.assertEqual(sorted(repo.state), sorted(s["id"] for s in SEED))
        r = got["receipt"]
        self.assertEqual((r["processed"], r["deferred"], r["stopped_at_deadline"]), (2, 3, True))
        self.assertEqual(r["carry_forward"]["boards"], 3)

    def test_without_a_window_environment_the_stage_still_runs_as_a_plain_window(self):
        repo = self.waiting((2, 1, 1, 1, 1))
        got = boards.run(1800, False, NOW, quiet, repo, SEED, {})
        self.assertEqual(
            (got["receipt"]["mode"], got["receipt"]["window"], got["receipt"]["cap"]),
            ("window", "", limits.BOARDS_PER_RUN),
        )
