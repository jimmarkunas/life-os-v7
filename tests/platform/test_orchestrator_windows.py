from tests.platform.test_orchestrator import *
import tempfile
from pathlib import Path

from lifeos.platform.buzz import buzz_events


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


class Los8KeysRouteOnlyToV8Windows(unittest.TestCase):
    """(Jim, Dec 21 2026): an LOS8 key is accepted, but only a live window the registry binds to life-os-v8 may take it."""

    V8 = {"agent": "orca-cx7", "ticket": "-", "surface": "orca", "id": "700", "screen": "idle", "project": "life-os-v8"}
    V7 = {"agent": "orca-cx8", "ticket": "-", "surface": "orca", "id": "800", "screen": "idle", "project": "life-os-v7"}
    RETIRED = {"agent": "v7-retired-cx", "ticket": "-", "surface": "vscode", "id": "900", "screen": "idle"}

    class Mac:
        def __init__(self, rows):
            self.rows = rows

        def sessions(self):
            return {"sessions": self.rows}

    def run_los8(self, rows, **extra):
        gate = Gate()
        args = {**ARGS, "ticket": "LOS8-17", "agent": "orca-cx7", **extra}
        return gate, O.run("agent_dispatch", args, state(gate=gate, mac=self.Mac(rows)))

    def refused(self, rows, why, **extra):
        gate = Gate()
        args = {**ARGS, "ticket": "LOS8-17", "agent": "orca-cx7", **extra}
        with self.assertRaises(O.OrchestratorError) as raised:
            O.run("agent_dispatch", args, state(gate=gate, mac=self.Mac(rows)))
        self.assertEqual((raised.exception.reason, raised.exception.detail["why"]), ("no_v8_window", why))
        self.assertEqual(gate.calls, [])  # nothing reached Concord

    def test_an_los8_key_goes_to_a_window_bound_to_v8(self):
        gate, out = self.run_los8([self.V8, self.V7])
        self.assertEqual([c[2]["agent"] for c in gate.calls], ["orca-cx7"])
        self.assertEqual((out["ticket"], out["delivered"]), ("LOS8-17", True))

    def test_authenticated_v8_peer_dispatch_persists_exact_return_binding_before_send(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = buzz_events.Store(Path(folder.name) / "events.json")
        source = {
            "agent": "orca-cc1",
            "ticket": "-",
            "surface": "orca",
            "id": "origin-id",
            "screen": "idle",
            "project": "life-os-v8",
        }
        target = {**self.V8, "agent": "orca-cx7", "id": "target-id"}
        gate = Gate()
        st = state(gate=gate, mac=self.Mac([source, target]))
        st.update(
            peer_store=store,
            peer_channel="chan",
            peer_actors={"codex": "key:0123456789abcdef"},
            peer_windows={"codex": {"orca-cx7": "target-pk"}, "claude-code": {"orca-cc1": "origin-pk"}},
        )
        args = {
            **ARGS,
            "ticket": "LOS8-17",
            "agent": "orca-cx7",
            "_peer_origin": {"agent": "orca-cc1", "window": "origin-id"},
        }
        out = O.run("agent_dispatch", args, st)
        record = store.data["peer"][ARGS["idempotency_key"]]
        self.assertTrue(out["delivered"])
        self.assertEqual(
            (record["origin"], record["target"], record["case"], record["target_window"]),
            ("orca-cc1", "orca-cx7", "LOS8-17", "target-id"),
        )
        sent = [c[2] for c in gate.calls if c[0] == "agent_dispatch"][0]
        self.assertEqual(sent["window"], "target-id")
        self.assertIn("addressed to orca-cc1", sent["text"])

    def test_life_dispatch_does_not_create_peer_state(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = buzz_events.Store(Path(folder.name) / "events.json")
        source = {
            "agent": "orca-cc1",
            "ticket": "-",
            "surface": "orca",
            "id": "origin-id",
            "screen": "idle",
            "project": "life-os-v7",
        }
        gate = Gate()
        st = state(gate=gate, mac=self.Mac([source]))
        st.update(peer_store=store, peer_channel="chan", peer_actors={"codex": "key:0123456789abcdef"}, peer_windows={})
        out = O.run("agent_dispatch", {**ARGS, "_peer_origin": {"agent": "orca-cc1", "window": "origin-id"}}, st)
        self.assertTrue(out["delivered"])
        self.assertEqual(store.data["peer"], {})

    def test_coding_agent_los8_dispatch_without_authenticated_origin_is_refused(self):
        gate = Gate()
        with self.assertRaises(O.OrchestratorError) as raised:
            O.run(
                "agent_dispatch",
                {**ARGS, "ticket": "LOS8-17", "agent": "orca-cx7", "_client": "mac-claude-code"},
                state(gate=gate, mac=self.Mac([self.V8])),
            )
        self.assertEqual(raised.exception.reason, "peer_origin_unverified")
        self.assertEqual(gate.calls, [])

    def test_peer_dispatch_fails_closed_without_durable_store_or_unique_live_v8_origin(self):
        source = {
            "agent": "orca-cc1",
            "ticket": "-",
            "surface": "orca",
            "id": "origin-id",
            "screen": "idle",
            "project": "life-os-v8",
        }
        target = {**self.V8, "agent": "orca-cx7", "id": "target-id"}
        args = {
            **ARGS,
            "ticket": "LOS8-17",
            "agent": "orca-cx7",
            "_peer_origin": {"agent": "orca-cc1", "window": "origin-id"},
        }
        gate = Gate()
        with self.assertRaises(O.OrchestratorError) as raised:
            O.run("agent_dispatch", args, state(gate=gate, mac=self.Mac([source, target])))
        self.assertEqual(raised.exception.reason, "peer_return_unavailable")
        duplicate = state(gate=gate, mac=self.Mac([source, target, {**source, "screen": "finished"}]))
        duplicate.update(
            peer_store=object(),
            peer_channel="chan",
            peer_actors={"codex": "actor"},
            peer_windows={"codex": {"orca-cx7": "target"}, "claude-code": {"orca-cc1": "origin"}},
        )
        with self.assertRaises(O.OrchestratorError) as raised:
            O.run("agent_dispatch", args, duplicate)
        self.assertEqual(raised.exception.reason, "peer_origin_unverified")
        self.assertEqual(gate.calls, [])

    def test_an_los8_key_is_refused_for_a_v7_or_retired_window(self):
        self.refused([self.V7], "window_not_bound_to_v8", agent="orca-cx8")
        self.refused([self.RETIRED], "window_not_bound_to_v8", agent="v7-retired-cx")
        self.refused([self.V8, self.V7], "window_not_bound_to_v8", agent="orca-cx8")

    def test_an_los8_key_is_refused_for_an_unknown_stale_or_unreadable_window_and_for_a_program(self):
        self.refused([self.V8], "window_not_live", agent="orca-cx9")
        self.refused([], "window_not_live")
        self.refused([{**self.V8, "screen": "unreadable"}], "window_not_bound_to_v8")
        self.refused([self.V8], "window_not_bound_to_v8", window="701")
        for program in ("claude", "codex"):
            self.refused([self.V8], "program_starts_v7_window", agent=program)

    def test_a_busy_v8_window_never_falls_back_to_a_v7_window(self):
        busy = {**self.V8, "screen": "working", "ticket": "LOS8-1"}
        gate, out = self.run_los8([busy, {**self.V7, "agent": "orca-cx8"}], surface="orca")
        self.assertNotIn("orca-cx8", [c[2]["agent"] for c in gate.calls])
        self.assertNotEqual(out.get("window"), "orca-cx8")

    def test_a_duplicate_idempotency_key_delivers_once(self):
        st = state(mac=self.Mac([self.V8]))
        args = {**ARGS, "ticket": "LOS8-17", "agent": "orca-cx7"}
        first, again = O.run("agent_dispatch", args, st), O.run("agent_dispatch", args, st)
        self.assertEqual(len(st["gateway"].calls), 1)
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

    def test_a_life_key_is_refused_for_a_v8_window(self):
        gate = Gate()
        with self.assertRaises(O.OrchestratorError) as raised:
            O.run("agent_dispatch", {**ARGS, "agent": "orca-cx7"}, state(gate=gate, mac=self.Mac([self.V8])))
        self.assertEqual(raised.exception.reason, "v8_window_for_life_key")
        self.assertEqual(gate.calls, [])
