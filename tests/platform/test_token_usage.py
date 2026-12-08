"""(synthetic): tools/token_usage.py prices Claude messages once per id, reads the ticket from the branch, and splits Codex's weekly percent by token share."""

import importlib.util
import json
import pathlib
import unittest

PATH = pathlib.Path(__file__).resolve().parents[2] / "tools" / "token_usage.py"
spec = importlib.util.spec_from_file_location("token_usage", PATH)
T = importlib.util.module_from_spec(spec)
spec.loader.exec_module(T)


def claude_line(mid, branch, model="claude-sonnet-5-5", inp=1_000_000, out=0, ts="2026-12-08T10:00:00Z"):
    return json.dumps(
        {
            "type": "assistant",
            "gitBranch": branch,
            "timestamp": ts,
            "message": {"id": mid, "model": model, "usage": {"input_tokens": inp, "output_tokens": out}},
        }
    )


class ClaudeTests(unittest.TestCase):
    def test_price_and_dedupe_by_message_id(self):
        lines = [
            claude_line("a", "life/LIFE-1278/x"),
            claude_line("a", "life/LIFE-1278/x"),
            claude_line("b", "life/LIFE-1278/x", out=1_000_000),
        ]
        r = T.claude_sessions({"f": lines})["LIFE-1278"]
        self.assertEqual(r["calls"], 2)
        self.assertAlmostEqual(r["cost"], 2.0 + 2.0 + 10.0)  # two 1M inputs at $2, one 1M output at $10

    def test_cache_write_one_hour_costs_double_input(self):
        usage = {
            "cache_creation_input_tokens": 1_000_000,
            "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 1_000_000},
        }
        cost, tin, _ = T.message_cost(usage, "claude-opus-5-5")
        self.assertAlmostEqual(cost, 8.0)
        self.assertEqual(tin, 1_000_000)

    def test_session_without_branch_goes_to_majority_ticket_else_unattributed(self):
        lines = [claude_line("a", "life-1271-b-boot"), claude_line("b", "")]
        self.assertEqual(set(T.claude_sessions({"f": lines})), {"LIFE-1271"})
        self.assertEqual(set(T.claude_sessions({"f": [claude_line("c", "main")]})), {T.UNATTRIBUTED})


def codex_lines(ticket, tokens, resets, used):
    msg = {
        "type": "event_msg",
        "payload": {
            "type": "item_completed",
            "item": {"type": "UserMessage", "content": [{"text": "work on " + ticket}]},
        },
    }
    cnt = {
        "type": "event_msg",
        "payload": {
            "type": "token_count",
            "info": {"total_token_usage": {"total_tokens": tokens}},
            "rate_limits": {"secondary": {"resets_at": resets, "used_percent": used}},
        },
    }
    return [json.dumps(msg), json.dumps(cnt)]


class CodexTests(unittest.TestCase):
    def test_weekly_percent_split_by_token_share_within_a_window(self):
        a = T.codex_session(codex_lines("LIFE-1", 300, 1_796_000_000, 10.0))
        b = T.codex_session(codex_lines("LIFE-2", 100, 1_796_000_001, 12.0))
        out = T.codex_tickets([a, b])
        self.assertAlmostEqual(out["LIFE-1"]["pct"], 0.12 * 0.75)
        self.assertAlmostEqual(out["LIFE-2"]["pct"], 0.12 * 0.25)
        self.assertEqual(out["LIFE-1"]["sessions"], 1)

    def test_session_without_counts_is_skipped(self):
        self.assertIsNone(T.codex_session(["{}"]))

    def test_rows_has_notion_columns(self):
        r = T.rows(
            {"LIFE-9": dict(cost=94.4, input=5, output=6, calls=2, first="2026-12-01T00:00:00Z", last=None)},
            {"LIFE-9": dict(tokens=7, sessions=1, pct=0.05)},
        )["LIFE-9"]
        self.assertEqual(r["% of weekly allowance"], 0.1)
        self.assertEqual(r["Codex sessions"], 1)
        self.assertNotIn("date:Last active:start", r)


if __name__ == "__main__":
    unittest.main()
