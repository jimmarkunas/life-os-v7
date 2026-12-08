"""The daily Notion grooming scan on Oracle: its units say what they should, the run script hands the scan only the tokens it needs
(the Inbox writer under the name the scan reads), and the installer touches only its own paths."""

from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[2]
HOME = ROOT / "lifeos/edge/notion_grooming"
ORACLE = HOME / "oracle"
SERVICE = (ORACLE / "lifeos-notion-grooming.service").read_text()
FAILED = (ORACLE / "lifeos-notion-grooming-failed.service").read_text()
TIMER = (ORACLE / "lifeos-notion-grooming.timer").read_text()


def lines(text):
    return [line for line in text.splitlines() if line and not line.startswith("#")]


def runner():
    loader = SourceFileLoader("notion_grooming_run", str(HOME / "bin/notion-grooming-run"))
    module = module_from_spec(spec_from_loader("notion_grooming_run", loader))
    loader.exec_module(module)
    return module


class Units(unittest.TestCase):
    def test_the_timer_fires_once_a_day_at_9_23_pm_central_and_catches_up(self):
        self.assertIn("OnCalendar=*-*-* 21:23:00 America/Chicago", lines(TIMER))
        self.assertIn("Persistent=true", lines(TIMER))

    def test_the_service_runs_the_script_as_the_vault_user_with_a_failure_hook(self):
        body = lines(SERVICE)
        self.assertEqual(
            [line for line in body if line.startswith("ExecStart=")],
            ["ExecStart=/usr/bin/python3 -I /opt/lifeos-notion-grooming/current/bin/notion-grooming-run"],
        )
        for needed in (
            "OnFailure=lifeos-notion-grooming-failed.service",
            "User=ubuntu",
            "Type=oneshot",
            "NoNewPrivileges=yes",
            "StateDirectory=lifeos-notion-grooming",
        ):
            self.assertIn(needed, body)
        self.assertNotIn("Credential", SERVICE)  # no credential file is loaded by the unit

    def test_the_failure_unit_sends_one_alert_and_a_failed_alert_never_fails_it(self):
        start = [line for line in lines(FAILED) if line.startswith("ExecStart=")]
        self.assertEqual(len(start), 1)
        self.assertTrue(start[0].startswith("ExecStart=-/opt/lifeos-buzz-mcp/current/bin/honcho-alert send "))
        self.assertIn('"Notion grooming scan"', start[0])


class Tokens(unittest.TestCase):
    def test_the_scan_gets_its_tokens_and_the_inbox_writer_under_the_name_it_reads_and_nothing_else(self):
        found = runner().tokens(
            {
                "lifeos/edge/NOTION_SCAN_TOKEN_1": "s1",
                "lifeos/edge/NOTION_SCAN_TOKEN_3": "s3",
                "lifeos/edge/NOTION_READONLY_TOKEN": "w",
                "openclaw/gmail/clientSecret": "other",
            }
        )
        self.assertEqual(found, {"NOTION_SCAN_TOKEN_1": "s1", "NOTION_SCAN_TOKEN_3": "s3", "NOTION_API_TOKEN": "w"})

    def test_no_writer_means_no_writer_name(self):
        self.assertNotIn("NOTION_API_TOKEN", runner().tokens({"lifeos/edge/NOTION_SCAN_TOKEN_1": "s1"}))


class Installer(unittest.TestCase):
    def test_the_installer_and_build_parse_and_touch_only_their_own_paths(self):
        for script, shell in ((ORACLE / "install-notion-grooming.sh", "bash"), (HOME / "build_release.sh", "sh")):
            done = subprocess.run([shell, "-n", str(script)], capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
        text = (ORACLE / "install-notion-grooming.sh").read_text()
        for path in ("/opt/lifeos-notion-grooming", "/etc/lifeos-notion-grooming", "/var/lib/lifeos-notion-grooming"):
            self.assertIn(path, text)
        for other in ("lifeos-buzz-mcp", "credstore", "place-credentials", "lifeos-graph-refresh"):
            self.assertNotIn(other, text)


if __name__ == "__main__":
    unittest.main()
