"""tools/pre_pr_check.py: the CI pull request rules, run before the PR opens, each reusing CI's own code."""

import unittest

from tools import pre_pr_check as C

RECEIPT = (
    "Local tests: 12 tests, 3 s, exit 0\n"
    "Time: total 5 min, local tests 1 min, CI waits 3 min, rework 0 min\n"
    "Tokens: 1,000 (cache read 900)\n"
)
COMMIT = [("abc1234def", "[LIFE-1300] x\n\nAgent: APP-CC2")]
GOOD = "What changed.\n\n" + RECEIPT + "\nAgent: APP-CC2\n"


class FirstFailure(unittest.TestCase):
    def failure(self, body=GOOD, commits=COMMIT, size=""):
        return C.first_failure(body, commits, size, hashes=set())

    def test_a_good_pull_request_passes(self):
        self.assertEqual(self.failure(), "")

    def test_each_missing_text_line_is_named(self):
        for body, word in (
            (GOOD.replace("Agent: APP-CC2", ""), "`Agent:"),
            (GOOD.replace("Local tests:", "Tests:"), "`Local tests:`"),
            (GOOD.replace("Time: total", "Time:"), "`Time:"),
            (GOOD.replace("Tokens:", "Token count:"), "`Tokens:`"),
        ):
            self.assertIn(word, self.failure(body), body)

    def test_a_commit_without_the_trailer_is_named_by_short_id(self):
        self.assertIn("abc1234", self.failure(commits=[("abc1234def", "no trailer")]))

    def test_a_tree_over_a_ceiling_fails_with_the_overage(self):
        self.assertIn(
            "over its ceiling", self.failure(size="net-size: lifeos/ is 9 lines, over its ceiling of 8 by 1.")
        )


if __name__ == "__main__":
    unittest.main()
