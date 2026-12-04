import contextlib
import datetime as dt
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from lifeos.jobs import security_audit as audit

NOW = dt.datetime(2026, 12, 7, 14, 0, tzinfo=dt.timezone.utc)
CLEAN = lambda url, body: {"results": [{} for _ in body["queries"]]}  # noqa: E731


def repo(files):
    folder = tempfile.TemporaryDirectory()
    root = Path(folder.name)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    return folder, root


def receipt(ok=True, hours=1, code="X"):
    return {"ok": ok, "as_of": (NOW - dt.timedelta(hours=hours)).isoformat(), "code": code}


class Checks(unittest.TestCase):
    def setUp(self):
        self.addCleanup(lambda: None)

    def run_check(self, name, files, receipts=None, **options):
        folder, root = repo(files)
        self.addCleanup(folder.cleanup)
        return audit.RUNNERS[name](root, receipts or {}, NOW, **options)

    def test_there_are_nine_checks_and_each_has_a_runner(self):
        self.assertEqual(len(audit.CHECKS), 9)
        self.assertEqual(set(audit.CHECKS), set(audit.RUNNERS))

    def test_a_secret_shaped_value_fails_and_is_never_printed(self):
        token = "ghp_" + "a1B2" * 9
        out = self.run_check("credential_exposure", {"a.py": f"X = '{token}'\n"}, {"notion_credential_scan": receipt()})
        self.assertEqual((out["status"], out["counts"]["github_token"]), (audit.FAIL, 1))
        self.assertNotIn(token, json.dumps(out))

    def test_a_clean_repo_without_the_notion_receipt_is_unverified_not_pass(self):
        out = self.run_check("credential_exposure", {"a.py": "X = 1\n"})
        self.assertEqual((out["status"], out["code"]), (audit.UNVERIFIED, "OK_REPO_ONLY_NO_RECEIPT"))

    def test_a_clean_repo_with_a_fresh_notion_receipt_passes_and_a_stale_or_failed_one_does_not(self):
        files = {"a.py": "X = 1\n"}
        self.assertEqual(
            self.run_check("credential_exposure", files, {"notion_credential_scan": receipt()})["status"], audit.PASS
        )
        stale = self.run_check("credential_exposure", files, {"notion_credential_scan": receipt(hours=24 * 9)})
        self.assertEqual((stale["status"], stale["code"]), (audit.UNVERIFIED, "OK_REPO_ONLY_RECEIPT_STALE"))
        failed = self.run_check("credential_exposure", files, {"notion_credential_scan": receipt(ok=False)})
        self.assertEqual(failed["status"], audit.FAIL)

    def test_the_tests_folder_is_skipped_because_its_fake_tokens_are_fixtures(self):
        token = "ghp_" + "a1B2" * 9
        out = self.run_check("credential_exposure", {"tests/t.py": f"X = '{token}'\n", "a.py": "1\n"})
        self.assertEqual(out["counts"]["matches"], 0)

    def test_a_private_identifier_shape_fails_privacy_enforcement(self):
        out = self.run_check(
            "privacy_enforcement", {"a.md": "write to someone" + "@gmail.com\n"}, {"privacy_stores": receipt()}
        )
        self.assertEqual((out["status"], out["counts"]["personal_email"]), (audit.FAIL, 1))
        self.assertNotIn("someone", json.dumps(out))

    def test_privacy_stays_unverified_until_the_stores_receipt_exists(self):
        out = self.run_check("privacy_enforcement", {"a.md": "nothing here\n"})
        self.assertEqual(out["status"], audit.UNVERIFIED)

    def test_the_lock_files_are_read_and_an_advisory_fails_the_check(self):
        files = {"requirements-x.lock": "foo==1.0 \\\n    --hash=sha256:00\nbar==2.0\n"}
        folder, root = repo(files)
        self.addCleanup(folder.cleanup)
        self.assertEqual(audit.pinned_packages(root), [("bar", "2.0"), ("foo", "1.0")])
        found = lambda url, body: {"results": [{"vulns": [{"id": "X"}]}, {}]}  # noqa: E731
        out = self.run_check("dependency_advisories", files, post=found)
        self.assertEqual((out["status"], out["counts"]["advisories"]), (audit.FAIL, 1))
        self.assertEqual(self.run_check("dependency_advisories", files, post=CLEAN)["status"], audit.PASS)

    def test_an_unreachable_or_malformed_advisory_source_fails_closed_as_unverified(self):
        files = {"requirements-x.lock": "foo==1.0\n"}

        def down(url, body):
            raise OSError("no route")

        self.assertEqual(
            self.run_check("dependency_advisories", files, post=down)["code"], "ADVISORY_SOURCE_UNAVAILABLE"
        )
        short = lambda url, body: {"results": []}  # noqa: E731
        self.assertEqual(self.run_check("dependency_advisories", files, post=short)["status"], audit.UNVERIFIED)

    def test_no_lock_files_is_unverified(self):
        self.assertEqual(
            self.run_check("dependency_advisories", {"a.py": "1\n"}, post=CLEAN)["status"], audit.UNVERIFIED
        )

    def test_the_synthetic_denials_hold_with_zero_provider_calls(self):
        for name in ("agent_operations", "tenant_isolation"):
            out = self.run_check(name, {"a.py": "1\n"})
            self.assertEqual((out["status"], out["counts"]["provider_calls"]), (audit.PASS, 0), name)
        self.assertEqual(self.run_check("tenant_isolation", {"a.py": "1\n"})["counts"]["pairs"], 6)

    def test_a_gate_that_lets_a_denied_call_through_is_a_fail(self):
        from lifeos.platform import authorization_gate as gate

        real = gate.execute

        def broken(session, request, catalog, policy, grants, approvals, humans, effect, audit_sink, at, excluded):
            effect()  # runs the provider before any decision
            return real(
                session,
                request,
                catalog,
                policy,
                grants,
                approvals,
                humans,
                lambda: {"ok": True},
                audit_sink,
                at,
                excluded,
            )

        gate.execute = broken
        try:
            out = self.run_check("tenant_isolation", {"a.py": "1\n"})
        finally:
            gate.execute = real
        self.assertEqual((out["status"], out["code"]), (audit.FAIL, "CROSS_TENANT_ALLOWED"))

    def test_receipt_only_checks_are_unverified_without_a_fresh_receipt_and_follow_it_with_one(self):
        for name, key in (
            ("host_drift", "host_drift"),
            ("backup_evidence", "backup_evidence"),
            ("grant_health", "grant_health"),
        ):
            self.assertEqual(self.run_check(name, {"a.py": "1\n"})["status"], audit.UNVERIFIED, name)
            self.assertEqual(self.run_check(name, {"a.py": "1\n"}, {key: receipt()})["status"], audit.PASS, name)
            self.assertEqual(
                self.run_check(name, {"a.py": "1\n"}, {key: receipt(ok=False, code="DRIFT")})["status"],
                audit.FAIL,
                name,
            )
            self.assertEqual(
                self.run_check(name, {"a.py": "1\n"}, {key: receipt(hours=24 * 30)})["status"], audit.UNVERIFIED, name
            )
            self.assertEqual(
                self.run_check(name, {"a.py": "1\n"}, {key: {"ok": True, "as_of": "2999-01-01T00:00:00+00:00"}})[
                    "status"
                ],
                audit.UNVERIFIED,
                name,
            )

    def test_workflow_permissions_a_missing_block_or_write_all_or_pull_request_target_fail(self):
        good = "name: a\non: push\npermissions:\n  contents: read\njobs: {}\n"
        folder, root = repo({".github/workflows/a.yml": good})
        self.addCleanup(folder.cleanup)
        self.assertEqual(audit.workflow_permission_findings(root), (1, 0))
        for bad in (
            "name: a\non: push\njobs: {}\n",
            good.replace("contents: read", "write-all").replace("permissions:\n  write-all", "permissions: write-all"),
            good + "  x:\n  pull_request_target:\n",
        ):
            bad_folder, bad_root = repo({".github/workflows/a.yml": bad})
            self.addCleanup(bad_folder.cleanup)
            self.assertGreater(audit.workflow_permission_findings(bad_root)[1], 0, bad)
        out = self.run_check("github_controls", {".github/workflows/a.yml": good})
        self.assertEqual((out["status"], out["code"]), (audit.UNVERIFIED, "OK_WORKFLOWS_ONLY_NO_RECEIPT"))
        self.assertEqual(
            self.run_check("github_controls", {".github/workflows/a.yml": good}, {"branch_protection": receipt()})[
                "status"
            ],
            audit.PASS,
        )
        self.assertEqual(self.run_check("github_controls", {"a.py": "1\n"})["status"], audit.UNVERIFIED)

    def test_the_repository_workflows_themselves_have_no_permission_drift(self):
        read, findings = audit.workflow_permission_findings()
        self.assertGreater(read, 50)
        self.assertEqual(findings, 0)


