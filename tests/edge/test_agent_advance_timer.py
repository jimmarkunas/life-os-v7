from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[2]
SERVICE = (ROOT / "deploy/lifeos-agent-advance.service").read_text()
TIMER = (ROOT / "deploy/lifeos-agent-advance.timer").read_text()
README = (ROOT / "deploy/LOS8-50-agent-advance.md").read_text()


class AgentAdvanceTimerTests(unittest.TestCase):
    def test_timer_is_disabled_by_default_and_has_one_fixed_service(self):
        self.assertIn("OnBootSec=5min", TIMER)
        self.assertIn("OnUnitActiveSec=5min", TIMER)
        self.assertIn("Unit=lifeos-agent-advance.service", TIMER)
        self.assertIn("WantedBy=timers.target", TIMER)
        self.assertNotRegex(TIMER, r"(?m)^\s*DefaultDependencies\s*=\s*no\s*$")

    def test_service_uses_existing_restricted_key_and_only_asks_for_advance(self):
        command = re.search(r"(?m)^ExecStart=(.*)$", SERVICE).group(1)
        self.assertIn("LoadCredentialEncrypted=agent_start_key:/etc/lifeos-buzz-mcp/agent_start_key.cred", SERVICE)
        self.assertIn(
            "LoadCredentialEncrypted=agent_start_hostkey:/etc/lifeos-buzz-mcp/agent_start_hostkey.cred", SERVICE
        )
        self.assertIn("EnvironmentFile=/etc/lifeos-tool-inventory/env", SERVICE)
        self.assertRegex(command, r"\$\{AGENT_START_USER\}@\$\{AGENT_START_HOST\} v1 advance$")
        self.assertEqual(command.split()[-2:], ["v1", "advance"])
        self.assertNotIn("ExecStartPre=", SERVICE)
        self.assertNotIn("ExecStartPost=", SERVICE)

    def test_runbook_gives_the_off_switch_without_enabling_it(self):
        self.assertIn("disabled-by-default", README)
        self.assertIn("systemctl disable --now lifeos-agent-advance.timer", README)
        self.assertNotIn("systemctl enable", README)


if __name__ == "__main__":
    unittest.main()
