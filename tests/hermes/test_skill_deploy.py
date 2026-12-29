"""The Hermes shared-skill adapters installed by hermes/deploy_roles.sh --target hermes-skills. Runs the real generator and the real script against temp dirs; nothing is mocked."""

import hashlib
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(ROOT, "hermes", "deploy_roles.sh")
HOMES = ["", "profiles/claude-hermes", "profiles/librarian", "profiles/writer"]
IDS = ["commitment-proposals", "context-discovery", "context-gate", "current-understanding", "professional-voice"]


def listing(top):
    out = {}
    for base, _dirs, files in os.walk(top):
        for name in files:
            path = os.path.join(base, name)
            with open(path, "rb") as handle:
                out[os.path.relpath(path, top)] = hashlib.sha256(handle.read()).hexdigest()
    return out


class HermesSkillDeploy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.join(self.tmp.name, "hermes")
        self.adapters = os.path.join(self.tmp.name, "adapters")
        self.backup = os.path.join(self.tmp.name, "backup")
        for rel in HOMES:
            os.makedirs(os.path.join(self.home, rel, "skills", "other"))
            for name, text in (
                ("SOUL.md", "role\n"),
                ("config.yaml", "model: x\n"),
                ("skills/other/SKILL.md", "---\nname: other\n---\n"),
            ):
                with open(os.path.join(self.home, rel, name), "w") as handle:
                    handle.write(text)
        subprocess.run(
            [sys.executable, "-m", "lifeos.platform.skill_adapters", "--target", "hermes", "--out", self.adapters],
            cwd=ROOT,
            check=True,
            capture_output=True,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def run_script(self, *args, adapters=None):
        return subprocess.run(
            [
                "bash",
                SCRIPT,
                "--target",
                "hermes-skills",
                "--skills-dir",
                adapters or self.adapters,
                "--home",
                self.home,
                "--backup",
                self.backup,
                *args,
            ],
            capture_output=True,
            text=True,
        )

    def test_dry_run_lists_twenty_files_and_writes_nothing(self):
        before = listing(self.home)
        done = self.run_script()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("20 file(s) would change", done.stdout)
        self.assertEqual(done.stdout.count("missing"), 20)
        self.assertEqual(listing(self.home), before)
        self.assertFalse(os.path.exists(self.backup))

    def test_apply_installs_only_the_adapters_then_the_next_dry_run_is_zero_diff(self):
        before = listing(self.home)
        done = self.run_script("--apply")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        after = listing(self.home)
        self.assertEqual(
            {
                k: v
                for k, v in after.items()
                if "/lifeos" not in k and not re.search(r"skills/(%s)/" % "|".join(IDS), k)
            },
            before,
        )
        for rel in HOMES:
            for skill in IDS:
                path = os.path.join(self.home, rel, "skills", skill, "SKILL.md")
                with open(path, "rb") as live, open(os.path.join(self.adapters, skill, "SKILL.md"), "rb") as generated:
                    self.assertEqual(live.read(), generated.read())
                self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
                self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(path)).st_mode), 0o700)
        self.assertIn("No restart was done", done.stdout)
        again = self.run_script()
        self.assertIn("0 file(s) would change", again.stdout)

    def test_the_printed_rollback_restores_the_exact_listing(self):
        before = listing(self.home)
        preexisting = os.path.join(self.home, "skills", "context-gate")
        os.makedirs(preexisting)
        with open(os.path.join(preexisting, "SKILL.md"), "w") as handle:
            handle.write("---\nname: context-gate\n---\nold\n")
        mid = listing(self.home)
        done = self.run_script("--apply")
        lines = [line.split(": ", 1)[1] for line in done.stdout.splitlines() if line.startswith("ROLLBACK ")]
        self.assertEqual(len(lines), 20)
        self.assertEqual(sum(1 for line in lines if line.startswith("cp -p")), 1)
        for line in lines:
            subprocess.run(["bash", "-c", line], check=True)
        self.assertEqual(listing(self.home), mid)
        self.assertEqual({k: v for k, v in mid.items() if k != "skills/context-gate/SKILL.md"}, before)

    def test_refuses_a_bad_adapter_before_writing_anything(self):
        before = listing(self.home)
        path = os.path.join(self.adapters, "context-gate", "SKILL.md")
        with open(path) as handle:
            good = handle.read()
        for bad in (
            good + "api_key: abcdefghijkl\n",
            good + "x" * 2100,
            good.replace("name: context-gate", "name: other"),
        ):
            with open(path, "w") as handle:
                handle.write(bad)
            done = self.run_script("--apply")
            self.assertEqual(done.returncode, 1, done.stdout)
            self.assertIn("REFUSED", done.stdout)
            self.assertEqual(listing(self.home), before)
        self.assertEqual(self.run_script("--apply", adapters=self.tmp.name + "/nowhere").returncode, 2)


if __name__ == "__main__":
    unittest.main()
