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
        default = (0, "started app-cc2 orca")
        if words[0] == "list" and "list" not in self.answers and self.began:
            # a window the Mac just started is on its live list, readable (the dispatch confirms a start there)
            said = self.answers.get("start", default)[1].split()
            default = (0, f"{said[1]} {self.began[2]} orca {self.began[3]} 4242 Nov 29, 05:00 AM CT state=working")
        answer = self.answers.get(words[0], default)
        code, out = answer[:2]
        err = answer[2] if len(answer) > 2 else ""
        return subprocess.CompletedProcess(argv, code, out.encode(), err.encode())


def wired(ssh, **extra):
    notes = []
    st = {**state(Gate(data=OFFLINE), notes=notes, **extra), "sleep": lambda seconds: None}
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
        self.assertEqual(argv[-3:], ["@".join(("someone", "100.64.0.9")), "v1", "start claude LIFE-987 idem-1 orca"])
        for needed in (
            "BatchMode=yes",
            "StrictHostKeyChecking=yes",
            "UserKnownHostsFile=/etc/example/known_hosts",
            "IdentitiesOnly=yes",
        ):
            self.assertIn(needed, argv)
        self.assertEqual(argv[argv.index("-i") + 1], "/run/credentials/x/agent_start_key")
        self.assertTrue(kwargs["input"].startswith(b"TOOL ORDER"))  # the tier order goes before the task
        self.assertIn(b"Please do the test.", kwargs["input"])
        self.assertTrue(kwargs["input"].endswith(b"Please do the test."))
        self.assertNotIn(b"Canon citations", kwargs["input"])
        self.assertNotIn("shell", kwargs)

    def test_no_surface_named_sends_none_so_the_mac_applies_the_default(self):
        ssh = Ssh()
        dispatch(wired(ssh))
        self.assertEqual(
            [c[0][-1] for c in ssh.calls if c[0][-1].startswith("start")], ["start app-cc2 LIFE-987 idem-1"]
        )

    def test_an_attended_start_says_waiting_for_jim_with_the_app_and_posts_no_ticket_line(self):
        ssh = Ssh(
            {"start": (0, "waiting_for_jim app-cc2 claude-app Claude app: confirm the folder dialog, then press Enter")}
        )
        st = wired(ssh)
        out = dispatch(st)
        self.assertEqual(out["waiting_for_jim"], "Claude app: confirm the folder dialog, then press Enter")
        self.assertEqual((out["surface"], "ticket_line" in out), ("claude-app", False))
        self.assertNotIn("started", out)
        self.assertEqual(len(st["inbox"]["client"].rows), 0)
        self.assertEqual(st["notes_posted"], [])

    def test_a_program_start_in_vs_code_is_refused_and_the_mac_is_never_asked(self):
        for program in ("claude", "codex"):
            ssh = Ssh({"start": (0, "waiting_for_jim vsc-cx2 vscode VS Code: never reached")})
            with self.assertRaises(O.OrchestratorError) as raised:
                dispatch(wired(ssh), agent=program, surface="vscode")
            self.assertEqual(raised.exception.reason, "vscode_new_window_refused")
            self.assertEqual(ssh.calls, [])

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
        self.assertEqual(st["notes_posted"], [])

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

    def test_a_read_retries_one_ssh_failure_and_recovers(self):
        class Once:
            calls = 0
            argvs = []

            def __call__(self, argv, **_kwargs):
                self.calls += 1
                self.argvs.append(argv)
                if self.calls == 1:
                    return subprocess.CompletedProcess(argv, 255, b"", b"")
                return subprocess.CompletedProcess(argv, 0, b"none_live", b"")

        ssh, delays = Once(), []
        mac = A.make(ENV, run=ssh, sleep=delays.append, now=lambda: "Dec 27 1:00 AM CT")
        self.assertEqual(mac.sessions()["sessions"], [])
        self.assertEqual((ssh.calls, delays), (2, [0.2]))
        self.assertIn("ConnectTimeout=4", ssh.argvs[0])

    def test_a_read_reports_the_first_offline_time_after_one_retry(self):
        class Offline:
            calls = 0

            def __call__(self, argv, **_kwargs):
                self.calls += 1
                return subprocess.CompletedProcess(
                    argv, 255, b"", b"ssh: connect to host example port 22: Operation timed out"
                )

        ssh, delays = Offline(), []
        mac = A.make(ENV, run=ssh, sleep=delays.append, now=lambda: "Dec 27 1:00 AM CT")
        self.assertEqual(mac.sessions(), {"error": "Mac offline since Dec 27 1:00 AM CT"})
        self.assertEqual((ssh.calls, delays), (2, [0.2]))

    def test_a_retry_uses_only_the_remaining_shared_budget(self):
        elapsed, timeouts = [0.0], []

        class SlowFirstAttempt:
            def __call__(self, argv, **kwargs):
                timeouts.append(kwargs["timeout"])
                if len(timeouts) == 1:
                    elapsed[0] += 5.5
                    return subprocess.CompletedProcess(argv, 255, b"", b"Connection reset by peer")
                return subprocess.CompletedProcess(argv, 0, b"none_live", b"")

        def advance(seconds):
            elapsed[0] += seconds

        ssh = SlowFirstAttempt()
        mac = A.make(ENV, run=ssh, sleep=advance, monotonic=lambda: elapsed[0])
        self.assertEqual(mac.sessions()["sessions"], [])
        self.assertEqual(len(timeouts), 2)
        self.assertLessEqual(timeouts[1], 3.8)

    def test_a_timed_out_read_gets_one_retry_inside_the_shared_budget(self):
        elapsed, timeouts = [0.0], []

        class TimeoutThenSuccess:
            def __call__(self, argv, **kwargs):
                timeouts.append(kwargs["timeout"])
                if len(timeouts) == 1:
                    elapsed[0] += kwargs["timeout"]
                    raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
                return subprocess.CompletedProcess(argv, 0, b"none_live", b"")

        ssh, delays = TimeoutThenSuccess(), []

        def advance(seconds):
            delays.append(seconds)
            elapsed[0] += seconds

        mac = A.make(ENV, run=ssh, sleep=advance, monotonic=lambda: elapsed[0])
        self.assertEqual(mac.sessions()["sessions"], [])
        self.assertEqual((len(timeouts), delays), (2, [0.2]))
        self.assertLessEqual(sum(timeouts) + sum(delays), 9.5)

    def test_a_dispatch_is_never_retried_after_ssh_failure(self):
        class Offline:
            calls = 0

            def __call__(self, argv, **_kwargs):
                self.calls += 1
                return subprocess.CompletedProcess(
                    argv, 255, b"", b"ssh: connect to host example port 22: Operation timed out"
                )

        ssh = Offline()
        mac = A.make(ENV, run=ssh, now=lambda: "Dec 27 1:00 AM CT")
        result = mac.start("claude", "LIFE-987", "dispatch-key", "test task")
        self.assertEqual(result, {"state": "failed", "reason": "Mac offline since Dec 27 1:00 AM CT"})
        self.assertEqual(ssh.calls, 1)

    def test_non_network_ssh_failure_is_not_called_offline_and_a_lost_write_is_uncertain(self):
        for message, expected, code in (
            (b"Permission denied (publickey)", "ssh_failed", 255),
            (b"client_loop: send disconnect: Broken pipe", "delivery_unknown", 255),
            (b"zsh: no such file or directory: start-agent", "mac_connector_stopped", 127),
        ):

            class FailedWrite:
                calls = 0

                def __call__(self, argv, message=message, code=code, **_kwargs):
                    self.calls += 1
                    return subprocess.CompletedProcess(argv, code, b"", message)

            ssh = FailedWrite()
            mac = A.make(ENV, run=ssh)
            self.assertEqual(
                mac.start("claude", "LIFE-987", "dispatch-key", "test task"),
                {"state": "failed", "reason": expected},
            )
            self.assertEqual(ssh.calls, 1)
        said = O._say({"answer": "refused mac_connector_stopped", "ticket": "LIFE-987"})
        self.assertIn("the Mac is on, but its LIFE OS connector is not running", said)

    def test_network_error_reaches_the_dispatch_answer_without_truncating_its_timestamp(self):
        class Offline:
            calls = 0

            def __call__(self, argv, **_kwargs):
                self.calls += 1
                return subprocess.CompletedProcess(
                    argv, 255, b"", b"ssh: connect to host example port 22: Operation timed out"
                )

        expected = "Mac offline since Dec 27 2026, 2:30 AM CT"
        ssh = Offline()
        st = wired(ssh)
        st["mac"] = A.make(ENV, run=ssh, now=lambda: "Dec 27 2026, 2:30 AM CT")
        out = dispatch(st)
        self.assertEqual(out["start_failed"], expected)

    def test_without_a_placed_mac_it_is_the_inbox_item_only(self):
        st = wired(Ssh())
        st["mac"] = None
        self.assertEqual(dispatch(st)["start_item"], "created")

    def test_an_unreleased_ticket_an_unknown_agent_or_surface_never_reaches_ssh(self):
        ssh = Ssh()
        with self.assertRaises(O.OrchestratorError) as raised:
            dispatch(wired(ssh, ticket="To Do"))
        self.assertEqual(raised.exception.reason, "ticket_not_released")
        for over in ({"agent": "Root; ls"}, {"surface": "terminal"}, {"surface": "Orca; ls"}):
            with self.assertRaises(O.OrchestratorError):
                dispatch(wired(ssh), **over)
        self.assertEqual(ssh.calls, [])
        mac = A.make(ENV, run=ssh)
        self.assertEqual(mac.start("Root; ls", "LIFE-1", "k", "t")["reason"], "invalid_argument")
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
            self.assertNotIn("ticket_line", out)
            self.assertEqual(st["notes_posted"], [])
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
        for old in ("Claude", "ORCA-CC1", "a b", "x;ls", ""):
            self.assertEqual(mac.start(old, "LIFE-1", "k", "t")["reason"], "invalid_argument", old)
        for old in ("Claude", "ORCA-CC1", "a b", "x;ls"):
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

    def test_a_ticket_another_agent_holds_names_that_agent_and_leaves_no_inbox_item(self):
        for agent in ("app-cc2", "claude"):
            out = dispatch(wired(Ssh({"start": (19, "refused ticket_busy vsc-cx1")})), agent=agent)
            self.assertEqual((out["answer"], out["held_by"]), ("refused ticket_busy", "vsc-cx1"))
            self.assertEqual(
                out["say"], "Ticket LIFE-987 is held by VSC-CX1; wait for its answer or use another ticket."
            )
            self.assertNotIn("start_item", out)

    def test_nothing_running_and_a_partly_unreadable_list_are_said_plainly(self):
        self.assertEqual(self.run_op("agent_sessions", Ssh({"list": (0, "none_live")}))["sessions"], [])
        out = self.run_op("agent_sessions", Ssh({"list": (10, ROW)}))
        self.assertTrue(out["partial"])
        with self.assertRaises(O.OrchestratorError) as raised:
            self.run_op(
                "agent_sessions",
                Ssh({"list": (255, "", "ssh: connect to host example port 22: Operation timed out")}),
            )
        self.assertRegex(raised.exception.reason, r"^Mac offline since .+ CT$")

    def test_each_request_names_its_version_and_a_mac_that_speaks_another_is_said_plainly(self):
        ssh = Ssh({w: (18, "refused contract 2") for w in ("list", "start", "status", "reply", "cancel")})
        mac = wired(ssh)["mac"]
        for said in (mac.sessions(), mac.status("app-cc2"), mac.reply("app-cc2", "k"), mac.cancel("app-cc2")):
            self.assertEqual(said, {"error": "contract_mismatch"})
        began = mac.start("app-cc2", "LIFE-1", "k", "go")
        self.assertEqual(began, {"state": "failed", "reason": "contract_mismatch"})
        self.assertEqual({c[0][-2] for c in ssh.calls}, {"v" + A.CONTRACT})

    def test_a_list_line_that_cannot_be_read_makes_the_list_partial(self):
        self.assertTrue(self.run_op("agent_sessions", Ssh({"list": (0, ROW + "\nsomething new")}))["partial"])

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
            self.assertNotIn("ticket_line", out)
            self.assertEqual(st["notes_posted"], [])
            self.assertIn("cancel app-cc2", [c[0][-1] for c in ssh.calls])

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
            for agent in ("claude", "codex", "claude-code", "chatgpt", "ORCA-CC1", "Bad Label!"):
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
        self.assertEqual(st["notes_posted"], [])

    def test_an_idle_receiver_without_its_own_comment_is_not_confirmed(self):
        out, _, _ = self.run_dispatch((0, self.LISTED.replace("state=working", "state=idle")))
        self.assertEqual(
            (out["state"], out["window"], out["answer"]), ("start_unconfirmed", "app-cc2", "refused start_unconfirmed")
        )
        self.assertIn("APP-CC2 may have the task", out["say"])

    def test_a_window_the_live_list_does_not_show_is_start_unconfirmed_with_its_name_never_started(self):
        for listing in ((0, "none_live"), (0, "orca-cc5 LIFE-1 orca k 9 - state=idle"), (255, "")):
            out, st, _ = self.run_dispatch(listing)
            self.assertEqual(
                (out["state"], out["start_unconfirmed"], out["window"]), ("start_unconfirmed", "app-cc2", "app-cc2")
            )
            self.assertIs(out["delivered"], False)
            self.assertNotIn("started", out)
            self.assertEqual(st["notes_posted"], [])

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
        out, st = self.run_dispatch((0, "orca-cc1 LIFE-987 orca idem-1 48978 - state=working"))
        self.assertEqual((out["state"], out["window"], out["answer"]), ("started", "orca-cc1", "started_new_window"))
        self.assertNotIn("start_failed", out)
        self.assertNotIn("start_item", out)

    def test_no_window_for_that_key_is_start_unconfirmed_never_nothing_is_running(self):
        for listing in ((0, "none_live"), (0, "orca-cc1 LIFE-987 orca other-key 48978 - state=idle"), (255, "")):
            out, st = self.run_dispatch(listing)
            self.assertEqual((out["state"], out["delivered"]), ("start_unconfirmed", False), listing)
            self.assertNotIn("start_item", out)
            self.assertEqual((out["answer"], "Check agent_sessions" in out["say"]), ("refused start_unconfirmed", True))
        self.assertEqual(st["notes_posted"], [])


