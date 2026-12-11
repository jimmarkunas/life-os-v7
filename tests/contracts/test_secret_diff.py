"""The pull request secret scan checks added lines without printing matched values."""

import contextlib
import io
import unittest

from tools import secret_diff


class SecretDiffTests(unittest.TestCase):
    def test_a_planted_fake_secret_fails_and_an_ordinary_file_passes(self):
        fake = "ghp_" + "a" * 36
        bad = f"diff --git a/src/config.py b/src/config.py\n+++ b/src/config.py\n@@ -0,0 +1 @@\n+TOKEN = {fake}\n"
        ordinary = "diff --git a/src/config.py b/src/config.py\n+++ b/src/config.py\n@@ -0,0 +1 @@\n+mode = 'ready'\n"
        output = io.StringIO()
        with contextlib.redirect_stderr(output), contextlib.redirect_stdout(output):
            self.assertEqual(secret_diff.main(bad), 1)
            self.assertEqual(secret_diff.main(ordinary), 0)
        self.assertIn("src/config.py: github token", output.getvalue())
        self.assertNotIn(fake, output.getvalue())


if __name__ == "__main__":
    unittest.main()
