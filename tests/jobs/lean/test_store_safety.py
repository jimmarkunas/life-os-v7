"""The weekly database checks: every repository statement is planned with one value per placeholder and a driver
error is reported by place and code only; the saved Fit set fails on a flipped decision; and a schema change another
lane made first is not a failure once it is confirmed."""

import json
import types
import unittest
from unittest import mock

from lifeos.jobs import safety, store
from tests.lean import Rows, rows


class Driver(Rows):
    """PyMySQL's own formatting (`sql % args`, a mismatched count raises) and a refusal per SQL fragment."""

    def __init__(self, errors=None):
        super().__init__()
        self.errors = errors or {}

    def execute(self, sql, args=()):
        sql % tuple(args)
        for fragment, error in self.errors.items():
            if fragment in sql:
                raise error
        return super().execute(sql, args)


class SqlSmoke(unittest.TestCase):
    def test_the_repository_statements_are_found_and_every_one_survives_driver_formatting(self):
        found = safety.statements()
        counts = safety.sql_smoke(Driver(), found)
        self.assertGreater(counts["statements"], 100)
        self.assertEqual((counts["failed"], counts["failures"]), (0, []))
        self.assertEqual(counts["ok"] + counts["fragments"], len(found))

    def test_a_driver_error_is_reported_by_location_and_code_never_by_text(self):
        driver = Driver({"BAD": Exception(1054, "Unknown column 'secret_name'")})
        counts = safety.sql_smoke(
            driver, [("a.py", 7, "SELECT BAD FROM v7_jobs"), ("b.py", 9, "SELECT 1 FROM v7_jobs")]
        )
        self.assertEqual((counts["ok"], counts["failed"], counts["failures"]), (1, 1, ["a.py:7:1054"]))
        self.assertNotIn("secret_name", json.dumps(counts))


class FitGolden(unittest.TestCase):
    def test_a_flipped_decision_fails_with_the_flip_and_the_count(self):
        saved = {"today": "2026-10-05", "jobs": {"1": ["Go", "ADMIT"], "2": ["No-Go", "EXCLUDE"]}}
        now = {"1": ("No-Go", "EXCLUDE"), "2": ("No-Go", "EXCLUDE")}
        scored = [
            (i, "fp", types.SimpleNamespace(decision=d), types.SimpleNamespace(status=s)) + (None,) * 3
            for i, (d, s) in now.items()
        ]
        with (
            mock.patch("lifeos.jobs.fit.profile.load", lambda environ, synced=None: "profile"),
            mock.patch("lifeos.jobs.fit.stage.score_rows", lambda rows, profile, today: scored),
            self.assertRaises(safety.SafetyError) as caught,
        ):
            safety.run_fit_golden(0, False, environ={}, rows=[("row",)], golden=saved)
        self.assertIn("FIT_GOLDEN_CHANGED:1of2:Go/ADMIT->No-Go/EXCLUDE", str(caught.exception))


class Racing(Rows):
    """Every column starts missing and each ALTER is refused with `code`; a check after a refused ALTER answers
    whether the other lane's column or key `landed`."""

    def __init__(self, code, landed):
        super().__init__({"information_schema.tables": [], "CHARACTER_MAXIMUM_LENGTH": [(2000,)]})
        self.code, self.landed, self.altered = code, landed, 0

    def execute(self, sql, args=()):
        if sql.startswith("ALTER"):
            self.altered += 1
            raise Exception(self.code, "Duplicate")
        self.answers["COUNT(*)"] = [(int(self.landed and self.altered > 0),)]
        return super().execute(sql, args)


class SchemaRace(unittest.TestCase):
    def test_a_column_or_key_another_lane_added_first_is_not_a_failure_once_it_is_confirmed_present(self):
        def case(name, code, landed):
            if landed:
                store.ensure_schema(Racing(code, landed))
                return
            with self.assertRaises(Exception) as caught:
                store.ensure_schema(Racing(code, landed))
            self.assertEqual(caught.exception.args[0], code)

        cases = [
            (f"{code} {'landed' if landed else 'missing'}", code, landed)
            for code in (1060, 1061)
            for landed in (True, False)
        ]
        rows(self, cases, case)
