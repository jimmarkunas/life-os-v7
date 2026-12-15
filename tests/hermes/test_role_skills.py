"""the librarian and writer roles as skills on main only. Real script, temp homes, nothing mocked."""

import os
import re
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(ROOT, "hermes", "deploy_roles.sh")
SKILLS = os.path.join(ROOT, "hermes", "role-skills")
HOMES = ["", "profiles/claude-hermes", "profiles/librarian", "profiles/writer"]


def files_under(top):
    return sorted(os.path.relpath(os.path.join(b, n), top) for b, _d, fs in os.walk(top) for n in fs)


class RoleSkills(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, "hermes")
        self.backup = os.path.join(self.tmp.name, "backup")
        for rel in HOMES:
            os.makedirs(os.path.join(self.home, rel))

    def run_script(self, *args):
        return subprocess.run(
            [
                "bash",
                SCRIPT,
                "--target",
                "hermes-skills",
                "--skills-dir",
                SKILLS,
                "--home",
                self.home,
                "--backup",
                self.backup,
                *args,
            ],
            capture_output=True,
            text=True,
        )

    def test_the_two_role_skills_fit_hermes_limits(self):
        for name in ("librarian", "writer"):
            with open(os.path.join(SKILLS, name, "SKILL.md")) as handle:
                text = handle.read()
            self.assertLessEqual(len(text.encode()), 2000)
            self.assertRegex(text, r"(?s)\A---\nname: %s\ndescription: [^\n]{1,60}\n---\n" % name)
            self.assertNotRegex(text, r"(?i)(api[_-]?key|password|token|secret)\s*[:=]")

    def test_librarian_skill_keeps_the_approval_and_protected_page_rules(self):
        with open(os.path.join(SKILLS, "librarian", "SKILL.md")) as handle:
            text = handle.read()
        self.assertIn("JIM APPROVED:", text)
        self.assertIn("Never delete a page", text)
        self.assertIn("propose the exact change, write nothing", text)
        with open(os.path.join(SKILLS, "writer", "SKILL.md")) as handle:
            self.assertIn("Never send, post, publish or schedule", handle.read())

    def test_only_homes_main_installs_two_files_and_the_rollback_removes_them(self):
        done = self.run_script("--only-homes", "main")
        self.assertIn("2 file(s) would change", done.stdout)
        self.assertEqual(files_under(self.home), [])
        done = self.run_script("--apply", "--only-homes", "main")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(files_under(self.home), ["skills/librarian/SKILL.md", "skills/writer/SKILL.md"])
        for line in re.findall(r"^ROLLBACK [^:]+: (.*)$", done.stdout, re.M):
            subprocess.run(["bash", "-c", line], check=True)
        self.assertEqual(files_under(self.home), [])

    def test_unknown_home_is_refused_and_default_is_all_four(self):
        self.assertEqual(self.run_script("--only-homes", "nobody").returncode, 2)
        self.assertIn("8 file(s) would change", self.run_script().stdout)


if __name__ == "__main__":
    unittest.main()
