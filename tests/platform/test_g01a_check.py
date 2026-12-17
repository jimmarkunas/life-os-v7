"""(synthetic): G-01a counts only required successful calls within each fresh session window."""

import json
import unittest
from datetime import datetime, timedelta

from tools import g01a_check as G


def row(stamp, tool, outcome="ok", client="codex"):
    data = {"client": client, "tool": tool, "outcome": outcome}
    return f"{stamp.isoformat()} host service[1]: {json.dumps(data)}"


class G01ACheck(unittest.TestCase):
    def setUp(self):
        start = datetime.fromisoformat("2026-12-17T10:00:00-06:00")
        self.sessions = [
            {
                "assistant": "codex",
                "client": "codex",
                "session_id": f"fresh-{i}",
                "start": (start + timedelta(minutes=i * 2)).isoformat(),
                "end": (start + timedelta(minutes=i * 2 + 1)).isoformat(),
            }
            for i in range(3)
        ]

    def test_counts_three_sessions_from_journal_and_repeats_deterministically(self):
        def fetch(begin, end):
            return "\n".join(
                row(begin + timedelta(seconds=offset), tool)
                for offset, tool in enumerate(
                    ("memory_recall", "jim_context", "notion_fetch", "mcp__notion__notion-fetch")
                )
            )

        first = G.check(self.sessions, fetch)
        second = G.check(self.sessions, fetch)
        self.assertEqual(first["counts"], {"codex": 3})
        self.assertEqual(first, second)

    def test_a_session_needs_two_notion_reads_and_success_for_every_required_tool(self):
        def fetch(begin, end):
            return "\n".join([row(begin, "memory_recall"), row(begin, "jim_context"), row(begin, "notion_fetch")])

        self.assertEqual(G.check(self.sessions, fetch)["counts"], {"codex": 0})

    def test_rejects_a_batch_that_is_not_exactly_three_sessions_per_assistant(self):
        with self.assertRaisesRegex(ValueError, "exactly three"):
            G.check(self.sessions[:2], lambda _begin, _end: "")


if __name__ == "__main__":
    unittest.main()
