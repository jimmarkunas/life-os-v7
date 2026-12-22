"""(synthetic): what a session's screen or transcript says about its state, as the Mac script reads it."""

import json
import os
import tempfile
import unittest

from lifeos.edge.agent_start.mac import agent_sessions as S

CODEX_DONE = [
    "• LIFE-1166 is Done. I posted the signed tables.",
    "  Worked for 14m 41s • 5:36 PM",
    "› Ask Codex to do anything",
    "  GPT-6-Luna medium · ~/Developer/LIFEOS/life-os-v7 · Read LIFE-1166 ticket",
]
CLAUDE_DONE = ["✻ Crunched for 1m 30s · done 3:50 PM", "❯", "  ⏵⏵ don't ask on"]

OWNER = {  # the module that holds each name a test replaces
    "REGISTRY": S.mac_base,
    "STATE": S.mac_base,
    "agents_json": S.mac_list,
    "claude_rows": S.mac_list,
    "project_of": S.mac_list,
    "project_of_path": S.mac_base,
    "process_cwd": S.mac_base,
    "is_vscode_claude_process": S.mac_base,
    "program_is_claude": S.mac_base,
    "pid_exists": S.mac_base,
    "run": S.mac_base,
    "sessions": S.mac_list,
    "slot_lock": S.mac_name,
    "started_of": S.mac_base,
    "state_of": S.mac_report,
    "subprocess": S.mac_wake,
    "time": S.mac_wake,
}


class Screen(unittest.TestCase):
    def test_a_turn_summary_above_an_empty_prompt_is_finished(self):
        self.assertEqual(S.screen_state(CODEX_DONE), "finished")
        self.assertEqual(S.screen_state(CLAUDE_DONE), "finished")

    def test_an_empty_prompt_with_no_summary_is_idle_and_esc_to_interrupt_is_working(self):
        self.assertEqual(S.screen_state(["some output", "❯", "status"]), "idle")
        self.assertEqual(
            S.screen_state(["• Working (12s • esc to interrupt)", "› Ask Codex to do anything"]), "working"
        )
        self.assertEqual(S.screen_state(["* Thinking... (esc to interrupt)", "❯"]), "working")

    def test_a_screen_that_shows_neither_is_unknown_not_a_guess(self):
        self.assertEqual(S.screen_state(["Allow this command? [y/n]"]), "unknown")
        self.assertEqual(S.screen_state([]), "unknown")


class Transcript(unittest.TestCase):
    def write(self, *entries):
        f = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
        f.write("\n".join(json.dumps(e) for e in entries) + "\n")
        f.close()
        return f.name

    def test_an_ended_turn_is_idle_and_an_unanswered_message_or_a_tool_call_is_working(self):
        ended = {
            "type": "assistant",
            "message": {"role": "assistant", "stop_reason": "end_turn", "content": [{"type": "text", "text": "done"}]},
        }
        tool = {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "stop_reason": "tool_use",
                "content": [{"type": "tool_use", "name": "Bash"}],
            },
        }
        asked = {"type": "user", "message": {"role": "user", "content": "do it"}}
        self.assertEqual(S.transcript_state(self.write(asked, ended)), "idle")
        self.assertEqual(S.transcript_state(self.write(ended, asked)), "working")
        self.assertEqual(S.transcript_state(self.write(asked, tool)), "working")
        self.assertEqual(S.transcript_state("/no/such/file"), "unknown")

    def test_working_only_while_the_transcript_is_still_being_written_and_an_interrupted_turn_is_idle(self):
        asked = {"type": "user", "message": {"role": "user", "content": "do it"}}
        stopped = {
            "type": "user",
            "message": {"role": "user", "content": [{"type": "text", "text": "[Request interrupted by user]"}]},
        }
        old = self.write(asked)
        past = os.path.getmtime(old) - S.STALE_SECONDS - 60
        os.utime(old, (past, past))
        self.assertEqual(
            S.transcript_state(old), "idle"
        )  # a turn that never ended and wrote nothing for ten minutes is not in progress
        self.assertEqual(S.transcript_state(self.write(asked)), "working")
        self.assertEqual(S.transcript_state(self.write(asked, stopped)), "idle")

    def test_local_command_records_after_an_ended_turn_are_skipped_for_state_and_last_line(self):
        ended = {
            "type": "assistant",
            "timestamp": "2026-12-15T19:20:00.000Z",
            "message": {"role": "assistant", "stop_reason": "end_turn", "content": [{"type": "text", "text": "Done."}]},
        }
        local = [
            {
                "type": "user",
                "timestamp": stamp,
                "isMeta": "<local-command-caveat>" in content,
                "message": {"role": "user", "content": content},
            }
            for stamp, content in (
                ("2026-12-15T19:21:00.000Z", "<local-command-caveat>Not a prompt</local-command-caveat>"),
                ("2026-12-15T19:21:01.000Z", "<command-name>/model</command-name><command-args>opus</command-args>"),
                ("2026-12-15T19:21:02.000Z", "<local-command-stdout>Set model</local-command-stdout>"),
            )
        ]
        path = self.write(ended, *local)

        self.assertEqual(S.transcript_state(path), "idle")
        self.assertEqual(S.mac_report.transcript_lines(path), (["Done."], "2026-12-15T19:20:00.000Z"))


