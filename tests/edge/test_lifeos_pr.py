"""Tests for lifeos-pr: one PR-create command for the window's registered branch."""

import json
import os
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
WRAPPER = ROOT / "lifeos" / "edge" / "agent_start" / "mac" / "lifeos-pr"
CLEAN_ENV = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}


def git(cwd, *args):
    result = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=CLEAN_ENV)
    if result.returncode:
        raise AssertionError(result.stderr)
    return result.stdout.strip()


class LifeosPr(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "--initial-branch=main")
        git(self.repo, "config", "user.name", "test")
        git(self.repo, "config", "user.email", "test@example.com")
        (self.repo / "file.txt").write_text("fixture\n")
        git(self.repo, "add", "file.txt")
        git(self.repo, "commit", "-qm", "initial", "--no-verify")
        git(self.repo, "init", "-q", "--bare", str(self.tmp / "origin.git"))
        git(self.repo, "remote", "add", "origin", str(self.tmp / "origin.git"))
        git(self.repo, "push", "-q", "-u", "origin", "main")
        self.worktree = self.repo / ".claude/worktrees/vsc-cx1-life-1300"
        git(self.repo, "worktree", "add", "-q", "-b", "life/LIFE-1300/vsc-cx1", str(self.worktree), "main")
        (self.worktree / "file.txt").write_text("latest\n")
        git(self.worktree, "commit", "-qam", "latest change\n\nCommit details", "--no-verify")
        git(self.worktree, "push", "-q", "-u", "origin", "life/LIFE-1300/vsc-cx1")
        self.state = self.tmp / "state"
        (self.state).mkdir(parents=True, exist_ok=True)
        (self.state / "roster.json").write_text(
            json.dumps(
                {
                    "agents": [
                        {"agent": a, "surface": "orca", "commit": True} for a in ("orca-cx1", "orca-cx2", "vsc-cx1")
                    ]
                }
            )
        )  # the Agent Directory copy the wrappers read
        registry = self.state / "worktrees" / self.worktree.name
        registry.parent.mkdir(parents=True)
        self.write_registry("life/LIFE-1300/vsc-cx1", "LIFE-1300", "vsc-cx1")
        self.ghbin = self.tmp / "bin"
        self.ghbin.mkdir()
        self.gh_log = self.tmp / "gh.json"
        self.gh = self.ghbin / "gh"
        self.gh.write_text(
            "#!/usr/bin/env python3\n"
            "import json, os, sys\n"
            "with open(os.environ['GH_LOG'], 'w') as f: json.dump(sys.argv[1:], f)\n"
            "if sys.argv[2] == 'create' and 'GH_FAIL' in os.environ: sys.exit(int(os.environ['GH_FAIL']))\n"
            "print(os.environ.get('GH_OPEN', '') if sys.argv[2] == 'list' else 'https://example.invalid/pull/1')\n"
        )
        self.gh.chmod(0o755)
        self.env = {
            **CLEAN_ENV,
            "HOME": str(self.tmp),
            "PATH": str(self.ghbin) + os.pathsep + os.environ["PATH"],
            "GH_LOG": str(self.gh_log),
            "LIFEOS_AGENT_START_STATE": str(self.state),
            "LIFEOS_WORKTREE": str(self.worktree),
        }

    def write_registry(self, branch, ticket, agent):
        (self.state / "worktrees" / self.worktree.name).write_text(
            f"path={self.worktree}\nbranch={branch}\nagent={agent}\nticket={ticket}\n"
        )

    def run_it(self, *args, cwd=None, env=None):
        return subprocess.run(
            ["sh", str(WRAPPER), *args],
            cwd=cwd or self.worktree,
            capture_output=True,
            text=True,
            env=env or self.env,
            timeout=15,
        )

    def refused(self, result, code):
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn(f"lifeos-pr: refused {code}", result.stderr)
        self.assertFalse(self.gh_log.exists(), "gh must not run on a refusal")

    def test_a_failed_create_prints_the_open_pr_and_else_keeps_the_failure(self):
        url = "https://example.invalid/pull/2"
        for found, code, out in ((url, 0, url), ("", 3, "")):
            result = self.run_it(env={**self.env, "GH_FAIL": "3", "GH_OPEN": found})
            self.assertEqual((result.returncode, result.stdout.strip()), (code, out), result.stderr)

    def test_without_the_variable_the_folder_must_be_a_registered_linked_worktree(self):
        env = {key: value for key, value in self.env.items() if key != "LIFEOS_WORKTREE"}
        self.refused(self.run_it(cwd=self.repo, env=env), "worktree_not_registered")
        self.assertEqual(self.run_it(env=env).returncode, 0)

    def test_refuses_every_argument_before_running_gh(self):
        self.refused(self.run_it("--title", "other"), "arguments_not_allowed")

    def test_refuses_main_before_running_gh(self):
        main_state = self.state / "worktrees" / self.repo.name
        main_state.write_text(f"path={self.repo}\nbranch=main\nagent=vsc-cx1\nticket=LIFE-1300\n")
        env = {**self.env, "LIFEOS_WORKTREE": str(self.repo)}
        self.refused(self.run_it(cwd=self.repo, env=env), "protected_branch")

    def test_refuses_a_branch_outside_the_registered_branch_pattern(self):
        self.write_registry("feature/try", "LIFE-1300", "vsc-cx1")
        self.refused(self.run_it(), "branch_not_allowed")

    def test_refuses_when_current_branch_is_not_the_registered_branch(self):
        self.write_registry("life/LIFE-1300/other-agent", "LIFE-1300", "other-agent")
        self.refused(self.run_it(), "branch_is_not_the_registered_one")

    def test_runs_only_gh_pr_create_for_main_with_ticket_and_latest_commit_message(self):
        result = self.run_it()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            json.loads(self.gh_log.read_text()),
            [
                "pr",
                "create",
                "--base",
                "main",
                "--title",
                "[LIFE-1300] latest change",
                "--body",
                "Ticket: LIFE-1300\n\nLatest commit:\nlatest change\n\nCommit details",
            ],
        )
        self.assertNotIn("token", result.stdout.lower() + result.stderr.lower())

    def add_check(self, line):
        script = self.worktree / "tools" / "pre_pr_check.py"
        script.parent.mkdir(exist_ok=True)
        script.write_text(f"print({line!r})\n")

    def test_a_failing_pre_pr_check_refuses_with_its_one_line_before_gh(self):
        self.add_check("pre-PR check: FAILED: the PR text needs a `Tokens:` line")
        self.refused(self.run_it(), "pre_pr_check: FAILED: the PR text needs a `Tokens:` line")

    def test_a_passing_pre_pr_check_lets_gh_open_the_pr(self):
        self.add_check("pre-PR check: ok")
        self.assertEqual(self.run_it().returncode, 0)
        self.assertTrue(self.gh_log.exists())

    def test_a_branch_without_the_pre_pr_check_opens_with_a_note(self):
        result = self.run_it()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("tools/pre_pr_check.py is not in this branch", result.stderr)


if __name__ == "__main__":
    unittest.main()
