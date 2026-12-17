"""(synthetic, no network): one call stamps, comments, moves to Done and reads both back"""

import io
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from lifeos.jira import closeout
from tests.fakes.jira import FakeJira

SHA = "a" * 40
NOW = datetime(2026, 11, 16, 15, 4, tzinfo=ZoneInfo("America/Chicago"))
TIMES = ("--code-done", "2026-11-16T20:50:00Z", "--merged", "2026-11-16T21:01:30Z")
LIVE = ("--release", "releases/8a789edd3a5a", "--proved-at", "Dec 15 2026, 8:02 PM CT", "--event", "hourly-49697607923")


GOOD = {"merged_sha": SHA, "pr_head": "b" * 40, "ci": "success", "ci_head": SHA}


def run(jira, *extra, keys=("LIFE-1",), facts=None):
    out = io.StringIO()
    code = closeout.main(
        [*keys, "--pr", "9", "--sha", SHA, "--run", "55", "--proof", "LIFE-1=ran the suite", *TIMES, *LIVE, *extra],
        jira=jira,
        now=NOW,
        out=out,
        facts=lambda pr, run_id: facts or GOOD,
    )
    return code, out.getvalue()


class Closeout(unittest.TestCase):
    def test_the_receipt_has_a_central_stamp_the_pr_the_sha_the_run_and_every_ticket(self):
        text = closeout.receipt(["LIFE-1", "LIFE-2"], 9, SHA, 55, {"LIFE-1": "ran the suite"}, NOW)
        self.assertIn("Nov 16 2026, 3:04 PM CT", text)
        self.assertIn("pull/9 at aaaaaaaa", text)
        self.assertIn("actions/runs/55", text)
        self.assertIn("LIFE-1: ran the suite", text)
        self.assertIn("LIFE-2: local proof as in the PR", text)
        self.assertNotIn("UTC", text)

    def test_a_dry_run_reads_and_writes_nothing(self):
        jira = FakeJira(status="In Progress")
        code, out = run(jira)
        self.assertEqual((code, jira.writes), (0, []))
        self.assertIn("LIFE-1 dry_run", out)

    def test_live_comments_moves_to_done_and_reads_both_back(self):
        jira = FakeJira(status="In Progress")
        code, out = run(jira, "--live")
        self.assertEqual((code, jira.writes), (0, ["comment", "transitions"]))
        self.assertIn("LIFE-1 closed", out)
        self.assertEqual(jira.status, "Done")

    def test_a_second_run_writes_nothing(self):
        jira = FakeJira(status="In Progress")
        run(jira, "--live")
        before = list(jira.writes)
        code, out = run(jira, "--live")
        self.assertEqual((code, jira.writes), (0, before))
        self.assertIn("already_done", out)

    def test_a_receipt_already_posted_is_not_posted_again(self):
        jira = FakeJira(status="In Progress", comments=[closeout.receipt(["LIFE-1"], 9, SHA, 55, {}, NOW)])
        run(jira, "--live")
        self.assertEqual(jira.writes, ["transitions"])

    def test_a_transition_that_does_not_stick_is_partial_and_exits_nonzero(self):
        jira = FakeJira(status="In Progress", sticky=True)
        code, out = run(jira, "--live")
        self.assertEqual(code, 1)
        self.assertIn("partial: status reads In Progress", out)

    def test_a_batch_closes_every_ticket_with_the_same_receipt(self):
        one, two = FakeJira(status="In Progress"), FakeJira(status="In Progress")
        jiras = {"LIFE-1": one, "LIFE-2": two}

        class Router:
            def get(self, path, params=None):
                return jiras[path.split("/")[5]].get(path, params)

            def post(self, path, payload, retry=False):
                return jiras[path.split("/")[5]].post(path, payload, retry)

        code, out = run(Router(), "--live", "--proof", "LIFE-2=ran the suite", keys=("LIFE-1", "LIFE-2"))
        self.assertEqual(code, 0)
        self.assertEqual(one.comments["LIFE-1"], two.comments["LIFE-2"])
        self.assertIn("LIFE-2", one.comments["LIFE-1"][0])

    def test_bad_keys_and_shas_are_refused_before_any_call(self):
        out = io.StringIO()
        self.assertEqual(closeout.main(["nope", "--pr", "1", "--sha", "x", "--run", "1"], jira=object(), out=out), 2)


