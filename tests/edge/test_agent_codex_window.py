"""(synthetic): a Codex window Jim started himself (vsc-cx1) is tied to its own rollout by the thread lock its process holds open, read
the way a Claude window is (state, last 20 lines, last-line time in CT), and a task for it is refused `window_not_promptable`, never typed or
started beside it. Same fakes as test_agent_start."""

import json
import os
import subprocess
import unittest

from tests.edge.test_agent_start import Base

THREAD = "aaaaaaaa-0000-4000-8000-000000000001"
CHILD = "aaaaaaaa-0000-4000-8000-000000000002"


def entry(ts, kind, payload):
    return json.dumps({"timestamp": ts, "type": kind, "payload": payload})


class CodexWindow(Base):
    def setUp(self):
        super().setUp()
        self.proc = self.window()
        began = " ".join(
            subprocess.run(["/bin/ps", "-o", "lstart=", "-p", str(self.proc.pid)], capture_output=True, check=True)
            .stdout.decode()
            .split()
        )
        registry = self.home / ".lifeos" / "agent-start" / "registered"
        registry.mkdir(parents=True, exist_ok=True)
        (registry / str(self.proc.pid)).write_text(f"vsc-cx1\n{began}\nvscode\n")
        locks = self.home / ".codex" / "thread-writer-locks"
        self.make(
            "lsof",
            f'#!/bin/sh\necho "p{self.proc.pid}"\necho "n{self.home}/.codex/logs_2.sqlite"\n'
            f'echo "n{locks}/{THREAD}.lock"\necho "n{locks}/{CHILD}.lock"\n',
        )
        day = self.home / ".codex" / "sessions" / "2026" / "12" / "01"
        day.mkdir(parents=True)
        self.rollout = day / f"rollout-2026-12-01T15-37-56-{THREAD}.jsonl"
        meta = {"id": THREAD, "cwd": "/repo", "originator": "codex_vscode", "source": "vscode", "thread_source": "user"}
        lines = [
            entry("2026-12-01T21:38:01.714Z", "session_meta", meta),
            entry("2026-12-02T17:00:00.000Z", "event_msg", {"type": "task_started"}),
            entry(
                "2026-12-02T17:00:00.100Z",
                "response_item",
                {"type": "message", "role": "developer", "content": [{"type": "input_text", "text": "never shown"}]},
            ),
            entry(
                "2026-12-02T17:00:01.000Z",
                "response_item",
                {
                    "type": "message",
                    "role": "user",
                    "content": [
                        {"type": "input_text", "text": "<environment_context>hidden</environment_context>"},
                        {"type": "input_text", "text": "check row 218"},
                    ],
                },
            ),
            entry(
                "2026-12-02T17:00:02.000Z",
                "response_item",
                {"type": "reasoning", "summary": [], "encrypted_content": "x"},
            ),
            entry(
                "2026-12-02T17:00:03.000Z", "response_item", {"type": "custom_tool_call", "name": "exec", "input": "ls"}
            ),
            entry(
                "2026-12-02T17:00:04.000Z",
                "response_item",
                {"type": "custom_tool_call_output", "output": "secret-ish output"},
            ),
            entry(
                "2026-12-02T17:22:00.000Z",
                "response_item",
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "Posted the receipt.\nAll done."}],
                },
            ),
            entry("2026-12-02T17:22:00.500Z", "event_msg", {"type": "task_complete", "last_agent_message": "Posted"}),
            entry("2026-12-02T17:22:00.600Z", "event_msg", {"type": "token_count"}),
        ]
        self.rollout.write_text("\n".join(lines) + "\n")
        child_day = self.home / ".codex" / "sessions" / "2026" / "12" / "02"
        child_day.mkdir(parents=True)
        child = child_day / f"rollout-2026-12-02T00-33-34-{CHILD}.jsonl"
        child_meta = {"id": CHILD, "source": {"subagent": {"thread_spawn": {"parent_thread_id": THREAD}}}}
        child.write_text(entry("2026-12-02T06:33:34.000Z", "session_meta", child_meta) + "\n")
        later = 1796000000  # a fixed time after the parent rollout was written
        os.utime(child, (later, later))  # the subagent was written last, and still is not the window's own thread

    def ask(self, *argv):
        done = self.helper("--lsof", str(self.home / "lsof"), *argv)
        return done.returncode, done.stdout.decode().splitlines()

    def test_status_reads_the_windows_own_rollout_with_its_lines_and_central_time(self):
        code, lines = self.ask("status", "vsc-cx1")
        self.assertEqual(code, 0)
        self.assertEqual(lines[0], f"vsc-cx1 - vscode registered {self.proc.pid} - state=idle last=Dec 02, 11:22 AM CT")
        self.assertEqual(
            lines[1:],
            ["last_line_at=Dec 02, 11:22 AM CT", "check row 218", "tool: exec", "Posted the receipt.", "All done."],
        )  # no developer text, no environment block, no reasoning, no tool output

    def test_a_turn_still_running_is_working(self):
        with open(self.rollout, "a") as f:
            f.write(entry("2026-12-02T17:30:00.000Z", "event_msg", {"type": "user_message", "message": "next"}) + "\n")
            f.write(entry("2026-12-02T17:30:01.000Z", "response_item", {"type": "reasoning", "summary": []}) + "\n")
        code, lines = self.ask("list")
        self.assertIn(f"vsc-cx1 - vscode registered {self.proc.pid} - state=working last=Dec 02, 11:22 AM CT", lines)

    def test_only_the_tail_of_a_large_rollout_is_read(self):
        with open(self.rollout, "r+") as f:
            head = f.readline()
            rest = f.read()
            f.seek(0)
            f.write(
                head + ("x" * 2_000_000) + "\n" + rest
            )  # 2 MB of junk before the tail: still read, from the end only
        code, lines = self.ask("status", "vsc-cx1")
        self.assertTrue(lines[0].endswith("state=idle last=Dec 02, 11:22 AM CT"), lines[0])

    def test_a_window_whose_process_holds_no_thread_lock_stays_transcript_not_found(self):
        self.make("lsof", f'#!/bin/sh\necho "p{self.proc.pid}"\n')
        code, lines = self.ask("status", "vsc-cx1")
        self.assertTrue(lines[0].endswith("state=unreadable"), lines[0])
        self.assertEqual(lines[1], f"transcript_not_found {self.proc.pid}")

    def test_a_task_for_the_codex_window_is_refused_not_promptable_and_nothing_starts(self):
        done = self.run_script("start vsc-cx1 LIFE-1187 key-2", "read-only check")
        self.assertEqual((done.returncode, self.out(done).splitlines()[0]), (16, "refused window_not_promptable"))
        self.assertIn(f"where: vsc-cx1 - vscode registered {self.proc.pid}", self.out(done))
        self.assertEqual(self.terminals(), [])  # no Orca tab
        self.assertFalse((self.home / "opened.log").exists())  # no link opened: nothing new started beside it


if __name__ == "__main__":
    unittest.main()
