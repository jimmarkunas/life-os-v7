"""(synthetic) the lifeos-git wrapper and its Codex rules file. Dec 5 2026 (Jim): a started Orca Codex window runs in a sandbox that keeps every `.git`
read-only, so it cannot stage, commit or push; the wrapper permits only its own host-made worktree and runs the repository's own hooks."""

import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
MAC = ROOT / "lifeos" / "edge" / "agent_start" / "mac"
WRAPPER = MAC / "lifeos-git"
RULES = MAC / "lifeos-git.rules.tmpl"
CODEX = shutil.which("codex") or str(pathlib.Path.home() / ".local/bin/codex")
GUARD = "lifeos/platform/public_repo_guard.py"
CLEAN_ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
FAST_FILES = (  # what the wrapper takes from origin/main to run CI's fast checks before a push
    "tools/ci_fast_checks.py",
    "tools/agent_trailer_check.py",
    "tools/secret_diff.py",
    "tools/tailnet_host_guard.py",
    "tests/__init__.py",
    "tests/contracts/__init__.py",
    "tests/contracts/test_privacy.py",
    "tests/contracts/private_text_hashes.txt",
)


def git(cwd, *args, check=True):
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=CLEAN_ENV)
    if check and done.returncode:
        raise AssertionError(done.stderr)
    return done


