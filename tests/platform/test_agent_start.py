"""(synthetic): the orchestrator sees, starts and cancels agents on the Mac through one restricted ssh call each (fake transport); every refusal or
failure keeps the inbox fallback, and nothing is ever started where Jim cannot see it."""

import subprocess
import unittest

from lifeos.platform import agent_start as A
from lifeos.platform import orchestrator as O
from tests.platform.test_orchestrator import ARGS, Gate, state

OFFLINE = {"delivered": False, "reason": "agent_offline", "state": "not_delivered", "agent": "app-cc2"}
ENV = {
    "AGENT_START_HOST": "100.64.0.9",
    "AGENT_START_USER": "someone",
    "AGENT_START_KNOWN_HOSTS": "/etc/example/known_hosts",
    "CREDENTIALS_DIRECTORY": "/run/credentials/x",
}
ROW = "app-cc2 LIFE-1126 orca idem-1 term_abc 2026-11-29 05:00:00"
CLIENTS = ("claude", "chatgpt")


class Ssh:
    """A fake transport: answers by the first word of the forced command (start, list, status, cancel)."""

    def __init__(self, answers=None, error=None):
        self.calls, self.answers, self.error, self.began = [], answers or {}, error, None

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        if self.error:
            raise self.error
        words = argv[-1].split()
        if words[0] == "start":
            self.began = words
        default = (
            (0, "on") if words[0] == "claims" else (0, "started app-cc2 orca")
        )  # these tests are about claims: the Mac's switch is on
        if words[0] == "list" and "list" not in self.answers and self.began:
            # a window the Mac just started is on its live list, readable (the dispatch confirms a start there)
            said = self.answers.get("start", default)[1].split()
            default = (0, f"{said[1]} {self.began[2]} orca {self.began[3]} 4242 Nov 29, 05:00 AM CT state=unknown")
        code, out = self.answers.get(words[0], default)
        return subprocess.CompletedProcess(argv, code, out.encode(), b"")


def wired(ssh, **extra):
    notes = []
    st = state(Gate(data=OFFLINE), notes=notes, **extra)
    st["mac"] = A.make(ENV, run=ssh)
    st["notes_posted"] = notes
    return st


def dispatch(st, **over):
    return O.run("agent_dispatch", {**ARGS, "agent": "app-cc2", **over}, st)


