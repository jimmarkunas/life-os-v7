"""The lean tests have one stand-in per outside system, in tests/lean: an area's test files hold only test classes and
take everything shared from there, never a private copy (LOS8-33, rule 1)."""

import ast
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]


def private(source):
    """The classes of a lean test file that are no test case, and what it imports from tests/ outside the lean layer."""
    found, cases = [], {"TestCase"}
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ClassDef):
            if cases & {ast.unparse(base).split(".")[-1] for base in node.bases}:
                cases.add(node.name)
            else:
                found.append(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [node.module or ""] if isinstance(node, ast.ImportFrom) else [alias.name for alias in node.names]
            found += [name for name in names if name.split(".")[0] == "tests" and "lean" not in name.split(".")]
    return found


class OneStandIn(unittest.TestCase):
    def test_no_area_keeps_a_private_stand_in(self):
        files = sorted(TESTS.glob("*/lean/*.py"))
        self.assertTrue(files)
        self.assertEqual({str(f.relative_to(TESTS)): p for f in files if (p := private(f.read_text()))}, {})

    def test_a_private_class_or_a_second_home_is_named(self):
        source = "from tests.fakes.jira import FakeJira\nfrom tests.lean import Http\nclass Drive(Http): pass\n"
        self.assertEqual(
            sorted(private(source + "class Case(unittest.TestCase): pass\n")), ["Drive", "tests.fakes.jira"]
        )
