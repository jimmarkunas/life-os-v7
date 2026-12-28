from tests.platform.test_orchestrator import *
from unittest import mock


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
                        "screen": "finished",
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
        self.assertEqual(mac.started, [("orca-cc1", "LIFE-987", None, "321")])  # the name itself, never a program
        self.assertEqual((out["answer"], out["delivered"]), ("started", True))
        self.assertNotIn("started", out)

    def test_a_named_orca_chat_gets_its_own_task_and_an_idle_one_only_when_it_cannot_start(self):
        chat = {"surface": "orca", "ticket": "-", "key": "registered"}
        other = {**chat, "agent": "orca-cc5", "id": "555", "screen": "idle"}
        done = {"state": "delivered", "surface": "vscode", "id": "0", "via": "socket", "confirmed": True}
        failed = {"state": "failed", "reason": "connector_not_delivered"}
        for pid, screen, answers, took, asked in (
            ("321", "idle", [done], "orca-cc1", [("orca-cc1", "321")]),
            ("0", "finished", [done], "orca-cc1", [("orca-cc1", None)]),  # closed: the Mac opens it
            ("0", "finished", [failed, done], "orca-cc5", [("orca-cc1", None), ("orca-cc5", "555")]),
            ("321", "working", [done], "orca-cc5", [("orca-cc5", "555")]),
        ):
            mac = self.Mac(done)
            named = {**chat, "agent": "orca-cc1", "id": pid, "screen": screen}
            mac.sessions = lambda named=named: {"sessions": [named, other]}
            mac.start = mock.Mock(side_effect=answers)
            gate = Gate()
            out = O.run("agent_dispatch", ARGS, state(gate=gate, mac=mac))
            self.assertEqual((out["answer"], out.get("window") or out["agent"]), ("started", took))
            self.assertEqual(
                [(c.args[0], c.args[5] if len(c.args) > 5 else None) for c in mac.start.call_args_list], asked
            )
            self.assertEqual("ORCA-CC5 took it because ORCA-CC1 answered" in out["say"], took == "orca-cc5")
            self.assertEqual(gate.calls, [])

    def test_a_concord_that_refuses_the_prompt_hands_the_task_to_the_mac(self):
        mac = self.Mac({"state": "delivered", "surface": "orca", "id": "321", "via": "orca", "confirmed": True})
        mac.sessions = lambda: {"sessions": []}  # not in the live list, so Concord is asked first
        gate = Gate(reply={"ok": False, "reason": "concord_refused"})
        out = O.run("agent_dispatch", ARGS, state(gate=gate, mac=mac))
        self.assertEqual((out["answer"], out["concord_failed"]), ("delivered", "concord_refused"))
        self.assertEqual(len(mac.started), 1)

    def test_a_window_still_working_on_another_ticket_is_refused_window_busy_never_replaced(self):
        out, mac = self.run_with({"state": "refused", "reason": "window_busy"})
        self.assertEqual(len(mac.started), 1)
        self.assertEqual((out["answer"], out["state"], out["delivered"]), ("refused:window_busy", "refused", False))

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

    def sibling(self, mac, screen="idle", name="vsc-cc2"):
        """The Mac's list: vsc-cc1 as given plus one more vsc-cc window."""
        first = mac.sessions()["sessions"][0]
        mac.sessions = lambda: {
            "sessions": [first, {"agent": name, "surface": "vscode", "id": "25038", "screen": screen, "state": "x"}]
        }

    def test_a_busy_window_goes_to_the_next_idle_window_of_the_same_program_and_names_it(self):
        mac = self.live(self.DELIVERED, screen="working")
        self.sibling(mac)
        out, _ = self.go(mac)
        self.assertEqual((out["answer"], out["delivered"], len(mac.started)), ("started", True, 1))
        self.assertEqual(
            (out["window"], out["fell_back_from"], out["fallback_why"]), ("vsc-cc2", "vsc-cc1", "window_busy")
        )
        self.assertIn("VSC-CC2 took it because VSC-CC1 answered window_busy", out["say"])

    def test_a_busy_window_with_no_idle_one_is_refused_with_the_reason_and_nothing_is_typed(self):
        mac = self.live(self.DELIVERED, screen="working")
        self.sibling(mac, screen="working")
        out, _ = self.go(mac)
        self.assertEqual((out["answer"], mac.started), ("refused:window_busy", []))
        self.assertEqual(out["fell_back_from"], "vsc-cc1")

    def test_when_the_window_and_its_stand_in_are_busy_the_sender_is_told_that_nothing_is_stored(self):
        both = "Not started: VSC-CC1 and VSC-CC2 are both working. Nothing is stored; send it again when one is free."
        alone = "Not started: VSC-CC1 is working. Nothing is stored; send it again when it is free."
        # the list may still call a window idle that has just begun to work: the Mac then refuses it
        for first, second, asked, say in (
            ("working", "working", [], both),
            ("working", "idle", ["vsc-cc2"], both),
            ("idle", "idle", ["vsc-cc1", "vsc-cc2"], both),
            ("working", None, [], alone),
        ):
            mac = self.live({"state": "refused", "reason": "window_busy"}, screen=first)
            if second:
                self.sibling(mac, screen=second)
            out, stt = self.go(mac)
            self.assertEqual(
                (out["state"], out["reason"], out["delivered"], out["say"]), ("refused", "window_busy", False, say)
            )
            self.assertEqual([a[0] for a in mac.started], asked)
        free = self.live(self.DELIVERED)  # the same key, sent again once a window is free, is really sent
        out = O.run(
            "agent_dispatch", {**ARGS, "agent": "vsc-cc1", "idempotency_key": "idem-live"}, {**stt, "mac": free}
        )
        self.assertEqual((out["answer"], len(free.started)), ("started", 1))

    def test_a_ticket_another_agent_holds_is_refused_with_its_name_and_never_moved_or_parked(self):
        held = {"state": "refused", "reason": "ticket_busy", "held_by": "app-cc2"}
        say = "Ticket LIFE-987 is held by APP-CC2; wait for its answer or use another ticket."
        for screen, asked in (("idle", "vsc-cc1"), ("working", "vsc-cc2")):  # a busy window's stand-in is told the same
            mac = self.live(held, screen=screen)
            self.sibling(mac)
            mac.hold = mock.Mock()
            out, _ = self.go(mac, spawn=mock.Mock(side_effect=AssertionError("parked")))
            self.assertEqual((out["answer"], out["held_by"], out["say"]), ("refused:ticket_busy", "app-cc2", say))
            self.assertEqual([a[0] for a in mac.started], [asked])
            mac.hold.assert_not_called()

    def test_a_window_that_is_not_promptable_goes_to_the_next_idle_one(self):
        mac = self.live({"state": "refused", "reason": "window_not_promptable"})
        self.sibling(mac)
        asked = []

        def start(agent, ticket, key, text, surface=None, window=None):
            asked.append(agent)
            return (
                {"state": "refused", "reason": "window_not_promptable"} if agent == "vsc-cc1" else dict(self.DELIVERED)
            )

        mac.start = start
        out, _ = self.go(mac)
        self.assertEqual(
            (out["answer"], out["window"], out["fallback_why"]), ("started", "vsc-cc2", "window_not_promptable")
        )
        self.assertEqual(asked, ["vsc-cc1", "vsc-cc2"])

    def test_when_every_idle_window_refuses_too_the_answer_is_the_refusal_and_no_new_window_opens(self):
        mac = self.live({"state": "refused", "reason": "window_not_promptable"})
        self.sibling(mac)
        out, _ = self.go(mac)
        self.assertEqual(out["answer"], "refused:window_not_promptable")
        self.assertIn("No other idle, promptable window", out["say"])
        self.assertEqual([a[0] for a in mac.started], ["vsc-cc1", "vsc-cc2"])

    def test_a_window_name_that_is_not_live_goes_to_an_idle_sibling_and_never_opens_a_new_window(self):
        mac = self.live(self.DELIVERED)
        mac.sessions = lambda: {
            "sessions": [{"agent": "vsc-cc2", "surface": "vscode", "id": "25038", "screen": "idle", "state": "x"}]
        }
        out, _ = self.go(mac)
        self.assertEqual((out["answer"], out["window"], out["fallback_why"]), ("started", "vsc-cc2", "window_not_live"))
        self.assertEqual(len(mac.started), 1)

    def test_a_refusal_the_mac_gives_a_live_window_is_refused_with_its_reason(self):
        mac = self.live({"state": "refused", "reason": "window_not_promptable"})
        out, _ = self.go(mac)
        self.assertEqual(out["answer"], "refused:window_not_promptable")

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
        self.assertEqual(
            out["say"],
            "Opened an Orca chat for ORCA-CC2 on LIFE-987. Receiver proof: its working state.",
        )
        self.assertNotIn("chat)", out["say"].replace("(not a chat)", ""))

    def test_only_a_working_or_finished_window_is_receiver_proof(self):
        mac = self.Mac({})
        st = {**state(mac=mac), "sleep": lambda seconds: None}
        for screen, proof in (("idle", False), ("finished", True), ("working", True)):
            mac.sessions = lambda screen=screen: {
                "sessions": [{"agent": "ORCA-CC2", "ticket": "LIFE-987", "screen": screen}]
            }
            self.assertEqual(O._live_and_readable("orca-cc2", "LIFE-987", st), proof, screen)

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
        self.assertIn("the agent may have the task for LIFE-5. Check agent_sessions", refused["say"])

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
            self.assertEqual((out["answer"], out["state"], "Check agent_sessions" in out["say"]), (*want, True), rows)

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


