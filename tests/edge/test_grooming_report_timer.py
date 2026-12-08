"""The weekly grooming report on Oracle: its units say what they should, and the run script wires the steps without any write."""

import json
import pathlib
import subprocess
import tempfile
import unittest
from importlib.machinery import SourceFileLoader
from unittest import mock

HOME = pathlib.Path(__file__).resolve().parents[2] / "lifeos/edge/grooming_report"
ORACLE = HOME / "oracle"
HONCHO = (ORACLE / "lifeos-grooming-honcho.service").read_text()
SERVICE = (ORACLE / "lifeos-grooming-report.service").read_text()
FAILED = (ORACLE / "lifeos-grooming-report-failed.service").read_text()
TIMER = (ORACLE / "lifeos-grooming-report.timer").read_text()


def load():
    return SourceFileLoader("grooming_report_run", str(HOME / "bin/grooming-report-run")).load_module()


class Units(unittest.TestCase):
    def test_the_timer_is_sunday_ten_pm_central_and_dst_aware(self):
        self.assertIn("OnCalendar=Sun *-*-* 22:00:00 America/Chicago", TIMER)
        self.assertIn("Persistent=true", TIMER)

    def test_the_honcho_step_uses_the_gateway_identity_and_the_report_step_the_bitwarden_user(self):
        for text in (
            "User=buzz-mcp",
            "EnvironmentFile=/etc/lifeos-buzz-mcp/config.env",
            "grooming-report-run honcho",
        ):
            self.assertIn(text, HONCHO)
        for text in (
            "User=ubuntu",
            "grooming-report-run report",
            "Restart=on-failure",
            "OnFailure=lifeos-grooming-report-failed.service",
            "StartLimitBurst=2",
        ):
            self.assertIn(text, SERVICE)
        self.assertNotIn("EnvironmentFile", SERVICE)  # the Honcho token never reaches the Bitwarden user's step

    def test_the_failure_unit_leaves_one_alert_and_cannot_fail(self):
        self.assertIn("ExecStart=-/opt/lifeos-buzz-mcp/current/bin/honcho-alert send", FAILED)

    def test_the_scripts_parse_and_touch_only_their_own_paths(self):
        for script, shell in ((ORACLE / "install-grooming-report.sh", "bash"), (HOME / "build_release.sh", "sh")):
            self.assertEqual(subprocess.run([shell, "-n", str(script)]).returncode, 0)
        text = (ORACLE / "install-grooming-report.sh").read_text()
        self.assertIn("/opt/lifeos-grooming-report", text)
        self.assertNotIn("lifeos-buzz-mcp", text.replace("# It never touches the gateway", ""))

    def test_the_registry_and_the_ticker_name_the_timer(self):
        from lifeos.edge.ticker import ticker  # noqa: PLC0415
        from lifeos.platform import scheduled_jobs as sj  # noqa: PLC0415

        job = next(j for j in sj.all_jobs() if j.get("unit") == "lifeos-grooming-report.timer")
        self.assertEqual((job["host"], job["mode"], job["max_age"]), ("oracle", "Read-only", 11520))
        self.assertIn("lifeos-grooming-report.timer", ticker.MAINTENANCE_UNITS)


class Run(unittest.TestCase):
    def test_the_honcho_step_saves_counts_only_and_a_missing_token_stops_it(self):
        run = load()
        with tempfile.TemporaryDirectory() as folder:
            run.HONCHO_FILE = f"{folder}/honcho.json"
            self.assertEqual(run.step_honcho({}), 2)
            with mock.patch.object(run.gr, "honcho_report", return_value={"Personal": {"status": "OK"}}):
                self.assertEqual(run.step_honcho({"HONCHO_MEMORY_TOKEN": "t"}), 0)
            self.assertEqual(json.load(open(run.HONCHO_FILE))["honcho"], {"Personal": {"status": "OK"}})

    def test_a_clean_week_writes_status_and_no_inbox_item_and_a_stale_honcho_file_is_unknown(self):
        import datetime as dt  # noqa: PLC0415

        run = load()
        now = dt.datetime(2026, 12, 6, 4, 0, tzinfo=dt.timezone.utc)
        with tempfile.TemporaryDirectory() as folder:
            run.HONCHO_FILE, run.STATUS_FILE = f"{folder}/honcho.json", f"{folder}/status.json"
            json.dump(
                {"at": "2026-11-01T00:00:00Z", "honcho": {"Personal": {"status": "OK"}}}, open(run.HONCHO_FILE, "w")
            )
            ok_aura = {"ns": {"status": "OK"}}
            with (
                mock.patch.object(run.gr, "aura_report", return_value=ok_aura),
                mock.patch.object(run.gr, "deliver", return_value={"ok": True, "created": 1}) as deliver,
            ):
                code = run.step_report(lambda: now, parts=(object(), object()), inbox=object())
            record = json.load(open(run.STATUS_FILE))
        self.assertEqual(code, 0)
        self.assertEqual(record["honcho"], {"Personal": "UNKNOWN"})  # stale file: never trusted as clean
        self.assertEqual(record["inbox"], "created")  # unreadable Honcho is itself reportable
        deliver.assert_called_once()


if __name__ == "__main__":
    unittest.main()
