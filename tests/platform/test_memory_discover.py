"""bounded discovery, exact identity, UNKNOWN on ambiguity."""

import unittest

from lifeos.platform import memory_router as M
from lifeos.platform.graph import graph_life_key as K


def prov(facts, source=None):
    def call(_q):
        return {
            "facts": facts,
            "freshness": "fresh",
            "provenance": {"revision": "rev1", "fetched_at": "Dec 12 2026, 3:40 AM CT"},
            **({"as_source": source} if source else {}),
        }

    return call


ALLOW = lambda store, phase: True  # noqa: E731


class DiscoverTests(unittest.TestCase):
    def test_canonical_wins_and_limit_three(self):
        facts = [{"subject": f"s{i}", "value": i, "cite": "c"} for i in range(5)]
        out = M.discover("status of the project", {"notion": prov(facts)}, ALLOW, sources=["notion"])
        self.assertEqual(out["status"], "OK")
        self.assertEqual(len(out["facts"]), 3)

    def test_derived_loses_to_canonical(self):
        providers = {
            "graph": prov([{"subject": "x", "value": "old", "cite": "g"}]),
            "notion": prov([{"subject": "x", "value": "new", "cite": "n"}]),
        }
        out = M.discover("which projects depend on x documented", providers, ALLOW, sources=["graph", "notion"])
        self.assertEqual([f["value"] for f in out["facts"]], ["new"])

    def test_excludes_revoked_and_wrong_workspace(self):
        facts = [
            {"subject": "a", "value": 1, "cite": "c", "revoked": True},
            {"subject": "b", "value": 1, "cite": "c", "workspace": "Other"},
            {"subject": "d", "value": 1, "cite": "c", "workspace": "Personal"},
        ]
        out = M.discover("spec", {"notion": prov(facts)}, ALLOW, workspace="Personal", sources=["notion"])
        self.assertEqual([f["subject"] for f in out["facts"]], ["d"])
        self.assertEqual(out["excluded"]["revoked"], 1)
        self.assertEqual(out["excluded"]["wrong_workspace"], 1)

    def test_denied_source_is_not_called(self):
        calls = []

        def spy(_q):
            calls.append(1)
            return None

        out = M.discover("spec", {"notion": spy, "github": spy}, lambda s, p: False)
        self.assertEqual(calls, [])
        self.assertEqual(out["status"], "denied")

    def test_ambiguous_targets_are_ambiguous(self):
        out = M.discover(
            "spec",
            {"notion": prov([])},
            ALLOW,
            targets=[{"kind": "person", "text": "A"}, {"kind": "company", "text": "A"}],
        )
        self.assertEqual(out["status"], "AMBIGUOUS")
        self.assertEqual(out["facts"], [])

    def test_no_evidence_is_unknown(self):
        out = M.discover("spec", {"notion": prov([]), "github": prov([])}, ALLOW, sources=["notion", "github"])
        self.assertEqual(out["status"], "UNKNOWN")


class IdentityTests(unittest.TestCase):
    def test_exact_match_and_ambiguity(self):
        person, company = K.key("person", "Jane Roe"), K.key("company", "Jane Roe")
        self.assertEqual(K.resolve("jane  ROE", {person}), person)
        self.assertIsNone(K.resolve("Jane Roe", {person, company}))
        self.assertIsNone(K.resolve("Jane", {person}))
        self.assertIsNone(K.resolve("", {person}))


if __name__ == "__main__":
    unittest.main()