class AppChatPlace(unittest.TestCase):
    """Live Dec 27: a dispatch for a new Claude app chat landed in APP-CC1 and was said to be rerouted for `no_checkout`."""

    def test_a_program_taken_by_a_window_is_no_reroute_and_an_app_chat_has_its_layout_place(self):
        out = {}
        self.assertEqual(O._rerouted("claude", {"agent": "app-cc1", "id": "7"}, out), ("app-cc1", "7"))
        self.assertEqual(out, {"window": "app-cc1"})
        out = {}
        O._rerouted("vsc-cc1", {"agent": "vsc-cc2", "id": "8"}, out)
        self.assertEqual(out["reroute_why"], "not_given")  # the Mac gave no reason, so none is made up
        line = "app-cc1 - claude-app registered 65829 Thu_Dec_24 UTC state=on_screen project=life-os-v8 seen=2026-12-27T08:20:00Z"
        row = A._row(A.LINE.match(line))
        self.assertEqual((row["screen"], row["seen"]), ("on_screen", "2026-12-27T08:20:00Z"))
        self.assertEqual(O._watch(dict(row, screen="hidden"), {}, {"gateway": lambda *a: {}})["state"], "hidden")

    def test_an_app_chat_restart_needs_jims_words_and_comment_and_a_working_chat_is_refused(self):
        said = []

        class Mac:
            def cancel(self, agent, window=None, jim_asked=False):
                said.append((agent, window, jim_asked))
                return {"state": "not_cancellable", "reason": "window_busy"}

        st = {"mac": Mac()}
        with self.assertRaises(O.OrchestratorError):
            O._session_ops("agent_cancel", {"agent": "app-cc1", "jim_asked": "restart them"}, st)
        out = O._session_ops(
            "agent_cancel", {"agent": "app-cc1", "jim_asked": "restart both app chats", "jira_comment": "19700"}, st
        )
        self.assertEqual(
            (said, out["reason"], out["jira_comment"]), ([("app-cc1", None, True)], "window_busy", "19700")
        )
