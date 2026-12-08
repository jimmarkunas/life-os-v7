"""tools/worktree_recover.py: a claimed branch's missing worktree comes back from the branch, nothing committed is lost, nothing is forced."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools import worktree_recover as W


def run(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


class Recover(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.origin = self.tmp / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True)
        self.repo = self.tmp / "repo"
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.repo)], check=True, capture_output=True)
        for key, val in (("user.email", "t@example.com"), ("user.name", "T")):
            run(self.repo, "config", key, val)
        (self.repo / "a.txt").write_text("one\n")
        run(self.repo, "add", "a.txt")
        run(self.repo, "commit", "-q", "-m", "first")
        run(self.repo, "push", "-q", "origin", "main")

    def make_worktree(self, branch="work/one"):
        folder = self.tmp / "wt"
        run(self.repo, "worktree", "add", "-q", "-b", branch, str(folder))
        (folder / "b.txt").write_text("committed work\n")
        run(folder, "add", "b.txt")
        run(folder, "commit", "-q", "-m", "work")
        return folder, run(folder, "rev-parse", "--short", "HEAD")

    def test_a_vanished_folder_comes_back_at_the_same_tip_with_its_committed_files(self):
        folder, tip = self.make_worktree()
        shutil.rmtree(folder)
        out = W.recover(self.repo, "work/one", folder)
        self.assertEqual((out["state"], out["tip"]), ("recovered", tip))
        self.assertEqual((folder / "b.txt").read_text(), "committed work\n")
        self.assertEqual(run(self.repo, "rev-parse", "--short", "work/one"), tip)

    def test_a_second_call_finds_it_present_and_changes_nothing(self):
        folder, tip = self.make_worktree()
        shutil.rmtree(folder)
        W.recover(self.repo, "work/one", folder)
        (folder / "b.txt").write_text("edited, not committed\n")
        out = W.recover(self.repo, "work/one", folder)
        self.assertEqual((out["state"], out["tip"]), ("present", tip))
        self.assertEqual((folder / "b.txt").read_text(), "edited, not committed\n")

    def test_a_branch_only_on_origin_becomes_a_local_branch_at_the_origin_tip(self):
        folder, tip = self.make_worktree()
        run(self.repo, "push", "-q", "origin", "work/one")
        shutil.rmtree(folder)
        run(self.repo, "worktree", "prune")
        run(self.repo, "branch", "-q", "-D", "work/one")
        out = W.recover(self.repo, "work/one", folder)
        self.assertEqual((out["state"], out["tip"]), ("recovered", tip))
        self.assertEqual(run(self.repo, "rev-parse", "--short", "work/one"), tip)

    def test_an_unknown_branch_a_used_folder_a_branch_elsewhere_and_a_bad_name_are_refused_and_change_nothing(self):
        self.assertEqual(W.recover(self.repo, "work/none", self.tmp / "x")["state"], "no_branch")
        self.assertFalse((self.tmp / "x").exists())
        folder, tip = self.make_worktree()
        shutil.rmtree(folder)
        folder.mkdir()
        (folder / "keep.txt").write_text("not a worktree\n")
        self.assertEqual(W.recover(self.repo, "work/one", folder)["state"], "path_in_use")
        self.assertEqual((folder / "keep.txt").read_text(), "not a worktree\n")
        shutil.rmtree(folder)
        W.recover(self.repo, "work/one", folder)
        self.assertEqual(W.recover(self.repo, "work/one", self.tmp / "other")["state"], "branch_checked_out")
        self.assertFalse((self.tmp / "other").exists())
        for bad in ("", "../x", "a b", "-x", "work/"):
            self.assertEqual(W.recover(self.repo, bad, self.tmp / "y")["state"], "bad_request", bad)


if __name__ == "__main__":
    unittest.main()
