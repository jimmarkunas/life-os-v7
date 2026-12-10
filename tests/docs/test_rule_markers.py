"""Every rule marker that tests rely on exists exactly once, so a reworded rule keeps its tests and a deleted rule fails one."""

import re
import unittest

from tests.docs.rules import FILES, rule

IDS = (
    "runs",
    "claim",
    "coordination",
    "dispatch-trust",
    "approval-relay",
    "name",
    "done",
    "jira-connector",
    "window-names",
    "never-idle",
    "uat-ticket",
    "build-done",
    "waiting-ticket",
    "agent-visible-sessions",
    "agent-session-controls",
    "agent-start-stop-controls",
    "agent-live-state",
    "agent-dispatch-evidence",
    "agent-session-boundaries",
    "agent-edge-session-security",
)


class RuleMarkers(unittest.TestCase):
    def test_every_expected_marker_is_present_exactly_once(self):
        for rule_id in IDS:
            self.assertTrue(rule(rule_id).strip(), rule_id)

    def test_no_unknown_marker_is_left_behind(self):
        found = {m for path in FILES for m in re.findall(r"<!-- rule:([a-z-]+) -->", path.read_text())}
        self.assertEqual(found - set(IDS), set(), "a marker with no expected id: add it to IDS or remove it")


if __name__ == "__main__":
    unittest.main()
