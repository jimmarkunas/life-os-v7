"""(synthetic): tools/token_usage.py prices Claude messages once per id, reads the ticket from the branch, and splits Codex's weekly percent by token share."""

import importlib.util
import json
import pathlib
import tempfile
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

    def test_a_date_range_counts_only_records_inside_it_and_the_table_prints_input_output_and_cost(self):
        with tempfile.TemporaryDirectory() as home:
            folder = pathlib.Path(home, ".claude", "projects", "x-life-os-v7")
            folder.mkdir(parents=True)
            old, new = "2026-12-01T00:00:00Z", "2026-12-10T10:00:00Z"
            lines = [claude_line("a", "life/LIFE-7/x", ts=old), claude_line("b", "life/LIFE-7/x", out=500_000, ts=new)]
            folder.joinpath("s.jsonl").write_text("\n".join(lines))
            codex = pathlib.Path(home, ".codex", "sessions")
            codex.mkdir(parents=True)
            usage = {"total_tokens": 9, "input_tokens": 6, "output_tokens": 3}
            asked = {"type": "UserMessage", "content": "LIFE-7"}
            rollout = [
                {"timestamp": new, "payload": {"type": "token_count", "info": {"total_token_usage": usage}}},
                {"timestamp": new, "payload": {"type": "item_completed", "item": asked}},
            ]
            codex.joinpath("r.jsonl").write_text("\n".join(json.dumps(x) for x in rollout))
            everything = T.collect(home)
            inside = T.collect(home, since="2026-12-09", until="2026-12-11")
            self.assertEqual(everything[0]["LIFE-7"]["calls"], 2)
            self.assertEqual((inside[0]["LIFE-7"]["calls"], inside[0]["LIFE-7"]["input"]), (1, 1_000_000))
            self.assertEqual(T.collect(home, until="2026-12-02")[1], {})
            self.assertEqual(T.table(*inside)[1], "LIFE-7 | 1,000,000 | 500,000 | 7.00 | 6 | 3 | not priced")


if __name__ == "__main__":
    unittest.main()