SESSION = str(__import__("uuid").UUID(int=0x5E55))


class Restore(unittest.TestCase):
    """A VS Code restart: the named Claude window comes back with the same name and Concord line, and nobody types."""

    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.saved = {
            k: getattr(OWNER[k], k)
            for k in (
                "STATE",
                "REGISTRY",
                "agents_json",
                "claude_rows",
                "project_of",
                "project_of_path",
                "process_cwd",
                "is_vscode_claude_process",
                "program_is_claude",
                "started_of",
                "pid_exists",
                "run",
                "slot_lock",
            )
        }
        S.mac_base.STATE, S.mac_base.REGISTRY = self.home, os.path.join(self.home, "registered")
        os.makedirs(S.mac_base.REGISTRY)
        self.opened, self.listed = [], []
        self.native_cwds = {}
        S.mac_list.agents_json = lambda config_dir=None, require_complete=False: self.listed
        S.mac_base.process_cwd = lambda pid: self.native_cwds.get(str(pid))
        S.mac_base.project_of_path = lambda path: next(
            (project for project in ("life-os-v8", "life-os-v7") if project in str(path)), None
        )
        S.mac_base.is_vscode_claude_process = lambda pid: True
        S.mac_base.program_is_claude = lambda pid, program="claude": True
        S.mac_base.started_of = lambda pid: "Tue Dec 8 21:30:00 2026"
        S.mac_base.pid_exists = lambda pid: False
        S.mac_base.run = lambda argv, *a, **k: self.opened.append(argv) or ""
        S.mac_name.reattach = lambda: []
        S.mac_name.slot_lock = lambda: __import__("contextlib").nullcontext()

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(OWNER[k], k, v)

    def register(self, pid):
        with open(os.path.join(S.mac_base.REGISTRY, pid), "w") as f:
            f.write("vsc-cc1\nTue Dec 8 21:30:00 2026\nvscode\n")

    def native_session(self, pid, session, project="life-os-v8"):
        cwd = "/Users/jimmarkunas/Developer/LIFEOS/" + project
        self.native_cwds[str(pid)] = cwd
        return {"pid": int(pid), "sessionId": session, "cwd": cwd, "kind": "interactive", "startedAt": 1764286200000}

    def test_a_registered_window_is_remembered_then_comes_back_under_a_new_process_with_the_same_name(
        self,
    ):
        self.register("111")
        self.listed = [self.native_session(111, SESSION)]
        S.restore()
        self.assertTrue(os.path.exists(os.path.join(S.mac_base.STATE, "claude-slots", "vsc-cc1.json")))
        os.remove(os.path.join(S.mac_base.REGISTRY, "111"))  # the restart: the old process and its entry are gone
        self.listed = []
        self.assertIn(
            "waiting vsc-cc1 session_not_running", S.restore()
        )  # nothing proves the session: no link, a log line
        self.assertEqual(self.opened, [])
        self.listed = [self.native_session(222, SESSION)]  # the exact session is back under a new process
        self.assertIn("reattached vsc-cc1 222", S.restore())
        self.assertEqual(S.registered(), {"222": ("vsc-cc1", "vscode", False)})

    def test_nothing_is_reopened_while_vs_code_is_not_running_and_another_window_is_never_touched(self):
        self.register("111")
        self.listed = [self.native_session(111, SESSION)]
        S.restore()
        os.remove(os.path.join(S.mac_base.REGISTRY, "111"))
        self.listed = [self.native_session(333, "other-session")]
        result = S.restore()
        self.assertIn("waiting vsc-cc1 session_not_running", result)
        self.assertIn("waiting vsc-cc1 no_v8_candidate", result)
        self.assertEqual(self.opened, [])
        self.assertFalse(os.path.exists(os.path.join(S.mac_base.REGISTRY, "333")))

    def test_a_unique_unmarked_native_v8_session_updates_and_rebinds_its_durable_slot(self):
        self.register("111")
        self.listed = [self.native_session(111, SESSION)]
        self.assertEqual(S.mac_list.claude_rows(), [])  # the reopened session has no launch marker/transcript row
        S.restore()
        with open(os.path.join(S.mac_base.STATE, "claude-slots", "vsc-cc1.json")) as f:
            remembered = json.load(f)
        self.assertEqual(remembered["project"], "life-os-v8")
        self.assertEqual(remembered["session"], SESSION)
        os.remove(os.path.join(S.mac_base.REGISTRY, "111"))

        replacement = str(__import__("uuid").UUID(int=0x5E56))
        self.listed = [self.native_session(222, replacement)]

        self.assertIn("reattached vsc-cc1 222", S.restore())
        self.assertEqual(S.registered(), {"222": ("vsc-cc1", "vscode", False)})

    def test_v8_native_session_without_vscode_parent_never_rebinds(self):
        self.register("111")
        self.listed = [self.native_session(111, SESSION)]
        S.restore()
        os.remove(os.path.join(S.mac_base.REGISTRY, "111"))
        self.listed = [self.native_session(222, str(__import__("uuid").UUID(int=0x5E56)))]
        S.mac_base.is_vscode_claude_process = lambda pid: False

        result = S.restore()
        self.assertNotIn("reattached vsc-cc1 222", result)
        self.assertEqual(S.registered(), {})

    def test_a_durable_v8_slot_never_rebinds_to_a_v7_process(self):
        self.register("111")
        self.listed = [self.native_session(111, SESSION)]
        S.restore()
        os.remove(os.path.join(S.mac_base.REGISTRY, "111"))
        self.listed = [self.native_session(222, str(__import__("uuid").UUID(int=0x5E56)), "life-os-v7")]

        self.assertNotIn("reattached vsc-cc1 222", S.restore())
        self.assertEqual(S.registered(), {})

    def test_v8_rebind_refuses_multiple_candidate_processes(self):
        self.register("111")
        self.listed = [self.native_session(111, SESSION)]
        S.restore()
        os.remove(os.path.join(S.mac_base.REGISTRY, "111"))
        self.listed = [
            self.native_session(pid, str(__import__("uuid").UUID(int=value)))
            for pid, value in ((222, 0x5E56), (333, 0x5E57))
        ]

        result = S.restore()
        self.assertIn("waiting vsc-cc1 ambiguous_project_binding", result)
        self.assertEqual(S.registered(), {})

    def test_v8_rebind_refuses_a_process_without_a_current_start_time(self):
        self.register("111")
        self.listed = [self.native_session(111, SESSION)]
        S.restore()
        os.remove(os.path.join(S.mac_base.REGISTRY, "111"))
        S.mac_base.started_of = lambda pid: None if str(pid) == "222" else "Tue Dec 8 21:30:00 2026"
        self.listed = [self.native_session(222, str(__import__("uuid").UUID(int=0x5E56)))]

        result = S.restore()
        self.assertIn("waiting vsc-cc1 no_v8_candidate", result)
        self.assertEqual(S.registered(), {})

    def test_v8_rebind_refuses_while_the_recorded_process_start_is_still_live(self):
        self.register("111")
        self.listed = [self.native_session(111, SESSION)]
        S.restore()
        os.remove(os.path.join(S.mac_base.REGISTRY, "111"))
        S.mac_base.pid_exists = lambda pid: str(pid) == "111"
        self.listed = [self.native_session(222, str(__import__("uuid").UUID(int=0x5E56)))]

        result = S.restore()
        self.assertNotIn("reattached vsc-cc1 222", result)
        self.assertEqual(S.registered(), {})

    def test_v8_rebind_refuses_when_native_session_listing_is_incomplete(self):
        self.register("111")
        self.listed = [self.native_session(111, SESSION)]
        S.restore()
        os.remove(os.path.join(S.mac_base.REGISTRY, "111"))
        self.listed = [self.native_session(222, str(__import__("uuid").UUID(int=0x5E56)))]
        S.mac_list.agents_json = lambda config_dir=None, require_complete=False: None

        self.assertIn("restore unreadable", S.restore())
        self.assertEqual(S.registered(), {})

    def test_v8_rebind_refuses_duplicate_durable_slots_for_one_process(self):
        self.register("111")
        self.listed = [self.native_session(111, SESSION)]
        S.restore()
        os.remove(os.path.join(S.mac_base.REGISTRY, "111"))
        folder = os.path.join(S.mac_base.STATE, "claude-slots")
        with open(os.path.join(folder, "vsc-cc2.json"), "w") as f:
            json.dump(
                {
                    "agent": "vsc-cc2",
                    "session": str(__import__("uuid").UUID(int=0x5E57)),
                    "surface": "vscode",
                    "project": "life-os-v8",
                    "pid": "110",
                    "process_started": "Tue Dec 8 21:30:00 2026",
                },
                f,
            )
        self.listed = [self.native_session(222, str(__import__("uuid").UUID(int=0x5E56)))]

        result = S.restore()
        self.assertIn("waiting vsc-cc1 ambiguous_project_binding", result)
        self.assertIn("waiting vsc-cc2 ambiguous_project_binding", result)
        self.assertEqual(S.registered(), {})


