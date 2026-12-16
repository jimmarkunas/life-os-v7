"""The OpenClaw role renderer (hermes/deploy_roles.sh --target openclaw). Runs the real script against temp dirs; nothing is mocked."""

import glob
import hashlib
import os
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(ROOT, "hermes", "deploy_roles.sh")
LIVE = "# AGENTS.md - LIFE OS edge assistant\n\n- Jim's current explicit instruction wins.\n- Detail: `read reference/rules.md`.\n"


def page(text):
    return "```markdown\n" + text[:-1] + "\n```"


class OpenClawRole(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.join(self.tmp.name, "workspace")
        os.makedirs(self.home)
        self.live = os.path.join(self.home, "AGENTS.md")
        with open(self.live, "w") as handle:
            handle.write(LIVE)
        os.chmod(self.live, 0o600)

    def tearDown(self):
        self.tmp.cleanup()

    def run_script(self, text, *extra, sha=None, raw=False):
        path = os.path.join(self.tmp.name, "page.txt")
        body = text if raw else page(text)
        with open(path, "w", newline="") as handle:
            handle.write(body)
        digest = sha or hashlib.sha256(body.encode()).hexdigest()
        args = [
            "bash",
            SCRIPT,
            "--target",
            "openclaw",
            "--page-text",
            path,
            "--sha",
            digest,
            "--home",
            self.home,
            *extra,
        ]
        done = subprocess.run(args, capture_output=True, text=True)
        return done.returncode, done.stdout + done.stderr

    def live_text(self):
        with open(self.live) as handle:
            return handle.read()

    def test_a_page_equal_to_the_live_file_is_a_zero_diff_dry_run(self):
        code, out = self.run_script(LIVE)
        self.assertEqual(code, 0, out)
        self.assertIn("SAME", out)
        self.assertIn("0 diff", out)

    def test_a_changed_page_dry_run_writes_nothing_and_says_how_to_apply(self):
        code, out = self.run_script(LIVE + "- New line.\n")
        self.assertEqual(code, 0, out)
        self.assertIn("CHANGED", out)
        self.assertIn("DRY RUN", out)
        self.assertEqual(self.live_text(), LIVE)
        self.assertEqual(glob.glob(self.live + ".bak-*"), [])

    def test_apply_backs_up_beside_the_file_installs_keeps_the_mode_reads_back_and_prints_rollback(self):
        new = LIVE + "- New line.\n"
        code, out = self.run_script(new, "--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.live_text(), new)
        backups = glob.glob(self.live + ".bak-life1145-*")
        self.assertEqual(len(backups), 1, out)
        with open(backups[0]) as handle:
            self.assertEqual(handle.read(), LIVE)
        self.assertEqual(os.stat(self.live).st_mode & 0o777, 0o600)
        self.assertIn("read-back OK", out)
        self.assertIn("ROLLBACK: cp -p " + backups[0], out)
        self.assertIn("No restart was done", out)
        self.assertEqual(glob.glob(self.live + ".tmp-*"), [])

    def test_a_read_whose_hash_does_not_match_is_refused_and_nothing_changes(self):
        code, out = self.run_script(LIVE + "- New line.\n", "--apply", sha="0" * 64)
        self.assertEqual(code, 1)
        self.assertIn("does not match --sha", out)
        self.assertEqual(self.live_text(), LIVE)

    def test_a_page_that_is_not_exactly_one_fenced_block_is_refused(self):
        for body in (
            "intro text\n" + page(LIVE),
            page(LIVE) + "\nmore text",
            "```markdown\na\n```\n```markdown\nb\n```",
        ):
            code, out = self.run_script(body, raw=True)
            self.assertEqual(code, 1, body[:20])
            self.assertIn("exactly one fenced block", out)

    def test_a_role_over_the_size_cap_is_refused(self):
        code, out = self.run_script("# role\n" + ("x" * 60 + "\n") * 400)
        self.assertEqual(code, 1)
        self.assertIn("over 19000", out)

    def test_a_role_that_looks_like_it_holds_a_secret_is_refused(self):
        code, out = self.run_script(LIVE + "api_key = abcdef123456\n", "--apply")
        self.assertEqual(code, 1)
        self.assertIn("secret", out)
        self.assertEqual(self.live_text(), LIVE)

    def test_a_role_too_big_for_one_file_installs_as_a_master_and_reference_files(self):
        big, mail = "- Jira: " + "x" * 10000 + "\n", "- Gmail: " + "y" * 10000 + "\n"
        code, out = self.run_script(LIVE + big + mail)
        self.assertIn("over 19000", out)
        split = "\n".join(
            [
                "AGENTS.md (master)",
                page(LIVE + "- Before using Jira, read reference/jira.md once per session.\n"),
                "file: reference/jira.md",
                page(big + "- Jira approval.\n"),
                "## file: reference/gmail.md",
                page(mail),
            ]
        )
        code, out = self.run_script(split, "--apply", raw=True)
        self.assertEqual(code, 0, out)
        self.assertTrue(self.live_text().endswith("read reference/jira.md once per session.\n"))
        with open(os.path.join(self.home, "reference", "jira.md")) as handle:
            self.assertEqual(handle.read(), big + "- Jira approval.\n")
        self.assertEqual(os.stat(os.path.join(self.home, "reference", "gmail.md")).st_mode & 0o777, 0o600)
        self.assertIn("ROLLBACK: rm " + os.path.join(self.home, "reference", "gmail.md"), out)
        code, out = self.run_script(split, raw=True)
        self.assertIn("0 diff", out)
        for bad in (
            split.replace("AGENTS.md (master)", "file: reference/x.md", 1),
            split.replace("gmail.md", "rules.md"),
        ):
            self.assertEqual(self.run_script(bad, raw=True)[0], 1)

    def test_the_hermes_mode_still_refuses_unknown_arguments(self):
        done = subprocess.run(["bash", SCRIPT, "--bogus"], capture_output=True, text=True)
        self.assertEqual(done.returncode, 2)


if __name__ == "__main__":
    unittest.main()
