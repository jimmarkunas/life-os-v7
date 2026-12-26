"""The thin Saturn reference is names and IDs only, resolves nothing without configuration, and rides the existing
router so canonical wins, a changed revision stays usable and a stale or missing one is never answered from. Fake providers only."""

import hashlib
import json
from pathlib import Path
import re
import unittest

from lifeos.platform import memory_router as r
from lifeos.platform.notion.notion_ids import configured_id, notion_id

REF = json.loads((Path(__file__).resolve().parents[2] / "docs/platform/saturn-foundation.json").read_text())
ASK = "What does the doctrine say about my goals?"


def fact(subject, value, revision="2026-12-02T10:18:00+00:00", freshness="fresh"):
    return {"facts": [{"subject": subject, "value": value}], "freshness": freshness, "revision": revision}


class Reference(unittest.TestCase):
    def test_it_holds_stable_names_and_ids_only_with_no_private_identifier_or_snapshot(self):
        text = json.dumps(REF)
        self.assertIsNone(re.search(r"[0-9a-f]{32}|[0-9a-f]{8}-[0-9a-f]{4}-", text))
        self.assertRegex(REF["doctrine"]["canon_revision"], r"^[0-9a-f]{8}$")
        self.assertEqual(REF["doctrine"]["changing_lock"]["master"], "lifeos/platform/assistant_rules.md")
        self.assertEqual(REF["principles"], [f"SAT-P{n:02d}" for n in range(1, 18)])
        self.assertEqual(list(REF["scenarios"]), [f"AS-{n:02d}" for n in range(1, 15)])
        self.assertTrue(all(w.startswith("saturn:walled/") for w in REF["walled"]))
        self.assertEqual(REF["out_of_scope"], ["notion:saturn_protocol"])  # the job protocol is not touched

    def test_a_commitment_scenario_is_proposed_never_executed(self):
        self.assertEqual(
            {k for k, v in REF["scenarios"].items() if v == "propose"}, {"AS-01", "AS-02", "AS-03", "AS-04", "AS-13"}
        )
        self.assertLessEqual(set(REF["scenarios"].values()), {"propose", "read"})  # no scenario mode writes

    def test_without_configuration_the_doctrine_resolves_to_nothing(self):
        for name in (REF["doctrine"]["id_name"], "SATURN_WALLED_SAT_P15"):
            self.assertEqual(configured_id(name, {}), "")
        self.assertNotEqual(notion_id(REF["doctrine"]["id_name"]), "")  # a synthetic hash that matches no page


def accepts(read):
    """Apply the reference's own read contract to a logical read (the logical reader's result shape)."""
    rule = REF["doctrine"]["read"]["accept_when"]
    text = read.get("content") or ""
    checks = {
        "complete": not read.get("truncated", False),
        "content_sha256_matches_returned_content": read.get("content_sha256")
        == hashlib.sha256(text.encode()).hexdigest(),
        "freshness": read.get("freshness") == "fresh",
        "revision_present": bool(read.get("revision")),
    }
    return set(rule) <= set(checks) and all(checks[k] for k in rule)


class ReadContract(unittest.TestCase):
    ORIGINAL = "Saturn doctrine as migrated."

    def read(self, content, **over):
        sha = hashlib.sha256(content.encode()).hexdigest()
        base = {
            "content": content,
            "content_sha256": sha,
            "freshness": "fresh",
            "revision": "2026-12-04T09:00:00+00:00",
            "truncated": False,
            "reconstruction": {
                "matches_original": content == self.ORIGINAL,
                "original_sha256": hashlib.sha256(self.ORIGINAL.encode()).hexdigest(),
            },
        }
        return {**base, **over}

    def test_the_contract_never_gates_a_current_read_on_the_migration_checksum(self):
        spec = REF["doctrine"]["read"]
        self.assertEqual(spec["view"], "logical")
        self.assertFalse(any("original" in k or "reconstruction" in k for k in spec["accept_when"]))
        self.assertIn("reconstruction.matches_original", spec["never_require"])

    def test_a_legitimately_edited_doctrine_is_accepted_though_its_checksum_differs_from_the_historical_one(self):
        edited = self.read(self.ORIGINAL + " Edited by Jim.")
        self.assertNotEqual(edited["content_sha256"], edited["reconstruction"]["original_sha256"])
        self.assertFalse(edited["reconstruction"]["matches_original"])
        self.assertTrue(accepts(edited))
        self.assertTrue(accepts(self.read(self.ORIGINAL)))  # unedited stays accepted

    def test_incomplete_stale_unrevisioned_or_inconsistent_reads_are_rejected(self):
        good = self.read("Edited doctrine.")
        self.assertTrue(accepts(good))
        for bad in (
            {**good, "truncated": True},
            {**good, "freshness": "stale"},
            {**good, "revision": None},
            {**good, "content": good["content"] + " tampered"},  # digest no longer matches the content returned
        ):
            self.assertFalse(accepts(bad))


class Routing(unittest.TestCase):
    @staticmethod
    def allow(source, phase):
        return True

    def test_canonical_wins_over_a_derived_doctrine_fact_and_the_conflict_is_named(self):
        found = {"graph": lambda q: fact("goal", "derived"), "notion": lambda q: fact("goal", "canonical")}
        out = r.reason(ASK, found, self.allow, sources=("graph", "notion"))
        self.assertEqual([f["value"] for f in out["facts"]], ["canonical"])
        self.assertEqual(
            out["conflicts"],
            [
                {
                    "subject": "goal",
                    "derived_source": "graph",
                    "canonical_source": "notion",
                    "correct": "the wrong fact is in Notion: correct that page",
                }
            ],
        )

    def test_a_legitimate_edit_is_usable_and_cites_its_own_revision(self):
        for revision in ("2026-12-02T10:18:00+00:00", "2026-12-04T09:00:00+00:00"):
            out = r.reason(
                ASK, {"notion": lambda q, v=revision: fact("doctrine", "v1.0", v)}, self.allow, sources=("notion",)
            )
            self.assertEqual((out["status"], out["facts"][0]["cite"]), ("OK", revision))

    def test_a_stale_or_unrevisioned_read_is_degraded_and_adds_nothing(self):
        stale = {"notion": lambda q: fact("doctrine", "v1.0", freshness="stale")}
        bare = {"notion": lambda q: {"facts": [{"subject": "doctrine", "value": "v1.0"}], "freshness": "fresh"}}
        out = r.reason(ASK, stale, self.allow, sources=("notion",))
        self.assertEqual((out["status"], out["facts"], out["skipped"]), ("DEGRADED", [], {"notion": "stale"}))
        out = r.reason(ASK, bare, self.allow, sources=("notion",))
        self.assertEqual((out["status"], out["facts"], out["skipped"]), ("DEGRADED", [], {"notion": "incomplete"}))

    def test_an_absent_goal_is_unknown_and_a_revoked_or_other_workspace_source_is_refused(self):
        self.assertEqual(r.reason(ASK, {}, self.allow, sources=())["status"], "UNKNOWN")
        calls = []
        out = r.reason(
            ASK,
            {"notion": lambda q: calls.append(q) or fact("doctrine", "v1.0")},
            lambda s, ph: False,
            sources=("notion",),
        )
        self.assertEqual((calls, out["status"], out["facts"]), ([], "denied", []))


if __name__ == "__main__":
    unittest.main()
