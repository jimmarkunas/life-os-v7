"""(synthetic, real git) prune-worktrees removes only worktrees where nothing can be lost (Jim, Nov 30 2026: junk worktrees in Orca):
clean ones whose commit is on a branch go; uncommitted, untracked, an unsaved detached commit, a running process inside, locked, recent
and the main checkout stay. Branches are never deleted. A dry run removes nothing."""

import os
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "lifeos" / "edge" / "agent_start" / "mac" / "prune-worktrees"


def git(*args, cwd):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


class Prune(unittest.TestCase):
    def setUp(self):
        # macOS temp is a symlink: git and lsof report the real path
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.repo = self.tmp / "Developer" / "LIFEOS" / "life-os-v7"
        self.repo.mkdir(parents=True)
        git("init", "-q", "-b", "main", cwd=self.repo)
        for k, v in (("user.name", "t"), ("user.email", "t@example.com")):
            git("config", k, v, cwd=self.repo)
        (self.repo / "a.txt").write_text("a\n")
        git("add", ".", cwd=self.repo)
        git("commit", "-qm", "init", cwd=self.repo)
        self.wt = {}
        for name in ("clean", "dirty", "untracked", "busy", "locked", "detached"):
            path = self.tmp / "wts" / name
            git("worktree", "add", "-q", "-b", f"wt-{name}", str(path), cwd=self.repo)
            self.wt[name] = path
        (self.wt["dirty"] / "a.txt").write_text("changed\n")
        (self.wt["untracked"] / "new.txt").write_text("new\n")
        git("worktree", "lock", str(self.wt["locked"]), cwd=self.repo)
        d = self.wt["detached"]
        git("checkout", "-q", "--detach", cwd=d)
        (d / "b.txt").write_text("b\n")
        git("add", ".", cwd=d)
        git("commit", "-qm", "unsaved", cwd=d)
        lsof = self.tmp / "lsof"
        lsof.write_text(f"#!/bin/sh\necho p1\necho n{self.wt['busy']}/sub\n")
        lsof.chmod(0o755)
        self.env = {
            **os.environ,
            "LIFEOS_AGENT_START_HOME": str(self.tmp),
            "LIFEOS_AGENT_START_REPO": str(self.repo),
            "LIFEOS_AGENT_START_ORCA": str(self.tmp / "no-orca"),
            "LIFEOS_PRUNE_LSOF": str(lsof),
            "LIFEOS_PRUNE_MIN_AGE_HOURS": "0",
        }

    def run_it(self, *args, **env):
        return subprocess.run(
            ["bash", str(SCRIPT), *args], capture_output=True, text=True, env={**self.env, **env}, timeout=60
        )

    def test_a_dry_run_names_only_the_clean_worktree_and_removes_nothing(self):
        out = self.run_it().stdout
        self.assertIn(f"remove {self.wt['clean']}", out)
        for name, why in (
            ("dirty", "uncommitted"),
            ("untracked", "uncommitted"),
            ("busy", "in_use"),
            ("locked", "locked"),
            ("detached", "unsaved_commit"),
        ):
            self.assertIn(f"keep   {self.wt[name]}  ({why})", out)
        self.assertTrue(all(p.exists() for p in self.wt.values()))
        self.assertIn("mode=dry-run removed=1", out)

    def test_apply_removes_only_the_clean_worktree_and_keeps_every_branch(self):
        out = self.run_it("--apply").stdout
        self.assertIn("mode=apply removed=1", out)
        self.assertFalse(self.wt["clean"].exists())
        self.assertTrue(all(self.wt[n].exists() for n in ("dirty", "untracked", "busy", "locked", "detached")))
        self.assertIn("wt-clean", git("branch", "--list", "wt-clean", cwd=self.repo))  # the branch stays
        self.assertIn("removed=1", (self.tmp / ".lifeos" / "agent-start" / "prune.log").read_text())

    def test_a_worktree_younger_than_the_age_guard_stays(self):
        out = self.run_it("--apply", LIFEOS_PRUNE_MIN_AGE_HOURS="24").stdout
        self.assertIn("removed=0", out)
        self.assertTrue(self.wt["clean"].exists())


if __name__ == "__main__":
    unittest.main()


class Installer(unittest.TestCase):
    def test_install_copies_the_script_fills_the_plist_and_loads_it_once_and_uninstall_unloads_it(self):
        tmp = pathlib.Path(tempfile.mkdtemp())
        (tmp / "bin").mkdir()
        calls = tmp / "calls"
        fake = tmp / "launchctl"
        fake.write_text(f'#!/bin/sh\necho "$@" >> {calls}\n')
        fake.chmod(0o755)
        env = {
            **os.environ,
            "HOME": str(tmp),
            "LIFEOS_AGENT_START_BIN": str(tmp / "bin"),
            "LIFEOS_LAUNCH_AGENTS": str(tmp / "LaunchAgents"),
            "LIFEOS_LAUNCHCTL": str(fake),
            "LIFEOS_AGENT_START_REPO": str(tmp / "no-repo"),
        }
        tool = ROOT / "tools" / "install_prune_worktrees.sh"
        done = subprocess.run(["sh", str(tool)], capture_output=True, text=True, env=env, timeout=60)
        self.assertIn("installed ai.lifeos.prune-worktrees", done.stdout, done.stderr)
        plist = (tmp / "LaunchAgents" / "ai.lifeos.prune-worktrees.plist").read_text()
        self.assertIn(f"{tmp}/.lifeos/bin/prune-worktrees", plist)
        self.assertNotIn("__HOME__", plist)
        self.assertEqual((tmp / "bin" / "prune-worktrees").read_text(), SCRIPT.read_text())
        self.assertIn("bootstrap gui/", calls.read_text())
        subprocess.run(["sh", str(tool), "--uninstall"], capture_output=True, text=True, env=env, timeout=60)
        self.assertFalse((tmp / "LaunchAgents" / "ai.lifeos.prune-worktrees.plist").exists())
        self.assertIn("bootout gui/", calls.read_text().splitlines()[-1])
