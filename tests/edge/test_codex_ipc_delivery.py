"""(synthetic): a task for a Codex chat open in VS Code goes through Codex's documented `codex queue`, run from the same program that has the chat
open; delivered is said only when the one-time tag is in that chat's own rollout. Fake lsof, ps and codex programs: no real Codex is touched."""

import importlib.util
import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

MAC = pathlib.Path(__file__).resolve().parents[2] / "lifeos" / "edge" / "agent_start" / "mac"
THREAD = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"  # made up


def load():
    for name in [n for n in sys.modules if n.startswith("mac_")]:  # each load gets its own settings
        del sys.modules[name]
    spec = importlib.util.spec_from_file_location("agent_sessions_ipc_test", MAC / "agent_sessions.py")
    module = importlib.util.module_from_spec(spec)
    # every default path and program is fake from the start: a setting a test forgets never reaches the real Mac
    with mock.patch.dict("os.environ", {"HOME": tempfile.mkdtemp(prefix="cx", dir="/tmp")}):
        spec.loader.exec_module(module)
    module.mac_base.OPEN = module.mac_base.CODEX_BIN = "/usr/bin/false"
    return module


def script(folder, name, body):
    path = os.path.join(folder, name)
    with open(path, "w") as f:
        f.write("#!/bin/sh\n" + body)
    os.chmod(path, 0o755)
    return path


def codex_app(mod, tmp, rollout, opened=True, rc=0):
    """One Codex process: it holds the chat's lock when `opened`, and its `codex queue` writes the message to the rollout, as the owner's turn would.
    -> the file with the arguments `codex queue` got."""
    os.makedirs(os.path.join(mod.mac_base.CODEX, "thread-writer-locks"), exist_ok=True)
    held = f"echo p{os.getpid()}; echo f3; echo n/x/thread-writer-locks\n"  # the helper's own handle: lsof can see
    held += f"echo p4242; echo f9; echo n/x/thread-writer-locks/{THREAD}.lock" if opened else "exit 1"
    mod.mac_base.LSOF = script(tmp, "lsof", held + "\n")
    os.makedirs(os.path.join(tmp, "app"), exist_ok=True)
    asked = os.path.join(tmp, "asked.txt")
    write = f"printf '{{\"text\":\"%s\"}}\\n' \"$4\" >> {rollout}\n" if rc == 0 else ""
    program = script(os.path.join(tmp, "app"), "codex", f'printf "%s|" "$@" > {asked}\n{write}exit {rc}\n')
    mod.mac_base.PS = script(tmp, "ps", f"echo {program}\n")
    return asked


