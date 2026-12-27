"""The weekly checks: a security check passes only what it read (else UNVERIFIED), every repository statement plans with
one value per placeholder, a flipped saved Fit fails, and a schema change another lane made first is not a failure."""

import contextlib
import datetime as dt
import functools
import io
import json
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from lifeos.jobs import safety, security_audit as audit, store
from lifeos.platform.gate import authorization_gate
from tests.lean import Rows, example, rows

NOW, TOKEN = dt.datetime(2026, 12, 7, 14, 0, tzinfo=dt.timezone.utc), "ghp_" + "a1B2" * 9  # split: no token shape here
CLEAN = lambda url, body: {"results": [{} for _ in body["queries"]]}  # noqa: E731
FOUND = lambda url, body: {"results": [{"vulns": [{"id": "X"}, {"id": "Y"}]}, {}]}  # noqa: E731
LOCK, ONE = (
    {"requirements-x.lock": "foo==1.0 \\\n    --hash=sha256:00\nbar==2.0\n"},
    {"requirements-x.lock": "foo==1.0\n"},
)
GAP, EXCLUDED = {"a.py": "1\n", "bad.txt": b"\xff\xfe\x00\x80"}, {"tests/t.py": "1\n", "a.py": "1\n", "p.png": "x"}
WORKFLOW = {".github/workflows/a.yml": "name: a\non: push\npermissions:\n  contents: read\njobs: {}\n"}
MALFORMED = ("oops", None, 5, {"vulns": "x"}, {"vulns": ["x"]}, {"vulns": [{"no_id": 1}]}, {"next_page_token": "t"})
RECEIPTS = dict.fromkeys(("notion_credential_scan", "privacy_stores"), {"ok": True, "code": "BRANCH_PROTECTION_OK"})
COUNTS = {"packages_checked": 2, "packages_affected": 1, "advisory_ids": 2}
BAD_ROW = {"status": "UNVERIFIED", "code": "ADVISORY_SOURCE_UNAVAILABLE"}


def ls_files(command, **_):  # git ls-files over the folder: every file in it is tracked
    names = sorted(str(p.relative_to(command[2])) for p in Path(command[2]).rglob("*") if p.is_file())
    return types.SimpleNamespace(stdout="\0".join(names).encode())


class Driver(Rows):  # PyMySQL's own formatting (`sql % args`: a mismatched count raises); SQL holding BAD is refused
    def execute(self, sql, args=()):
        sql % tuple(args)
        if "BAD" in sql:
            raise Exception(1054, "Unknown column 'secret_name'")
        return super().execute(sql, args)


class Racing(Rows):  # each ALTER is refused with `code`; the check after it finds the column only if it `landed`
    def execute(self, sql, args=()):
        if sql.startswith("ALTER"):
            self.answers["COUNT(*)"] = [(int(self.landed),)]
            raise Exception(self.code, "Duplicate")
        return super().execute(sql, args)


