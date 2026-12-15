"""(synthetic): a start by name gives the task to that live window (and only that one) instead of starting another: typed into its Orca tab (one replay on
a transport failure, one re-find of a recreated tab) or sent to an app window's own message socket; the answer says whether the one-time tag was then seen.
Same fakes as test_agent_start."""

import json
import os
import socket
import tempfile
import threading
import unittest

from tests.edge.test_agent_start import Base


class Deliver(Base):
    def sends(self):
        path = self.home / "send.log"
        return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []

    def test_a_task_for_a_running_orca_agent_is_typed_into_its_prompt_seen_in_the_tab_and_nothing_new_starts(self):
        self.run_script("start claude LIFE-9 key-1 orca")
        pid = self.terminals()[0]["pid"]
        done = self.run_script("start orca-cc1 LIFE-9 key-2", "second task")
        self.assertEqual((done.returncode, self.out(done)), (0, f"delivered orca-cc1 orca {pid} orca confirmed"))
        sent = self.sends()
        self.assertEqual(len(sent), 1)
        self.assertIn("--enter", sent[0])
        self.assertIn("--wait-submit", sent[0])
        text = sent[0][sent[0].index("--text") + 1]
        self.assertRegex(text, r"^\(task [0-9a-f]{10}\) New task from Chat for LIFE-9 \(dispatch key key-2\)")
        self.assertIn("second task", text)
        self.assertIn("approves nothing new", text)
        self.assertEqual(len(self.terminals()), 1)  # no second tab

    def test_a_task_goes_to_the_named_window_only_when_an_agent_has_several(self):
        self.run_script("start claude LIFE-9 key-1 orca")
        self.run_script("start claude LIFE-9 key-2 orca")
        done = self.run_script("start orca-cc2 LIFE-9 key-3", "only for the second")
        self.assertEqual(done.returncode, 0, self.out(done))
        sent = self.sends()
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][sent[0].index("--terminal") + 1], "term_2")

    def test_a_task_the_tab_never_shows_is_delivered_but_unconfirmed(self):
        self.run_script("start claude LIFE-9 key-1 orca")
        (self.home / "send-not-shown").write_text("")
        done = self.run_script("start orca-cc1 LIFE-9 key-2")
        self.assertTrue(self.out(done).endswith("orca unconfirmed"), self.out(done))

    def test_an_unclear_send_failure_replays_the_same_request_and_the_task_is_typed_once(self):
        self.run_script("start claude LIFE-9 key-1 orca")
        (self.home / "send-fails-once").write_text("")
        done = self.run_script("start orca-cc1 LIFE-9 key-2", "again")
        self.assertEqual(done.returncode, 0)
        sent = self.sends()
        self.assertEqual(len(sent), 2)
        self.assertIn("--text", sent[0])
        self.assertEqual(sent[1][sent[1].index("--retry-request") + 1], "req-7")
        self.assertNotIn("--text", sent[1])  # the replay carries no text: it cannot type the task twice
        self.assertEqual((self.home / "sent-text").read_text().count("again"), 1)

    def test_a_recreated_tab_is_found_again_once_and_the_task_is_sent_afresh(self):
        self.run_script("start claude LIFE-9 key-1 orca")
        (self.home / "send-stale-once").write_text("")
        done = self.run_script("start orca-cc1 LIFE-9 key-2")
        self.assertEqual(done.returncode, 0)
        self.assertEqual(len(self.sends()), 2)
        self.assertIn("--text", self.sends()[1])

    def test_a_session_that_cannot_take_the_task_is_refused_with_where_it_is(self):
        self.run_script("start claude LIFE-9 key-1 orca")
        (self.home / "send-always-fails").write_text("")
        done = self.run_script("start orca-cc1 LIFE-9 key-2")
        self.assertEqual((done.returncode, self.out(done).splitlines()[0]), (3, "refused session_live"))
        self.assertIn("where: orca-cc1 LIFE-9 orca key-1", self.out(done))


