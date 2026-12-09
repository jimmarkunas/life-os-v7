"""the Mac wrapper fills the caller's own Concord id and refuses any other."""

import unittest
from types import SimpleNamespace

from tools import lifeos_concord_stdio as w

MINE = ("claude-code:85373b09", "")


def call(tool, **args):
    return {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": tool, "arguments": args}}


class RewriteTests(unittest.TestCase):
    def test_the_own_id_is_filled_in_when_nothing_is_passed_or_the_same_is(self):
        for tool in w.WRITERS:
            for given in ({}, {"agent_id": MINE[0]}):
                sent, err = w.rewrite(call(tool, task_id="LIFE-1", **given), MINE)
                self.assertIsNone(err)
                self.assertEqual(sent["params"]["arguments"]["agent_id"], MINE[0])
                self.assertEqual(sent["params"]["arguments"]["task_id"], "LIFE-1")

    def test_another_id_or_a_window_name_is_refused_and_not_sent(self):
        for other in ("vsc-cc1", "claude-code:37da1b93", "codex:35508686"):
            sent, err = w.rewrite(call("start_work", agent_id=other), MINE)
            self.assertIsNone(sent)
            self.assertTrue(err["result"]["isError"])
            self.assertEqual(err["id"], 3)

    def test_reads_and_other_methods_pass_untouched(self):
        read = call("inspect_work", task_id="LIFE-1")
        self.assertEqual(w.rewrite(read, MINE), (read, None))
        init = {"jsonrpc": "2.0", "id": 1, "method": "initialize"}
        self.assertEqual(w.rewrite(init, MINE), (init, None))

    def test_an_unknown_caller_has_every_write_refused_with_the_reason_but_reads_pass(self):
        sent, err = w.rewrite(call("finish_work"), (None, "refused no_window"))
        self.assertIsNone(sent)
        self.assertIn("no_window", err["result"]["content"][0]["text"])
        read = call("inspect_work")
        self.assertEqual(w.rewrite(read, (None, "x")), (read, None))


class OwnIdTests(unittest.TestCase):
    def fake(self, out):
        return lambda *a, **k: SimpleNamespace(stdout=out + "\n", returncode=0)

    def test_the_process_table_answer_wins(self):
        self.assertEqual(
            w.own_id(run=self.fake("claude-code:85373b09"), pid=1, env={"CODEX_THREAD_ID": "x"}),
            ("claude-code:85373b09", ""),
        )

    def test_codex_falls_back_to_its_own_thread_id_and_claude_never_to_the_environment(self):
        got, _ = w.own_id(run=self.fake("refused no_window"), pid=1, env={"CODEX_THREAD_ID": "019b-thread"})
        self.assertRegex(got, r"^codex:[0-9a-f]{8}$")
        got, why = w.own_id(run=self.fake("refused no_window"), pid=1, env={"CLAUDE_CODE_SESSION_ID": "stale"})
        self.assertIsNone(got)
        self.assertIn("no_window", why)


if __name__ == "__main__":
    unittest.main()


class RefreshTests(unittest.TestCase):
    def test_a_wrapper_started_before_its_window_was_named_asks_again_at_the_next_write_only(self):
        unknown = (None, "no registered window owns this process")
        named = ("claude-code:85373b09", "")
        write = {"method": "tools/call", "params": {"name": "start_work"}}
        read = {"method": "tools/call", "params": {"name": "inspect_work"}}
        calls = []
        ask = lambda: calls.append(1) or named  # noqa: E731
        self.assertEqual(w.refreshed(unknown, read, ask), unknown)
        self.assertEqual(calls, [])
        self.assertEqual(w.refreshed(unknown, write, ask), named)
        self.assertEqual(w.refreshed(named, write, ask), named)
        self.assertEqual(calls, [1])