class Run(unittest.TestCase):
    def test_the_report_has_nine_rows_a_summary_and_a_crashed_check_is_unverified(self):
        folder, root = repo({"a.py": "1\n"})
        self.addCleanup(folder.cleanup)
        original = audit.RUNNERS["host_drift"]
        audit.RUNNERS["host_drift"] = lambda *a: 1 / 0
        try:
            report = audit.audit(root, {}, NOW, dependency_advisories={"post": CLEAN})
        finally:
            audit.RUNNERS["host_drift"] = original
        self.assertEqual(len(report["checks"]), 9)
        drift = [r for r in report["checks"] if r["check"] == "host_drift"][0]
        self.assertEqual((drift["status"], drift["code"]), (audit.UNVERIFIED, "CHECK_CRASHED_ZERODIVISIONERROR"))
        self.assertEqual(sum(report["summary"].values()), 9)
        self.assertEqual(report["summary"][audit.FAIL], 0)

    def test_a_repeat_run_gives_the_same_rows(self):
        folder, root = repo({"a.py": "1\n"})
        self.addCleanup(folder.cleanup)
        first = audit.audit(root, {}, NOW, dependency_advisories={"post": CLEAN})
        self.assertEqual(first, audit.audit(root, {}, NOW, dependency_advisories={"post": CLEAN}))

    def test_a_fail_raises_with_fixed_codes_and_counts_only(self):
        folder, root = repo({"a.py": "k = '" + "ghp_" + "a1B2" * 9 + "'\n"})
        self.addCleanup(folder.cleanup)
        real = audit.audit
        audit.audit = lambda: real(root, {}, NOW, dependency_advisories={"post": CLEAN})
        try:
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(audit.AuditError) as caught:
                audit.run_security_audit(None, False)
        finally:
            audit.audit = real
        self.assertEqual(str(caught.exception), "SECURITY_AUDIT_FAILED:1of9:credential_exposure")

    def test_receipts_come_from_one_file_and_a_bad_file_is_no_receipts(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "r.json"
            path.write_text(json.dumps({"host_drift": receipt()}))
            self.assertIn("host_drift", audit.load_receipts({"LIFEOS_SECURITY_RECEIPTS": str(path)}))
            path.write_text("not json")
            self.assertEqual(audit.load_receipts({"LIFEOS_SECURITY_RECEIPTS": str(path)}), {})
        self.assertEqual(audit.load_receipts({}), {})


class Workflow(unittest.TestCase):
    def test_the_audit_runs_in_the_existing_safety_workflow_after_the_loader_and_adds_no_trigger(self):
        text = (Path(__file__).resolve().parents[2] / ".github/workflows/safety.yml").read_text()
        self.assertLess(text.index("bws-load"), text.index("lifeos.run safety-security-audit"))
        self.assertEqual(text.count("cron:"), 1)
        self.assertIn("steps.audit.outcome == 'failure'", text)


if __name__ == "__main__":
    unittest.main()
