"""The graph index refresh on Oracle: its units say what they should, and its alert counter speaks only at the third failure and on
recovery. The alert command is a fake that records its calls."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
ORACLE = ROOT / "lifeos/edge/graph_refresh/oracle"
ALERT = ROOT / "lifeos/edge/graph_refresh/bin/graph-refresh-alert"
SERVICE = (ORACLE / "lifeos-graph-refresh.service").read_text()
FAILED = (ORACLE / "lifeos-graph-refresh-failed.service").read_text()
TIMER = (ORACLE / "lifeos-graph-refresh.timer").read_text()


def lines(text):
    return [line for line in text.splitlines() if line and not line.startswith("#")]


class Units(unittest.TestCase):
    def test_the_timer_fires_six_times_a_day_in_central_time_and_catches_up(self):
        self.assertIn("OnCalendar=*-*-* 01,05,09,13,17,21:42:00 America/Chicago", lines(TIMER))
        self.assertIn("Persistent=true", lines(TIMER))
        self.assertIn("RandomizedDelaySec=300", lines(TIMER))

    def test_the_service_reloads_only_the_served_namespace_with_the_run_scoped_approval_and_a_failure_hook(self):
        body = lines(SERVICE)
        command = [line for line in body if line.startswith("ExecStart=")]
        self.assertEqual(
            command,
            [
                "ExecStart=/usr/bin/python3 -I /opt/lifeos-graph-refresh/current/tools/graph_index_sync.py --source real --apply --live --ns build",
                "ExecStart=/usr/bin/python3 -I /opt/lifeos-graph-refresh/current/tools/graph_index_sync.py --source real --apply --live --ns prod",
                "ExecStart=-/usr/bin/timeout 540 /usr/bin/python3 -I /opt/lifeos-graph-refresh/current/tools/brain_refresh.py --apply --live",
                "ExecStart=-/usr/bin/python3 -I /opt/lifeos-graph-refresh/current/tools/graph_index_clean_scheduled.py --state-dir /var/lib/lifeos-graph-refresh",
            ],
        )
        for needed in "OnFailure=lifeos-graph-refresh-failed.service User=ubuntu Environment=GI3_PROD_LOAD_APPROVED=1 Environment=GI3_CLEANUP_APPROVED=1 Type=oneshot NoNewPrivileges=yes TimeoutStartSec=1500".split():
            self.assertIn(needed, body)
        self.assertNotIn("rebuild", " ".join(command))  # the twin is loaded once, never refreshed
        self.assertTrue(
            any(line.startswith("ExecStartPost=+") and line.endswith("graph-refresh-alert ok") for line in body)
        )
        self.assertNotIn(
            "Credential", SERVICE.replace("credentials by name", "")
        )  # no credential file is loaded by the unit

    def test_the_failure_unit_only_counts_and_a_failed_alert_never_fails_it(self):
        self.assertIn("ExecStart=-/opt/lifeos-graph-refresh/current/bin/graph-refresh-alert fail", lines(FAILED))
        self.assertIn("User=root", lines(FAILED))

    def test_the_installer_parses_and_touches_only_its_own_paths(self):
        script = ORACLE / "install-graph-refresh.sh"
        done = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        text = script.read_text()
        unit = (
            ORACLE / "lifeos-graph-refresh-rebuild.service"
        ).read_text()  # the manual twin load: both namespaces, no timer
        for need in "/opt/lifeos-graph-refresh /etc/lifeos-graph-refresh run-now|run-rebuild) rebuild.service".split():
            self.assertIn(need, text)
        self.assertIn("--apply --live --ns both\n", unit)
        for other in ("lifeos-buzz-mcp", "credstore", "place-credentials"):
            self.assertNotIn(other, text.replace("the gateway, its credentials", ""))


class SetEnv(unittest.TestCase):
    """Set-env merges into the stored file, so a name it is not given (the Vision Master id) survives."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        text = (ORACLE / "install-graph-refresh.sh").read_text()
        text = text.replace('[ "$(id -u)" = 0 ] || die "run as root via opc"', "true")
        text = text.replace("ETC=/etc/lifeos-graph-refresh", f"ETC={self.tmp}/etc").replace("-o root -g ubuntu", "")
        text = text.replace("[ -t 0 ] && die", "false && die")
        self.script = self.tmp / "install.sh"
        self.script.write_text(text)
        self.env = self.tmp / "etc" / "env"

    def set_env(self, lines):
        return subprocess.run(["bash", str(self.script), "set-env"], input=lines, capture_output=True, text=True)

    def test_a_name_not_given_stays_and_a_given_name_wins(self):
        first = self.set_env(
            "JIRA_BASE_URL=https://example.invalid\nLIFEOS_NOTION_PRODUCT_REQUIREMENTS_SOURCE=abc-1\nLIFEOS_NOTION_VISION_MASTER_PAGE_ID=vm-1\n"
        )
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        second = self.set_env("JIRA_BASE_URL=https://other.invalid\nLIFEOS_NOTION_PRODUCT_REQUIREMENTS_SOURCE=abc-2\n")
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        stored = sorted(self.env.read_text().split())
        self.assertEqual(
            stored,
            [
                "JIRA_BASE_URL=https://other.invalid",
                "LIFEOS_NOTION_PRODUCT_REQUIREMENTS_SOURCE=abc-2",
                "LIFEOS_NOTION_VISION_MASTER_PAGE_ID=vm-1",
            ],
        )
        self.assertNotIn("vm-1", second.stdout)

    def test_a_first_store_without_the_two_required_names_stores_nothing(self):
        done = self.set_env("LIFEOS_NOTION_VISION_MASTER_PAGE_ID=vm-1\n")
        self.assertNotEqual(done.returncode, 0)
        self.assertFalse(self.env.exists())


