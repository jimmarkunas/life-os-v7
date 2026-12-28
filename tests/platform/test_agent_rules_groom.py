from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch
import unittest

from lifeos.platform import agent_rules_groom as groom


class AgentRulesGroom(unittest.TestCase):
    def setUp(self):  # between midnight and 1 AM CT the daily generator would run for real
        hour = patch.object(groom, "GENERATOR_HOUR", -1)
        hour.start()
        self.addCleanup(hour.stop)

    def test_switch_off_does_not_scan_or_contact_github(self):
        output = StringIO()
        with patch.object(groom.rule_groom, "find") as scan, patch.object(groom, "_finding_pr") as make_pr:
            with redirect_stdout(output):
                result = groom.run({"AGENT_RULES_GROOM": "off"}, root=Path("."))
        self.assertEqual(result, 0)
        self.assertEqual(output.getvalue().strip(), "agent-rules-groom: off")
        scan.assert_not_called()
        make_pr.assert_not_called()

    def test_missing_or_wrong_repository_token_is_refused_before_scanning(self):
        output = StringIO()
        env = {"AGENT_RULES_GROOM": "on", "GITHUB_REPOSITORY": "someone/else"}
        with patch.object(groom.rule_groom, "find") as scan:
            with redirect_stdout(output):
                result = groom.run(env, root=Path("."))
        self.assertEqual(result, 2)
        self.assertEqual(output.getvalue().strip(), "agent-rules-groom: refused configuration")
        scan.assert_not_called()

    def test_enabled_tick_records_findings_without_printing_the_token(self):
        output = StringIO()
        env = {
            "AGENT_RULES_GROOM": "on",
            "GITHUB_REPOSITORY": groom.REPO,
            "GITHUB_TOKEN": "test-token-never-print",
        }
        findings = [{"id": "finding-a", "path": "AGENTS.md"}, {"id": "finding-b", "path": "docs/agent/job.md"}]
        with (
            patch.object(groom.rule_groom, "find", return_value=findings) as scan,
            patch.object(groom, "_finding_pr", side_effect=[("opened", 51), ("existing", 52)]) as make_pr,
        ):
            with redirect_stdout(output):
                result = groom.run(env, root=Path("."))
        self.assertEqual(result, 0)
        self.assertIn("findings=2 opened=1 existing=1 prs=51,52", output.getvalue())
        self.assertNotIn(env["GITHUB_TOKEN"], output.getvalue())
        scan.assert_called_once_with(Path("."))
        self.assertEqual(make_pr.call_count, 2)

    def test_scan_errors_return_a_fixed_receipt_without_exception_text(self):
        output = StringIO()
        env = {
            "AGENT_RULES_GROOM": "on",
            "GITHUB_REPOSITORY": groom.REPO,
            "GITHUB_TOKEN": "test-token-never-print",
        }
        with patch.object(groom.rule_groom, "find", side_effect=OSError("private path")):
            with redirect_stdout(output):
                result = groom.run(env, root=Path("."))
        self.assertEqual(result, 1)
        self.assertEqual(output.getvalue().strip(), "agent-rules-groom: failed reason=scan_failed")
        self.assertNotIn("private path", output.getvalue())
        self.assertNotIn(env["GITHUB_TOKEN"], output.getvalue())


if __name__ == "__main__":
    unittest.main()
