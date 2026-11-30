"""day_snapshot: the Chicago day window, the parallel fan-out with per-source results, and the routing hook."""

import json
import unittest
from datetime import datetime, timezone

from lifeos.platform import day_snapshot as D, memory_tools as T


class FakeHandler:
    class server:  # noqa: N801  the handler's server only needs its address
        server_address = ("127.0.0.1", 8787)

    headers = {"Authorization": "Bearer synthetic", "MCP-Protocol-Version": "2025-06-18"}


def call(arguments):
    return {
        "jsonrpc": "2.0",
        "id": 9,
        "method": "tools/call",
        "params": {"name": "day_snapshot", "arguments": arguments},
    }


def body(reply):
    return json.loads(reply["result"]["content"][0]["text"])


class Window(unittest.TestCase):
    def test_a_chicago_day_runs_midnight_to_midnight_with_the_local_offset(self):
        start, end, day = D.window("2026-11-30")
        self.assertEqual((start, end, day), ("2026-11-30T00:00:00-06:00", "2026-12-01T00:00:00-06:00", "2026-11-30"))

    def test_today_is_the_chicago_date_even_when_utc_is_already_tomorrow(self):
        now = datetime(2026, 12, 1, 3, 30, tzinfo=timezone.utc)  # 9:30 PM CT on Nov 30
        self.assertEqual(D.window(None, now)[2], "2026-11-30")

    def test_a_bad_date_is_refused_as_an_invalid_argument(self):
        out = body(D.run(call({"date": "tomorrow"}), FakeHandler(), post=lambda *a: {}))
        self.assertEqual((out["ok"], out["error"]), (False, "invalid_argument"))
        self.assertEqual(
            body(D.run(call({"extra": 1}), FakeHandler(), post=lambda *a: {}))["error"], "invalid_argument"
        )


class FanOut(unittest.TestCase):
    def test_each_source_answers_on_its_own_and_a_refusal_or_failure_never_hides_the_others(self):
        seen = []

        def post(port, headers, operation, arguments):
            seen.append((operation, arguments.get("account")))
            self.assertEqual((port, headers["Authorization"]), (8787, "Bearer synthetic"))
            if arguments.get("account") == "bytalos":
                return {"ok": False, "error": "access_denied", "reason": "no_grant"}
            if operation == "todoist_tasks":
                raise OSError("boom")
            return {"ok": True, "data": {"results": [1, 2]}}

        out = body(D.run(call({"date": "2026-11-30"}), FakeHandler(), post=post))
        self.assertEqual(
            sorted(seen, key=str),
            [
                ("calendar_events", "bytalos"),
                ("calendar_events", "personal"),
                ("jira_open_work", None),
                ("todoist_tasks", None),
            ],
        )
        self.assertEqual(out["date"], "2026-11-30")
        self.assertEqual(out["calendar_personal"], {"ok": True, "data": {"results": [1, 2]}})
        self.assertEqual(out["calendar_bytalos"], {"ok": False, "error": "access_denied"})
        self.assertEqual(out["todoist"], {"ok": False, "error": "source_unavailable"})
        self.assertEqual(out["jira"], {"ok": True, "data": {"results": [1, 2]}})


class Routing(unittest.TestCase):
    def test_only_a_call_with_a_handler_is_routed_to_the_snapshot(self):
        self.assertIsNone(T.retired(call({}), tuple(), None))
        out = T.retired(call({"date": "bad"}), tuple(), FakeHandler())
        self.assertEqual(body(out)["error"], "invalid_argument")

    def test_the_entry_is_read_only_and_closed(self):
        e = D.entry()
        self.assertTrue(e["annotations"]["readOnlyHint"])
        self.assertFalse(e["inputSchema"]["additionalProperties"])


if __name__ == "__main__":
    unittest.main()