class CodexRestore(unittest.TestCase):
    THREAD = str(__import__("uuid").UUID(int=0x5E58))

    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.saved = {
            "STATE": S.mac_base.STATE,
            "CODEX": S.mac_base.CODEX,
            "project_of_path": S.mac_base.project_of_path,
            "codex_ipc": S.mac_wake.codex_ipc,
            "ipc_open": S.mac_wake.ipc_open,
            "thread_owner": S.mac_wake.thread_owner,
            "codex_rollout": S.mac_list.codex_rollout,
        }
        S.mac_base.STATE = self.home
        S.mac_base.CODEX = os.path.join(self.home, ".codex")
        S.mac_base.project_of_path = lambda path: "life-os-v8"
        S.mac_wake.codex_ipc = lambda: "native-codex-socket"
        S.mac_wake.ipc_open = lambda path: type("Socket", (), {"close": lambda self: None})()
        S.mac_wake.thread_owner = lambda sock, thread: thread
        S.mac_list.codex_rollout = lambda thread: os.path.join(self.home, thread + ".jsonl")
        with open(S.mac_list.codex_rollout(self.THREAD), "w") as f:
            f.write(json.dumps({"payload": {"cwd": "/v8"}}) + "\n")

    def tearDown(self):
        for key, value in self.saved.items():
            setattr(
                S.mac_base
                if key in ("STATE", "CODEX", "project_of_path")
                else S.mac_wake
                if key in ("codex_ipc", "ipc_open", "thread_owner")
                else S.mac_list,
                key,
                value,
            )

    def record(self, thread, agent):
        folder = os.path.join(S.mac_base.STATE, "vscode-codex")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, thread + ".json"), "w") as f:
            json.dump({"agent": agent, "ticket": "LOS8-17", "key": "k1", "thread": thread, "started": 1.0}, f)

    def test_a_resumed_codex_thread_recovers_its_existing_name_only_from_native_thread_ownership(self):
        self.record(self.THREAD, "vsc-cx1")

        rows = S.mac_list.vscode_threads()
        self.assertEqual([(row["agent"], row["thread"]) for row in rows], [("vsc-cx1", self.THREAD)])
        self.assertEqual(S.mac_list.project_of(rows[0]), "life-os-v8")

    def test_a_duplicate_open_codex_thread_binding_is_not_listed(self):
        self.record(self.THREAD, "vsc-cx1")
        second = str(__import__("uuid").UUID(int=0x5E59))
        self.record(second, "vsc-cx1")
        with open(S.mac_list.codex_rollout(second), "w") as f:
            f.write(json.dumps({"payload": {"cwd": "/v8"}}) + "\n")

        self.assertEqual(S.mac_list.vscode_threads(), [])


