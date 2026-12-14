"""The Hermes role renderer reading Notion pages (hermes/deploy_roles.sh --notion-dir). Runs the real script against temp dirs; nothing is mocked."""

import glob
import hashlib
import os
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(ROOT, "hermes", "deploy_roles.sh")
ROLES = {
    "main": "SOUL.md",
    "claude-hermes": "profiles/claude-hermes/SOUL.md",
    "librarian": "profiles/librarian/SOUL.md",
    "writer": "profiles/writer/SOUL.md",
}


def seed(name):
    with open(os.path.join(ROOT, "hermes", "roles", name, "SOUL.md"), encoding="utf-8") as handle:
        return handle.read()


def page(text):
    return "```markdown\n" + text[:-1] + "\n```"


def built(text):
    with open(os.path.join(ROOT, "hermes", "roles", "STYLE.md"), encoding="utf-8") as handle:
        return text + "\n\n" + handle.read()


class NotionRoles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.join(self.tmp.name, "hermes")
        self.pages = os.path.join(self.tmp.name, "pages")
        os.makedirs(self.pages)
        for name, rel in ROLES.items():
            os.makedirs(os.path.dirname(os.path.join(self.home, rel)), exist_ok=True)
            self.write_live(name, seed(name))
            self.write_page(name, page(seed(name)))

    def tearDown(self):
        self.tmp.cleanup()

    def write_live(self, name, text):
        with open(os.path.join(self.home, ROLES[name]), "w", encoding="utf-8", newline="") as handle:
            handle.write(built(text))

    def write_page(self, name, body, sha=None):
        with open(os.path.join(self.pages, name + ".txt"), "w", encoding="utf-8", newline="") as handle:
            handle.write(body)
        with open(os.path.join(self.pages, name + ".sha"), "w") as handle:
            handle.write(sha or hashlib.sha256(body.encode()).hexdigest())

    def live(self, name):
        with open(os.path.join(self.home, ROLES[name]), encoding="utf-8") as handle:
            return handle.read()

    def run_script(self, *extra):
        backup = os.path.join(self.tmp.name, "backup")
        done = subprocess.run(
            ["bash", SCRIPT, "--home", self.home, "--backup", backup, "--notion-dir", self.pages, *extra],
            capture_output=True,
            text=True,
        )
        return done.returncode, done.stdout + done.stderr

    def test_pages_seeded_from_the_live_files_are_a_zero_diff_dry_run_for_all_four_roles(self):
        code, out = self.run_script()
        self.assertEqual(code, 0, out)
        self.assertIn("Notion role pages", out)
        self.assertEqual(out.count("SAME"), 4, out)
        self.assertIn("0 file(s) would change", out)

    def test_a_marker_line_on_a_page_changes_only_that_role_and_a_dry_run_writes_nothing(self):
        self.write_page("writer", page(seed("writer") + "MARKER-LINE\n"))
        code, out = self.run_script()
        self.assertEqual(code, 0, out)
        self.assertEqual(out.count("CHANGED"), 1, out)
        self.assertNotIn("MARKER-LINE", self.live("writer"))

    def test_apply_installs_the_page_text_plus_the_style_backs_up_reads_back_and_prints_rollback(self):
        self.write_page("writer", page(seed("writer") + "MARKER-LINE\n"))
        code, out = self.run_script("--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.live("writer"), built(seed("writer") + "MARKER-LINE\n"))
        self.assertEqual(len(glob.glob(os.path.join(self.tmp.name, "backup", "writer.SOUL.md"))), 1, out)
        self.assertIn("ROLLBACK writer: cp -p", out)
        self.assertEqual(self.live("main"), built(seed("main")))
        # removing the marker from the page removes it from the file
        self.write_page("writer", page(seed("writer")))
        code, out = self.run_script("--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.live("writer"), built(seed("writer")))

    def test_a_text_that_does_not_match_its_hash_is_refused_and_nothing_is_written(self):
        self.write_page("librarian", page(seed("librarian") + "x\n"), sha="0" * 64)
        code, out = self.run_script("--apply")
        self.assertEqual(code, 1, out)
        self.assertIn("REFUSED: librarian", out)
        self.assertEqual(self.live("librarian"), built(seed("librarian")))
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "backup")))

    def test_a_page_that_is_not_one_fenced_block_or_is_missing_is_refused(self):
        self.write_page("main", seed("main"))
        code, out = self.run_script()
        self.assertEqual(code, 1, out)
        self.assertIn("REFUSED: main", out)
        self.write_page("main", page(seed("main")))
        os.remove(os.path.join(self.pages, "claude-hermes.txt"))
        code, out = self.run_script()
        self.assertEqual(code, 1, out)
        self.assertIn("REFUSED: claude-hermes", out)

    def test_the_size_limit_and_the_secret_scan_still_apply_to_page_text(self):
        self.write_page("main", page(seed("main") + "x" * 9000 + "\n"))
        code, out = self.run_script("--apply")
        self.assertEqual(code, 1, out)
        self.assertIn("over 8192", out)
        self.write_page("main", page(seed("main") + "password: hunter22222\n"))
        code, out = self.run_script("--apply")
        self.assertEqual(code, 1, out)
        self.assertIn("secret", out)

    def test_without_notion_dir_the_repo_seeds_are_still_the_source(self):
        done = subprocess.run(["bash", SCRIPT, "--home", self.home], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("repo roles", done.stdout)
        self.assertEqual(done.stdout.count("SAME"), 4, done.stdout)


if __name__ == "__main__":
    unittest.main()