class Start(unittest.TestCase):
    def test_the_call_is_one_fixed_ssh_with_a_pinned_host_key_and_the_text_on_stdin(self):
        ssh = Ssh()
        out = dispatch(wired(ssh), agent="claude", text="Please do the test.", surface="orca")
        self.assertEqual((out["started"], out["surface"]), (True, "orca"))
        self.assertNotIn("start_item", out)
        argv, kwargs = next(c for c in ssh.calls if c[0][-1].startswith("start"))  # the others only list the windows
        self.assertEqual(argv[0], "/usr/bin/ssh")
        self.assertEqual(argv[-2:], ["@".join(("someone", "100.64.0.9")), "start claude LIFE-987 idem-1 orca"])
        for needed in (
            "BatchMode=yes",
            "StrictHostKeyChecking=yes",
            "UserKnownHostsFile=/etc/example/known_hosts",
            "IdentitiesOnly=yes",
        ):
            self.assertIn(needed, argv)
        self.assertEqual(argv[argv.index("-i") + 1], "/run/credentials/x/agent_start_key")
        self.assertTrue(kwargs["input"].startswith(b"TOOL ORDER"))  # the tier order goes before the task
        self.assertTrue(kwargs["input"].endswith(b"Please do the test."))
        self.assertNotIn("shell", kwargs)

    def test_no_surface_named_sends_none_so_the_mac_applies_the_default(self):
        ssh = Ssh()
        dispatch(wired(ssh))
        self.assertEqual(
            [c[0][-1] for c in ssh.calls if c[0][-1].startswith("start")], ["start app-cc2 LIFE-987 idem-1"]
        )

    def test_an_attended_start_says_waiting_for_jim_with_the_app_and_posts_one_ticket_line(self):
        ssh = Ssh(
            {"start": (0, "waiting_for_jim app-cc2 claude-app Claude app: confirm the folder dialog, then press Enter")}
        )
        st = wired(ssh)
        out = dispatch(st)
        self.assertEqual(out["waiting_for_jim"], "Claude app: confirm the folder dialog, then press Enter")
        self.assertEqual((out["surface"], out["ticket_line"]), ("claude-app", "posted"))
        self.assertNotIn("started", out)
        self.assertEqual(len(st["inbox"]["client"].rows), 0)
        self.assertEqual(len(st["notes_posted"]), 1)
        self.assertEqual(st["notes_posted"][0][0], "LIFE-987")
        self.assertIn("waiting_for_jim", st["notes_posted"][0][1])

    def test_a_codex_start_in_vs_code_says_it_opens_a_thread_with_no_enter_to_press(self):
        ssh = Ssh(
            {
                "start": (
                    0,
                    "waiting_for_jim vsc-cx2 vscode VS Code: bring VS Code to the front if the Codex thread has not opened in its panel",
                )
            }
        )
        out = dispatch(wired(ssh), agent="codex", surface="vscode")
        self.assertEqual(out["window"], "vsc-cx2")
        self.assertIn("Codex thread in VS Code for VSC-CX2", out["say"])
        self.assertNotIn("presses Enter", out["say"])

    def test_a_live_session_is_refused_and_no_inbox_item_is_made(self):
        st = wired(Ssh({"start": (3, "refused session_live")}))
        out = dispatch(st)
        self.assertEqual(out["start_refused"], "session_live")
        self.assertNotIn("started", out)
        self.assertNotIn("start_item", out)
        self.assertEqual(len(st["inbox"]["client"].rows), 0)

    def test_a_window_that_is_not_live_is_refused_window_not_live_never_session_live(self):
        for answer in ("refused none_live_window", "refused session_live\nwhere: refused bad_request"):
            st = wired(Ssh({"start": (3, answer)}))
            out = dispatch(st, agent="vsc-cc9")
            self.assertEqual(
                (out["answer"], out["reason"], out["delivered"]), ("refused window_not_live", "window_not_live", False)
            )
            self.assertNotIn("started", out)
            self.assertNotIn("live_session", out)
            self.assertEqual(len(st["inbox"]["client"].rows), 0)

    def test_an_open_window_that_lost_its_name_is_refused_unregistered_never_window_not_live(self):
        st = wired(Ssh({"start": (3, "refused unregistered app-cc1 98493")}))
        out = dispatch(st, agent="app-cc1")
        self.assertEqual((out["reason"], out["delivered"]), ("unregistered", False))
        self.assertNotEqual(out["reason"], "window_not_live")

    def test_a_live_window_that_only_typing_could_reach_is_refused_window_not_promptable_with_one_state(self):
        # vsc-cx1, a Codex window Jim started in VS Code: Concord says offline, the Mac says live but not promptable.
        where = "vsc-cx1 - vscode registered 75143 -"
        st = wired(Ssh({"start": (16, f"refused window_not_promptable\nwhere: {where}")}))
        out = dispatch(st, agent="vsc-cx1")
        self.assertEqual((out["state"], out["reason"], out["delivered"]), ("failed", "window_not_promptable", False))
        self.assertEqual(out["live_session"]["id"], "75143")
        for contradiction in ("not_delivered", "started", "start_item"):
            self.assertNotIn(contradiction, out)  # never agent_offline beside a live window, never a duplicate start
        self.assertEqual(len(st["inbox"]["client"].rows), 0)

    def test_a_live_session_refusal_says_where_the_live_one_is(self):
        where = "app-cc1 - claude-app registered 4242 -"
        st = wired(Ssh({"start": (3, f"refused session_live\nwhere: {where}")}))
        out = dispatch(st)
        self.assertEqual(out["start_refused"], "session_live")
        self.assertEqual(
            out["live_session"],
            {
                "agent": "app-cc1",
                "ticket": "-",
                "surface": "claude-app",
                "key": "registered",
                "id": "4242",
                "started": "-",
            },
        )

    def test_a_task_for_a_running_orca_agent_is_reported_as_delivered_to_the_live_session(self):
        st = wired(Ssh({"start": (0, "delivered app-cc2 claude-app 4242 socket confirmed")}))
        out = dispatch(st)
        self.assertEqual(
            (out["delivered_to_live_session"], out["surface"], out["via"], out["confirmed"]),
            (True, "claude-app", "socket", True),
        )
        self.assertNotIn("start_refused", out)
        self.assertNotIn("start_item", out)
        self.assertIn("live session", st["notes_posted"][0][1])

    def test_when_concord_cannot_take_the_task_over_the_live_session_on_the_mac_decides(self):
        for reason in ("child_start_failed", "handoff_unavailable", "handoff_offer_failed", "agent_ambiguous"):
            st = wired(Ssh({"start": (0, "delivered app-cc2 orca 4242 orca confirmed")}))
            st["gateway"] = lambda op, client, args, reason=reason: {"ok": False, "reason": reason}
            out = dispatch(st)
            self.assertEqual((out["concord_failed"], out["delivered_to_live_session"]), (reason, True), reason)

    def test_a_start_frees_the_claims_of_sessions_that_are_gone_and_says_which(self):
        ops = []

        def gate(op, client, args):
            ops.append((op, args))
            if op == "agent_sweep":
                return {"ok": True, "data": {"released": ["LIFE-7"]}}
            return {"ok": True, "data": OFFLINE}

        st = wired(Ssh({"start": (0, "started app-cc2 orca")}))
        st["gateway"] = gate
        out = dispatch(st, surface="orca")
        self.assertEqual(out["swept"], ["LIFE-7"])
        self.assertIn(("agent_sweep", {"apply": True}), ops)

    def test_a_failing_sweep_never_fails_the_start(self):
        st = wired(Ssh({"start": (0, "started app-cc2 orca")}))
        st["gateway"] = lambda op, client, args: (
            {"ok": False, "reason": "gateway_failed"} if op == "agent_sweep" else {"ok": True, "data": OFFLINE}
        )
        out = dispatch(st, agent="claude", surface="orca")
        self.assertEqual((out["started"], "swept" in out), (True, False))

    def test_every_other_refusal_gives_the_inbox_item_with_the_reason_and_starts_nothing(self):
        for code, word in (
            (4, "start_disabled"),
            (5, "no_token"),
            (6, "session_exited"),
            (7, "surface_unsupported"),
            (7, "orca_not_running"),
            (7, "app_not_running"),
            (7, "no_gui_session"),
        ):
            st = wired(Ssh({"start": (code, f"refused {word}")}))
            out = dispatch(st)
            self.assertEqual(
                (out.get("started"), out["start_failed"], out["start_item"]), (None, word, "created"), word
            )
            self.assertEqual(st["notes_posted"], [])

    def test_a_failed_ssh_falls_back_to_the_inbox_item(self):
        for ssh in (Ssh({"start": (255, "")}), Ssh(error=OSError())):
            out = dispatch(wired(ssh))
            self.assertEqual(out["start_item"], "created")
            self.assertNotIn("started", out)
        timed_out = dispatch(
            wired(Ssh(error=subprocess.TimeoutExpired("ssh", 12)))
        )  # it may have opened: never a second ask
        self.assertEqual((timed_out["state"], timed_out.get("start_item")), ("start_unconfirmed", None))

    def test_without_a_placed_mac_it_is_the_inbox_item_only(self):
        st = wired(Ssh())
        st["mac"] = None
        self.assertEqual(dispatch(st)["start_item"], "created")

    def test_an_unreleased_ticket_an_unknown_agent_or_surface_never_reaches_ssh(self):
        ssh = Ssh()
        with self.assertRaises(O.OrchestratorError) as raised:
            dispatch(wired(ssh, ticket="To Do"))
        self.assertEqual(raised.exception.reason, "ticket_not_released")
        for over in ({"agent": "root"}, {"surface": "terminal"}, {"surface": "Orca; ls"}):
            with self.assertRaises(O.OrchestratorError):
                dispatch(wired(ssh), **over)
        self.assertEqual(ssh.calls, [])
        mac = A.make(ENV, run=ssh)
        self.assertEqual(mac.start("root", "LIFE-1", "k", "t")["reason"], "invalid_argument")
        self.assertEqual(mac.start("orca-cc1", "LIFE-1", "k", "t", "terminal")["reason"], "invalid_argument")

    def test_a_program_starts_a_new_window_without_asking_concord_and_the_reply_names_the_window(self):
        for program in ("claude", "codex"):
            ssh = Ssh({"start": (0, "started orca-cc3 orca")})
            st = wired(ssh)
            out = dispatch(st, agent=program, surface="orca")
            self.assertEqual((out["started"], out["window"], out["surface"]), (True, "orca-cc3", "orca"), program)
            self.assertEqual(out["agent"], program)
            self.assertNotIn("agent_dispatch", [c[0] for c in st["gateway"].calls], program)
            self.assertIn(f"start {program} LIFE-987 idem-1 orca", [c[0][-1] for c in ssh.calls])
            self.assertEqual(out["ticket_line"], "posted")
            self.assertIn("orca-cc3", st["notes_posted"][0][1])
            self.assertNotIn("start_item", out)

    def test_a_program_start_that_waits_for_jim_names_the_window_too(self):
        ssh = Ssh({"start": (0, "waiting_for_jim app-cc3 claude-app Claude app: press Enter")})
        out = dispatch(wired(ssh), agent="claude")
        self.assertEqual((out["window"], out["surface"]), ("app-cc3", "claude-app"))
        self.assertEqual(out["waiting_for_jim"], "Claude app: press Enter")

    def test_a_name_that_is_not_live_is_refused_with_no_inbox_item_and_nothing_started(self):
        st = wired(Ssh({"start": (7, "refused none_live_window")}))
        out = dispatch(st, agent="vsc-cx2")
        self.assertEqual((out["start_failed"], out["not_live"]), ("none_live_window", "vsc-cx2"))
        self.assertNotIn("start_item", out)
        self.assertNotIn("started", out)
        self.assertNotIn("window", out)
        self.assertEqual(len(st["inbox"]["client"].rows), 0)
        self.assertEqual(st["notes_posted"], [])

    def test_a_program_that_cannot_start_still_gets_the_inbox_item_and_is_never_called_not_live(self):
        st = wired(Ssh({"start": (7, "refused none_live_window")}))
        out = dispatch(st, agent="codex")
        self.assertEqual(out["start_item"], "created")
        self.assertNotIn("not_live", out)

    def test_a_named_dispatch_goes_to_concord_first_then_the_mac_for_that_window_only(self):
        ssh = Ssh({"start": (0, "delivered app-cc2 claude-app 4242 socket confirmed")})
        st = wired(ssh)
        out = dispatch(st)
        self.assertIn("agent_dispatch", [c[0] for c in st["gateway"].calls])
        starts = [c[0][-1] for c in ssh.calls if c[0][-1].startswith("start ")]
        self.assertEqual(
            starts, ["start app-cc2 LIFE-987 idem-1"]
        )  # the Mac is told to deliver once, to that window only
        self.assertTrue(out["delivered_to_live_session"])

    def test_old_agent_names_never_reach_ssh_through_the_mac_calls(self):
        ssh = Ssh()
        mac = A.make(ENV, run=ssh)
        for old in ("oc", "mc01", "mc02", "Claude", "orca-cc0", "orca-cc01", "ORCA-CC1"):
            self.assertEqual(mac.start(old, "LIFE-1", "k", "t")["reason"], "invalid_argument", old)
        for old in ("oc", "mc01", "mc02", "codex", "claude", "orca-cc0"):
            self.assertEqual(mac.status(old), {"error": "invalid_argument"}, old)
            self.assertEqual(mac.cancel(old), {"error": "invalid_argument"}, old)
        for name in ("claude", "codex"):
            self.assertNotIn("reason", mac.start(name, "LIFE-1", "k", "t"))  # a program is a valid start target
        self.assertEqual([c[0][-1] for c in ssh.calls], ["start claude LIFE-1 k", "start codex LIFE-1 k"])

    def test_it_is_not_placed_unless_every_name_is_set(self):
        for name in ENV:
            self.assertIsNone(A.make({k: v for k, v in ENV.items() if k != name}))
        self.assertIsNone(A.make({**ENV, "AGENT_START_HOST": "a b; ls"}))

    def test_a_delivered_dispatch_never_starts_anything(self):
        ssh = Ssh()
        st = wired(ssh)
        st["gateway"] = Gate()
        out = O.run("agent_dispatch", ARGS, st)
        self.assertEqual((out["delivered"], [c[0][-1] for c in ssh.calls if "start" in c[0][-1]]), (True, []))