class NativeClaudeOwner(unittest.TestCase):
    def setUp(self):
        self.saved_run = S.mac_base.run
        self.saved_program_check = S.mac_base.program_is_claude
        S.mac_base.program_is_claude = lambda pid, program="claude": str(pid) == "111"
        self.commands = {
            ("ppid", "111"): "222",
            (
                "command",
                "222",
            ): "/Applications/Visual Studio Code.app/Contents/Frameworks/Code Helper (Plugin).app/Contents/MacOS/Code Helper (Plugin)",
            ("ppid", "222"): "333",
            ("command", "333"): "/Applications/Visual Studio Code.app/Contents/MacOS/Electron",
            ("ppid", "333"): "1",
        }
        S.mac_base.run = lambda argv: self.commands.get((argv[2].removesuffix("="), argv[-1]))

    def tearDown(self):
        S.mac_base.run = self.saved_run
        S.mac_base.program_is_claude = self.saved_program_check

    def test_native_claude_process_must_descend_from_vscode_plugin_host(self):
        self.assertTrue(S.mac_base.is_vscode_claude_process("111"))
        self.commands[("command", "222")] = "/Applications/Other.app/Contents/Frameworks/Code Helper (Plugin)"
        self.assertFalse(S.mac_base.is_vscode_claude_process("111"))


