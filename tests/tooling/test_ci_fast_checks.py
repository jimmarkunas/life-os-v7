"""tools/ci_fast_checks.py: CI's trailer, secret and hostname checks run on a real branch before the push, with CI's own lines."""

import os
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools" / "ci_fast_checks.py"
CLEAN_ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
TRAILER = "\n\nAgent: VSC-CC1"


def git(cwd, *args):
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=CLEAN_ENV)
    if done.returncode:
        raise AssertionError(done.stderr)
    return done.stdout


class FastChecks(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        origin = self.tmp / "origin.git"
        git(self.tmp, "init", "-q", "--bare", "-b", "main", str(origin))
        self.repo = self.tmp / "repo"
        git(self.tmp, "clone", "-q", str(origin), str(self.repo))
        git(self.repo, "config", "user.email", "a@example.com")
        git(self.repo, "config", "user.name", "t")
        self.commit("a.txt", "a\n", "init" + TRAILER)
        git(self.repo, "push", "-q", "origin", "HEAD:main")
        git(self.repo, "checkout", "-q", "-b", "life/LIFE-1/x")

    def commit(self, name, text, message, where=None):
        where = where or self.repo
        (where / name).write_text(text)
        git(where, "add", name)
        git(where, "commit", "-q", "-m", message)

    def check(self):
        start = time.perf_counter()
        done = subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(self.repo), "--base", "origin/main"],
            capture_output=True,
            text=True,
            env=CLEAN_ENV,
        )
        return done.returncode, done.stdout + done.stderr, time.perf_counter() - start

    def test_a_clean_branch_passes(self):
        self.commit("b.txt", "b\n", "b" + TRAILER)
        code, text, _ = self.check()
        self.assertEqual(code, 0, text)
        self.assertIn("ci fast checks: ok", text)

    def test_a_commit_without_the_trailer_fails_in_seconds_with_the_line_ci_prints(self):
        self.commit("b.txt", "b\n", "no trailer")
        short = git(self.repo, "rev-parse", "--short=7", "HEAD").strip()
        code, text, seconds = self.check()
        self.assertEqual(code, 1)
        self.assertIn(
            f"::error::1 commit(s) have no `Agent:` trailer ({short}); add it as the last line of the message", text
        )
        self.assertIn("ci fast checks: FAIL", text)
        self.assertLess(seconds, 15)

    def test_a_merge_of_main_into_the_branch_passes_without_a_trailer(self):
        self.commit("b.txt", "b\n", "b" + TRAILER)
        other = self.tmp / "other"
        git(self.tmp, "clone", "-q", str(self.tmp / "origin.git"), str(other))
        git(other, "config", "user.email", "a@example.com")
        git(other, "config", "user.name", "t")
        self.commit("c.txt", "c\n", "c" + TRAILER, where=other)
        git(other, "push", "-q", "origin", "HEAD:main")
        git(self.repo, "fetch", "-q", "origin", "main")
        git(self.repo, "merge", "-q", "--no-edit", "origin/main")  # git's own message, no trailer
        self.assertEqual(len(git(self.repo, "log", "-1", "--format=%P").split()), 2)
        code, text, _ = self.check()
        self.assertEqual(code, 0, text)

    def test_a_secret_shaped_value_and_a_tailnet_name_fail_without_printing_them(self):
        value = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
        host = "box.example" + "." + "ts" + ".net"
        self.commit("s.txt", f"token = {value}\n", "s" + TRAILER)
        self.commit("h.txt", f"see {host}\n", "h" + TRAILER)
        code, text, _ = self.check()
        self.assertEqual(code, 1)
        self.assertIn("secret diff scan: failed", text)
        self.assertIn("h.txt: tailnet domain detected", text)
        self.assertNotIn(value, text)
        self.assertNotIn(host, text)


if __name__ == "__main__":
    unittest.main()