class SeeAndCancel(unittest.TestCase):
    def run_op(self, op, ssh, client="claude", **args):
        return O.run(op, {"_client": client, **args}, wired(ssh))

    def test_sessions_lists_what_the_mac_reports_for_both_chat_clients(self):
        ssh = Ssh({"list": (0, ROW + "\napp-cc1 LIFE-1127 vscode k2 4242 2026-11-29 05:01:00")})
        for client in CLIENTS:
            out = self.run_op("agent_sessions", ssh, client)
            self.assertEqual([r["agent"] for r in out["sessions"]], ["app-cc2", "app-cc1"], client)
            self.assertEqual(out["sessions"][0]["surface"], "orca")
            self.assertFalse(out["partial"])
        self.assertEqual(ssh.calls[0][0][-1], "list")

    def test_sessions_show_each_windows_concord_id_and_flag_a_name_with_none_as_unlinked(self):
        ssh = Ssh(
            {
                "list": (0, ROW + "\napp-cc1 LIFE-1127 vscode k2 4242 2026-11-29 05:01:00"),
                "ids": (0, "app-cc2 term_abc claude-code:aaaaaaaa\napp-cc1 4242 unlinked"),
            }
        )
        out = self.run_op("agent_sessions", ssh, CLIENTS[0])
        self.assertEqual(
            [(r["agent"], r["concord"]) for r in out["sessions"]],
            [("app-cc2", "claude-code:aaaaaaaa"), ("app-cc1", "unlinked")],
        )
        self.assertEqual(out["unlinked"], ["app-cc1"])
        self.assertEqual(ssh.calls[-1][0][-1], "ids")

    def test_an_older_mac_script_that_cannot_list_ids_flags_nothing(self):
        out = self.run_op("agent_sessions", Ssh({"list": (0, ROW), "ids": (2, "refused bad_request")}), CLIENTS[0])
        self.assertNotIn("concord", out["sessions"][0])
        self.assertNotIn("unlinked", out)

    def test_the_orca_tabs_the_mac_closed_or_does_not_know_reach_both_chat_clients(self):
        # every agent_sessions call reports what the tidy closed and the tabs nobody knows (closed only on Jim's yes)
        lines = "none_live\norca_tab closed term_1 orca-cc3 LIFE-1191\norca_tab unknown term_77 42m zsh"
        for client in CLIENTS:
            out = self.run_op("agent_sessions", Ssh({"list": (0, lines)}), client)
            self.assertEqual(out["sessions"], [])
            self.assertEqual(
                out["orca_tabs"],
                {
                    "closed": [{"tab": "term_1", "agent": "orca-cc3", "ticket": "LIFE-1191"}],
                    "unknown": [{"tab": "term_77", "age": "42m", "title": "zsh"}],
                },
                client,
            )

    def test_a_named_window_still_working_on_another_ticket_is_refused_window_busy_for_both_chat_clients(self):
        for client in CLIENTS:
            st = wired(Ssh({"start": (17, f"refused window_busy\nwhere: {ROW}")}))
            out = O.run("agent_dispatch", {**ARGS, "_client": client, "agent": "app-cc2"}, st)
            self.assertEqual((out["answer"], out["delivered"]), ("refused window_busy", False), client)

    def test_nothing_running_and_a_partly_unreadable_list_are_said_plainly(self):
        self.assertEqual(self.run_op("agent_sessions", Ssh({"list": (0, "none_live")}))["sessions"], [])
        out = self.run_op("agent_sessions", Ssh({"list": (10, ROW)}))
        self.assertTrue(out["partial"])
        with self.assertRaises(O.OrchestratorError) as raised:
            self.run_op("agent_sessions", Ssh({"list": (255, "")}))
        self.assertEqual(raised.exception.reason, "ssh_failed")

    def test_status_gives_the_line_and_the_last_lines_or_none_live(self):
        ssh = Ssh({"status": (0, ROW + "\nline one\nline two")})
        for client in CLIENTS:
            out = self.run_op("agent_session_status", ssh, client, agent="app-cc2")
            self.assertEqual(
                (out["state"], out["live"], out["ticket"], out["recent"]),
                ("unknown", True, "LIFE-1126", ["line one", "line two"]),
            )
        none = self.run_op("agent_session_status", Ssh({"status": (0, "none_live app-cc2")}), agent="app-cc2")
        self.assertEqual(none["state"], "gone")

    def test_cancel_answers_gone_only_when_the_mac_says_so_and_posts_one_line_on_the_sessions_ticket(self):
        for client in CLIENTS:
            ssh = Ssh({"list": (0, ROW), "cancel": (0, "cancelled app-cc2 orca term_abc gone")})
            st = wired(ssh)
            out = O.run("agent_cancel", {"_client": client, "agent": "app-cc2"}, st)
            self.assertEqual(
                (out["state"], out["gone"], out["surface"], out["id"]), ("cancelled", True, "orca", "term_abc")
            )
            self.assertEqual(out["ticket_line"], "posted")
            self.assertEqual(st["notes_posted"][0][0], "LIFE-1126")
            self.assertIn("term_abc", st["notes_posted"][0][1])
            self.assertIn("cancel app-cc2", [c[0][-1] for c in ssh.calls])

    HOLDER = "claude-code:d4c2e03c"

    def gate(self, released, calls, task=None):
        task = {"holder": self.HOLDER, "version": 4} if task is None else task

        def ask(op, client, args):
            calls.append((op, client, args))
            if op == "agent_status":
                return {"ok": True, "data": {"agents": [], "task": task}}
            return {"ok": True, "data": {"state": released}}

        return ask

    def test_a_confirmed_cancel_frees_only_the_cancelled_sessions_claim_and_says_exactly_what_happened(self):
        for client in CLIENTS:
            for released, want in (
                ("released", "released"),
                ("not_permitted", "not_permitted"),
                ("holder_mismatch", "holder_mismatch"),
                ("version_changed", "version_changed"),
                ("not_archived", "not_archived"),
                ("ownerless", "ownerless"),
                ("pending_handoff", "pending_handoff"),
                ("???", "unavailable"),
            ):
                calls = []
                ssh = Ssh({"list": (0, ROW), "cancel": (0, f"cancelled app-cc2 orca term_abc gone {self.HOLDER}")})
                st = wired(ssh)
                st["gateway"] = self.gate(released, calls)
                out = O.run("agent_cancel", {"_client": client, "agent": "app-cc2"}, st)
                self.assertEqual((out["state"], out["claim"]), ("cancelled", want), (client, released))
                self.assertEqual(calls[0], ("agent_status", client, {"ticket": "LIFE-1126"}))
                self.assertEqual(  # the cancelled session's own id and the claim's version just read, never the ticket alone
                    calls[1],
                    (
                        "agent_release",
                        client,
                        {"ticket": "LIFE-1126", "holder": self.HOLDER, "expected_version": 4, "confirmed_gone": True},
                    ),
                )
                self.assertIn(f"Concord claim: {want}", st["notes_posted"][0][1])

    def test_a_claim_still_held_by_a_live_looking_holder_says_when_it_frees_and_is_retried_by_the_next_cancel(self):
        calls, answers = [], {"state": "not_archived", "frees_in_seconds": 600}

        def ask(op, client, args):
            calls.append((op, args))
            if op == "agent_status":
                return {"ok": True, "data": {"agents": [], "task": {"holder": self.HOLDER, "version": 4}}}
            if op == "agent_release":
                return {"ok": True, "data": dict(answers)}
            return {"ok": True, "data": {"released": []}}

        ssh = Ssh({"list": (0, ROW), "cancel": (0, f"cancelled app-cc2 orca term_abc gone {self.HOLDER}")})
        st = wired(ssh)
        st["gateway"] = ask
        out = O.run("agent_cancel", {"_client": "claude", "agent": "app-cc2"}, st)
        self.assertEqual((out["claim"], type(out["claim_frees_at"])), ("not_archived", str))
        self.assertTrue(out["claim_frees_at"].endswith(" CT"))
        self.assertIn("Concord frees it about", st["notes_posted"][0][1])
        self.assertEqual(st["pending_release"], {"LIFE-1126": self.HOLDER})
        answers.clear()
        answers.update({"state": "released"})  # Concord now calls the holder away
        again = wired(Ssh({"list": (0, ROW), "cancel": (0, "cancelled app-cc2 orca term_xyz gone -")}))
        again["gateway"], again["pending_release"] = ask, st["pending_release"]
        out = O.run("agent_cancel", {"_client": "claude", "agent": "app-cc2"}, again)
        self.assertIn("LIFE-1126", out.get("swept", []))
        self.assertEqual(again["pending_release"], {})

    def reap_gate(self, calls, answer="released"):
        def ask(op, client, args):
            calls.append((op, args))
            if op == "agent_status":
                return {"ok": True, "data": {"agents": [], "task": {"holder": self.HOLDER, "version": 7}}}
            if op == "agent_release":
                return {"ok": True, "data": {"state": answer}}
            return {"ok": True, "data": {"released": []}}

        return ask

    def test_a_started_window_that_vanished_from_the_mac_list_has_its_claim_freed_and_a_live_one_is_left_alone(self):
        calls = []
        st = wired(Ssh({"list": (0, ROW)}))
        st["gateway"] = self.reap_gate(calls)
        st["seen"] = {
            "dead-1": {"started": True, "ticket": "LIFE-1126", "state": "started", "proved_holder": self.HOLDER},
            "idem-1": {"started": True, "ticket": "LIFE-1127", "state": "started"},  # still listed by the Mac: live
            "plain": {"started": False, "ticket": "LIFE-1128"},
        }
        self.assertEqual(O._sweep({"_client": "claude"}, st), ["LIFE-1126"])
        self.assertEqual(
            [c for c in calls if c[0] == "agent_release"],
            [
                (
                    "agent_release",
                    {"ticket": "LIFE-1126", "holder": self.HOLDER, "expected_version": 7, "session_gone": True},
                )
            ],
        )
        self.assertEqual(st["reaped"], {"dead-1": True})
        calls.clear()
        self.assertEqual(O._sweep({"_client": "claude"}, st), [])  # settled: never asked twice
        self.assertNotIn("agent_release", [c[0] for c in calls])

    def test_the_sweep_never_releases_a_current_holder_that_is_not_the_window_the_dead_record_is_about(self):
        other = "claude-code:bb585de5"  # a newer window that claimed the same ticket with its own start_work
        for rec in (
            {
                "started": True,
                "ticket": "LIFE-1184",
                "proved_holder": other.replace("bb585de5", "91580abc"),
            },  # proved a different principal
            {"started": True, "ticket": "LIFE-1184"},  # never proved
        ):
            calls = []

            def ask(op, client, args, calls=calls):
                calls.append((op, args))
                if op == "agent_status":
                    return {"ok": True, "data": {"agents": [], "task": {"holder": other, "version": 9}}}
                return {"ok": True, "data": {"state": "released", "released": []}}

            st = wired(Ssh({"list": (0, ROW)}))
            st["gateway"] = ask
            st["seen"] = {"old-1": dict(rec)}
            self.assertEqual(O._sweep({"_client": "claude"}, st), [])
            self.assertNotIn("agent_release", [c[0] for c in calls], rec)
            self.assertEqual(st["reaped"], {"old-1": True})  # the stale record is retired, never asked about again

    def test_a_claim_is_kept_when_its_holder_is_a_live_window_under_a_newer_dispatch_key(self):
        calls = []
        st = wired(Ssh({"list": (0, ROW), "holder": (0, self.HOLDER)}))  # the Mac proves app-cc2 live as HOLDER
        st["gateway"] = self.reap_gate(calls)
        st["seen"] = {"dead-1": {"started": True, "ticket": "LIFE-1126", "proved_holder": self.HOLDER}}
        self.assertEqual(O._sweep({"_client": "claude"}, st), [])
        self.assertNotIn("agent_release", [c[0] for c in calls])
        self.assertEqual(st["reaped"], {"dead-1": True})
        self.assertIn(("agent_sweep", {"apply": True, "keep": [self.HOLDER]}), calls)  # Concord's own sweep is told too

    def test_the_principal_is_learned_while_the_window_is_live_and_a_later_release_names_only_it(self):
        calls = []
        st = wired(Ssh({"list": (0, ROW), "holder": (0, self.HOLDER)}))
        st["gateway"] = self.reap_gate(calls)
        st["seen"] = {"idem-1": {"started": True, "ticket": "LIFE-1127", "state": "started"}}  # listed by the Mac: live
        O._sweep({"_client": "claude"}, st)
        self.assertEqual(st["seen"]["idem-1"].get("proved_holder"), self.HOLDER)
        self.assertNotIn("agent_release", [c[0] for c in calls])

    def test_nothing_is_reaped_when_the_mac_list_is_missing_partial_or_the_holder_is_still_heartbeating(self):
        for lists in ({"list": (3, "")}, {"list": (10, ROW)}):
            calls = []
            st = wired(Ssh(lists))
            st["gateway"] = self.reap_gate(calls)
            st["seen"] = {"dead-1": {"started": True, "ticket": "LIFE-1126", "proved_holder": self.HOLDER}}
            O._sweep({"_client": "claude"}, st)
            self.assertNotIn("agent_release", [c[0] for c in calls], lists)
        calls = []
        st = wired(Ssh({"list": (0, ROW)}))
        st["gateway"] = self.reap_gate(calls, "not_archived")  # Concord shows a live heartbeat: kept, retried later
        st["seen"] = {"dead-1": {"started": True, "ticket": "LIFE-1126", "proved_holder": self.HOLDER}}
        self.assertEqual(O._sweep({"_client": "claude"}, st), [])
        self.assertEqual(st.get("reaped"), {})

    def test_no_release_is_asked_when_the_mac_cannot_prove_who_the_cancelled_session_was_or_nothing_is_held(self):
        for said, task in (
            ("cancelled app-cc2 orca term_abc gone", None),
            ("cancelled app-cc2 orca term_abc gone -", None),
            (f"cancelled app-cc2 orca term_abc gone {self.HOLDER}", {"holder": "", "version": None}),
        ):
            calls = []
            ssh = Ssh({"list": (0, ROW), "cancel": (0, said)})
            st = wired(ssh)
            st["gateway"] = self.gate("released", calls, task)
            out = O.run("agent_cancel", {"_client": "claude", "agent": "app-cc2"}, st)
            self.assertNotIn("agent_release", [c[0] for c in calls], said)
            self.assertIn(out["claim"], ("unavailable", "no_claim"))

    def test_a_failing_release_never_fails_the_cancel(self):
        ssh = Ssh({"list": (0, ROW), "cancel": (0, "cancelled app-cc2 orca term_abc gone")})
        st = wired(ssh)
        st["gateway"] = Gate(reply={"ok": False, "reason": "concord_timeout"})
        out = O.run("agent_cancel", {"_client": "claude", "agent": "app-cc2"}, st)
        self.assertEqual((out["state"], out["gone"], out["claim"]), ("cancelled", True, "unavailable"))

    def test_no_release_is_asked_when_the_session_will_not_stop_or_nothing_runs(self):
        for answers in (
            {"list": (0, ROW), "cancel": (9, "cancel_failed app-cc2 orca term_abc still_alive")},
            {"list": (0, "none_live"), "cancel": (0, "none_live app-cc2")},
        ):
            calls = []
            st = wired(Ssh(answers))
            st["gateway"] = lambda op, c, args, calls=calls: (
                calls.append(op) or {"ok": True, "data": {"state": "released"}}
            )
            O.run("agent_cancel", {"_client": "claude", "agent": "app-cc2"}, st)
            self.assertEqual(calls, [])

    def test_a_session_that_will_not_stop_is_cancel_failed_never_gone(self):
        ssh = Ssh({"list": (0, ROW), "cancel": (9, "cancel_failed app-cc2 orca term_abc still_alive")})
        out = self.run_op("agent_cancel", ssh, agent="app-cc2")
        self.assertEqual((out["state"], out["gone"]), ("cancel_failed", False))

    def test_a_registered_window_is_listed_but_cancel_refuses_it_in_plain_words(self):
        row = "app-cc1 - claude-app registered 4242 -"
        ssh = Ssh({"list": (0, row), "cancel": (8, "refused registered_window app-cc1 claude-app 4242")})
        listed = self.run_op("agent_sessions", ssh)
        self.assertEqual(listed["sessions"][0]["key"], "registered")
        out = self.run_op("agent_cancel", ssh, agent="app-cc1")
        self.assertEqual((out["state"], out["reason"], out["id"]), ("not_cancellable", "registered_window", "4242"))
        self.assertIn("close it in its app", out["note"])
        self.assertNotIn("claim", out)

    def test_cancel_with_nothing_running_is_none_live(self):
        out = self.run_op(
            "agent_cancel", Ssh({"list": (0, "none_live"), "cancel": (0, "none_live app-cc2")}), agent="app-cc2"
        )
        self.assertEqual(out["state"], "none_live")

    def test_an_unknown_agent_never_reaches_ssh_and_an_unplaced_mac_is_a_fixed_word(self):
        ssh = Ssh()
        for op in ("agent_session_status", "agent_cancel"):
            for agent in ("root", "claude", "codex", "oc", "mc01", "mc02", "orca-cc0", "ORCA-CC1"):
                with self.assertRaises(O.OrchestratorError) as raised:
                    self.run_op(op, ssh, agent=agent)
                self.assertEqual(raised.exception.reason, "invalid_argument", (op, agent))
        self.assertEqual(ssh.calls, [])
        st = wired(ssh)
        st["mac"] = None
        with self.assertRaises(O.OrchestratorError) as raised:
            O.run("agent_sessions", {"_client": "claude"}, st)
        self.assertEqual(raised.exception.reason, "mac_unavailable")

    def test_only_the_two_chat_clients_may_call_the_new_operations(self):
        for op in ("agent_sessions", "agent_session_status", "agent_cancel"):
            with self.assertRaises(O.OrchestratorError) as raised:
                O.run(op, {"_client": "someone-else", "agent": "orca-cc1"}, wired(Ssh()))
            self.assertEqual(raised.exception.reason, "client_not_allowed")