class LostName(unittest.TestCase):
    """An open window that lost its registry entry (its name was freed for a slot, or `ps` failed once) gets its last name and Concord line back with nobody typing."""

    BEGAN = "Tue Dec 8 21:30:00 2026"

    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.saved = {
            k: getattr(OWNER[k], k)
            for k in (
                "STATE",
                "REGISTRY",
                "agents_json",
                "started_of",
                "run",
                "slot_lock",
                "pid_exists",
            )
        }
        S.mac_base.STATE, S.mac_base.REGISTRY = self.home, os.path.join(self.home, "registered")
        os.makedirs(S.mac_base.REGISTRY)
        self.began = {"98493": self.BEGAN}
        S.mac_list.agents_json = lambda config_dir=None, require_complete=False: []
        S.mac_base.started_of = lambda pid: self.began.get(str(pid))
        S.mac_base.run = lambda argv, *a, **k: ""
        S.mac_name.slot_lock = lambda: __import__("contextlib").nullcontext()

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(OWNER[k], k, v)

    def entry(self, pid="98493", agent="app-cc1", folder="registered"):
        os.makedirs(os.path.join(self.home, folder), exist_ok=True)
        with open(os.path.join(self.home, folder, pid), "w") as f:
            f.write(f"{agent}\n{self.BEGAN}\nclaude-app\n")

    def test_a_ps_that_answers_nothing_never_deletes_a_live_entry(self):
        self.entry()
        S.mac_base.pid_exists = lambda pid: True  # the process runs; only `ps` answered nothing
        self.began.clear()  # ps failed or timed out once
        self.assertEqual(S.registered(), {})
        self.assertTrue(
            os.path.exists(os.path.join(S.mac_base.REGISTRY, "98493"))
        )  # kept, so the next pass lists it again
        self.began["98493"] = self.BEGAN
        self.assertEqual(S.registered(), {"98493": ("app-cc1", "claude-app", False)})

    def test_an_entry_whose_process_no_longer_exists_is_forgotten_even_when_ps_answers_nothing(self):
        self.entry()
        S.mac_base.pid_exists = lambda pid: False
        self.began.clear()
        self.assertEqual(S.registered(), {})
        self.assertFalse(os.path.exists(os.path.join(S.mac_base.REGISTRY, "98493")))

    def test_a_process_that_really_ended_is_still_forgotten(self):
        self.entry()
        self.began["98493"] = "Tue Dec 8 22:00:00 2026"  # same pid, another process
        self.assertEqual(S.registered(), {})
        self.assertFalse(os.path.exists(os.path.join(S.mac_base.REGISTRY, "98493")))

    def test_a_freed_name_of_an_open_window_comes_back_on_the_next_sweep(self):
        self.entry(
            folder="registered-retired"
        )  # what the slot rollover leaves behind: the window is open, its name is not
        self.assertEqual(S.registered(), {})
        self.assertEqual(S.restore(), "reattached app-cc1 98493")
        self.assertEqual(S.registered(), {"98493": ("app-cc1", "claude-app", False)})
        self.assertEqual(S.restore(), "restore nothing_to_do")

    def test_a_closed_window_and_a_taken_name_stay_where_they_are(self):
        self.entry(folder="registered-retired")
        self.began.clear()  # the window is gone
        self.assertEqual(S.mac_name.reattach(), [])
        self.began["98493"] = self.BEGAN
        self.entry("555", "app-cc1")  # another live window holds the name
        self.began["555"] = self.BEGAN
        self.assertEqual(S.mac_name.reattach(), [])

    def test_a_dispatch_to_an_open_window_without_a_name_is_unregistered_never_not_live(self):
        self.entry(folder="registered-retired")
        self.assertEqual(S.unregistered("app-cc1"), ("unregistered app-cc1 98493", 0))
        self.assertEqual(S.unregistered("app-cc2"), ("none", 1))


