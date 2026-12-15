"""the main-model switch script."""

import hashlib
import os
import subprocess
import unittest

from tests.kit.hermes_home import HermesHome

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(ROOT, "hermes", "set_main_model.sh")
PROVIDER = "claude-subscription-directsdk-experimental"
CONFIG = """# Hermes config (comments are kept)
model:
  default: "gpt-6-luna"
  context_length: 64000   # set by hand
  provider: "openai-codex"   # codex login
  base_url: https://chatgpt.com/backend-api/codex
  api_key: SECRET-SHOULD-NEVER-PRINT
telemetry:
  shared_metrics:
    enabled: true
plugins:
  enabled:
    - connector-allowlist
  disabled: []

mcp_servers:
  lifeos-buzz:
    enabled: true
"""


def sha(path):
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


class MainModel(HermesHome, unittest.TestCase):
    CONFIG = CONFIG

    def run_script(self, *args):
        done = subprocess.run(
            ["bash", SCRIPT, "--home", self.home, "--backup", self.backup, *args], capture_output=True, text=True
        )
        return done.returncode, done.stdout + done.stderr

    def test_dry_run_shows_before_and_after_hides_secrets_and_writes_nothing(self):
        before = sha(self.conf)
        status, out = self.run_script()
        self.assertEqual(status, 0, out)
        self.assertIn("DRY RUN", out)
        self.assertIn('default: "gpt-6-luna"', out)
        self.assertIn('> ', out)
        self.assertIn('default: "opus"', out)
        self.assertNotIn("SECRET-SHOULD-NEVER-PRINT", out)
        self.assertEqual(sha(self.conf), before)
        self.assertFalse(os.path.exists(self.backup))

    def test_apply_changes_only_the_model_lines_and_the_plugin_and_prints_the_rollback(self):
        status, out = self.run_script("--apply")
        self.assertEqual(status, 0, out)
        text = open(self.conf).read()
        for kept in (
            "# Hermes config (comments are kept)",
            "context_length: 64000   # set by hand",
            "    - connector-allowlist",
            "  disabled: []",
            "api_key: SECRET-SHOULD-NEVER-PRINT",
            "mcp_servers:",
        ):
            self.assertIn(kept, text)
        self.assertIn('  default: "opus"', text)
        self.assertIn('  provider: "%s"   # codex login' % PROVIDER, text)
        self.assertIn("  base_url: ''", text)
        self.assertIn("    - connector-allowlist\n    - %s\n" % PROVIDER, text)
        self.assertEqual(open(os.path.join(self.backup, "config.yaml")).read(), CONFIG)
        self.assertEqual(os.stat(self.conf).st_mode & 0o777, 0o640)
        self.assertRegex(out, r"read-back OK")
        self.assertIn("ROLLBACK: cp -p %s" % os.path.join(self.backup, "config.yaml"), out)
        self.assertIn("Nothing was restarted", out)
        self.assertNotIn("SECRET-SHOULD-NEVER-PRINT", out)

    def test_the_rollback_line_restores_the_exact_file(self):
        self.assertEqual(self.run_script("--apply")[0], 0)
        subprocess.run(["cp", "-p", os.path.join(self.backup, "config.yaml"), self.conf], check=True)
        self.assertEqual(open(self.conf).read(), CONFIG)

    def test_a_second_apply_changes_nothing_more_and_does_not_duplicate_the_plugin(self):
        self.assertEqual(self.run_script("--apply")[0], 0)
        once = open(self.conf).read()
        self.assertEqual(self.run_script("--apply")[0], 0)
        self.assertEqual(open(self.conf).read(), once)
        self.assertEqual(once.count("    - %s\n" % PROVIDER), 1)

    def test_fable_is_only_used_when_named_and_odd_names_are_refused(self):
        self.assertEqual(self.run_script("--apply", "--model", "fable")[0], 0)
        self.assertIn('default: "fable"', open(self.conf).read())
        for bad in (["--provider", "a b"], ["--model", "x;rm"], ["--model", "$(id)"]):
            self.assertEqual(self.run_script(*bad)[0], 1, bad)

    def test_a_config_without_the_expected_shape_is_refused_untouched(self):
        for text in (CONFIG.replace("  enabled:\n    - connector-allowlist\n", "  enabled: []\n"), "x: 1\n"):
            self.write(text)
            before = sha(self.conf)
            status, out = self.run_script("--apply")
            self.assertEqual(status, 1, out)
            self.assertEqual(sha(self.conf), before)

    def test_unknown_argument_missing_config_and_no_restart_command_in_the_code(self):
        self.assertEqual(self.run_script("--nonsense")[0], 2)
        done = subprocess.run(
            ["bash", SCRIPT, "--home", os.path.join(self.tmp, "none")], capture_output=True, text=True
        )
        self.assertEqual(done.returncode, 1)
        code = "\n".join(
            l for l in open(SCRIPT).read().splitlines() if not l.lstrip().startswith("#") and "echo" not in l
        )
        self.assertNotIn("systemctl", code)


if __name__ == "__main__":
    unittest.main()