class Wrapper(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        origin = self.tmp / "origin.git"
        git(self.tmp, "init", "-q", "--bare", "-b", "main", str(origin))
        self.repo = self.tmp / "repo"
        git(self.tmp, "clone", "-q", str(origin), str(self.repo))
        git(self.repo, "config", "user.email", "a@example.com")
        git(self.repo, "config", "user.name", "t")
        (self.repo / "lifeos/platform").mkdir(parents=True)
        (self.repo / "tools").mkdir()
        (self.repo / GUARD).write_text(
            "import sys\nsys.exit(0)\n"
        )  # the real guard is the repo's; here it only has to run
        (self.repo / "tools/install_hooks.sh").write_text((ROOT / "tools/install_hooks.sh").read_text())
        (self.repo / "a.txt").write_text("a\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "init", "--no-verify")
        git(self.repo, "push", "-q", "origin", "HEAD:main")
        git(self.repo, "fetch", "-q", "origin", "main")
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
        (self.state / "worktrees").mkdir(parents=True)
        self.wt = self.repo / ".claude/worktrees/orca-cx1-life-9"
        git(self.repo, "worktree", "add", "-q", "-b", "life/LIFE-9/orca-cx1", str(self.wt), "origin/main")
        subprocess.run(["sh", "tools/install_hooks.sh"], cwd=self.wt, check=True, capture_output=True, env=CLEAN_ENV)
        self.register(self.wt, "life/LIFE-9/orca-cx1")
        self.env = {
            **CLEAN_ENV,
            "LIFEOS_AGENT_START_STATE": str(self.state),
            "LIFEOS_WORKTREE": str(self.wt),
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "a@example.com",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "a@example.com",
        }

    def register(self, path, branch):
        (self.state / "worktrees" / path.name).write_text(
            f"path={path}\nbranch={branch}\nagent=orca-cx1\nticket=LIFE-9\nkey=k\n"
        )

    def run_it(self, *args, cwd=None, env=None):
        return subprocess.run(
            ["sh", str(WRAPPER), *args],
            cwd=cwd or self.wt,
            capture_output=True,
            text=True,
            env=env or self.env,
            timeout=60,
        )

    def refused(self, done, code):
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn(f"lifeos-git: refused {code}", done.stderr)

    def test_a_window_stages_and_commits_in_its_own_worktree_and_the_hook_runs(self):
        (self.wt / "b.txt").write_text("b\n")
        self.assertEqual(self.run_it("add", "b.txt").returncode, 0)
        (self.wt / GUARD).write_text("raise SystemExit(0)\n")
        done = self.run_it("commit", "-m", "x")
        self.refused(
            done, "guard_changed"
        )  # the guard file differs from origin/main: the window cannot commit its way past the hook
        git(self.wt, "checkout", "--", GUARD)
        done = self.run_it("commit", "-m", "x")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(git(self.wt, "log", "-1", "--format=%s").stdout.strip(), "x")

    def test_the_variables_a_real_codex_window_carries_are_accepted_and_their_programs_never_run(self):
        marker = self.tmp / "ran"
        env = {
            **self.env,
            "GIT_EDITOR": f"touch {marker}; true",  # Codex sets GIT_EDITOR in every window; the wrapper replaces it
            "GIT_PAGER": f"touch {marker}",
            "GIT_ASKPASS": f"touch {marker}",
            "GIT_TERMINAL_PROMPT": "0",
        }
        (self.wt / "b.txt").write_text("b\n")
        self.assertEqual(self.run_it("add", "b.txt", env=env).returncode, 0)
        done = self.run_it("commit", env=env)  # no message: git would start the editor
        self.assertNotEqual(done.returncode, 0)
        self.assertNotIn("lifeos-git: refused", done.stderr)
        self.assertFalse(marker.exists())
        self.assertEqual(self.run_it("commit", "-m", "ok", env=env).returncode, 0)

    def test_the_hook_really_runs_and_can_refuse_the_commit(self):
        hook = (
            pathlib.Path(git(self.wt, "rev-parse", "--path-format=absolute", "--git-path", "hooks").stdout.strip())
            / "pre-commit"
        )
        self.assertIn("public-repo-guard", hook.read_text())
        # the real guard refuses a personal address, so the commit is refused by the hook, not by the wrapper
        shutil.copy(ROOT / GUARD, self.repo / GUARD)
        git(self.repo, "add", GUARD)
        git(self.repo, "commit", "-qm", "real guard", "--no-verify")
        git(self.repo, "push", "-q", "origin", "HEAD:main")
        git(self.repo, "fetch", "-q", "origin", "main")
        git(self.wt, "merge", "-q", "--ff-only", "origin/main")
        (self.wt / "c.txt").write_text("jimmarkunas" + "@gmail.com\n")
        self.assertEqual(self.run_it("add", "c.txt").returncode, 0)
        done = self.run_it("commit", "-m", "leak")
        self.assertNotEqual(done.returncode, 0)
        self.assertNotIn("lifeos-git: refused", done.stderr)  # git's own hook said no
        self.assertEqual(git(self.wt, "log", "-1", "--format=%s").stdout.strip(), "real guard")

    def with_fast_checks_on_main(self):
        """origin/main gets CI's fast-check scripts, the copy the wrapper runs; -> an environment push accepts (no GIT_*)."""
        for f in FAST_FILES:
            (self.repo / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / f, self.repo / f)
        git(self.repo, "add", *FAST_FILES)
        git(self.repo, "commit", "-qm", "fast checks\n\nAgent: VSC-CC1", "--no-verify")
        git(self.repo, "push", "-q", "origin", "HEAD:main")
        git(self.wt, "fetch", "-q", "origin", "main")
        git(self.wt, "rebase", "-q", "origin/main")
        return {k: v for k, v in self.env.items() if not k.startswith("GIT_")}

    def test_push_runs_cis_fast_checks_from_main_and_refuses_a_commit_without_the_trailer(self):
        for f in FAST_FILES:  # the wrapper archives exactly these from main
            self.assertIn(f, WRAPPER.read_text())
        env = self.with_fast_checks_on_main()
        (self.wt / "b.txt").write_text("b\n")
        self.assertEqual(self.run_it("add", "b.txt").returncode, 0)
        self.assertEqual(self.run_it("commit", "-m", "no trailer").returncode, 0)
        done = self.run_it("push", env=env)
        self.refused(done, "ci_fast_checks_failed")
        self.assertIn("1 commit(s) have no `Agent:` trailer", done.stderr)
        self.assertNotIn("life/LIFE-9/orca-cx1", git(self.repo, "ls-remote", "origin").stdout)  # nothing was pushed

    def test_push_with_the_fast_checks_passing_reaches_origin(self):
        env = self.with_fast_checks_on_main()
        (self.wt / "b.txt").write_text("b\n")
        self.assertEqual(self.run_it("add", "b.txt").returncode, 0)
        self.assertEqual(self.run_it("commit", "-m", "b\n\nAgent: ORCA-CX1").returncode, 0)
        done = self.run_it("push", env=env)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("ci fast checks: ok", done.stderr)
        self.assertIn("life/LIFE-9/orca-cx1", git(self.repo, "ls-remote", "origin").stdout)

    def test_check_runs_every_window_check_and_changes_nothing(self):
        env = {k: v for k, v in self.env.items() if not k.startswith("GIT_")}
        done = self.run_it("check", env=env)
        self.assertEqual((done.returncode, done.stdout), (0, "lifeos-git: check ok orca-cx1\n"), done.stderr)
        self.refused(self.run_it("check", "--x", env=env), "check_arguments_not_allowed")
        self.refused(self.run_it("check"), "git_environment_not_allowed")  # like push, it takes no git variable at all
        self.refused(self.run_it("check", env={**env, "LIFEOS_WORKTREE": str(self.repo)}), "not_this_windows_worktree")
        (self.wt / GUARD).write_text("raise SystemExit(0)\n")
        self.refused(self.run_it("check", env=env), "guard_changed")
        self.assertEqual(git(self.wt, "log", "-1", "--format=%s").stdout.strip(), "init")

    def ship(self, *args, env=None):
        return subprocess.run(
            ["sh", str(MAC / "lifeos-ship"), *args], cwd=self.wt, capture_output=True, text=True, env=env, timeout=120
        )

    def test_lifeos_ship_takes_only_its_four_options_and_no_git_variable(self):
        env = {k: v for k, v in self.env.items() if not k.startswith("GIT_")}
        for args, code in (
            (["--box", "/bin/sh"], "argument_not_allowed"),
            (["--root", "/tmp"], "argument_not_allowed"),
            (["--title=x"], "argument_not_allowed"),
            (["--summary", "f", "--bo", "x"], "argument_not_allowed"),
            (["--title"], "argument_value_missing"),
        ):
            done = self.ship(*args, env=env)
            self.assertEqual((done.returncode, done.stderr), (2, f"lifeos-ship: refused {code}\n"), args)
        self.assertIn(
            "lifeos-ship: refused git_environment_not_allowed", self.ship(env={**env, "GIT_DIR": "/x"}).stderr
        )
        for carried in ("GIT_EDITOR", "GIT_PAGER"):  # a real window carries these; they are dropped, never refused
            done = self.ship("--box", "x", env={**env, carried: "touch /tmp/never"})
            self.assertEqual(done.stderr, "lifeos-ship: refused argument_not_allowed\n", carried)
        self.assertIn(
            "refused git_executable_override_not_allowed", self.ship(env={**env, "LIFEOS_GIT_REAL": "/x"}).stderr
        )
        done = self.ship(
            env={**env, "LIFEOS_WORKTREE": str(self.repo)}
        )  # the window checks come first, from lifeos-git
        self.assertEqual(done.returncode, 2)
        self.assertIn("lifeos-git: refused not_this_windows_worktree", done.stderr)
        done = self.ship("--dry-run", env=env)  # main has no tools/ship.py yet: nothing from the window is run instead
        self.assertEqual((done.returncode, done.stderr.splitlines()[-1]), (2, "lifeos-ship: refused ship_not_on_main"))

    @unittest.skipUnless(os.path.exists("/usr/bin/sandbox-exec"), "the box is macOS sandbox-exec")
    def test_lifeos_ship_runs_mains_ship_and_the_windows_own_code_only_in_the_box(self):
        for f in (*FAST_FILES, "tools/ship.py", "tools/open_pr.py", "tools/session_tokens.py", "tools/automerge.sh"):
            (self.repo / f).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / f).write_bytes((ROOT / f).read_bytes())
        escaped = (
            pathlib.Path.home() / f".lifeos-box-probe-{os.getpid()}"
        )  # outside the worktree and temp: the box denies the write
        self.addCleanup(lambda: escaped.unlink(missing_ok=True))
        (
            self.repo / "tools/test.sh"
        ).write_text(  # the window's own code: inside the box it cannot write outside the worktree
            f'#!/bin/sh\ntouch {escaped} 2>/dev/null\n[ "$1" = --quick ] && echo "test.sh: 2 tests ran, exit 0, 1 s"\nexit 0\n'
        )
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "tools\n\nAgent: ORCA-CX1", "--no-verify")
        git(self.repo, "push", "-q", "origin", "HEAD:main")
        home = self.tmp / "home"
        (home / ".lifeos/agent-start/worktrees").mkdir(parents=True)
        reg = self.state / "worktrees" / self.wt.name
        (home / ".lifeos/agent-start/worktrees" / self.wt.name).write_text(reg.read_text())
        (self.wt / "b.txt").write_text("b\n")
        git(self.wt, "add", "b.txt")
        git(self.wt, "commit", "-qm", "[LIFE-9] work with no line")
        env = {**{k: v for k, v in self.env.items() if not k.startswith("GIT_")}, "HOME": str(home)}
        done = self.ship("--dry-run", env=env)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("lifeos-git: check ok orca-cx1", done.stderr)
        self.assertIn("lifeos-ship: merged origin/main", done.stdout)
        self.assertIn("Agent-for:", git(self.wt, "log", "--format=%B", "-3").stdout)  # the fix is a new commit
        self.assertIn("Local tests: 2 tests", done.stdout)
        self.assertIn("Agent: ORCA-CX1", done.stdout)
        self.assertIn("dry run OK, nothing pushed", done.stdout)
        self.assertFalse(escaped.exists())  # the window's test.sh ran, but only inside lifeos-box
        self.assertNotIn("life/LIFE-9/orca-cx1", git(self.repo, "ls-remote", "origin").stdout)

    def test_every_other_verb_is_refused(self):
        for verb in (
            "reset",
            "checkout",
            "branch",
            "worktree",
            "config",
            "rebase",
            "merge",
            "clean",
            "stash",
            "-C",
        ):
            self.refused(self.run_it(verb), "verb_not_allowed")
        self.refused(self.run_it(), "usage: lifeos-git add|commit ...")

    def test_the_primary_checkout_another_worktree_and_an_outside_directory_are_refused(self):
        self.refused(self.run_it("add", "a.txt", cwd=self.repo), "not_this_windows_worktree")
        other = self.repo / ".claude/worktrees/orca-cx2-life-8"
        git(self.repo, "worktree", "add", "-q", "-b", "life/LIFE-8/orca-cx2", str(other), "origin/main")
        self.register(other, "life/LIFE-8/orca-cx2")  # registered, but another window's
        self.refused(self.run_it("add", "a.txt", cwd=other), "not_this_windows_worktree")
        outside = self.tmp / "outside"
        outside.mkdir()
        git(outside, "init", "-q")
        self.refused(self.run_it("add", ".", cwd=outside), "not_this_windows_worktree")
        self.refused(self.run_it("add", ".", cwd=self.tmp), "not_in_a_repository")
        env = {
            **self.env,
            "LIFEOS_WORKTREE": str(self.repo),
        }  # naming the primary checkout as the window's worktree does not make it one
        self.refused(self.run_it("add", "a.txt", cwd=self.repo, env=env), "worktree_not_registered")

    def test_a_folder_without_a_registry_entry_or_branch_is_refused_with_or_without_the_variable(self):
        env = {k: v for k, v in self.env.items() if k != "LIFEOS_WORKTREE"}
        self.assertEqual(self.run_it("add", "a.txt", env=env).returncode, 0)  # unset: the folder it runs in
        self.refused(self.run_it("add", "a.txt", cwd=self.tmp, env=env), "no_worktree_for_this_window")
        self.refused(self.run_it("add", "a.txt", cwd=self.repo, env=env), "worktree_not_registered")
        git(self.repo, "checkout", "-q", "-b", "life/LIFE-9/p")
        self.register(self.repo, "life/LIFE-9/p")
        self.refused(self.run_it("add", "a.txt", cwd=self.repo, env=env), "primary_checkout_is_not_a_window_worktree")
        (self.state / "worktrees" / self.wt.name).unlink()
        for each in (self.env, env):
            self.refused(self.run_it("add", "a.txt", env=each), "worktree_not_registered")
        self.register(self.wt, "life/LIFE-9/orca-cx1")
        git(self.wt, "checkout", "-q", "-b", "life/LIFE-9/other")
        self.refused(self.run_it("add", "a.txt"), "branch_is_not_the_registered_one")

    def test_a_bad_registry_entry_is_refused(self):
        self.register(self.wt, "main")
        self.refused(self.run_it("add", "a.txt"), "registry_branch_invalid")
        (self.state / "worktrees" / self.wt.name).write_text("path=/elsewhere\nbranch=life/LIFE-9/orca-cx1\n")
        self.refused(self.run_it("add", "a.txt"), "registry_path_mismatch")

    def test_no_verify_in_any_spelling_a_git_environment_and_a_redirecting_option_are_refused(self):
        (self.wt / "b.txt").write_text("b\n")
        self.assertEqual(self.run_it("add", "b.txt").returncode, 0)
        for flags in (["--no-verify"], ["-n"], ["-nm"], ["-an"], ["--no-verify=1"], ["--template", "x"]):
            self.refused(self.run_it("commit", *flags, "-m", "x"), "hook_bypass_not_allowed")
        for flag in ("-C", "-c", "--git-dir", "--work-tree=/x", "--exec-path"):
            self.refused(self.run_it("commit", flag, "x", "-m", "x"), "option_not_allowed")
        for var in (
            "GIT_DIR",
            "GIT_WORK_TREE",
            "GIT_INDEX_FILE",
            "GIT_CONFIG_GLOBAL",
            "GIT_CONFIG_COUNT",
            "GIT_EXEC_PATH",
        ):
            self.refused(self.run_it("add", "b.txt", env={**self.env, var: "/tmp/x"}), "git_environment_not_allowed")
        self.assertEqual(git(self.wt, "log", "-1", "--format=%s").stdout.strip(), "init")

    def test_a_hooks_path_or_missing_hooks_or_a_primary_checkout_are_refused(self):
        git(self.repo, "config", "core.hooksPath", "/tmp/x")
        self.refused(self.run_it("add", "a.txt"), "hooks_path_is_set")
        git(self.repo, "config", "--unset", "core.hooksPath")
        hooks = pathlib.Path(git(self.wt, "rev-parse", "--path-format=absolute", "--git-path", "hooks").stdout.strip())
        (hooks / "commit-msg").unlink()
        self.assertEqual(self.run_it("add", "a.txt").returncode, 0)  # staging needs no hook
        self.refused(self.run_it("commit", "-m", "x"), "hooks_not_installed")

    def test_the_install_hooks_file_changed_is_refused_too(self):
        (self.wt / "tools/install_hooks.sh").write_text("exit 0\n")
        self.refused(self.run_it("commit", "-m", "x"), "guard_changed")

    @unittest.skipUnless(os.path.exists(CODEX), "codex CLI not installed here")
    def test_the_rules_allow_only_the_wrapper_add_and_commit_and_nothing_else_leaves_the_sandbox(self):
        rules = pathlib.Path(tempfile.mkdtemp()) / "lifeos-git.rules"
        rules.write_text(RULES.read_text().replace("__HOME__", "/Users/x"))

        def check(*command):
            done = subprocess.run(
                [CODEX, "execpolicy", "check", "--rules", str(rules), "--", *command],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(done.returncode, 0, done.stderr)
            return json.loads(done.stdout).get("decision") == "allow"

        bin_ = "/Users/x/.lifeos/bin/lifeos-git"
        self.assertTrue(check(bin_, "add", "a.txt"))
        self.assertTrue(check(bin_, "commit", "-m", "x"))
        self.assertTrue(check(bin_, "push"))
        self.assertTrue(check("/Users/x/.lifeos/bin/lifeos-test"))
        self.assertTrue(check("/Users/x/.lifeos/bin/lifeos-ship", "--dry-run"))
        self.assertFalse(check("/Users/x/.lifeos/bin/lifeos-box", "all"))  # only through lifeos-test or lifeos-ship
        for command in (
            (bin_, "reset", "--hard"),
            (bin_, "merge"),
            (bin_, "pull"),
            (bin_,),
            ("git", "push"),
            ("git", "add", "a.txt"),
            ("git", "commit", "-m", "x"),
            ("/usr/bin/git", "commit", "-m", "x"),
            ("/Users/y/.lifeos/bin/lifeos-git", "commit"),
            ("sh", bin_, "commit"),
        ):
            self.assertFalse(check(*command), command)


class SuiteWrapper(unittest.TestCase):
    def test_it_refuses_arguments_git_variables_and_any_unregistered_directory(self):
        home = tempfile.mkdtemp()
        base = {"PATH": "/usr/bin:/bin", "HOME": home}
        repo, box = pathlib.Path(home) / "r", pathlib.Path(home) / "r/.claude/worktrees/w"
        for path in (repo, box):  # variable unset: the folder it runs in is the worktree it checks
            git(home, "init", "-q", str(path))
        for path, code in (
            (repo, "primary_checkout_is_not_a_window_worktree"),
            (box, "worktree_not_registered"),
        ):
            done = subprocess.run(
                ["/bin/sh", str(MAC / "lifeos-test")], cwd=path, env=base, capture_output=True, text=True
            )
            self.assertEqual((done.returncode, done.stderr), (2, f"lifeos-test: refused {code}\n"))
        for args, extra, code in (
            (["tests.x"], {}, "arguments_not_allowed"),
            ([], {"GIT_DIR": "/x"}, "git_environment_not_allowed"),
            ([], {"GIT_PAGER": "cat"}, "no_worktree_for_this_window"),
            ([], {"LIFEOS_WORKTREE": home}, "primary_checkout_is_not_a_window_worktree"),
        ):
            done = subprocess.run(
                ["/bin/sh", str(MAC / "lifeos-test"), *args],
                cwd=home,
                env={**base, **extra},
                capture_output=True,
                text=True,
            )
            self.assertEqual((done.returncode, done.stderr), (2, f"lifeos-test: refused {code}\n"))
        for mode in ("x", "--all", "sh"):  # the box runs one of four fixed modes, never a command
            done = subprocess.run(
                ["/bin/sh", str(MAC / "lifeos-box"), mode], cwd=home, env=base, capture_output=True, text=True
            )
            self.assertEqual((done.returncode, done.stderr), (2, "lifeos-box: refused mode_not_allowed\n"))


if __name__ == "__main__":
    unittest.main()