class Holds(unittest.TestCase):
    """A message for a window that is mid-turn is kept on the Mac and delivered at its next idle moment, or ends `failed` with a reason; it is never dropped."""

    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.saved = {k: getattr(OWNER[k], k) for k in ("STATE", "sessions", "state_of", "time", "subprocess")}
        S.mac_base.STATE = self.home
        self.rows = []
        self.working = True
        self.ran = []
        self.answer = (0, "delivered app-cc1 claude-app 98493 socket confirmed")
        S.mac_list.sessions = lambda: (self.rows, False)
        S.mac_report.state_of = lambda row: "working" if self.working else "idle"

        class Fake:
            @staticmethod
            def run(argv, input=None, env=None, **k):
                outer.ran.append((env["SSH_ORIGINAL_COMMAND"], input))
                return type("R", (), {"returncode": outer.answer[0], "stdout": outer.answer[1] + "\n"})()

            SubprocessError = S.mac_wake.subprocess.SubprocessError

        outer = self
        S.mac_wake.subprocess = Fake

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(OWNER[k], k, v)

    def row(self, agent, surface, pid):
        self.rows[:] = [{"agent": agent, "id": pid, "surface": surface, "ticket": "LIFE-1291", "key": "k"}]

    def test_a_claude_app_window_gets_the_held_message_at_idle_and_only_then(self):
        self.row("app-cc1", "claude-app", "98493")
        self.assertEqual(S.hold("app-cc1", "LIFE-1291", "key-a", "", "98493", "do it"), ("held key-a", 0))
        self.assertEqual(
            S.hold("app-cc1", "LIFE-1291", "key-a", "", "98493", "again"), ("held key-a", 0)
        )  # a retry holds nothing twice
        self.assertEqual(S.deliver_holds(), [])  # still mid-turn: nothing typed
        self.assertEqual(self.ran, [])
        self.working = False
        self.assertEqual(S.deliver_holds(), ["delivered key-a"])
        self.assertEqual(self.ran, [("start app-cc1 LIFE-1291 key-a 98493", "do it")])
        self.assertEqual(S.hold_read("key-a")["status"], "delivered")
        self.assertEqual(S.deliver_holds(), [])  # once

    def test_a_vs_code_window_gets_the_held_message_at_idle(self):
        self.row("vsc-cx1", "vscode", "94796567")
        self.answer = (0, "delivered vsc-cx1 vscode 94796567 ipc confirmed")
        S.hold("vsc-cx1", "LIFE-1270", "key-b", "vscode", "94796567", "task")
        self.working = False
        self.assertEqual(S.deliver_holds(), ["delivered key-b"])
        self.assertEqual(self.ran, [("start vsc-cx1 LIFE-1270 key-b vscode 94796567", "task")])

    def test_a_hold_that_cannot_be_delivered_ends_failed_with_the_reason(self):
        self.row("app-cc1", "claude-app", "98493")
        S.hold("app-cc1", "LIFE-1291", "key-c", "", "98493", "x")
        self.working = False
        self.answer = (16, "refused window_not_promptable")
        self.assertEqual(S.deliver_holds(), ["failed key-c window_not_promptable"])
        rec = S.hold_read("key-c")
        self.assertEqual((rec["status"], rec["reason"], rec["text"]), ("failed", "window_not_promptable", ""))

    def test_a_window_that_never_goes_idle_or_never_comes_back_ends_failed_after_the_wait(self):
        self.row("app-cc1", "claude-app", "98493")
        S.hold("app-cc1", "LIFE-1291", "key-d", "", "98493", "x")
        S.hold("app-cc1", "LIFE-1291", "key-e", "", "55555", "y")
        for key in ("key-d", "key-e"):
            rec = S.hold_read(key)
            rec["created"] -= S.HOLD_LIFE + 1
            S.hold_write(rec)
        self.assertEqual(sorted(S.deliver_holds()), ["failed key-d held_timeout", "failed key-e not_live"])

    def test_a_busy_refusal_keeps_it_held_and_the_record_survives_a_restart(self):
        self.row("app-cc1", "claude-app", "98493")
        S.hold("app-cc1", "LIFE-1291", "key-f", "", "98493", "x")
        self.working = False
        self.answer = (17, "refused window_busy")
        self.assertEqual(S.deliver_holds(), [])
        self.assertEqual(S.hold_read("key-f")["status"], "held")  # on disk, not in a thread