class FakeWindow:
    """A running app window: a process named claude, Claude Code's registry files for it (socket path, session id, auth key) and a socket that checks the
    key and writes each message into the window's transcript, as the real session does."""

    def __init__(self, case, agent="app-cc1", ticket="LIFE-9", key="k1", surface="claude-app"):
        self.case = case
        self.proc = case.window()
        sid = "dddddddd-4444"
        self.sock_dir = tempfile.mkdtemp(dir="/tmp")
        case.addCleanup(self.cleanup)
        self.path = os.path.join(self.sock_dir, f"{self.proc.pid}.sock")
        self.token = "tok-" + "x" * 24
        self.received, self.bad = [], 0
        sessions = case.home / ".claude" / "sessions"
        sessions.mkdir(parents=True, exist_ok=True)
        (sessions / f"{self.proc.pid}.json").write_text(
            json.dumps({"pid": self.proc.pid, "sessionId": sid, "messagingSocketPath": self.path})
        )
        (sessions / f"{self.proc.pid}.abc123.key").write_text(self.token)
        projects = case.home / ".claude" / "projects" / "p"
        projects.mkdir(parents=True, exist_ok=True)
        self.transcript = projects / f"{sid}.jsonl"
        marker = f"lifeos-agent={agent}:{ticket}:{key} lifeos-surface={surface}"
        self.transcript.write_text(json.dumps({"message": {"role": "user", "content": f"started ({marker})"}}) + "\n")
        listing = case.home / "claude-agents.json"
        listing.write_text(
            json.dumps([{"pid": self.proc.pid, "kind": "interactive", "sessionId": sid, "startedAt": 1795949550230}])
        )
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(self.path)
        self.server.listen(4)
        self.running = True
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while self.running:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            data = b""
            conn.settimeout(2)
            try:
                while data.count(b"\n") < 2:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    data += chunk
            except OSError:
                pass
            conn.close()
            lines = [json.loads(x) for x in data.decode().splitlines() if x.strip()]
            if len(lines) == 2 and lines[0] == {"type": "auth", "token": self.token} and lines[1].get("type") == "user":
                self.received.append(lines[1]["message"]["content"])
                with open(self.transcript, "a") as f:
                    f.write(json.dumps({"message": {"role": "user", "content": lines[1]["message"]["content"]}}) + "\n")
            else:
                self.bad += 1

    def cleanup(self):
        self.running = False
        self.server.close()
        for name in os.listdir(self.sock_dir):
            os.remove(os.path.join(self.sock_dir, name))
        os.rmdir(self.sock_dir)


class Socket(Base):
    def test_a_task_for_a_running_app_window_goes_to_its_message_socket_and_is_seen_in_its_transcript(self):
        window = FakeWindow(self)
        done = self.run_script("start app-cc1 LIFE-9 k2 claude-app", "do the next thing")
        self.assertEqual(
            (done.returncode, self.out(done)), (0, f"delivered app-cc1 claude-app {window.proc.pid} socket confirmed")
        )
        self.assertEqual(len(window.received), 1)
        self.assertRegex(window.received[0], r"^\(task [0-9a-f]{10}\) New task from Chat for LIFE-9")
        self.assertIn("do the next thing", window.received[0])
        self.assertEqual(window.bad, 0)  # authenticated with the window's own key
        self.assertEqual(self.opened(), [])  # no link was opened: nothing new started

    def test_a_named_window_gets_the_whole_dispatch_text_not_the_shorter_link_cut(self):
        window = FakeWindow(self, agent="vsc-cc1")
        self.helper("--claude", str(self.home / "claude"), "register", "app", "cc", "vscode", str(window.proc.pid))
        text = (
            "preface line\n" * 150 + "task line\n" * 450 + "THE TASK ITSELF: do the next thing.\n"
        )  # about 6,500 characters: the gateway's preface and a long task
        done = self.run_script("start vsc-cc1 LIFE-9 k3 vscode", text)
        self.assertEqual(done.returncode, 0, self.out(done))
        self.assertEqual(len(window.received), 1)
        self.assertIn("THE TASK ITSELF: do the next thing.", window.received[0])  # a 1,500 or 4,000 cut lost it
        self.assertNotIn("[cut:", window.received[0])

    def test_a_named_window_that_asks_for_a_name_again_keeps_it_and_gets_the_task_through_its_socket(self):
        window = FakeWindow(self, agent="vsc-cc1")
        done = self.helper(
            "--claude", str(self.home / "claude"), "register", "app", "cc", "claude-app", str(window.proc.pid)
        )
        self.assertEqual(done.stdout.decode().strip(), f"registered vsc-cc1 {window.proc.pid}")
        done = self.run_script("start vsc-cc1 LIFE-9 k2")
        self.assertEqual(
            (done.returncode, self.out(done)), (0, f"delivered vsc-cc1 claude-app {window.proc.pid} socket confirmed")
        )

    def test_a_window_with_no_socket_or_key_is_refused_with_where_it_is_and_nothing_is_sent(self):
        window = FakeWindow(self)
        os.remove(window.path)  # the socket is gone: the session is not accepting messages
        window.server.close()
        done = self.run_script("start app-cc1 LIFE-9 k2")
        self.assertEqual((done.returncode, self.out(done).splitlines()[0]), (16, "refused window_not_promptable"))
        self.assertIn(f"where: app-cc1 LIFE-9 claude-app k1 {window.proc.pid}", self.out(done))
        self.assertEqual(window.received, [])

    def test_a_socket_that_is_not_ours_or_a_wrong_key_is_never_trusted(self):
        window = FakeWindow(self)
        (self.home / ".claude" / "sessions" / f"{window.proc.pid}.abc123.key").write_text("wrong-key")
        self.run_script("start app-cc1 LIFE-9 k2")
        self.assertEqual(window.received, [])  # the window refused it
        self.assertEqual(window.bad, 1)

    def opened(self):
        path = self.home / "opened.log"
        return path.read_text().splitlines() if path.exists() else []


if __name__ == "__main__":
    unittest.main()