class CodexIpc(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(
            prefix="cx", dir="/tmp"
        )  # a short path: a unix socket path must stay under 104 bytes
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.mod = load()
        self.mod.mac_base.CODEX = os.path.join(self.tmp, ".codex")
        self.mod.mac_base.POLL = 0.01
        self.rollout = os.path.join(self.mod.mac_base.CODEX, "sessions", f"rollout-2026-12-02T15-58-34-{THREAD}.jsonl")
        os.makedirs(os.path.dirname(self.rollout))
        self.finish_turn()
        self.row = {
            "agent": "vsc-cx1",
            "surface": "vscode",
            "id": "75143",
            "ticket": "-",
            "registered": True,
            "path": self.rollout,
        }

    def finish_turn(self):
        with open(self.rollout, "a") as f:
            f.write(json.dumps({"type": "event_msg", "payload": {"type": "task_complete"}}) + "\n")

    def test_an_idle_open_chat_gets_the_task_through_codex_queue_and_is_confirmed_in_its_own_rollout(self):
        asked = codex_app(self.mod, self.tmp, self.rollout)
        answer = self.mod.deliver_row("vsc-cx1", self.row, "(task abc123) read-only check", "abc123")
        self.assertEqual(answer, ("delivered vsc-cx1 vscode 75143 codex_ipc confirmed", 0))
        with open(asked) as f:
            self.assertEqual(f.read(), f"queue|--thread|{THREAD}|--message=(task abc123) read-only check|")

    def test_a_chat_that_is_not_open_is_refused_and_nothing_is_queued_to_run_later(self):
        asked = codex_app(self.mod, self.tmp, self.rollout, opened=False)
        answer = self.mod.deliver_row("vsc-cx1", self.row, "(task abc123) x", "abc123")
        self.assertEqual(answer, ("refused thread_not_open vsc-cx1 vscode 75143", 12))
        self.assertFalse(os.path.exists(asked))

    def test_a_codex_that_no_longer_takes_the_command_is_a_refusal_never_a_delivery(self):
        codex_app(self.mod, self.tmp, self.rollout, rc=2)
        answer = self.mod.deliver_row("vsc-cx1", self.row, "(task abc123) x", "abc123")
        self.assertEqual(answer, ("refused deliver_failed vsc-cx1 vscode 75143", 12))

    def test_a_queue_command_that_runs_out_of_time_is_unconfirmed_never_failed_so_nobody_sends_it_twice(self):
        codex_app(self.mod, self.tmp, self.rollout)
        self.mod.mac_wake.QUEUE_WAIT = 0.05
        real = self.mod.mac_wake.subprocess.run

        def slow(argv, **kw):
            if "queue" in argv:
                raise self.mod.mac_wake.subprocess.TimeoutExpired(argv, 8)
            return real(argv, **kw)

        with mock.patch.object(self.mod.mac_wake.subprocess, "run", slow):
            answer = self.mod.deliver_row("vsc-cx1", self.row, "(task abc123) x", "abc123")
        self.assertEqual(answer, ("delivered vsc-cx1 vscode 75143 codex_ipc unconfirmed", 0))

    def test_a_helper_that_cannot_see_other_processes_never_says_every_chat_is_closed(self):
        codex_app(self.mod, self.tmp, self.rollout, opened=False)
        self.assertEqual(self.mod.mac_base.codex_open(), {})  # it can see, and nothing is open
        self.mod.mac_base.LSOF = script(self.tmp, "lsof", "exit 1\n")  # blind: not even its own handle
        self.assertIsNone(self.mod.mac_base.codex_open())
        codex_app(self.mod, self.tmp, self.rollout, opened=False)
        self.mod.mac_base.PS = "/usr/bin/false"  # a sandbox that hides other processes
        self.assertIsNone(self.mod.mac_base.codex_open())

    def test_a_running_turn_is_refused_window_busy_and_nothing_is_sent(self):
        with open(self.rollout, "a") as f:
            f.write(json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}) + "\n")
        answer, code = self.mod.deliver_row("vsc-cx1", self.row, "(task abc123) x", "abc123")
        self.assertEqual((answer, code), ("refused window_busy vsc-cx1 vscode 75143", 17))

    def test_the_answer_lines_are_read_by_the_gateway(self):
        import lifeos.platform.agent_start as A

        self.assertTrue(A.DELIVERED.match("delivered vsc-cx1 vscode 75143 codex_ipc confirmed"))
        self.assertEqual(A.TAB.match("orca_tab unknown term_77 2m zsh").groups(), ("unknown", "term_77", "2m", "zsh"))


