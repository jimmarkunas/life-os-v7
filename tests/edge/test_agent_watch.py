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


SESSION = str(__import__("uuid").UUID(int=0x5E55))


class Restore(unittest.TestCase):
    """A VS Code restart: the named Claude window comes back with the same name and Concord line, and nobody types."""

    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.saved = {
            k: getattr(S, k)
            for k in ("STATE", "REGISTRY", "agents_json", "started_of", "run", "slot_lock", "vscode_running")
        }
        S.STATE, S.REGISTRY = self.home, os.path.join(self.home, "registered")
        os.makedirs(S.REGISTRY)
        self.opened, self.listed = [], []
        S.agents_json = lambda config_dir=None: self.listed
        S.started_of = lambda pid: "Tue Dec 8 21:30:00 2026"
        S.run = lambda argv, *a, **k: self.opened.append(argv) or ""
        S.vscode_running = lambda: True
        S.reattach = lambda: []
        S.slot_lock = lambda: __import__("contextlib").nullcontext()

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(S, k, v)

    def register(self, pid):
        with open(os.path.join(S.REGISTRY, pid), "w") as f:
            f.write("vsc-cc1\nTue Dec 8 21:30:00 2026\nvscode\nconcord claude-code:85373b09\n")

    def test_a_registered_window_is_remembered_then_comes_back_under_a_new_process_with_the_same_name_and_concord_line(
        self,
    ):
        self.register("111")
        self.listed = [{"pid": 111, "sessionId": SESSION}]
        S.restore()
        self.assertTrue(os.path.exists(os.path.join(S.STATE, "claude-slots", "vsc-cc1.json")))
        os.remove(os.path.join(S.REGISTRY, "111"))  # the restart: the old process and its entry are gone
        self.listed = []
        self.assertIn(
            "waiting vsc-cc1 session_not_running", S.restore()
        )  # nothing proves the session: no link, a log line
        self.assertEqual(self.opened, [])
        self.listed = [{"pid": 222, "sessionId": SESSION}]  # the exact session is back under a new process
        self.assertIn("reattached vsc-cc1 222", S.restore())
        self.assertEqual(S.registered(), {"222": ("vsc-cc1", "vscode", False)})
        self.assertIn("concord claude-code:85373b09", open(os.path.join(S.REGISTRY, "222")).read())

    def test_a_closed_codex_thread_is_reopened_by_its_own_link_only_when_proven_closed_and_once_a_minute(self):
        thread = str(__import__("uuid").UUID(int=0xC0DE))
        os.makedirs(os.path.join(S.STATE, "vscode-slots"))
        open(os.path.join(S.STATE, "vscode-slots", "vsc-cx1.json"), "w").write(
            json.dumps({"agent": "vsc-cx1", "thread": thread})
        )
        S.sessions = lambda: ([], False)
        S.codex_rollout = lambda thread: "/rollout"
        S.ipc_answers = lambda: False
        self.assertIn("waiting vsc-cx1 codex_owner_discovery_silent", S.restore())
        self.assertEqual(self.opened, [])
        S.ipc_answers = lambda: True
        self.assertIn("reopened vsc-cx1", S.restore())
        self.assertEqual(self.opened, [[S.OPEN, "vscode://openai.chatgpt/local/" + thread]])
        S.restore()
        self.assertEqual(len(self.opened), 1)  # not again within a minute

    def test_nothing_is_reopened_while_vs_code_is_not_running_and_another_window_is_never_touched(self):
        self.register("111")
        self.listed = [{"pid": 111, "sessionId": SESSION}]
        S.restore()
        os.remove(os.path.join(S.REGISTRY, "111"))
        self.listed = [{"pid": 333, "sessionId": "other-session"}]
        S.vscode_running = lambda: False
        self.assertEqual(S.restore(), "waiting vsc-cc1 session_not_running")
        self.assertEqual(self.opened, [])
        self.assertFalse(os.path.exists(os.path.join(S.REGISTRY, "333")))

    def test_free_name_refuses_a_fixed_named_window_unless_a_fresh_chat_asked_for_the_slot(self):
        row = {"agent": "vsc-cx1", "id": "9", "thread": "t", "registered": True, "surface": "vscode"}
        S.sessions = lambda: ([row], False)
        S.state_of = lambda r: "idle"
        S.wanted_slots = lambda: []
        self.assertEqual(S.free_name("vsc-cx1", "9"), ("refused fixed_slot vsc-cx1", 16))
        other = {**row, "agent": "vsc-cx3"}
        S.sessions = lambda: ([other], False)
        self.assertNotEqual(
            S.free_name("vsc-cx3", "9")[0], "refused fixed_slot vsc-cx3"
        )  # only the fixed names are held back

    def test_a_codex_name_that_is_unlisted_after_a_reopen_comes_back_once_from_retired(self):
        thread = str(__import__("uuid").UUID(int=0xC0DE))
        retired = os.path.join(S.STATE, S.VSCODE_THREADS, "retired")
        os.makedirs(retired)
        record = {"agent": "vsc-cx1", "ticket": "-", "key": "k", "thread": thread, "started": 1.0}
        open(os.path.join(retired, thread + ".json"), "w").write(json.dumps(record))
        S.codex_rollout = lambda t: "/rollout"
        S.sessions = lambda: ([], False)
        S.ipc_answers = lambda: True
        self.assertIn("reopened vsc-cx1", S.restore())
        self.assertEqual(self.opened, [[S.OPEN, "vscode://openai.chatgpt/local/" + thread]])
        self.assertTrue(
            os.path.exists(os.path.join(S.STATE, S.VSCODE_THREADS, thread + ".json"))
        )  # the record and the slot are back
        self.assertEqual(S.slot_thread("vsc-cx1"), thread)
        S.restore()
        self.assertEqual(len(self.opened), 1)  # once


