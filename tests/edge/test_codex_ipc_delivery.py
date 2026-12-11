"""(synthetic): a task for a Codex window in VS Code goes through Codex's own IPC socket (`~/.codex/ipc/ipc.sock`, the
VS Code extension's router) as `thread-follower-start-turn` to the window that owns the thread; delivered is said only when the one-time tag is
in that thread's own rollout. A fake router stands in for the extension: nothing here touches a real Codex window."""

import importlib.util
import json
import os
import pathlib
import socket
import struct
import sys
import tempfile
import threading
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


def frames(conn):
    buf = b""
    while True:
        chunk = conn.recv(65536)
        if not chunk:
            return
        buf += chunk
        while len(buf) >= 4:
            size = struct.unpack("<I", buf[:4])[0]
            if len(buf) < 4 + size:
                break
            yield json.loads(buf[4 : 4 + size])
            buf = buf[4 + size :]


def send(conn, doc):
    body = json.dumps(doc).encode()
    conn.sendall(struct.pack("<I", len(body)) + body)


class Router(threading.Thread):
    """The extension's router as seen by a client: answers initialize, owner discovery (`owner` after `late` asks), then the start-turn (writing the
    text to the rollout as the owner would; `lose`: the turn runs but the answer is a timeout, as seen live on Dec 4 2026)."""

    def __init__(self, path, rollout, error=None, owner="c9", late=0, lose=False):
        super().__init__(daemon=True)
        self.rollout, self.error, self.owner, self.late, self.lose, self.requests = (
            rollout,
            error,
            owner,
            late,
            lose,
            [],
        )
        # set the moment the turn's text is in the rollout: what a test waits on instead of a clock
        self.written = threading.Event()
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(path)
        self.server.listen(5)

    def run(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            with conn:
                try:
                    self.serve(conn)
                except OSError:
                    pass

    def serve(self, conn):
        for doc in frames(conn):
            self.requests.append(doc)
            if doc["method"] == "initialize":
                send(
                    conn,
                    {
                        "type": "response",
                        "requestId": doc["requestId"],
                        "resultType": "success",
                        "result": {"clientId": "c1"},
                    },
                )
                continue
            if doc["method"] == "thread-owner-discovery":
                self.late -= 1
                if self.owner and self.late < 0:
                    answer = {
                        "resultType": "success",
                        "handledByClientId": self.owner,
                        "result": {"supportsUntrustedAppInput": True},
                    }
                else:
                    answer = {"resultType": "error", "error": "no-client-found"}
                send(conn, {"type": "response", "requestId": doc["requestId"], **answer})
                continue
            send(conn, {"type": "broadcast", "method": "client-status-changed", "params": {}})  # skipped by the reader
            if self.error:
                send(
                    conn,
                    {"type": "response", "requestId": doc["requestId"], "resultType": "error", "error": self.error},
                )
                continue
            text = doc["params"]["turnStart"]["request"]["input"][0]["text"]
            with open(self.rollout, "a") as f:
                f.write(json.dumps({"type": "event_msg", "payload": {"type": "user_message", "message": text}}) + "\n")
            self.written.set()
            if self.lose:
                send(
                    conn,
                    {
                        "type": "response",
                        "requestId": doc["requestId"],
                        "resultType": "error",
                        "error": "thread-follower-start-turn-timeout",
                    },
                )
                continue
            send(
                conn,
                {
                    "type": "response",
                    "requestId": doc["requestId"],
                    "resultType": "success",
                    "result": {"result": {"turn": {"id": "t1"}}},
                },
            )


class CodexIpc(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(
            prefix="cx", dir="/tmp"
        )  # a short path: a unix socket path must stay under 104 bytes
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.mod = load()
        self.mod.mac_base.CODEX = os.path.join(self.tmp, ".codex")
        self.mod.mac_base.POLL = 0.01
        os.makedirs(os.path.join(self.mod.mac_base.CODEX, "ipc"))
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

    def router(self, error=None, **kw):
        router = Router(os.path.join(self.mod.mac_base.CODEX, "ipc", "ipc.sock"), self.rollout, error, **kw)
        router.start()
        self.addCleanup(router.server.close)
        return router

    def test_an_idle_codex_thread_gets_a_turn_through_its_owner_and_is_confirmed_in_its_own_rollout(self):
        router = self.router()
        answer, code = self.mod.deliver_row("vsc-cx1", self.row, "(task abc123) read-only check", "abc123")
        self.assertEqual((answer, code), ("delivered vsc-cx1 vscode 75143 codex_ipc confirmed", 0))
        self.assertEqual([r["method"] for r in router.requests[:2]], ["initialize", "thread-owner-discovery"])
        turn = router.requests[2]
        self.assertEqual(turn["targetClientId"], "c9")  # addressed to the window that has the thread open
        self.assertEqual(
            (turn["method"], turn["version"], turn["params"]["conversationId"]),
            ("thread-follower-start-turn", 2, THREAD),
        )
        self.assertEqual(turn["params"]["turnStart"]["request"]["threadId"], THREAD)
        # the thread keeps its own model, approvals and sandbox: none is sent
        self.assertEqual(sorted(turn["params"]["turnStart"]["request"]), ["clientUserMessageId", "input", "threadId"])
        self.assertTrue(turn["params"]["turnStart"]["context"]["useAppServerPermissionDefault"])

    def test_the_turn_carries_the_model_the_thread_last_ran_on(self):
        dated = os.path.join(self.mod.mac_base.CODEX, "sessions", "2026", "12", "02")
        os.makedirs(dated)
        with open(os.path.join(dated, f"rollout-2026-12-02T15-58-34-{THREAD}.jsonl"), "w") as f:
            f.write(json.dumps({"type": "turn_context", "payload": {"model": "gpt-6-luna"}}) + "\n")
        router = self.router()
        self.mod.deliver_row("vsc-cx1", self.row, "(task abc123) x", "abc123")
        request = router.requests[2]["params"]["turnStart"]["request"]
        self.assertEqual(request["model"], "gpt-6-luna")
        self.assertEqual(
            request["collaborationMode"]["settings"]["model"], "gpt-6-luna"
        )  # the turn runs on the mode's model

    def test_a_lost_answer_is_still_delivered_when_the_tag_is_in_the_rollout(self):
        self.router(lose=True)
        answer, code = self.mod.deliver_row("vsc-cx1", self.row, "(task abc123) x", "abc123")
        self.assertEqual((answer, code), ("delivered vsc-cx1 vscode 75143 codex_ipc confirmed", 0))

    def test_a_thread_no_window_has_open_is_refused_thread_not_open(self):
        self.router(error="no-client-found")
        answer, code = self.mod.deliver_row("vsc-cx1", self.row, "(task abc123) x", "abc123")
        self.assertEqual((answer, code), ("refused thread_not_open vsc-cx1 vscode 75143", 12))

    def test_a_running_turn_is_refused_window_busy_and_nothing_is_sent(self):
        with open(self.rollout, "a") as f:
            f.write(json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}) + "\n")
        answer, code = self.mod.deliver_row("vsc-cx1", self.row, "(task abc123) x", "abc123")
        self.assertEqual((answer, code), ("refused window_busy vsc-cx1 vscode 75143", 17))

    def test_without_the_router_socket_it_is_refused_never_typed(self):
        answer, code = self.mod.deliver_row("vsc-cx1", self.row, "(task abc123) x", "abc123")
        self.assertEqual((answer, code), ("refused window_not_promptable vsc-cx1 vscode 75143", 11))

    def test_the_answer_lines_are_read_by_the_gateway(self):
        import lifeos.platform.agent_start as A

        self.assertTrue(A.DELIVERED.match("delivered vsc-cx1 vscode 75143 codex_ipc confirmed"))
        self.assertEqual(A.TAB.match("orca_tab unknown term_77 2m zsh").groups(), ("unknown", "term_77", "2m", "zsh"))