class CodeDoneToMerged(unittest.TestCase):
    """Every closeout carries the code-done and merged times and the minutes between."""

    def test_the_receipt_line_and_what_it_says_when_a_time_is_missing(self):
        text = closeout.receipt(["LIFE-1"], 9, SHA, 55, {}, NOW, (TIMES[1], TIMES[3]))
        self.assertEqual(
            text.splitlines()[1],
            "Code done Nov 16 2026, 2:50 PM CT, merged Nov 16 2026, 3:01 PM CT: 12 min code-done to merged.",
        )
        self.assertEqual(closeout.timing("", TIMES[3]), "Code done to merged: unknown (no code-done time).")
        self.assertEqual(closeout.timing("x", ""), "Code done to merged: unknown (no code-done and merged time).")
        self.assertEqual(
            closeout.CODE_DONE.search("a\nCode done: 2026-12-15T21:05:00Z\n").group(1), "2026-12-15T21:05:00Z"
        )


class DeliveryClaim(unittest.TestCase):
    def check(self, facts, *extra):
        jira = FakeJira(status="In Progress")
        code, out = run(jira, "--live", *extra, facts=facts)
        return code, out, jira

    def test_matching_merged_pr_green_same_head_ci_and_proof_is_verified(self):
        code, out, jira = self.check(GOOD)
        self.assertEqual((code, jira.status), (0, "Done"))

    def test_an_unmerged_pr_stays_unverified_and_writes_nothing(self):
        code, out, jira = self.check({**GOOD, "merged_sha": ""})
        self.assertEqual((code, jira.writes), (1, []))
        self.assertIn("LIFE-1 unverified: the PR is not merged", out)

    def test_denied_access_reads_as_unverified_never_as_proof(self):
        denied = closeout.delivery_facts(9, 55, run=lambda *a, **k: type("R", (), {"returncode": 1, "stdout": ""})())
        self.assertEqual(denied, {"merged_sha": "", "pr_head": "", "ci": "", "ci_head": ""})
        code, out, jira = self.check(denied)
        self.assertEqual((code, jira.writes), (1, []))
        self.assertIn("could not be read", out)
        self.assertIn("CI is unreadable", out)

    def test_a_merge_at_another_sha_is_named(self):
        code, out, jira = self.check({**GOOD, "merged_sha": "c" * 40})
        self.assertEqual((code, jira.writes), (1, []))
        self.assertIn("merged at cccccccc, not aaaaaaaa", out)

    def test_a_green_run_on_a_stale_head_is_not_proof(self):
        code, out, jira = self.check({**GOOD, "ci_head": "d" * 40})
        self.assertEqual((code, jira.writes), (1, []))
        self.assertIn("different head (stale)", out)

    def test_failed_ci_is_named(self):
        code, out, jira = self.check({**GOOD, "ci": "failure"})
        self.assertEqual(code, 1)
        self.assertIn("CI is failure, not success", out)

    def test_a_claim_without_a_first_proof_names_it(self):
        jira = FakeJira(status="In Progress")
        out = io.StringIO()
        code = closeout.main(
            ["LIFE-1", "--pr", "9", "--sha", SHA, "--run", "55", *TIMES, *LIVE, "--live"],
            jira=jira,
            now=NOW,
            out=out,
            facts=lambda p, r: GOOD,
        )
        self.assertEqual((code, jira.writes), (1, []))
        self.assertIn("no first proof", out.getvalue())

    def test_repeat_runs_give_the_same_unverified_answer_and_still_write_nothing(self):
        jira = FakeJira(status="In Progress")
        first = run(jira, "--live", facts={**GOOD, "ci": ""})
        second = run(jira, "--live", facts={**GOOD, "ci": ""})
        self.assertEqual((first, jira.writes), (second, []))


if __name__ == "__main__":
    unittest.main()
