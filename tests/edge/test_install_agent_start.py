"""(synthetic) tools/install_agent_start.sh: the one install path for the agent-start Mac scripts (Jim, Nov 30 2026: "Allow agent-start
install"). It copies only start-agent and agent_sessions.py, keeps each previous copy as .rollback, and --rollback restores them."""

import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools" / "install_agent_start.sh"
SRC = ROOT / "lifeos" / "edge" / "agent_start" / "mac"


class Install(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        for f in ("start-agent", "agent_sessions.py"):
            (self.bin / f).write_text(f"old {f}\n")
        (self.bin / "atlassian_lite_mcp.py").write_text("untouched\n")

    def run_it(self, *args):
        env = {
            **os.environ,
            "LIFEOS_AGENT_START_BIN": str(self.bin),
            "LIFEOS_AGENT_START_HOME": str(self.tmp),
            "LIFEOS_INSTALL_SKIP_GIT_CHECK": "1",
            "HOME": str(self.tmp),
        }
        return subprocess.run(["sh", str(SCRIPT), *args], capture_output=True, text=True, env=env, timeout=60)

    def test_installs_only_the_two_scripts_and_the_guard_settings_and_keeps_rollback_copies(self):
        done = self.run_it()
        self.assertIn("installed start-agent", done.stdout)
        self.assertIn("installed agent_sessions.py", done.stdout)
        self.assertIn("installed token-guard-settings.json", done.stdout)
        for f in ("start-agent", "agent_sessions.py"):
            self.assertEqual((self.bin / f).read_text(), (SRC / f).read_text())
            self.assertEqual((self.bin / f"{f}.rollback").read_text(), f"old {f}\n")
        self.assertEqual(
            (self.bin / "token-guard-settings.json").read_text(), (SRC / "token-guard-settings.json").read_text()
        )
        lite = SRC / "atlassian_lite_mcp.py"  # installed with the previous hand copy kept as the rollback baseline
        self.assertEqual((self.bin / "atlassian_lite_mcp.py").read_text(), lite.read_text())
        self.assertEqual((self.bin / "atlassian_lite_mcp.py.rollback").read_text(), "untouched\n")
        self.assertIn("installed buzz_selfcheck.py", done.stdout)
        self.assertEqual((self.bin / "buzz_selfcheck.py").read_text(), (SRC / "buzz_selfcheck.py").read_text())
        helper = [sys.executable, "-I", str(self.bin / "agent_sessions.py"), "link", "vscode", str(SCRIPT), "/x"]
        subprocess.run(helper, capture_output=True, check=True, timeout=60)  # every module it imports was installed

    def test_installs_the_ssh_wrapper_and_the_codex_rules_with_home_filled_in_and_rollback_removes_them(self):
        (self.tmp / ".lifeos/agent-start/codex-home").mkdir(parents=True)
        done = self.run_it()
        self.assertIn("installed lifeos-ssh ", done.stdout)
        self.assertIn("installed lifeos-ssh.rules", done.stdout)
        self.assertEqual((self.bin / "lifeos-ssh").read_text(), (SRC / "lifeos-ssh").read_text())
        rules = (self.tmp / ".lifeos/agent-start/codex-home/rules/lifeos-ssh.rules").read_text()
        self.assertIn(f'"{self.tmp}/.lifeos/bin/lifeos-ssh"', rules)
        self.assertNotIn("__HOME__", rules)
        # Codex runs `zsh -lc`, which moves the shim behind /usr/bin: the ZDOTDIR files load Jim's own and then put the shim first again
        home = self.tmp / ".lifeos/agent-start/codex-home"
        self.assertTrue((home / "shim/ssh").exists())
        for name in (".zshenv", ".zprofile", ".zlogin", ".zshrc"):
            text = (home / "zdot" / name).read_text()
            self.assertIn(f'. "$HOME/{name}"', text)
            # the shim first, then the repo's Python 3.12 (Dec 3 2026: the Mac's python3 is 3.9)
            self.assertIn(
                f'PATH="{self.tmp}/.lifeos/agent-start/codex-home/shim:{self.tmp}/Developer/LIFEOS/life-os-v7/.venv/bin:$PATH"',
                text,
            )
        self.assertEqual(self.run_it("--rollback").returncode, 0)
        self.assertFalse((home / "zdot/.zprofile").exists())
        self.assertFalse((self.bin / "lifeos-ssh").exists())
        self.assertFalse((self.tmp / ".lifeos/agent-start/codex-home/rules/lifeos-ssh.rules").exists())

    def test_installs_the_git_wrapper_and_its_own_rules_file_and_rollback_removes_only_those(self):
        home = self.tmp / ".lifeos/agent-start/codex-home"
        home.mkdir(parents=True)
        done = self.run_it()
        self.assertIn("installed lifeos-git ", done.stdout)
        self.assertIn("installed lifeos-git.rules", done.stdout)
        self.assertEqual((self.bin / "lifeos-git").read_text(), (SRC / "lifeos-git").read_text())
        self.assertTrue(os.access(self.bin / "lifeos-git", os.X_OK))
        rules = (home / "rules/lifeos-git.rules").read_text()
        self.assertIn(f'"{self.tmp}/.lifeos/bin/lifeos-git", "commit"', rules)
        self.assertNotIn("__HOME__", rules)
        self.assertTrue((home / "rules/lifeos-ssh.rules").exists())  # the ssh rules are a different file
        self.assertEqual(self.run_it("--rollback").returncode, 0)
        self.assertFalse((self.bin / "lifeos-git").exists())
        self.assertFalse((home / "rules/lifeos-git.rules").exists())

    def test_git_rule_install_adds_push_and_rollback_restores_a_preexisting_rule_file(self):
        home = self.tmp / ".lifeos/agent-start/codex-home"
        rules_dir = home / "rules"
        rules_dir.mkdir(parents=True)
        rules = rules_dir / "lifeos-git.rules"
        original = 'prefix_rule(pattern = ["/old/.lifeos/bin/lifeos-git", "commit"], decision = "allow")\n'
        rules.write_text(original)
        done = self.run_it()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        installed = rules.read_text()
        self.assertIn('"push"', installed)
        self.assertEqual((rules_dir / "lifeos-git.rules.rollback").read_text(), original)
        rolled_back = self.run_it("--rollback")
        self.assertEqual(rolled_back.returncode, 0, rolled_back.stdout + rolled_back.stderr)
        self.assertEqual(rules.read_text(), original)

    def test_pr_only_install_changes_only_the_wrapper_and_one_allow_rule(self):
        bin_dir = self.tmp / ".lifeos/bin"
        bin_dir.mkdir(parents=True)
        rules_dir = self.tmp / ".lifeos/agent-start/codex-home/rules"
        rules_dir.mkdir(parents=True)
        rules = rules_dir / "lifeos-git.rules"
        original = 'prefix_rule(pattern = ["/old/.lifeos/bin/lifeos-test"], decision = "allow")\n'
        rules.write_text(original)
        env = {
            **os.environ,
            "LIFEOS_AGENT_START_BIN": str(bin_dir),
            "LIFEOS_INSTALL_SKIP_GIT_CHECK": "1",
            "HOME": str(self.tmp),
        }
        result = subprocess.run(["sh", str(SCRIPT), "--install-lifeos-pr"], capture_output=True, text=True, env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        installed = bin_dir / "lifeos-pr"
        self.assertEqual(installed.read_text(), (SRC / "lifeos-pr").read_text())
        self.assertEqual(oct(installed.stat().st_mode & 0o777), "0o700")
        self.assertEqual(
            rules.read_text(),
            original + f'prefix_rule(pattern = ["{self.tmp}/.lifeos/bin/lifeos-pr"], decision = "allow")\n',
        )
        # Re-running is idempotent and does not add a second permission line.
        self.assertEqual(
            subprocess.run(
                ["sh", str(SCRIPT), "--install-lifeos-pr"], capture_output=True, text=True, env=env
            ).returncode,
            0,
        )
        self.assertEqual(rules.read_text().count("lifeos-pr"), 1)

    def test_the_started_codex_window_config_is_installed_with_home_filled_in_mode_600_and_rolled_back(self):
        home = self.tmp / ".lifeos/agent-start/codex-home"
        home.mkdir(parents=True)
        (home / "config.toml").write_text("old config\n")
        done = self.run_it()
        self.assertIn("installed config.toml", done.stdout)
        cfg = home / "config.toml"
        text = cfg.read_text()
        self.assertEqual(oct(cfg.stat().st_mode & 0o777), "0o600")
        self.assertNotIn("__HOME__", text)
        self.assertNotIn("__REPO__", text)
        self.assertIn(
            f'args = ["-I", "{self.tmp}/.lifeos/bin/lifeos_concord_stdio.py"]', text
        )  # the Concord entry runs the Concord wrapper, which fills the window's own id
        self.assertEqual((home / "config.toml.rollback").read_text(), "old config\n")
        self.run_it("--rollback")
        self.assertEqual(cfg.read_text(), "old config\n")

    def test_a_started_codex_window_claims_under_its_own_thread_and_has_the_signing_buzz_client_with_publish_only(self):
        text = (SRC / "codex-home-config.toml").read_text()
        self.assertNotIn(
            "CONCORD_AGENT_ID", text.replace("No CONCORD_AGENT_ID is pinned", "")
        )  # the shared `codex` id is no longer pinned
        block = text.split("[mcp_servers.lifeos-buzz]")[1].split("[mcp_servers.")[0]
        self.assertIn('"--credential", "codex"', block)
        self.assertIn(
            'enabled_tools = ["buzz_capabilities", "buzz_read", "buzz_publish"]', block
        )  # read tools and publish, no other write
        self.assertIn("lifeos_mcp_stdio.py", block)
        self.assertIn(
            '[mcp_servers.lifeos-buzz.tools.buzz_publish]\n', text
        )  # the post itself is approved by name: the server-wide default alone left it refused under approval_policy never
        self.assertIn(
            'approval_mode = "approve"', text.split("[mcp_servers.lifeos-buzz.tools.buzz_publish]")[1].split("[")[0]
        )

    def test_rollback_restores_the_previous_copies_and_removes_the_new_guard_settings(self):
        self.run_it()
        done = self.run_it("--rollback")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        for f in ("start-agent", "agent_sessions.py"):
            self.assertEqual((self.bin / f).read_text(), f"old {f}\n")
        self.assertFalse((self.bin / "token-guard-settings.json").exists())  # it had no earlier copy
        self.assertFalse((self.bin / "buzz_selfcheck.py").exists())  # nor had the Buzz self-check

    def test_the_stdio_client_is_installed_with_a_rollback_baseline_that_a_rerun_or_a_manual_copy_never_replaces(self):
        client = self.bin / "lifeos_mcp_stdio.py"
        source = ROOT / "tools" / "lifeos_mcp_stdio.py"
        client.write_text("old client\n")
        client.chmod(0o755)
        first = self.run_it()
        self.assertIn("installed lifeos_mcp_stdio.py", first.stdout)
        self.assertEqual(client.read_text(), source.read_text())
        self.assertEqual(oct(client.stat().st_mode & 0o777), "0o755")
        baseline = self.bin / "lifeos_mcp_stdio.py.rollback"
        self.assertEqual(baseline.read_text(), "old client\n")
        second = (
            self.run_it()
        )  # idempotent: the installed copy equals the source, so the baseline is not replaced by it
        self.assertEqual(
            (second.returncode, client.read_text(), baseline.read_text()), (0, source.read_text(), "old client\n")
        )
        client.write_text(source.read_text())  # the same version put there by hand
        self.run_it()
        self.assertEqual(baseline.read_text(), "old client\n")
        client.write_text("hand edit\n")  # a different copy: it becomes the baseline before the install
        self.run_it()
        self.assertEqual((baseline.read_text(), client.read_text()), ("hand edit\n", source.read_text()))
        self.assertEqual(self.run_it("--rollback").returncode, 0)
        self.assertEqual(client.read_text(), "hand edit\n")
        self.assertEqual(
            (self.bin / "atlassian_lite_mcp.py").read_text(), "untouched\n"
        )  # rolled back to the baseline, not removed

    def test_a_rollback_with_no_baseline_never_removes_the_stdio_client(self):
        self.run_it()
        (self.bin / "lifeos_mcp_stdio.py.rollback").unlink(missing_ok=True)
        self.assertEqual(self.run_it("--rollback").returncode, 0)
        self.assertTrue((self.bin / "lifeos_mcp_stdio.py").exists())

    def test_refuses_without_the_bin_folder_or_with_an_unknown_option(self):
        self.assertEqual(self.run_it("--force").returncode, 2)
        os.rename(self.bin, self.tmp / "gone")
        self.assertIn("refused no_bin", self.run_it().stdout)


if __name__ == "__main__":
    unittest.main()