class LostName(unittest.TestCase):
    """An open window that lost its registry entry (its name was freed for a slot, or `ps` failed once) gets its last name and Concord line back with nobody typing."""

    BEGAN = "Tue Dec 8 21:30:00 2026"

    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.saved = {
            k: getattr(S, k)
            for k in (
                "STATE",
                "REGISTRY",
                "agents_json",
                "started_of",
                "run",
                "slot_lock",
                "pid_exists",
                "wanted_slots",
            )
        }
        S.STATE, S.REGISTRY = self.home, os.path.join(self.home, "registered")
        os.makedirs(S.REGISTRY)
        self.began = {"98493": self.BEGAN}
        S.agents_json = lambda config_dir=None: []
        S.started_of = lambda pid: self.began.get(str(pid))
        S.run = lambda argv, *a, **k: ""
        S.slot_lock = lambda: __import__("contextlib").nullcontext()

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(S, k, v)

    def entry(self, pid="98493", agent="app-cc1", folder="registered"):
        os.makedirs(os.path.join(self.home, folder), exist_ok=True)
        with open(os.path.join(self.home, folder, pid), "w") as f:
            f.write(f"{agent}\n{self.BEGAN}\nclaude-app\nconcord claude-code:27e4acba\n")

    def test_a_ps_that_answers_nothing_never_deletes_a_live_entry(self):
        self.entry()
        S.pid_exists = lambda pid: True  # the process runs; only `ps` answered nothing
        self.began.clear()  # ps failed or timed out once
        self.assertEqual(S.registered(), {})
        self.assertTrue(os.path.exists(os.path.join(S.REGISTRY, "98493")))  # kept, so the next pass lists it again
        self.began["98493"] = self.BEGAN
        self.assertEqual(S.registered(), {"98493": ("app-cc1", "claude-app", False)})

    def test_an_entry_whose_process_no_longer_exists_is_forgotten_even_when_ps_answers_nothing(self):
        self.entry()
        S.pid_exists = lambda pid: False
        self.began.clear()
        self.assertEqual(S.registered(), {})
        self.assertFalse(os.path.exists(os.path.join(S.REGISTRY, "98493")))

    def test_a_process_that_really_ended_is_still_forgotten(self):
        self.entry()
        self.began["98493"] = "Tue Dec 8 22:00:00 2026"  # same pid, another process
        self.assertEqual(S.registered(), {})
        self.assertFalse(os.path.exists(os.path.join(S.REGISTRY, "98493")))

    def test_a_freed_name_of_an_open_window_comes_back_with_its_concord_line_on_the_next_sweep(self):
        self.entry(
            folder="registered-retired"
        )  # what the slot rollover leaves behind: the window is open, its name is not
        self.assertEqual(S.registered(), {})
        self.assertEqual(S.restore(), "reattached app-cc1 98493")
        self.assertEqual(S.registered(), {"98493": ("app-cc1", "claude-app", False)})
        self.assertIn("concord claude-code:27e4acba", open(os.path.join(S.REGISTRY, "98493")).read())
        self.assertEqual(S.restore(), "restore nothing_to_do")

    def test_a_closed_window_a_taken_name_and_a_name_a_fresh_chat_waits_for_stay_where_they_are(self):
        self.entry(folder="registered-retired")
        self.began.clear()  # the window is gone
        self.assertEqual(S.reattach(), [])
        self.began["98493"] = self.BEGAN
        self.entry("555", "app-cc1")  # another live window holds the name
        self.began["555"] = self.BEGAN
        self.assertEqual(S.reattach(), [])
        os.remove(os.path.join(S.REGISTRY, "555"))
        os.makedirs(os.path.join(S.STATE, S.WANTED))
        open(os.path.join(S.STATE, S.WANTED, "app-cc"), "w").write(
            "1"
        )  # the name was freed for a chat that is asking now
        self.assertEqual(S.reattach(), [])
        self.assertEqual(S.unregistered("app-cc1"), ("none", 1))  # nothing to hand back while the chat waits

    def test_a_dispatch_to_an_open_window_without_a_name_is_unregistered_never_not_live(self):
        self.entry(folder="registered-retired")
        os.makedirs(os.path.join(S.STATE, S.WANTED))
        open(os.path.join(S.STATE, S.WANTED, "app-cc"), "w").write(str(int(__import__("time").time())))
        self.assertEqual(S.reattach("app-cc1"), [])  # kept free for the waiting chat, so the window cannot take it yet
        S.wanted_slots = lambda: []
        self.assertEqual(S.unregistered("app-cc1"), ("unregistered app-cc1 98493", 0))
        self.assertEqual(S.unregistered("app-cc2"), ("none", 1))


class Holds(unittest.TestCase):
    """A message for a window that is mid-turn is kept on the Mac and delivered at its next idle moment, or ends `failed` with a reason; it is never dropped."""

    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.saved = {k: getattr(S, k) for k in ("STATE", "sessions", "state_of", "time", "subprocess")}
        S.STATE = self.home
        self.rows = []
        self.working = True
        self.ran = []
        self.answer = (0, "delivered app-cc1 claude-app 98493 socket confirmed")
        S.sessions = lambda: (self.rows, False)
        S.state_of = lambda row: "working" if self.working else "idle"

        class Fake:
            @staticmethod
            def run(argv, input=None, env=None, **k):
                outer.ran.append((env["SSH_ORIGINAL_COMMAND"], input))
                return type("R", (), {"returncode": outer.answer[0], "stdout": outer.answer[1] + "\n"})()

            SubprocessError = S.subprocess.SubprocessError

        outer = self
        S.subprocess = Fake

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(S, k, v)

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