if __name__ == "__main__":
    unittest.main()


class StartConfirmed(unittest.TestCase):
    """A dispatch answers `started` only when the Mac's live list (the one agent_sessions reads) shows that window, readable; else `start_unconfirmed`."""

    LISTED = "app-cc2 LIFE-987 orca idem-1 4242 Dec 01, 03:33 PM CT state=working last=Dec 01, 03:34 PM CT"

    def run_dispatch(self, listing):
        ssh = Ssh({"start": (0, "started app-cc2 orca"), "list": listing})
        st = wired(ssh)
        return dispatch(st, agent="claude", surface="orca"), st, ssh

    def test_a_started_window_that_the_live_list_shows_readable_is_started(self):
        out, st, ssh = self.run_dispatch((0, self.LISTED))
        self.assertEqual((out["state"], out["started"], out["window"]), ("started", True, "app-cc2"))
        self.assertNotIn("start_unconfirmed", out)
        self.assertIn("Opened an Orca terminal tab (not a chat) for app-cc2", st["notes_posted"][0][1])

    def test_a_window_moved_to_the_chat_view_after_the_start_is_still_confirmed_from_its_transcript(self):
        out, _, _ = self.run_dispatch((0, self.LISTED.replace("state=working", "state=idle")))
        self.assertEqual((out["state"], out["window"]), ("started", "app-cc2"))

    def test_a_window_the_live_list_does_not_show_is_start_unconfirmed_with_its_name_never_started(self):
        for listing in ((0, "none_live"), (0, "orca-cc5 LIFE-1 orca k 9 - state=idle"), (255, "")):
            out, st, _ = self.run_dispatch(listing)
            self.assertEqual(
                (out["state"], out["start_unconfirmed"], out["window"]), ("start_unconfirmed", "app-cc2", "app-cc2")
            )
            self.assertIs(out["delivered"], False)
            self.assertNotIn("started", out)
            self.assertIn("start_unconfirmed", st["notes_posted"][0][1])

    def test_a_window_listed_but_unreadable_or_on_another_ticket_is_start_unconfirmed(self):
        for listing in (
            "app-cc2 LIFE-987 orca idem-1 4242 - state=unreadable",
            "app-cc2 LIFE-1 orca idem-1 4242 - state=idle",
        ):
            out, _, _ = self.run_dispatch((0, listing))
            self.assertEqual(out["state"], "start_unconfirmed", listing)


