from tests.edge.test_agent_start import *  # noqa: F403,F405


class CodexWorktree(Base):
    """the host makes the window's worktree and installs the hooks before the sandboxed window starts."""

    def setUp(self):
        super().setUp()
        self.codex_home = self.state / "codex-home"
        self.codex_home.mkdir()
        (self.codex_home / "config.toml").write_text("")
        (self.codex_home / "auth.json").write_text("{}")

    def start(self, ticket="LIFE-5", key="k5"):
        return self.run_script(f"start codex {ticket} {key} orca")

    def wt(self, name="orca-cx1", ticket="LIFE-5"):
        return (self.home / "repo").resolve() / ".claude/worktrees" / f"{name}-{ticket.lower()}"

    def lifeos_git_env(self, worktree, fake_git=None, **extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(
            HOME=str(self.home), LIFEOS_AGENT_START_STATE=str(self.state), LIFEOS_WORKTREE=str(worktree), **extra
        )
        if fake_git:
            env["LIFEOS_GIT_REAL"] = str(fake_git)
        return env

    def run_lifeos_git(self, *args, cwd=None, env=None):
        return subprocess.run(
            ["/bin/sh", str(MAC / "lifeos-git"), *args],
            cwd=cwd or self.wt(),
            capture_output=True,
            text=True,
            env=env or self.lifeos_git_env(self.wt()),
            timeout=30,
            check=False,
        )

    def fake_git(self):
        fake = self.home / "git-real"
        fake.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$FAKE_GIT_LOG"\nexec /usr/bin/git "$@"\n')
        fake.chmod(0o755)
        return fake

    def assert_push_refused(self, done, reason, log=None):
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertEqual(len(done.stderr.splitlines()), 1, done.stderr)
        self.assertIn(f"lifeos-git: refused {reason}", done.stderr)
        if log:
            commands = log.read_text().splitlines() if log.exists() else []
            self.assertFalse(any(command == "push" or command.startswith("push ") for command in commands), commands)

    def test_a_codex_start_gets_its_own_worktree_branch_hooks_and_registry_entry_before_the_window_opens(self):
        done = self.start()
        self.assertEqual((done.returncode, self.out(done)), (0, "started orca-cx1 orca"))
        wt = self.wt()
        self.assertEqual(self.git("branch", "--show-current", cwd=wt), "life/LIFE-5/orca-cx1")
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=wt), self.git("rev-parse", "origin/main"))
        hooks = pathlib.Path(self.git("rev-parse", "--path-format=absolute", "--git-path", "hooks", cwd=wt))
        self.assertIn("public-repo-guard", (hooks / "pre-commit").read_text())
        self.assertIn("public-repo-guard", (hooks / "commit-msg").read_text())
        entry = (self.state / "worktrees" / wt.name).read_text()
        self.assertEqual(entry, f"path={wt}\nbranch=life/LIFE-5/orca-cx1\nagent=orca-cx1\nticket=LIFE-5\nkey=k5\n")
        command = self.terminals()[0]["command"]
        self.assertIn(f"cd '{wt}' && LIFEOS_WORKTREE='{wt}' CODEX_HOME=", command)
        self.assertIn("--sandbox workspace-write", command)  # the sandbox is exactly what it was
        self.assertIn("LIFEOS_AGENT='ORCA-CX1' ", command)
        prompt = (self.state / "prompts" / "orca-cx1-LIFE-5.txt").read_text()
        self.assertIn("task id LIFE-5/ORCA-CX1", prompt)
        self.assertIn(f"{wt} on branch life/LIFE-5/orca-cx1", prompt)
        self.assertIn(f"{MAC}/lifeos-git add", prompt)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_lifeos_git_push_refuses_refspecs_remotes_and_options_before_a_push_can_run(self):
        self.assertEqual(self.start().returncode, 0)
        fake = self.fake_git()
        log = self.home / "git.log"
        env = self.lifeos_git_env(self.wt(), fake, FAKE_GIT_LOG=str(log))
        cases = (
            ("branch refspec", ("life/LIFE-5/other",)),
            ("main refspec", ("main",)),
            ("master refspec", ("master",)),
            ("arbitrary refspec", ("HEAD:main",)),
            ("other remote", ("upstream", "life/LIFE-5/orca-cx1")),
            ("--force", ("--force",)),
            ("-f", ("-f",)),
            ("--force-with-lease", ("--force-with-lease",)),
            ("--delete", ("--delete", "life/LIFE-5/orca-cx1")),
            ("--mirror", ("--mirror",)),
            ("--all", ("--all",)),
            ("--tags", ("--tags",)),
            ("--no-verify", ("--no-verify",)),
            ("-n", ("-n",)),
            ("-C", ("-C", "/tmp")),
            ("-c", ("-c", "core.hooksPath=/tmp")),
            ("--git-dir", ("--git-dir=/tmp/repo.git",)),
            ("--work-tree", ("--work-tree=/tmp",)),
        )
        for label, args in cases:
            with self.subTest(label=label):
                log.unlink(missing_ok=True)
                done = self.run_lifeos_git("push", *args, env=env)
                self.assert_push_refused(done, "push_arguments_not_allowed", log)
                self.assertFalse(log.exists(), f"git ran for rejected arguments: {label}")

    def test_lifeos_git_push_refuses_every_git_environment_variable_before_git_runs(self):
        self.assertEqual(self.start().returncode, 0)
        fake = self.fake_git()
        log = self.home / "git.log"
        base = self.lifeos_git_env(self.wt(), fake, FAKE_GIT_LOG=str(log))
        for variable in (
            "GIT_DIR",
            "GIT_WORK_TREE",
            "GIT_INDEX_FILE",
            "GIT_CONFIG_COUNT",
            "GIT_EXEC_PATH",
            "GIT_EDITOR",
            "GIT_TRACE2",
            "GIT_CONFIG_KEY_0",
        ):
            with self.subTest(variable=variable):
                log.unlink(missing_ok=True)
                done = self.run_lifeos_git("push", env={**base, variable: "/tmp/redirect"})
                self.assert_push_refused(done, "git_environment_not_allowed", log)
                self.assertFalse(log.exists(), f"git ran with {variable}")
        done = self.run_lifeos_git("push", env={**base, "GIT_PAGER": "less", "GIT_DIR": "/tmp/redirect"})
        self.assert_push_refused(done, "git_environment_not_allowed", log)
        self.assertFalse(log.exists(), "GIT_PAGER must not carry another variable through")

    def test_lifeos_git_push_refuses_a_replaced_git_executable_before_running_it(self):
        self.assertEqual(self.start().returncode, 0)
        fake = self.fake_git()
        log = self.home / "git.log"
        env = self.lifeos_git_env(self.wt(), fake, FAKE_GIT_LOG=str(log))
        done = self.run_lifeos_git("push", env=env)
        self.assert_push_refused(done, "git_executable_override_not_allowed", log)
        self.assertFalse(log.exists())

    def test_lifeos_git_push_refuses_unregistered_branches_main_primary_and_other_worktrees(self):
        self.assertEqual(self.start().returncode, 0)
        env = self.lifeos_git_env(self.wt())
        entry = self.state / "worktrees" / self.wt().name
        original = entry.read_text()
        entry.write_text(original.replace("branch=life/LIFE-5/orca-cx1", "branch=life/LIFE-5/other"))
        self.assert_push_refused(self.run_lifeos_git("push", env=env), "branch_is_not_the_registered_one")
        for branch in ("main", "master"):
            entry.write_text(original.replace("branch=life/LIFE-5/orca-cx1", f"branch={branch}"))
            self.assert_push_refused(self.run_lifeos_git("push", env=env), "protected_branch")
        entry.write_text(original)
        repo = (self.home / "repo").resolve()
        self.git("checkout", "-q", "-b", "life/LIFE-5/primary")
        primary_entry = self.state / "worktrees" / repo.name
        primary_entry.write_text(f"path={repo}\nbranch=life/LIFE-5/primary\n")
        primary_env = self.lifeos_git_env(repo)
        self.assert_push_refused(
            self.run_lifeos_git("push", cwd=repo, env=primary_env), "primary_checkout_is_not_a_window_worktree"
        )
        other = repo / ".claude/worktrees/orca-cx2-life-6"
        self.git("worktree", "add", "-q", "-b", "life/LIFE-6/orca-cx2", str(other), "origin/main")
        (self.state / "worktrees" / other.name).write_text(f"path={other}\nbranch=life/LIFE-6/orca-cx2\n")
        self.assert_push_refused(self.run_lifeos_git("push", cwd=other, env=env), "not_this_windows_worktree")

    def test_lifeos_git_push_refuses_a_changed_public_guard_or_install_hooks(self):
        self.assertEqual(self.start().returncode, 0)
        env = self.lifeos_git_env(self.wt())
        for path in ("lifeos/platform/public_repo_guard.py", "tools/install_hooks.sh"):
            with self.subTest(path=path):
                target = self.wt() / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("changed\n")
                done = self.run_lifeos_git("push", env=env)
                self.assert_push_refused(done, "guard_changed")
                if path.endswith("install_hooks.sh"):
                    self.git("checkout", "--", "tools/install_hooks.sh", cwd=self.wt())

    def test_lifeos_git_push_sends_only_its_registered_branch_and_runs_pre_push(self):
        self.assertEqual(self.start().returncode, 0)
        log = self.home / "pre-push.log"
        hooks = pathlib.Path(self.git("rev-parse", "--path-format=absolute", "--git-path", "hooks", cwd=self.wt()))
        hook = hooks / "pre-push"
        hook.write_text('#!/bin/sh\necho "$1" > "$PUSH_HOOK_LOG"\n')
        hook.chmod(0o755)
        done = self.run_lifeos_git("push", env=self.lifeos_git_env(self.wt(), PUSH_HOOK_LOG=str(log), GIT_PAGER="less"))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(log.read_text().strip(), "origin")
        branch = "life/LIFE-5/orca-cx1"
        remote = self.home / "origin.git"
        pushed = subprocess.run(
            ["git", "--git-dir", str(remote), "show-ref", "--verify", f"refs/heads/{branch}"], capture_output=True
        )
        self.assertEqual(pushed.returncode, 0, pushed.stderr)
        self.assertEqual(self.git("config", "--get", f"branch.{branch}.remote", cwd=self.wt()), "origin")
        self.assertEqual(self.git("config", "--get", f"branch.{branch}.merge", cwd=self.wt()), f"refs/heads/{branch}")

    @unittest.skipUnless(os.path.exists(CODEX_CLI), "codex CLI not installed here")
    def test_exec_policy_allows_only_lifeos_git_push_not_raw_git_or_other_verbs(self):
        rules = self.home / "lifeos-git.rules"
        rules.write_text((MAC / "lifeos-git.rules.tmpl").read_text().replace("__HOME__", str(self.home)))
        binary = f"{self.home}/.lifeos/bin/lifeos-git"

        def allowed(*command):
            done = subprocess.run(
                [CODEX_CLI, "execpolicy", "check", "--rules", str(rules), "--", *command],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(done.returncode, 0, done.stderr)
            return json.loads(done.stdout).get("decision") == "allow"

        self.assertTrue(allowed(binary, "push"))
        for command in (("git", "push"), (binary, "merge"), (binary, "pull"), (binary, "reset", "--hard")):
            self.assertFalse(allowed(*command), command)

    def test_two_windows_get_two_worktrees_and_a_restart_reuses_its_own_and_deletes_nothing(self):
        self.assertEqual(self.start("LIFE-5", "k5").returncode, 0)
        self.assertEqual(self.start("LIFE-6", "k6").returncode, 0)
        first, second = self.wt("orca-cx1", "LIFE-5"), self.wt("orca-cx2", "LIFE-6")
        self.assertTrue(first.is_dir() and second.is_dir() and first != second)
        (first / "work.txt").write_text("unfinished\n")
        self.end_agents()
        done = self.start("LIFE-5", "k5b")
        self.assertEqual((done.returncode, self.out(done)), (0, "started orca-cx1 orca"))
        self.assertEqual((first / "work.txt").read_text(), "unfinished\n")
        self.assertIn("key=k5b", (self.state / "worktrees" / first.name).read_text())

    def test_a_path_that_is_not_its_worktree_or_is_on_another_branch_is_refused_and_no_tab_opens(self):
        self.ensure_repo()
        wt = self.wt()
        wt.mkdir(parents=True)
        done = self.start()
        self.assertEqual((done.returncode, self.out(done)), (2, "refused worktree_path_is_not_a_worktree"))
        wt.rmdir()
        self.git("worktree", "add", "-q", "-b", "life/LIFE-5/other", str(wt), "origin/main")
        done = self.start()
        self.assertEqual((done.returncode, self.out(done)), (2, "refused worktree_on_another_branch"))
        self.assertEqual(self.terminals(), [])
        self.assertTrue(wt.is_dir())

    def test_a_hook_that_is_not_ours_is_refused_not_overwritten(self):
        self.ensure_repo()
        hooks = pathlib.Path(self.git("rev-parse", "--path-format=absolute", "--git-path", "hooks"))
        (hooks / "pre-commit").write_text("#!/bin/sh\n# somebody else's\n")
        done = self.start()
        self.assertEqual((done.returncode, self.out(done)), (2, "refused hooks_not_installed"))
        self.assertEqual(self.terminals(), [])
        self.assertIn("somebody else's", (hooks / "pre-commit").read_text())

    def test_a_claude_start_makes_no_worktree_and_starts_where_it_always_did(self):
        done = self.run_script("start claude LIFE-5 k5 orca")
        self.assertEqual(done.returncode, 0)
        self.assertFalse((self.home / "repo/.claude").exists())
        self.assertIn(f"cd '{self.home}/repo' &&", self.terminals()[0]["command"])
        self.assertFalse((self.state / "worktrees").exists())

    @unittest.skipUnless(os.path.exists(CODEX_CLI), "codex CLI not installed here")
    def test_in_the_real_sandbox_the_window_edits_its_worktree_and_nothing_else_and_cannot_write_git(self):
        self.assertEqual(self.start().returncode, 0)
        wt, repo = self.wt(), (self.home / "repo").resolve()

        def sandboxed(*command):
            return subprocess.run(
                [
                    CODEX_CLI,
                    "sandbox",
                    "-c",
                    'sandbox_mode="workspace-write"',
                    "-c",
                    "sandbox_workspace_write.exclude_tmpdir_env_var=true",
                    "-c",
                    "sandbox_workspace_write.exclude_slash_tmp=true",
                    "--",
                    *command,
                ],
                cwd=wt,
                capture_output=True,
                text=True,
                timeout=60,
            )

        self.assertEqual(
            sandboxed("sh", "-c", "echo ok > edited.txt").returncode, 0
        )  # an ordinary edit in the worktree works
        self.assertEqual((wt / "edited.txt").read_text(), "ok\n")
        for denied in (
            f"echo x > '{repo}/outside.txt'",
            f"echo x > '{self.home}/elsewhere.txt'",
            f"echo x > '{self.wt('orca-cx9', 'LIFE-9')}.txt'",  # a sibling worktree path
        ):
            self.assertNotEqual(sandboxed("sh", "-c", denied).returncode, 0, denied)
        gitdir = pathlib.Path(self.git("rev-parse", "--path-format=absolute", "--git-dir", cwd=wt))
        direct = sandboxed("sh", "-c", "git add edited.txt && git commit -qm x")
        self.assertNotEqual(
            direct.returncode, 0
        )  # a bare git write still fails in the sandbox: lifeos-git is the only way
        self.assertIn("Operation not permitted", direct.stderr)
        self.assertNotEqual(sandboxed("sh", "-c", f"echo x > '{gitdir}/probe'").returncode, 0)
        self.assertFalse((repo / "outside.txt").exists())
