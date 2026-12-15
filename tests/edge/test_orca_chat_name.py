import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

HELPER = pathlib.Path(__file__).resolve().parents[2] / "lifeos" / "edge" / "agent_start" / "mac" / "agent_sessions.py"
THREAD = "aaaaaaaa-0000-4000-8000-000000000001"  # made up


class OrcaChatName(unittest.TestCase):
    """The helper run as a real process over a home holding what a chat start leaves: its handle file and its Codex rollout."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = pathlib.Path(folder.name)
        handles = self.home / ".lifeos" / "agent-start" / "handles"
        handles.mkdir(parents=True)
        (handles / "orca-cx1.LIFE-1.key-1").write_text("orca_session_id:chat-sid-1\n")
        self.rollout = self.home / ".codex" / "sessions" / "2026" / "12" / "11"
        self.rollout.mkdir(parents=True)

    def started_by(self, originator):
        lines = [
            {"type": "session_meta", "payload": {"originator": originator}},
            {"payload": {"role": "user", "content": "(lifeos-agent=orca-cx1:LIFE-1:key-1 lifeos-surface=orca)"}},
        ]
        (self.rollout / f"rollout-x-{THREAD}.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))

    def helper(self, *args, **env):
        done = subprocess.run(
            [sys.executable, "-I", str(HELPER), *args],
            env={"HOME": str(self.home), "PATH": "/usr/bin:/bin", **env},
            capture_output=True,
            text=True,
            timeout=60,
        )
        return done.stdout.strip()

    def test_a_codex_tool_server_with_no_environment_is_named_by_its_thread(self):
        self.started_by("orca_desktop")
        self.assertEqual(self.helper("whoami", str(os.getpid()), THREAD), "orca-cx1")

    def test_a_thread_orca_did_not_start_is_not_given_a_chats_name(self):
        self.started_by("codex_vscode")
        self.assertNotIn("orca-cx1", self.helper("whoami", str(os.getpid()), THREAD))

    def test_registering_from_a_chat_answers_its_own_name_and_writes_nothing(self):
        said = self.helper(
            "register", "vsc", "cx", "vscode", str(os.getpid()), THREAD, ORCA_AGENT_SESSION_ID="chat-sid-1"
        )
        self.assertEqual(said, "registered orca-cx1 -")
        self.assertFalse((self.home / ".lifeos" / "agent-start" / "registered").exists())

    def test_a_chat_records_its_native_tools_under_its_own_name(self):
        program = self.home / "codex"
        program.write_text(f'#!/bin/sh\n"{sys.executable}" -I "{HELPER}" native $$ jira=native\n')
        env = {"HOME": str(self.home), "PATH": "/usr/bin:/bin", "ORCA_AGENT_SESSION_ID": "chat-sid-1"}
        done = subprocess.run(["/bin/sh", str(program)], env=env, capture_output=True, text=True, timeout=60)
        self.assertRegex(done.stdout, r"^native orca-cx1 [0-9]+ jira=native")


class VscodeThreadNative(unittest.TestCase):
    """A VS Code Codex thread shares one app-server process with other threads, so it is named, and records its tools, by its own thread id."""

    @unittest.skipUnless(
        os.path.exists("/usr/sbin/lsof"), "the writer lock is read with the Mac's lsof, which this host lacks"
    )
    def test_a_vscode_thread_records_its_native_tools_in_its_own_thread_record(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        home = pathlib.Path(folder.name)
        threads = home / ".lifeos" / "agent-start" / "vscode-codex"
        threads.mkdir(parents=True)
        record = threads / f"{THREAD}.json"
        record.write_text(
            json.dumps({"agent": "vsc-cx1", "ticket": "-", "key": "registered", "thread": THREAD, "started": 1.0})
        )
        locks = home / "thread-writer-locks"
        locks.mkdir()
        held = open(
            locks / f"{THREAD}.lock", "w"
        )  # this test process holds the thread's writer lock, as Codex's app-server does
        self.addCleanup(held.close)
        env = {"HOME": str(home), "PATH": "/usr/bin:/bin"}

        def helper(*args):
            return subprocess.run(
                [sys.executable, "-I", str(HELPER), *args], env=env, capture_output=True, text=True, timeout=60
            ).stdout.strip()

        self.assertEqual(helper("whoami", str(os.getpid()), THREAD), "vsc-cx1")
        self.assertEqual(
            helper("native", str(os.getpid()), "memory=native"), "refused unknown_agent"
        )  # no thread id: not this thread
        said = helper("native", str(os.getpid()), "memory=native,slack=none", THREAD)
        self.assertRegex(said, r"^native vsc-cx1 [0-9]+ memory=native slack=none$")
        helper("native", str(os.getpid()), "jira=native", THREAD)
        kept = json.loads(record.read_text())
        self.assertEqual(kept["agent"], "vsc-cx1")
        self.assertEqual(
            {c: e["state"] for c, e in kept["native"].items()}, {"memory": "native", "slack": "none", "jira": "native"}
        )