class Security(unittest.TestCase):
    def repo(self, files):
        self.enterContext(mock.patch.object(audit.subprocess, "run", ls_files))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name, text in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(text if isinstance(text, bytes) else text.encode())
        return root

    def said(self, check, files, receipts=None, gate=None, answer=None):
        """What one check says of a folder holding `files`; `gate`: [decision, provider calls] the access gate gives."""

        def execute(session, request, catalog, policy, grants, used, humans, provider, *rest):
            for _ in range(gate[1]):
                provider()
            return types.SimpleNamespace(decision=gate[0])

        root, post = self.repo(files), {"post": lambda url, body: answer} if answer else {}
        with mock.patch.object(authorization_gate, "execute", execute) if gate else contextlib.nullcontext():
            out = audit.RUNNERS[check](root, receipts or {}, NOW, **post)
        return [out["status"], out["code"], {k: v for k, v in out["counts"].items() if v}]

    def all_said(self, receipts, given=True):
        """The whole audit of a small clean folder: each check's verdict, and the hour it is dated."""
        root, options = self.repo(WORKFLOW | ONE), {"dependency_advisories": {"post": CLEAN}}
        offline = mock.patch.object(audit, "_post_json", side_effect=OSError)
        with offline, mock.patch.dict(audit.os.environ, {"GITHUB_REPOSITORY": "", "GITHUB_TOKEN": ""}):
            report = audit.audit(root, receipts, NOW if given else None, **options)
        return [
            {r["check"]: r["code"] for r in report["checks"]},
            report["summary"],
            report["as_of"][:13] == "2026-12-07T14",
        ]

    def produced(self, environ):
        return audit.produce_receipts(environ, get=lambda url, token: {"protected": False})

    def test_a_check_says_ok_only_with_its_own_evidence_and_fails_on_what_it_finds(self):
        def case(name, helper, args, want):
            self.assertEqual(json.loads(json.dumps(getattr(self, helper)(*args))), want)

        rows(self, example("store_cases", "security"), case)

    def test_each_check_passes_only_what_it_read_and_counts_honestly(self):
        self.assertEqual(audit.pinned_packages(self.repo(LOCK)), [("bar", "2.0"), ("foo", "1.0")])
        unread = {"status": "UNVERIFIED", "counts.unreadable_files": 1}
        cases = [
            ("readable files", "credential_exposure", {"a.py": "X = 1\n", "b.txt": ""}, None, {"status": "PASS"}),
            ("an unreadable file", "credential_exposure", GAP, None, {**unread, "code": "COVERAGE_GAP"}),
            ("privacy, unreadable", "privacy_enforcement", GAP, None, unread),
            ("excluded files", "credential_exposure", EXCLUDED, None, {"counts.excluded_files": 2}),
            ("an advisory", "dependency_advisories", LOCK, FOUND, {"status": "FAIL", "counts": COUNTS}),
            ("no advisory", "dependency_advisories", LOCK, CLEAN, {"status": "PASS"}),
        ]
        cases += [
            (f"row {r!r}", "dependency_advisories", ONE, lambda u, b, r=r: {"results": [r]}, BAD_ROW) for r in MALFORMED
        ]

        def case(name, check, files, post, want):
            out = audit.RUNNERS[check](self.repo(files), RECEIPTS, NOW, **({"post": post} if post else {}))
            self.assertEqual({key: functools.reduce(dict.get, key.split("."), out) for key in want}, want)

        rows(self, cases, case)

    def test_a_repeat_run_gives_the_same_rows_and_a_fail_raises_with_fixed_codes_and_counts_only(self):
        root, real, printed = self.repo({"a.py": f"k = '{TOKEN}'\n"}), audit.audit, io.StringIO()
        run = lambda: real(root, {}, NOW, dependency_advisories={"post": CLEAN})  # noqa: E731
        self.assertEqual(run(), run())
        with mock.patch.object(audit, "audit", run), contextlib.redirect_stdout(printed):
            with self.assertRaises(audit.AuditError) as caught:
                audit.run_security_audit(None, False)
        self.assertEqual(str(caught.exception), "SECURITY_AUDIT_FAILED:1of9:credential_exposure")
        self.assertNotIn(TOKEN, printed.getvalue())

    def test_receipts_are_made_in_the_run_from_the_branch_protection_read_and_nothing_else_counts(self):
        def case(name, answer, ok, code, status):
            get = mock.Mock(
                side_effect=[OSError(answer) if answer == "<no route>" else answer]
            )  # the read, or its error
            receipts = audit.produce_receipts({"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "t"}, get=get)
            self.assertEqual((receipts["branch_protection"]["ok"], receipts["branch_protection"]["code"]), (ok, code))
            self.assertEqual(audit.RUNNERS["github_controls"](self.repo(WORKFLOW), receipts, NOW)["status"], status)

        rows(self, map(tuple, example("store_cases", "receipts")), case)
        self.assertEqual(audit.produce_receipts({}), {})


class Database(unittest.TestCase):
    def test_every_repository_statement_survives_driver_formatting_and_an_error_is_reported_by_place_and_code(self):
        found = safety.statements()
        counts = safety.sql_smoke(Driver(), found)
        self.assertEqual((counts["failed"], counts["failures"], counts["statements"] > 100), (0, [], True))
        self.assertEqual(counts["ok"] + counts["fragments"], len(found))
        counts = safety.sql_smoke(Driver(), [("a.py", 7, "SELECT BAD FROM v7_jobs"), ("b.py", 9, "SELECT 1 FROM t")])
        self.assertEqual((counts["ok"], counts["failed"], counts["failures"]), (1, 1, ["a.py:7:1054"]))
        self.assertNotIn("secret_name", json.dumps(counts))

    def test_a_flipped_fit_decision_fails_with_the_flip_and_the_count(self):
        saved = {"today": "2026-10-05", "jobs": {"1": ["Go", "ADMIT"], "2": ["No-Go", "EXCLUDE"]}}
        now = types.SimpleNamespace(decision="No-Go"), types.SimpleNamespace(status="EXCLUDE")
        self.enterContext(mock.patch("lifeos.jobs.fit.profile.load", lambda environ, synced=None: "profile"))
        self.enterContext(
            mock.patch("lifeos.jobs.fit.stage.score_rows", lambda *a: [(i, "f", *now) + (None,) * 3 for i in "12"])
        )
        with self.assertRaises(safety.SafetyError) as caught:
            safety.run_fit_golden(0, False, environ={}, rows=[("row",)], golden=saved)
        self.assertIn("FIT_GOLDEN_CHANGED:1of2:Go/ADMIT->No-Go/EXCLUDE", str(caught.exception))

    def test_a_column_or_key_another_lane_added_first_is_not_a_failure_once_it_is_confirmed_present(self):
        def case(name, code, landed):
            db = Racing({"information_schema.tables": [], "CHARACTER_MAXIMUM_LENGTH": [(2000,)], "COUNT(*)": [(0,)]})
            db.code, db.landed = code, landed
            if landed:
                return store.ensure_schema(db)
            with self.assertRaises(Exception) as caught:
                store.ensure_schema(db)
            self.assertEqual(caught.exception.args[0], code)

        rows(self, [(f"{c} {'landed' if ok else 'missing'}", c, ok) for c in (1060, 1061) for ok in (1, 0)], case)
