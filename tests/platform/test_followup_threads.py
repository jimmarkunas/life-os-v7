import unittest
from datetime import datetime, timezone

from lifeos.platform.followup_threads import describe_thread


class FollowupThreadsTests(unittest.TestCase):
    def test_thread_read_contains_governed_projection_and_ct_freshness(self):
        result = describe_thread(
            {
                "thread_id": "a" * 64,
                "klass": "owed",
                "owner": "jim",
                "state": "needs_action",
                "effective_checkpoint": "2026-12-15T19:00:00Z",
                "source_refs": ["https://example.com/source"],
                "resolution": "open",
            },
            datetime(2026, 12, 16, 1, 2, tzinfo=timezone.utc),
        )

        self.assertEqual(
            result,
            {
                "id": "a" * 64,
                "class": "owed",
                "direction": "owed_by_jim",
                "owner": "jim",
                "next_move": "act",
                "checkpoint_due": "2026-12-15T19:00:00Z",
                "state": "needs_action",
                "source_refs": ["https://example.com/source"],
                "freshness_ct": "12/15 · 7:02 PM CT",
            },
        )

    def test_ambiguous_owner_requires_review(self):
        result = describe_thread(
            {
                "thread_id": "b" * 64,
                "klass": "waiting",
                "owner": "ambiguous",
                "state": "review",
                "effective_checkpoint": "",
                "source_refs": ["https://example.com/source"],
                "resolution": "open",
            },
            datetime(2026, 12, 16, 1, 2, tzinfo=timezone.utc),
        )
        self.assertEqual(result["direction"], "ambiguous")
        self.assertEqual(result["next_move"], "review")
        self.assertIsNone(result["checkpoint_due"])


if __name__ == "__main__":
    unittest.main()