class AnyAgentTakesAnyTicket(unittest.TestCase):
    """(Jim, Dec 21 2026): any agent takes any released ticket, LIFE or LOS8."""

    V8 = {"agent": "orca-cx7", "ticket": "-", "surface": "orca", "id": "700", "screen": "idle", "project": "life-os-v8"}
    V7 = {"agent": "orca-cx8", "ticket": "-", "surface": "orca", "id": "800", "screen": "idle", "project": "life-os-v7"}
    RETIRED = {"agent": "v7-retired-cx", "ticket": "-", "surface": "vscode", "id": "900", "screen": "idle"}

    class Mac:
        def __init__(self, rows):
            self.rows, self.took = rows, []

        def sessions(self):
            return {"sessions": self.rows}

        def start(self, agent, *_):
            self.took.append(agent)
            return {"state": "delivered", "surface": "orca", "id": "700", "via": "orca", "confirmed": True}

        def reply(self, *_):
            return {"state": "working"}

    def run_los8(self, rows, **extra):
        gate = Gate()
        args = {**ARGS, "ticket": "LOS8-17", "agent": "orca-cx7", **extra}
        self.mac = self.Mac(rows)
        return gate, O.run("agent_dispatch", args, state(gate=gate, mac=self.mac))

    def test_an_los8_key_goes_to_a_window_bound_to_v8(self):
        _, out = self.run_los8([self.V8])
        self.assertEqual(self.mac.took, ["orca-cx7"])
        self.assertEqual((out["ticket"], out["delivered"]), ("LOS8-17", True))

    def test_a_closed_chat_that_duet_names_becomes_any_claude_or_any_codex(self):
        for name, program in (("vsc-cx9", "codex"), ("app-cc2", "claude")):
            began = mock.Mock(return_value=None)
            with mock.patch.object(O, "_begin", began):
                gate, out = self.run_los8([self.V8], agent=name, surface="vscode", window="9", _client="duet")
            self.assertEqual((began.call_args.args[0], began.call_args.args[4]), (program, "orca"))
            self.assertEqual(gate.calls, [])  # Concord does not know Duet and is not asked

    def test_a_duplicate_idempotency_key_delivers_once(self):
        st = state(mac=self.Mac([self.V8]))
        args = {**ARGS, "ticket": "LOS8-17", "agent": "orca-cx7"}
        first, again = O.run("agent_dispatch", args, st), O.run("agent_dispatch", args, st)
        self.assertEqual(st["mac"].took, ["orca-cx7"])
        self.assertTrue(again["repeat"])
        self.assertEqual(first["ticket"], "LOS8-17")

    def test_a_malformed_los8_key_is_still_invalid_and_a_life_key_ignores_the_project(self):
        for bad in ("LOS8-", "LOS8-x", "los8-17", "LOS9-17", "LOS8-1234567"):
            with self.assertRaises(O.OrchestratorError) as raised:
                O.run("agent_dispatch", {**ARGS, "ticket": bad}, state(mac=self.Mac([self.V8])))
            self.assertEqual(raised.exception.reason, "invalid_argument", bad)
        for row in (self.V7, self.RETIRED, {**self.V7, "project": None}):  # LIFE behaves as before
            gate = Gate()
            out = O.run("agent_dispatch", {**ARGS, "agent": row["agent"]}, state(gate=gate, mac=self.Mac([row])))
            self.assertEqual(out["ticket"], "LIFE-987", row["agent"])
