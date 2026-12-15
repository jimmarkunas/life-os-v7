"""hermes/openclaw-runbooks/bin/openclaw-ops: the fixed read-only status readers behind the OpenClaw device and health runbooks. Runs the real script; nothing is mocked."""

import os
import re
import subprocess
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(ROOT, "hermes", "openclaw-runbooks", "bin", "openclaw-ops")


def run(*args):
    return subprocess.run(["sh", SCRIPT, *args], capture_output=True, text=True, timeout=30)


class Ops(unittest.TestCase):
    def test_anything_but_the_four_readers_is_refused_before_any_command_runs(self):
        for args in ((), ("restart",), ("disk; rm -rf /",), ("--help",), ("systemctl",)):
            done = run(*args)
            self.assertEqual(done.returncode, 64, args)
            self.assertIn("usage: openclaw-ops units|disk|mem|uptime", done.stderr)
            self.assertEqual(done.stdout, "")

    def test_the_script_names_no_state_changing_verb_or_write(self):
        text = open(SCRIPT, encoding="utf-8").read()
        body = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
        for forbidden in (
            r"\brestart\b",
            r"\bstop\b",
            r"\bstart\b",
            r"\brm\b",
            r"\bmv\b",
            r"\bcp\b",
            r"\bsudo\b",
            r">\s*/",
            r"\btee\b",
            r"\bkill\b",
            r"\bchmod\b",
            r"\bchown\b",
        ):
            self.assertIsNone(re.search(forbidden, body), forbidden)
        self.assertEqual(set(re.findall(r"^  ([a-z]+)\)", body, re.M)), {"units", "disk", "mem", "uptime"})

    @unittest.skipUnless(os.path.exists("/proc/loadavg"), "Linux readers")
    def test_uptime_runs_on_linux(self):
        done = run("uptime")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(done.stdout.startswith("up "))


if __name__ == "__main__":
    unittest.main()
