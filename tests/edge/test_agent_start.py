"""(synthetic): the Mac start-agent forced command, run against a fake claude in a temporary home: it refuses what it must, starts one session and
never a second, and the kill switch stops it."""

import os
import pathlib
import subprocess
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "lifeos" / "edge" / "agent_start" / "mac" / "start-agent"


class Script(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = pathlib.Path(self.tmp.name)
        (self.home / "repo").mkdir()
        fake = self.home / "claude"
        fake.write_text('#!/bin/sh\necho "$@" > "$0.args"\nsleep 5\n')
        fake.chmod(0o755)
        self.addCleanup(self.tmp.cleanup)

    def run_script(self, command, text="do it"):
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(self.home),
            "LIFEOS_AGENT_START_HOME": str(self.home),
            "LIFEOS_AGENT_START_REPO": str(self.home / "repo"),
            "LIFEOS_AGENT_START_CLAUDE": str(self.home / "claude"),
            "LIFEOS_AGENT_START_CODEX": str(self.home / "claude"),
            "SSH_ORIGINAL_COMMAND": command,
        }
        return subprocess.run(
            ["/bin/sh", str(SCRIPT)], input=text.encode(), env=env, capture_output=True, timeout=20, check=False
        )

    def tearDown(self):
        for pidfile in (self.home / ".lifeos" / "agent-start").glob("*.pid"):
            try:
                os.kill(int(pidfile.read_text()), 9)
            except (OSError, ValueError):
                pass

    def test_it_refuses_anything_but_the_three_fixed_words(self):
        for bad in (
            "",
            "oc",
            "oc LIFE-1",
            "oc LIFE-1 k extra",
            "root LIFE-1 k",
            "oc LIFE-x k",
            "oc LIFE-1 k;ls",
            "oc LIFE-1 *",
            "oc LIFE-1234567 k",
        ):
            done = self.run_script(bad)
            self.assertEqual(done.returncode, 2, bad)
            self.assertTrue(done.stdout.startswith(b"refused"), bad)

    def test_it_starts_one_session_and_refuses_a_second_for_the_same_agent(self):
        first = self.run_script("mc02 LIFE-1 key-1", "the task")
        self.assertEqual((first.returncode, first.stdout.split()[:2]), (0, [b"started", b"mc02"]))
        second = self.run_script("mc02 LIFE-2 key-2")
        self.assertEqual((second.returncode, second.stdout.strip()), (3, b"refused session_live"))
        other = self.run_script("oc LIFE-3 key-3")
        self.assertEqual(other.returncode, 0)

    def test_the_session_is_headless_with_the_agent_name_and_a_narrow_allowlist(self):
        self.run_script("mc02 LIFE-1 key-1", "the task text")
        args = ""
        for _ in range(40):
            f = self.home / "claude.args"
            if f.exists() and f.read_text().strip():
                args = f.read_text()
                break
            subprocess.run(["sleep", "0.1"], check=False)
        self.assertIn("-p", args)
        self.assertIn("MC02", args)
        self.assertIn("the task text", args)
        self.assertIn("--permission-mode dontAsk", args)
        for refused in ("Bash(sudo:*)", "Bash(ssh:*)"):
            self.assertIn(refused, args)

    def test_the_kill_switch_stops_every_start(self):
        state = self.home / ".lifeos" / "agent-start"
        state.mkdir(parents=True)
        (state / "DISABLED").write_text("")
        done = self.run_script("oc LIFE-1 key-1")
        self.assertEqual((done.returncode, done.stdout.strip()), (4, b"refused start_disabled"))
        self.assertFalse((state / "oc.pid").exists())


if __name__ == "__main__":
    unittest.main()
