import io
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

import agent_trailer_check as check  # noqa: E402

RECEIPT = "\nLocal tests: 12 tests, 9 s, exit 0\nTime: total 20 min, local tests 1 min, CI waits 5 min, rework 2 min"
OK = "[LIFE-1] x\n\nCo-Authored-By: Someone\nAgent: ORCA-CC1"
EVENT = {"pull_request": {"number": 7, "body": "text\n\nAgent: APP-CC2"}}


def go(body, commits, name="pull_request", raises=False, created="2026-12-01T00:00:00Z", receipt=True):
    event = {"pull_request": {"number": 7, "body": body + (RECEIPT if receipt else ""), "created_at": created}}

    def fetch(*_):
        if raises:
            raise OSError("down")
        return commits

    out = io.StringIO()
    return check.run(name, event, "o/r", "", fetch=fetch, out=out), out.getvalue()


class Trailer(unittest.TestCase):
    def test_every_commit_and_the_description_with_a_trailer_passes(self):
        code, text = go("a\nAgent: ORCA-CC1", [("a" * 40, OK), ("b" * 40, "x\n\nAgent: VSC-CX1")])
        self.assertEqual((code, "ok (2 commits" in text), (0, True))

    def test_a_cloud_window_name_is_a_known_trailer(self):
        code, _ = go("a\nAgent: WEB-CC1", [("a" * 40, "x\n\nAgent: WEB-CC1")])
        self.assertEqual(code, 0)

    def test_a_commit_without_the_trailer_fails_and_names_its_short_id(self):
        code, text = go("a\nAgent: ORCA-CC1", [("a" * 40, OK), ("b" * 40, "no trailer here")])
        self.assertEqual(code, 1)
        self.assertIn("1 commit(s)", text)
        self.assertIn("bbbbbbb", text)

    def test_a_description_without_the_trailer_fails(self):
        code, text = go("nothing", [("a" * 40, OK)])
        self.assertEqual(code, 1)
        self.assertIn("description has no", text)

    def test_the_trailer_must_be_a_whole_line_with_a_known_name(self):
        for bad in (
            "Agent: Someone",
            "Agent: ORCA-CC1 and more",
            "the Agent: APP-CC2 said",
            "agent: orca-cc1",
            "Agent: MC01",
            "Agent: OC",
            "Agent: ORCA-CC0",
            "Agent: ORCA-CC100",
            "Agent: ORCA-CC01",
        ):
            self.assertEqual(go("x\n" + bad, [])[0], 1, bad)
        self.assertEqual(go("x\nAgent: Jim", [])[0], 0)

    def test_a_trailer_among_other_trailers_counts(self):
        message = "x\n\nCo-Authored-By: A\nAgent: APP-CC2\nSigned-off-by: B"
        self.assertEqual(go("Agent: APP-CC2", [("c" * 40, message)])[0], 0)

    def test_a_pull_request_opened_before_the_rule_began_is_never_checked(self):
        code, text = go("none", [("a" * 40, "none")], created="2026-11-27T22:00:00Z")
        self.assertEqual((code, "before the rule began" in text), (0, True))
        self.assertEqual(go("none", [("a" * 40, "none")], created="2026-11-28T00:00:00Z")[0], 1)  # from the cutoff on

    def test_a_description_needs_the_local_tests_and_time_lines_from_the_receipt_cutoff(self):
        ok = "a\nAgent: ORCA-CC1"
        self.assertEqual(go(ok, [("a" * 40, OK)])[0], 0)
        code, text = go(ok, [("a" * 40, OK)], receipt=False)
        self.assertEqual((code, "Local tests:" in text), (1, True))
        for bad in (
            "Local tests:\nTime: total 1 min, local tests 1 min, CI waits 1 min, rework 1 min",
            "Local tests: x\nTime: some time",
        ):
            event = {"pull_request": {"number": 7, "body": ok + "\n" + bad, "created_at": "2026-12-01T00:00:00Z"}}
            self.assertEqual(
                check.run("pull_request", event, "o/r", "", fetch=lambda *_: [], out=io.StringIO()), 1, bad
            )
        before = go(
            ok, [("a" * 40, OK)], receipt=False, created="2026-11-28T01:00:00Z"
        )  # opened before 8:00 PM CT: only the trailer is needed
        self.assertEqual(before[0], 0)

    def test_a_description_needs_a_tokens_line_from_the_tokens_cutoff(self):
        """`Tokens: <total> (cache read <n>)`, or `Tokens: n/a <why>`, next to `Time:`."""
        ok, late = "a\nAgent: ORCA-CC1", "2026-12-01T02:00:00Z"
        code, text = go(ok, [("a" * 40, OK)], created=late)
        self.assertEqual((code, "Tokens:" in text), (1, True))
        for good in (
            "Tokens: 12,345,678 (cache read 12,000,000)",
            "Tokens: 9 (cache read 0)",
            "Tokens: n/a Codex window",
            "Tokens: 9 (cache read 0) (agent-reported, unverified)",
        ):
            self.assertEqual(go(ok + "\n" + good, [("a" * 40, OK)], created=late)[0], 0, good)
        for bad in ("Tokens: lots", "Tokens: 5", "Tokens:", "Tokens: n/a"):
            self.assertEqual(go(ok + "\n" + bad, [("a" * 40, OK)], created=late)[0], 1, bad)
        self.assertEqual(go(ok, [("a" * 40, OK)], created="2026-12-01T00:30:00Z")[0], 0)  # opened before 7:00 PM CT

    def test_only_a_pull_request_event_is_checked(self):
        self.assertEqual(go("none", [("a" * 40, "none")], name="merge_group")[0], 0)
        self.assertEqual(go("none", [("a" * 40, "none")], name="push")[0], 0)

    def test_an_unreadable_commit_list_warns_and_still_checks_the_description(self):
        code, text = go("a\nAgent: ORCA-CC1", [], raises=True)
        self.assertEqual((code, "::warning::" in text), (0, True))
        self.assertEqual(go("none", [], raises=True)[0], 1)

    def test_commits_are_read_a_page_at_a_time(self):
        pages = [
            [{"sha": "a" * 40, "commit": {"message": "m%d" % i}} for i in range(100)],
            [{"sha": "b" * 40, "commit": {"message": "last"}}],
        ]

        class Response:
            def __init__(self, rows):
                self.rows = rows

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                import json  # noqa: PLC0415

                return json.dumps(self.rows).encode()

        seen = []

        def opener(request, timeout=0):
            seen.append(request.full_url)
            return Response(pages[len(seen) - 1])

        self.assertEqual(len(check.fetch_commits("o/r", 7, "", opener=opener)), 101)
        self.assertEqual(len(seen), 2)


