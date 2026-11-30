"""tools/open_pr.py refuses, before any push, everything CI's pull request checks would refuse"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

import open_pr  # noqa: E402


def fake(outputs):
    def run(cmd, **_):
        for needle, (code, out) in outputs.items():
            if needle in " ".join(cmd):
                return subprocess.CompletedProcess(cmd, code, out, "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    return run


class Refusals(unittest.TestCase):
    def go(self, outputs, title="[LIFE-1] x"):
        with tempfile.NamedTemporaryFile("w", suffix=".txt") as summary:
            summary.write("what changed")
            summary.flush()
            with mock.patch.object(open_pr.subprocess, "run", fake(outputs)):
                with self.assertRaises(SystemExit) as stop:
                    open_pr.main(["--title", title, "--summary", summary.name, "--dry-run"])
        return str(stop.exception)

    def test_main_a_dirty_tree_a_stale_branch_a_merge_commit_and_a_missing_trailer_are_each_refused_before_any_push(
        self,
    ):
        base = {"branch --show-current": (0, "life/LIFE-1/x\n")}
        self.assertIn("work branch", self.go({"branch --show-current": (0, "main\n")}))
        self.assertIn("work branch", self.go(base, title="no ticket"))
        self.assertIn("uncommitted", self.go({**base, "status --porcelain": (0, " M a.py\n")}))
        self.assertIn("behind origin/main", self.go({**base, "--is-ancestor": (1, "")}))
        self.assertIn("merge commit", self.go({**base, "rev-list --merges": (0, "abc\n")}))
        self.assertIn(
            "lack the `Agent:", self.go({**base, "rev-list --reverse": (0, "abc123\n"), "log -1": (0, "[LIFE-1] x\n")})
        )
        self.assertIn("no commits", self.go(base))
        ready = {
            **base,
            "rev-list --reverse": (0, "abc123\n"),
            "log -1": (0, "[LIFE-1] x\n\nAgent: APP-CC2\n"),
        }
        self.assertIn("test.sh --lint", self.go({**ready, "tools/test.sh --lint": (1, "would reformat")}))


if __name__ == "__main__":
    unittest.main()