class TimeoutChecked(unittest.TestCase):
    """The Mac's start call timed out: the live list is asked once for that dispatch key before any answer."""

    def run_dispatch(self, listing):
        ssh = Ssh({"list": listing})
        st = wired(ssh)
        real = ssh.__call__

        def slow_start(argv, **kwargs):
            if argv[-1].startswith("start"):
                ssh.calls.append((argv, kwargs))
                raise subprocess.TimeoutExpired(argv, 25)
            return real(argv, **kwargs)

        st["mac"] = A.make(ENV, run=slow_start)
        return dispatch(st, agent="claude", surface="orca"), st

    def test_a_window_that_opened_anyway_is_started_with_its_name(self):
        out, st = self.run_dispatch((0, "orca-cc1 LIFE-987 orca idem-1 48978 - state=finished"))
        self.assertEqual((out["state"], out["window"], out["answer"]), ("started", "orca-cc1", "started_new_window"))
        self.assertNotIn("start_failed", out)
        self.assertNotIn("start_item", out)

    def test_no_window_for_that_key_is_start_unconfirmed_never_nothing_is_running(self):
        for listing in ((0, "none_live"), (0, "orca-cc1 LIFE-987 orca other-key 48978 - state=idle"), (255, "")):
            out, st = self.run_dispatch(listing)
            self.assertEqual((out["state"], out["delivered"]), ("start_unconfirmed", False), listing)
            self.assertNotIn("start_item", out)
            self.assertEqual(out["answer"], "refused start_unconfirmed")
            self.assertIn("not confirmed", st["notes_posted"][0][1])
