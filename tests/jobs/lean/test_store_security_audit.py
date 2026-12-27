"""The weekly security audit: each check reads its own evidence; anything it could not read is UNVERIFIED, never PASS."""

import contextlib
import datetime as dt
import io
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from lifeos.jobs import security_audit as audit
from tests.lean import rows

NOW = dt.datetime(2026, 12, 7, 14, 0, tzinfo=dt.timezone.utc)
TOKEN = "ghp_" + "a1B2" * 9  # split so this file holds no token shape
CLEAN = lambda url, body: {"results": [{} for _ in body["queries"]]}  # noqa: E731
OK = {"ok": True, "code": "BRANCH_PROTECTION_OK"}
GOOD_WORKFLOW = {".github/workflows/a.yml": "name: a\non: push\npermissions:\n  contents: read\njobs: {}\n"}
ENV = {"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "t"}
PROTECTED = {"protected": True, "protection": {"required_status_checks": {"contexts": ["unit-tests"]}}}


def ls_files(command, **_):
    """git ls-files over the folder: every file in it is tracked."""
    root = Path(command[2])
    names = sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())
    return types.SimpleNamespace(stdout="\0".join(names).encode())


class Audit(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(audit.subprocess, "run", ls_files))

    def repo(self, files):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        for name, text in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(text if isinstance(text, bytes) else text.encode())
        return root

    def check(self, name, files, receipts=None, **options):
        return audit.RUNNERS[name](self.repo(files), receipts or {}, NOW, **options)

    def test_an_unreadable_file_is_a_coverage_gap_never_a_pass(self):
        receipt = {"notion_credential_scan": OK}
        self.assertEqual(
            self.check("credential_exposure", {"a.py": "X = 1\n", "b.txt": ""}, receipt)["status"], audit.PASS
        )
        root = self.repo({"a.py": "X = 1\n", "bad.txt": b"\xff\xfe\x00\x80"})
        gap = audit.RUNNERS["credential_exposure"](root, receipt, NOW)
        self.assertEqual(
            (gap["status"], gap["code"], gap["counts"]["unreadable_files"]), (audit.UNVERIFIED, "COVERAGE_GAP", 1)
        )
        privacy = audit.RUNNERS["privacy_enforcement"](root, {"privacy_stores": OK}, NOW)
        self.assertEqual((privacy["status"], privacy["counts"]["unreadable_files"]), (audit.UNVERIFIED, 1))

    def test_the_excluded_files_are_counted_in_the_report(self):
        out = self.check("credential_exposure", {"tests/t.py": "1\n", "a.py": "1\n", "p.png": "x"})
        self.assertEqual(out["counts"]["excluded_files"], 2)

    def test_the_lock_files_are_read_and_an_advisory_fails_the_check_with_honest_counts(self):
        files = {"requirements-x.lock": "foo==1.0 \\\n    --hash=sha256:00\nbar==2.0\n"}
        self.assertEqual(audit.pinned_packages(self.repo(files)), [("bar", "2.0"), ("foo", "1.0")])
        found = lambda url, body: {"results": [{"vulns": [{"id": "X"}, {"id": "Y"}]}, {}]}  # noqa: E731
        out = self.check("dependency_advisories", files, post=found)
        counts = {"packages_checked": 2, "packages_affected": 1, "advisory_ids": 2}
        self.assertEqual((out["status"], out["counts"]), (audit.FAIL, counts))
        self.assertEqual(self.check("dependency_advisories", files, post=CLEAN)["status"], audit.PASS)

    def test_every_malformed_advisory_row_is_unverified_never_a_clean_pass(self):
        malformed = (
            "oops",
            None,
            5,
            {"vulns": "x"},
            {"vulns": ["x"]},
            {"vulns": [{"no_id": 1}]},
            {"next_page_token": "t"},
        )

        def case(row):
            out = self.check(
                "dependency_advisories", {"requirements-x.lock": "foo==1.0\n"}, post=lambda u, b: {"results": [row]}
            )
            self.assertEqual((out["status"], out["code"]), (audit.UNVERIFIED, "ADVISORY_SOURCE_UNAVAILABLE"))

        rows(self, [(row,) for row in malformed], case)

    def test_a_repeat_run_gives_the_same_rows(self):
        root = self.repo({"a.py": "1\n"})
        first = audit.audit(root, {}, NOW, dependency_advisories={"post": CLEAN})
        self.assertEqual(first, audit.audit(root, {}, NOW, dependency_advisories={"post": CLEAN}))

    def test_a_fail_raises_with_fixed_codes_and_counts_only(self):
        root, real, printed = self.repo({"a.py": f"k = '{TOKEN}'\n"}), audit.audit, io.StringIO()
        with (
            mock.patch.object(audit, "audit", lambda: real(root, {}, NOW, dependency_advisories={"post": CLEAN})),
            contextlib.redirect_stdout(printed),
            self.assertRaises(audit.AuditError) as caught,
        ):
            audit.run_security_audit(None, False)
        self.assertEqual(str(caught.exception), "SECURITY_AUDIT_FAILED:1of9:credential_exposure")
        self.assertNotIn(TOKEN, printed.getvalue())

    def test_receipts_are_made_in_the_run_from_the_branch_protection_read_and_nothing_else_counts(self):
        def down(url, token):
            raise OSError("no route")

        cases = (
            ("good", lambda u, t: PROTECTED, True, "BRANCH_PROTECTION_OK", audit.PASS),
            ("not protected", lambda u, t: {"protected": False}, False, "BRANCH_NOT_PROTECTED", audit.FAIL),
            (
                "other check",
                lambda u, t: {"protected": True, "protection": {"required_status_checks": {"contexts": ["x"]}}},
                False,
                "REQUIRED_CHECK_MISSING",
                audit.FAIL,
            ),
            ("hidden", lambda u, t: {"protected": True}, False, "PROTECTION_DETAIL_HIDDEN", audit.UNVERIFIED),
            ("odd flag", lambda u, t: {"protected": "yes"}, False, "PROTECTION_UNREADABLE", audit.UNVERIFIED),
            ("junk", lambda u, t: "junk", False, "PROTECTION_UNREADABLE", audit.UNVERIFIED),
            ("down", down, False, "PROTECTION_UNREADABLE", audit.UNVERIFIED),
        )

        def case(name, get, ok, code, status):
            receipts = audit.produce_receipts(ENV, get=get)
            self.assertEqual((receipts["branch_protection"]["ok"], receipts["branch_protection"]["code"]), (ok, code))
            self.assertEqual(self.check("github_controls", GOOD_WORKFLOW, receipts)["status"], status)

        rows(self, cases, case)
        self.assertEqual(audit.produce_receipts({}), {})