class AgentFor(unittest.TestCase):
    """A commit without the line is fixed by a NEW commit that names it (`Agent-for:`) and carries the line itself: no rewrite, no force-push."""

    def test_a_named_commit_passes_and_nothing_else_does(self):
        bare, other = ("a" * 40, "no line"), ("b" * 40, "no line either")
        fix = ("c" * 40, "Agent line for aaaaaaa\n\nAgent-for: aaaaaaa\nAgent: VSC-CC1")
        self.assertEqual(check.missing("Agent: VSC-CC1", [bare, other, fix]), (True, ["bbbbbbb"]))
        self.assertEqual(check.missing("Agent: VSC-CC1", [bare, fix])[1], [])
        unsigned = ("d" * 40, "Agent-for: aaaaaaa")  # a fix without its own line vouches for nothing
        self.assertEqual(check.missing("", [bare, unsigned])[1], ["aaaaaaa", "ddddddd"])
        short = ("e" * 40, "Agent-for: aaaa\nAgent: VSC-CC1")  # fewer than 7 characters names nothing
        self.assertEqual(check.missing("", [bare, short])[1], ["aaaaaaa"])


if __name__ == "__main__":
    unittest.main()


class MergeFromMain(unittest.TestCase):
    """A merge of main into the branch carries no trailer and cannot be amended without a force-push, so it passes."""

    def go(self, commits, on_main):
        event = {
            "pull_request": {"number": 7, "body": "a\nAgent: ORCA-CC1" + RECEIPT, "created_at": "2026-12-01T00:00:00Z"}
        }
        out = io.StringIO()
        return check.run(
            "pull_request", event, "o/r", "", fetch=lambda *_: commits, out=out, on_main=on_main
        ), out.getvalue()

    def test_a_merge_of_main_passes_without_a_trailer_and_every_other_commit_still_needs_one(self):
        main_sha, mine = "m" * 40, "a" * 40
        merge = ("c" * 40, "Merge branch 'main' into life/LIFE-1/x", [mine, main_sha])
        code, text = self.go([(mine, OK, ["p" * 40]), merge], lambda sha: sha == main_sha)
        self.assertEqual((code, "ok (2 commits" in text), (0, True))
        code, text = self.go([(mine, "no trailer", ["p" * 40]), merge], lambda sha: sha == main_sha)
        self.assertEqual(code, 1)
        self.assertIn("1 commit(s)", text)
        self.assertIn("aaaaaaa", text)

    def test_a_merge_of_anything_not_on_main_still_needs_the_trailer(self):
        merge = ("c" * 40, "Merge branch 'other'", ["a" * 40, "o" * 40])
        code, text = self.go([merge], lambda sha: False)
        self.assertEqual(code, 1)
        self.assertIn("ccccccc", text)
        plain = ("d" * 40, "no trailer", ["a" * 40])  # one parent: never a merge
        self.assertEqual(self.go([plain], lambda sha: True)[0], 1)

    def test_github_says_on_main_only_for_behind_or_identical_and_an_error_means_not(self):
        class Response:
            def __init__(self, status):
                self.status = status

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return ('{"status": "%s"}' % self.status).encode()

        seen = []

        def opener(status):
            def open_(request, timeout=0):
                seen.append(request.full_url)
                if status is None:
                    raise OSError("down")
                return Response(status)

            return open_

        for status, want in (
            ("behind", True),
            ("identical", True),
            ("ahead", False),
            ("diverged", False),
            (None, False),
        ):
            self.assertEqual(check.on_main_api("o/r", "main", "", opener=opener(status))("m" * 40), want, status)
        self.assertEqual(seen[0], "https://api.github.com/repos/o/r/compare/main..." + "m" * 40)


class PrivateCodes(unittest.TestCase):
    def test_a_private_code_in_the_description_or_a_commit_fails_and_is_never_printed(self):
        import hashlib

        code = "QX4" + "7-LM2" + "8-ZP90"
        hashes = {hashlib.sha256(code.upper().encode()).hexdigest()}
        event = {
            "pull_request": {
                "number": 7,
                "body": "key " + code.lower() + "\nAgent: ORCA-CC1" + RECEIPT,
                "created_at": "2026-12-01T00:00:00Z",
            }
        }
        out = io.StringIO()
        code_out = check.run(
            "pull_request", event, "o/r", "", fetch=lambda *_: [("c" * 40, OK + "\n" + code)], out=out, hashes=hashes
        )
        self.assertEqual(code_out, 1)
        self.assertIn("description, commit ccccccc", out.getvalue())
        self.assertNotIn(code.lower(), out.getvalue().lower())

    def test_the_shipped_fingerprints_load(self):
        self.assertTrue(check.private_hashes())