class VscodeStart(unittest.TestCase):
    """A Codex window started in VS Code: a seed turn makes the thread, the start prompt goes in through `codex queue`."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cx", dir="/tmp")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.mod = load()
        self.mod.mac_start.OWN_WAIT = 5
        m = self.mod.mac_base
        m.CODEX, m.STATE, m.POLL = (
            os.path.join(self.tmp, ".codex"),
            os.path.join(self.tmp, "state"),
            0.01,
        )
        self.rollout = os.path.join(
            m.CODEX, "sessions", "2026", "12", "04", f"rollout-2026-12-04T13-00-57-{THREAD}.jsonl"
        )
        os.makedirs(os.path.dirname(self.rollout))
        with open(self.rollout, "w") as f:
            f.write(json.dumps({"type": "event_msg", "payload": {"type": "task_complete"}}) + "\n")
        self.seed = os.path.join(self.tmp, "seed.txt")
        m.CODEX_BIN = self.script(
            "codex", f'printf "%s" "$7" > {self.seed}\necho \'{{"type":"thread.started","thread_id":"{THREAD}"}}\'\n'
        )
        self.opened = os.path.join(self.tmp, "opened.txt")
        m.OPEN = self.script("open", f'[ "$1" = "-g" ] || exit 8; shift; echo "$1" >> {self.opened}\n')
        self.prompt = os.path.join(self.tmp, "prompt.txt")
        with open(self.prompt, "w") as f:
            f.write("You were started (dispatch key k-7) as VSC-CX2.")

    def script(self, name, body):
        return script(self.tmp, name, body)

    def codex(self, **kw):
        return codex_app(self.mod, self.tmp, self.rollout, **kw)

    def test_the_seeded_thread_open_in_vs_code_is_given_the_task_and_listed_as_its_own_window(self):
        asked = self.codex()
        answer, code = self.mod.vscode_start("vsc-cx1", "LIFE-9", "k-7", self.prompt, self.tmp)
        number = self.mod.thread_number(THREAD)
        self.assertEqual((answer, code), (f"delivered vsc-cx1 vscode {number} codex_ipc confirmed", 0))
        self.assertTrue(number.startswith("9") and len(number) == 8)
        with open(self.seed) as f:
            self.assertIn("lifeos-agent=vsc-cx1:LIFE-9:k-7 lifeos-surface=vscode", f.read())
        self.assertFalse(os.path.exists(self.opened))  # no link: Jim's focus is never taken
        with open(asked) as f:
            text = f.read()
        self.assertTrue(text.startswith(f"queue|--thread|{THREAD}|--message=(task ") and "as VSC-CX2." in text, text)
        rows = self.mod.vscode_threads()
        self.assertEqual(
            [(r["agent"], r["ticket"], r["key"], r["surface"], r["id"], r["path"]) for r in rows],
            [("vsc-cx1", "LIFE-9", "k-7", "vscode", number, self.rollout)],
        )
        import lifeos.platform.agent_start as A

        listed = " ".join(rows[0][k] for k in ("agent", "ticket", "surface", "key", "id", "started")) + " state=idle"
        self.assertTrue(A.LINE.match(listed), listed)

    def test_a_thread_vs_code_never_opens_is_refused_and_listed_only_while_young(self):
        self.codex(opened=False)
        self.mod.mac_start.OWN_WAIT = 0.2
        answer, code = self.mod.vscode_start("vsc-cx1", "LIFE-9", "k-7", self.prompt, self.tmp)
        self.assertEqual(
            (answer, code), (f"refused thread_not_open vsc-cx1 vscode {self.mod.thread_number(THREAD)}", 12)
        )
        self.assertEqual(
            len(self.mod.vscode_threads()), 1
        )  # started moments ago: still counted, so its name is not given twice
        record = os.path.join(self.mod.mac_base.STATE, "vscode-codex", THREAD + ".json")
        with open(record) as f:
            doc = json.load(f)
        with open(record, "w") as f:
            json.dump({**doc, "started": 1.0}, f)  # long ago, and no VS Code window has it open
        self.assertEqual(self.mod.vscode_threads(), [])

    def test_the_vs_code_window_jim_started_never_reads_a_thread_started_here(self):
        other = "bbbbbbbb-cccc-4ddd-8eee-ffffffffffff"
        mine = os.path.join(os.path.dirname(self.rollout), f"rollout-2026-12-04T09-00-00-{other}.jsonl")
        with open(mine, "w") as f:
            f.write("{}\n")
        os.utime(mine, (1, 1))  # written long before the thread started here
        locks = "".join(f"echo n/x/.codex/thread-writer-locks/{t}.lock\n" for t in (THREAD, other))
        self.mod.mac_base.LSOF = self.script("lsof", locks)
        self.assertEqual(self.mod.codex_transcript("75143"), self.rollout)  # the newest-written thread of the process
        os.makedirs(os.path.join(self.mod.mac_base.STATE, "vscode-codex"))
        with open(os.path.join(self.mod.mac_base.STATE, "vscode-codex", THREAD + ".json"), "w") as f:
            json.dump({"agent": "vsc-cx1", "ticket": "LIFE-9", "key": "k-7", "thread": THREAD, "started": 1.0}, f)
        self.assertEqual(self.mod.codex_transcript("75143"), mine)  # that thread is vsc-cx1's own window

    def test_a_thread_seeded_by_codex_exec_and_opened_in_the_panel_is_never_the_window_jim_started(self):
        own = "bbbbbbbb-cccc-4ddd-8eee-ffffffffffff"
        mine = os.path.join(os.path.dirname(self.rollout), f"rollout-2026-12-02T14-40-00-{own}.jsonl")
        with open(mine, "w") as f:
            f.write(
                json.dumps(
                    {"type": "session_meta", "payload": {"id": own, "originator": "codex_vscode", "source": "vscode"}}
                )
                + "\n"
            )
        os.utime(mine, (1, 1))  # Jim's own thread, last written long before the probe
        with open(self.rollout, "w") as f:
            f.write(
                json.dumps(
                    {"type": "session_meta", "payload": {"id": THREAD, "originator": "codex_exec", "source": "exec"}},
                    separators=(",", ":"),
                )
                + "\n"
            )
        locks = "".join(f"echo n/x/.codex/thread-writer-locks/{t}.lock\n" for t in (THREAD, own))
        self.mod.mac_base.LSOF = self.script("lsof", locks)
        self.assertEqual(self.mod.codex_transcript("75143"), mine)  # no record of it here, still not the window's own

    def test_a_seed_that_makes_no_thread_is_refused_and_nothing_is_opened(self):
        self.mod.mac_base.CODEX_BIN = self.script("codex", "echo not json\n")
        self.assertEqual(
            self.mod.vscode_start("vsc-cx1", "LIFE-9", "k-7", self.prompt, self.tmp), ("refused seed_failed vsc-cx1", 7)
        )
        self.assertFalse(os.path.exists(self.opened))

    # --- a VS Code Codex slot survives a restart: the chat that took the name is opened again on the next dispatch ---

    def test_a_vs_code_codex_chat_that_registers_keeps_its_slot_in_a_file_that_outlives_the_thread_record(self):
        self.only_threads()
        self.codex(opened=False)
        with mock.patch.object(self.mod.mac_base, "codex_thread_ids", return_value={THREAD}):
            self.assertEqual(
                self.mod.register_thread("vsc", "cx", 4242, THREAD, "vscode"),
                (f"registered vsc-cx1 {self.mod.thread_number(THREAD)}", 0),
            )
        self.assertEqual(self.mod.slot_thread("vsc-cx1"), THREAD)
        self.record(THREAD, 1.0)  # long ago
        self.mod.retire_stale_threads()  # the restart: VS Code owns nothing yet, so the thread record is retired
        self.assertEqual(self.mod.thread_records(), [])
        self.assertEqual(self.mod.slot_thread("vsc-cx1"), THREAD)  # the slot map is untouched

    def test_a_dispatch_after_a_restart_reuses_the_same_chat_and_never_makes_a_second_one(self):
        self.mod.slot_save("vsc-cx1", THREAD)
        self.mod.mac_list.sessions = lambda: ([], False)  # nothing is live: VS Code was quit
        self.codex()
        answer, code = self.mod.vscode_start("vsc-cx1", "LIFE-1270", "k-8", self.prompt, self.tmp)
        self.assertEqual(
            (answer, code), (f"delivered vsc-cx1 vscode {self.mod.thread_number(THREAD)} codex_ipc confirmed", 0)
        )
        self.assertFalse(os.path.exists(self.seed))  # no seed turn: no new thread
        self.assertFalse(os.path.exists(self.opened))  # no link: Jim's focus is never taken
        self.assertEqual([r["agent"] for r in self.mod.thread_records()], ["vsc-cx1"])  # listed again as vsc-cx1

    def test_a_slot_whose_name_a_live_window_holds_is_never_opened_again(self):
        self.mod.slot_save("vsc-cx1", THREAD)
        self.mod.mac_list.sessions = lambda: ([{"agent": "vsc-cx1", "id": "5"}], False)
        self.assertEqual(
            self.mod.vscode_start("vsc-cx1", "LIFE-1270", "k-8", self.prompt, self.tmp),
            ("refused window_live vsc-cx1", 17),
        )
        self.assertFalse(os.path.exists(self.opened))

    def test_a_slot_whose_chat_is_gone_falls_back_to_a_new_seeded_chat(self):
        self.mod.slot_save("vsc-cx1", "bbbbbbbb-cccc-4ddd-8eee-ffffffffffff")  # no rollout for it
        self.assertIsNone(self.mod.slot_thread("vsc-cx1"))
        self.codex()
        answer, _ = self.mod.vscode_start("vsc-cx1", "LIFE-1270", "k-8", self.prompt, self.tmp)
        self.assertTrue(answer.startswith("delivered vsc-cx1 vscode"), answer)
        self.assertTrue(os.path.exists(self.seed))

    # --- the one VS Code Codex slot is reused by the next chat, only when the prior thread is proven closed ---

    def record(self, thread, started):
        folder = os.path.join(self.mod.mac_base.STATE, self.mod.mac_name.VSCODE_THREADS)
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, thread + ".json"), "w") as f:
            json.dump({"agent": "vsc-cx1", "ticket": "-", "key": "registered", "thread": thread, "started": started}, f)

    def only_threads(self):
        self.mod.mac_list.sessions = lambda: (self.mod.vscode_threads(), False)  # no real process or Orca lookups

    def test_a_closed_thread_is_retired_and_its_slot_goes_to_the_next_chat_with_the_old_record_kept_as_evidence(self):
        self.only_threads()
        self.record(THREAD, 1.0)  # long ago, and VS Code no longer owns it
        self.codex(opened=False)
        self.assertEqual(self.mod.next_name("vsc", "cx"), "vsc-cx1")  # not listed: nothing holds the slot
        self.mod.retire_stale_threads()
        self.assertEqual(self.mod.thread_records(), [])  # the prior thread can no longer be named or routed to
        kept = os.path.join(self.mod.mac_base.STATE, self.mod.mac_name.VSCODE_THREADS, "retired", THREAD + ".json")
        self.assertTrue(os.path.exists(kept))

    def test_a_thread_VS_Code_still_owns_keeps_the_slot_and_a_second_claim_is_refused(self):
        self.only_threads()
        self.record(THREAD, 1.0)
        self.codex()  # its lock is held: the thread is open
        self.assertEqual(self.mod.next_name("vsc", "cx"), "vsc-cx2")  # slot 1 stays held; the second fixed slot is free
        self.mod.retire_stale_threads()
        self.assertEqual([r["thread"] for r in self.mod.thread_records()], [THREAD])  # an active claim is never retired

    def test_a_new_chat_gets_vsc_cx1_by_itself_and_the_older_open_chat_takes_the_next_number(self):
        self.only_threads()
        self.codex()
        self.record("bbbbbbbb-cccc-4ddd-8eee-ffffffffffff", 1.0)
        both = {THREAD: "4242", "bbbbbbbb-cccc-4ddd-8eee-ffffffffffff": "4242"}
        with (
            mock.patch.object(self.mod.mac_base, "codex_open", lambda: both),
            mock.patch.object(self.mod.mac_name, "_nameless_chat", lambda thread, pid: __import__("time").time()),
        ):
            self.assertEqual(len(self.mod.mac_name.name_codex_chats()), 2)
            self.assertEqual(self.mod.mac_name.name_codex_chats(), [])  # named once
        names = {r["thread"]: r["agent"] for r in self.mod.thread_records()}
        self.assertEqual(names, {THREAD: "vsc-cx1", "bbbbbbbb-cccc-4ddd-8eee-ffffffffffff": "vsc-cx2"})

    def test_with_no_proof_a_thread_is_closed_the_slot_stays_held_and_nothing_is_retired(self):
        self.only_threads()
        self.record(THREAD, 1.0)  # no lock folder: what is open cannot be read
        self.assertEqual(self.mod.next_name("vsc", "cx"), "vsc-cx2")  # slot 1 stays held
        self.mod.retire_stale_threads()
        self.assertEqual([r["thread"] for r in self.mod.thread_records()], [THREAD])


if __name__ == "__main__":
    unittest.main()