class Alerts(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.log = self.tmp / "calls.log"
        fake = self.tmp / "alert"
        fake.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> {self.log}\n')
        fake.chmod(0o755)
        self.env = {**os.environ, "GRAPH_REFRESH_STATE": str(self.tmp), "GRAPH_REFRESH_ALERT": str(fake)}

    def run_alert(self, word):
        return subprocess.run(["sh", str(ALERT), word], capture_output=True, text=True, env=self.env)

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_the_first_two_failures_are_silent_the_third_speaks_and_a_longer_outage_keeps_the_same_subject(self):
        for _ in range(2):
            self.assertEqual(self.run_alert("fail").returncode, 0)
        self.assertEqual(self.calls(), [])
        self.run_alert("fail")
        self.run_alert("fail")
        calls = self.calls()
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(c.startswith("send Graph index refresh ") and "--urgency Today" in c for c in calls))
        self.assertIn("3 tries in a row", calls[0])

    def test_a_success_after_an_alert_sends_one_recovery_and_resets_the_count(self):
        for _ in range(3):
            self.run_alert("fail")
        self.run_alert("ok")
        self.assertEqual(len(self.calls()), 2)
        self.assertIn("--urgency FYI", self.calls()[-1])
        self.assertEqual((self.tmp / "failures").read_text().strip(), "0")
        self.run_alert("ok")
        self.assertEqual(len(self.calls()), 2)  # no second recovery

    def test_a_success_after_a_short_run_of_failures_says_nothing(self):
        self.run_alert("fail")
        self.run_alert("fail")
        self.run_alert("ok")
        self.assertEqual(self.calls(), [])
        self.run_alert("fail")
        self.run_alert("fail")
        self.assertEqual(self.calls(), [])  # the count restarted from zero

    def test_a_failing_alert_command_never_fails_the_counter_and_a_bad_word_is_refused(self):
        bad = self.tmp / "bad"
        bad.write_text("#!/bin/sh\nexit 1\n")
        bad.chmod(0o755)
        self.env["GRAPH_REFRESH_ALERT"] = str(bad)
        for _ in range(3):
            self.assertEqual(self.run_alert("fail").returncode, 0)
        self.assertEqual(self.run_alert("nonsense").returncode, 64)
        (self.tmp / "failures").write_text("garbage\n")
        self.assertEqual(self.run_alert("fail").returncode, 0)  # an unreadable count restarts from zero
        self.assertEqual((self.tmp / "failures").read_text().strip(), "1")


if __name__ == "__main__":
    unittest.main()