class VscodeStart(unittest.TestCase):
    """A Codex window started in VS Code: a seed turn makes the thread, the extension's link opens it, the start prompt goes in through the IPC."""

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
        os.makedirs(os.path.join(m.CODEX, "ipc"))
        self.rollout = os.path.join(
            m.CODEX, "sessions", "2026", "12", "04", f"rollout-2026-12-04T13-00-57-{THREAD}.jsonl"
        )
        os.makedirs(os.path.dirname(self.rollout))
        with open(self.rollout, "w") as f:
            f.write(json.dumps({"type": "event_msg", "payload": {"type": "task_complete"}}) + "\n")
        self.seed = os.path.join(self.tmp, "seed.txt")
        m.CODEX_BIN = self.script(
            "codex", f'printf "%s" "$5" > {self.seed}\necho \'{{"type":"thread.started","thread_id":"{THREAD}"}}\'\n'
        )
        self.opened = os.path.join(self.tmp, "opened.txt")
        m.OPEN = self.script("open", f'[ "$1" = "-g" ] || exit 8; shift; echo "$1" >> {self.opened}\n')
        self.prompt = os.path.join(self.tmp, "prompt.txt")
        with open(self.prompt, "w") as f:
            f.write("You were started (dispatch key k-7) as VSC-CX2.")

    def script(self, name, body):
        path = os.path.join(self.tmp, name)
        with open(path, "w") as f:
            f.write("#!/bin/sh\n" + body)
        os.chmod(path, 0o755)
        return path

    def router(self, **kw):
        router = Router(os.path.join(self.mod.mac_base.CODEX, "ipc", "ipc.sock"), self.rollout, **kw)
        router.start()
        self.addCleanup(router.server.close)
        return router

    def test_the_seeded_thread_is_opened_in_vs_code_given_the_task_and_listed_as_its_own_window(self):
        router = self.router(late=3)  # VS Code takes a few asks to open it
        answer, code = self.mod.vscode_start("vsc-cx1", "LIFE-9", "k-7", self.prompt, self.tmp)
        number = self.mod.thread_number(THREAD)
        self.assertEqual((answer, code), (f"delivered vsc-cx1 vscode {number} codex_ipc confirmed", 0))
        self.assertTrue(number.startswith("9") and len(number) == 8)
        with open(self.seed) as f:
            self.assertIn("lifeos-agent=vsc-cx1:LIFE-9:k-7 lifeos-surface=vscode", f.read())
        with open(self.opened) as f:
            self.assertEqual(f.read().strip(), "vscode://openai.chatgpt/local/" + THREAD)
        turn = [r for r in router.requests if r["method"] == "thread-follower-start-turn"][0]
        self.assertEqual(turn["targetClientId"], "c9")
        text = turn["params"]["turnStart"]["request"]["input"][0]["text"]
        self.assertTrue(text.startswith("(task ") and text.endswith("as VSC-CX2."), text)
        rows = self.mod.vscode_threads()
        self.assertEqual(
            [(r["agent"], r["ticket"], r["key"], r["surface"], r["id"], r["path"]) for r in rows],
            [("vsc-cx1", "LIFE-9", "k-7", "vscode", number, self.rollout)],
        )
        import lifeos.platform.agent_start as A

        listed = " ".join(rows[0][k] for k in ("agent", "ticket", "surface", "key", "id", "started")) + " state=idle"
        self.assertTrue(A.LINE.match(listed), listed)

    def test_a_router_socket_that_appears_a_few_seconds_after_a_restart_is_waited_for(self):
        router = Router(os.path.join(self.mod.mac_base.CODEX, "ipc", "ipc.sock"), self.rollout)
        timer = threading.Timer(0.3, router.start)
        timer.start()
        self.addCleanup(timer.cancel)
        self.addCleanup(lambda: router.server and router.server.close())
        self.mod.mac_start.OWN_WAIT = 5
        real = self.mod.mac_wake.rollout_shows

        def after_the_router_wrote(path, nonce, tries=10):
            # the look at the rollout starts once the router has written the turn, not after a fixed number of polls: a slow runner cannot end it early
            self.assertTrue(router.written.wait(60), "the router never received the turn")
            return real(path, nonce, tries)

        with mock.patch.object(self.mod.mac_wake, "rollout_shows", after_the_router_wrote):
            answer, code = self.mod.vscode_start("vsc-cx1", "LIFE-9", "k-7", self.prompt, self.tmp)
        self.assertEqual(
            (answer, code), (f"delivered vsc-cx1 vscode {self.mod.thread_number(THREAD)} codex_ipc confirmed", 0)
        )

    def test_a_thread_vs_code_never_opens_is_refused_and_listed_only_while_young(self):
        self.router(owner=None)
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
        self.router(owner=None)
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

    def test_a_dispatch_after_a_restart_opens_the_same_chat_again_and_never_makes_a_second_one(self):
        self.mod.slot_save("vsc-cx1", THREAD)
        self.mod.mac_list.sessions = lambda: ([], False)  # nothing is live: VS Code was quit
        router = self.router(late=2)
        answer, code = self.mod.vscode_start("vsc-cx1", "LIFE-1270", "k-8", self.prompt, self.tmp)
        self.assertEqual(
            (answer, code), (f"delivered vsc-cx1 vscode {self.mod.thread_number(THREAD)} codex_ipc confirmed", 0)
        )
        self.assertFalse(os.path.exists(self.seed))  # no seed turn: no new thread
        with open(self.opened) as f:
            self.assertEqual(f.read().strip(), "vscode://openai.chatgpt/local/" + THREAD)
        self.assertEqual(len([r for r in router.requests if r["method"] == "thread-follower-start-turn"]), 1)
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
        self.router()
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
        self.router(owner=None)
        self.assertEqual(self.mod.next_name("vsc", "cx"), "vsc-cx1")  # not listed: nothing holds the slot
        self.mod.retire_stale_threads()
        self.assertEqual(self.mod.thread_records(), [])  # the prior thread can no longer be named or routed to
        kept = os.path.join(self.mod.mac_base.STATE, self.mod.mac_name.VSCODE_THREADS, "retired", THREAD + ".json")
        self.assertTrue(os.path.exists(kept))

    def test_a_thread_VS_Code_still_owns_keeps_the_slot_and_a_second_claim_is_refused(self):
        self.only_threads()
        self.record(THREAD, 1.0)
        self.router()  # an owner answers: the thread is open
        self.assertEqual(self.mod.next_name("vsc", "cx"), "vsc-cx2")  # slot 1 stays held; the second fixed slot is free
        self.mod.retire_stale_threads()
        self.assertEqual([r["thread"] for r in self.mod.thread_records()], [THREAD])  # an active claim is never retired

    def test_with_no_proof_a_thread_is_closed_the_slot_stays_held_and_nothing_is_retired(self):
        self.only_threads()
        self.record(THREAD, 1.0)  # no router: Codex's owner discovery cannot be asked
        self.assertEqual(self.mod.next_name("vsc", "cx"), "vsc-cx2")  # slot 1 stays held
        self.mod.retire_stale_threads()
        self.assertEqual([r["thread"] for r in self.mod.thread_records()], [THREAD])


if __name__ == "__main__":
    unittest.main()
