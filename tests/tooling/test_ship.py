"""tools/ship.py (lifeos-ship) on real git repositories with a real bare origin: it merges main in with a normal merge that carries the Agent line,
stops on a conflict with the files named and no merge left behind, fixes a commit without the Agent line with a NEW commit CI's own check accepts
(history is never rewritten), commits a format fix, and a plain push then succeeds even when the origin branch moved."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import ci_fast_checks  # noqa: E402
import ship  # noqa: E402

ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
ENV.update(
    GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com"
)
NAMES = ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL")
# a stand-in preflight and lint for the temporary repository (the real ones need this repository's whole tree)
PREFLIGHT = '#!/bin/sh\necho "test.sh: 3 tests ran, exit 0, 1 s"\n'
LINT = '#!/bin/sh\n[ "$1" = --lint ] || exit 0\ngrep -q "x=1" f.py || exit 0\nsed -i.bak "s/x=1/x = 1/" f.py && rm -f f.py.bak\necho "lint: CI\'s format check would have failed; ruff format has now fixed them" >&2\nexit 1\n'


def git(cwd, *args, check=True):
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=ENV)
    if check and done.returncode:
        raise AssertionError(done.stderr)
    return done


class Ship(unittest.TestCase):
    def setUp(self):
        os.environ.update({k: ENV[k] for k in NAMES}, LIFEOS_AGENT="VSC-CC1")
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.origin = self.tmp / "origin.git"
        git(self.tmp, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.main = self.clone("main-copy")
        (self.main / "tools").mkdir()
        (self.main / "tools/preflight.sh").write_text(PREFLIGHT)
        (self.main / "tools/test.sh").write_text(LINT)
        (self.main / "a.txt").write_text("one\n")
        git(self.main, "add", "-A")
        git(self.main, "commit", "-qm", "init\n\nAgent: VSC-CC1")
        git(self.main, "push", "-q", "origin", "HEAD:main")
        self.repo = self.clone("work")
        git(self.repo, "checkout", "-q", "-b", "life/LIFE-9/vsc-cc1")
        self.lines = []
        self.ship = ship.Ship(self.repo, out=self.lines.append)

    def tearDown(self):
        for k in (*NAMES, "LIFEOS_AGENT"):
            os.environ.pop(k, None)

    def clone(self, name):
        path = self.tmp / name
        git(self.tmp, "clone", "-q", str(self.origin), str(path))
        return path

    def commit(self, repo, name, text, message):
        (repo / name).write_text(text)
        git(repo, "add", name)
        git(repo, "commit", "-qm", message)
        return git(repo, "rev-parse", "HEAD").stdout.strip()

    def advance_main(self, name="m.txt", text="main\n"):
        self.commit(self.main, name, text, "main moved\n\nAgent: APP-CC1")
        git(self.main, "push", "-q", "origin", "HEAD:main")

    def test_main_is_merged_in_with_a_normal_merge_that_carries_the_agent_line_and_ci_accepts_it(self):
        mine = self.commit(self.repo, "b.txt", "b\n", "work\n\nAgent: VSC-CC1")
        self.advance_main()
        self.ship.sync("VSC-CC1", "life/LIFE-9/vsc-cc1")
        parents = git(self.repo, "log", "-1", "--format=%P").stdout.split()
        self.assertEqual(len(parents), 2)
        self.assertEqual(parents[0], mine)  # a merge on top of the work: nothing rebased or rewritten
        self.assertTrue(git(self.repo, "log", "-1", "--format=%B").stdout.strip().endswith("Agent: VSC-CC1"))
        self.assertEqual(ci_fast_checks.failures(self.repo, "origin/main"), [])

    def test_a_conflict_stops_with_the_files_named_and_leaves_no_merge_behind(self):
        self.commit(self.repo, "a.txt", "mine\n", "work\n\nAgent: VSC-CC1")
        self.advance_main("a.txt", "theirs\n")
        with self.assertRaises(ship.Stop) as stop:
            self.ship.sync("VSC-CC1", "life/LIFE-9/vsc-cc1")
        self.assertIn("conflicts in a.txt", str(stop.exception))
        self.assertEqual(git(self.repo, "status", "--porcelain").stdout, "")
        self.assertNotEqual(git(self.repo, "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False).returncode, 0)

    def test_a_commit_without_the_agent_line_gets_a_new_commit_ci_accepts_and_is_never_rewritten(self):
        bare = self.commit(self.repo, "b.txt", "b\n", "work with no line")
        self.assertTrue(any("Agent:" in line for line in ci_fast_checks.failures(self.repo, "origin/main")))
        self.assertTrue(self.ship.fix_trailer("VSC-CC1"))
        self.assertEqual(git(self.repo, "log", "-1", "--format=%P").stdout.strip(), bare)
        self.assertIn(f"Agent-for: {bare[:7]}", git(self.repo, "log", "-1", "--format=%B").stdout)
        self.assertEqual(ci_fast_checks.failures(self.repo, "origin/main"), [])
        self.assertFalse(self.ship.fix_trailer("VSC-CC1"))  # nothing left to fix: no second commit

    def test_a_format_fix_is_committed_and_lint_rerun_once(self):
        self.commit(self.repo, "f.py", "x=1\n", "code\n\nAgent: VSC-CC1")
        self.assertTrue(self.ship.fix_lint("VSC-CC1"))
        self.assertEqual((self.repo / "f.py").read_text(), "x = 1\n")
        self.assertTrue(git(self.repo, "log", "-1", "--format=%s").stdout.startswith("Format: ruff format on 1 file"))
        self.assertEqual(git(self.repo, "status", "--porcelain").stdout, "")

    def test_a_dry_run_writes_a_description_ci_accepts_and_pushes_nothing(self):
        self.commit(self.repo, "b.txt", "b\n", "[LIFE-9] the work\n\nAgent: VSC-CC1")
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "a second step with no line")
        self.advance_main()
        self.assertIsNone(self.ship.ship(dry_run=True))
        body = "\n".join(self.lines)
        for line in ("Local tests: 3 tests", "Time: total", "Tokens: ", "Code done: 20", "Agent: VSC-CC1", "[LIFE-9]"):
            self.assertIn(line, body)
        self.assertIn("Fixed by lifeos-ship: Agent line for", body)
        self.assertEqual(ci_fast_checks.failures(self.repo, "origin/main"), [])
        self.assertNotEqual(
            git(self.repo, "ls-remote", "--exit-code", "origin", "life/LIFE-9/vsc-cc1", check=False).returncode, 0
        )

    def test_a_plain_push_succeeds_after_the_origin_branch_moved_and_main_and_a_dirty_tree_are_refused(self):
        self.commit(self.repo, "b.txt", "b\n", "work\n\nAgent: VSC-CC1")
        git(self.repo, "push", "-q", "-u", "origin", "life/LIFE-9/vsc-cc1")
        other = self.clone("other")
        git(other, "checkout", "-q", "life/LIFE-9/vsc-cc1")
        self.commit(other, "c.txt", "c\n", "another window\n\nAgent: ORCA-CX1")
        git(other, "push", "-q", "origin", "life/LIFE-9/vsc-cc1")
        self.commit(self.repo, "d.txt", "d\n", "more\n\nAgent: VSC-CC1")
        self.assertNotEqual(git(self.repo, "push", "-q", "origin", "life/LIFE-9/vsc-cc1", check=False).returncode, 0)
        self.ship.sync("VSC-CC1", "life/LIFE-9/vsc-cc1")
        self.assertEqual(git(self.repo, "push", "-q", "origin", "life/LIFE-9/vsc-cc1", check=False).returncode, 0)
        (self.repo / "e.txt").write_text("dirty\n")
        with self.assertRaises(ship.Stop) as stop:
            self.ship.ship(dry_run=True)
        self.assertIn("uncommitted", str(stop.exception))
        with self.assertRaises(ship.Stop) as stop:
            ship.Ship(self.main, out=self.lines.append).ship(dry_run=True)
        self.assertIn("not main", str(stop.exception))


if __name__ == "__main__":
    unittest.main()
