"""evidence-backed current understanding."""

import unittest

from lifeos.platform import synthesis as S


class SynthesisTests(unittest.TestCase):
    def test_newest_revision_wins_and_old_is_superseded(self):
        facts = [
            {"subject": "owner", "value": "A", "cite": "r1", "revised": "2026-12-01"},
            {"subject": "owner", "value": "B", "cite": "r2", "revised": "2026-12-09"},
            {"subject": "owner", "value": "C", "cite": "r0", "revised": "2026-11-01"},
        ]
        out = S.synthesize(facts, "2026-12-11")
        self.assertEqual([c["value"] for c in out["claims"]], ["B"])
        self.assertEqual(len(out["superseded"]), 2)

    def test_uncited_is_unsupported_not_a_claim(self):
        out = S.synthesize([{"subject": "x", "value": 1}, {"subject": "y", "value": 2, "cite": "c"}], "d")
        self.assertEqual((len(out["claims"]), out["unsupported"]), (1, 1))

    def test_same_input_same_output(self):
        facts = [{"subject": "x", "value": 1, "cite": "c", "revised": "1"}]
        self.assertEqual(S.synthesize(facts, "d"), S.synthesize(list(facts), "d"))

    def test_empty(self):
        self.assertEqual(S.synthesize([], "d")["claims"], [])


if __name__ == "__main__":
    unittest.main()
