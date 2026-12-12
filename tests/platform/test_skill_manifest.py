"""the skill manifest and the cross-client rule."""

import json
import tempfile
import unittest
from pathlib import Path

from lifeos.platform import skill_manifest as M

RULES = (Path(M.__file__).parent / "assistant_rules.md").read_text(encoding="utf-8")


class ManifestTests(unittest.TestCase):
    def test_shipped_manifest_is_valid_and_every_test_exists(self):
        skills = M.load()
        self.assertGreaterEqual(len(skills), 4)

    def _write(self, doc):
        d = tempfile.mkdtemp()
        p = Path(d) / "s.json"
        p.write_text(json.dumps(doc))
        return p, d

    def test_missing_field_duplicate_and_missing_test(self):
        base = {
            "id": "a",
            "version": 1,
            "trigger": "t",
            "input": "i",
            "source": "s",
            "output": "o",
            "guard": "g",
            "owner": "x",
            "test": "tests/platform/test_synthesis.py",
        }
        p, _ = self._write({"version": 1, "skills": [{k: v for k, v in base.items() if k != "guard"}]})
        with self.assertRaisesRegex(M.ManifestError, "missing_field"):
            M.load(p)
        p, _ = self._write({"version": 1, "skills": [base, base]})
        with self.assertRaisesRegex(M.ManifestError, "duplicate_id"):
            M.load(p)
        p, _ = self._write({"version": 1, "skills": [{**base, "test": "tests/nope.py"}]})
        with self.assertRaisesRegex(M.ManifestError, "test_missing"):
            M.load(p)


class RuleTests(unittest.TestCase):
    def test_context_rule_is_in_the_shared_rules(self):
        self.assertIn("11. Context before answering", RULES)
        self.assertIn("at most three", RULES)
        self.assertIn("phone push is unverified", RULES)


if __name__ == "__main__":
    unittest.main()
