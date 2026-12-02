"""(synthetic): LIFE-1191 target C. A task for a Codex window in VS Code goes through Codex's own IPC socket (`~/.codex/ipc/ipc.sock`, the
VS Code extension's router) as `thread-follower-start-turn` to the window that owns the thread; delivered is said only when the one-time tag is
in that thread's own rollout. A fake router stands in for the extension: nothing here touches a real Codex window."""

import importlib.util
import json
import os
import pathlib
import socket
import struct
import tempfile
import threading
import unittest

MAC = pathlib.Path(__file__).resolve().parents[2] / "lifeos" / "edge" / "agent_start" / "mac"
THREAD = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"  # made up


def load():
    spec = importlib.util.spec_from_file_location("agent_sessions_ipc_test", MAC / "agent_sessions.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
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
    """The extension's router as seen by a client: answers initialize, then the start-turn (writing the text to the rollout as the owner would)."""

    def __init__(self, path, rollout, error=None):
        super().__init__(daemon=True)
        self.rollout, self.error, self.requests = rollout, error, []
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(path)
        self.server.listen(1)

    def run(self):
        conn, _ = self.server.accept()
        with conn:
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
                send(
                    conn, {"type": "broadcast", "method": "client-status-changed", "params": {}}
                )  # skipped by the reader
                if self.error:
                    send(
                        conn,
                        {"type": "response", "requestId": doc["requestId"], "resultType": "error", "error": self.error},
                    )
                    continue
                text = doc["params"]["turnStart"]["request"]["input"][0]["text"]
                with open(self.rollout, "a") as f:
                    f.write(
                        json.dumps({"type": "event_msg", "payload": {"type": "user_message", "message": text}}) + "\n"
                    )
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
        self.mod.CODEX = os.path.join(self.tmp, ".codex")
        self.mod.POLL = 0.01
        os.makedirs(os.path.join(self.mod.CODEX, "ipc"))
        self.rollout = os.path.join(self.mod.CODEX, "sessions", f"rollout-2026-12-02T15-58-34-{THREAD}.jsonl")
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

    def router(self, error=None):
        router = Router(os.path.join(self.mod.CODEX, "ipc", "ipc.sock"), self.rollout, error)
        router.start()
        self.addCleanup(router.server.close)
        return router

    def test_an_idle_codex_thread_gets_a_turn_through_its_owner_and_is_confirmed_in_its_own_rollout(self):
        router = self.router()
        answer, code = self.mod.deliver_row("vsc-cx1", self.row, "(task abc123) read-only check", "abc123")
        self.assertEqual((answer, code), ("delivered vsc-cx1 vscode 75143 codex_ipc confirmed", 0))
        turn = router.requests[1]
        self.assertEqual(
            (turn["method"], turn["version"], turn["params"]["conversationId"]),
            ("thread-follower-start-turn", 2, THREAD),
        )
        self.assertEqual(turn["params"]["turnStart"]["request"]["threadId"], THREAD)
        # the thread keeps its own model, approvals and sandbox: none is sent
        self.assertEqual(sorted(turn["params"]["turnStart"]["request"]), ["clientUserMessageId", "input", "threadId"])
        self.assertTrue(turn["params"]["turnStart"]["context"]["useAppServerPermissionDefault"])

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


if __name__ == "__main__":
    unittest.main()
