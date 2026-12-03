"""The thin Saturn reference is names and IDs only, resolves nothing without configuration, and rides the existing
router so canonical wins, a changed revision stays usable and a stale or missing one is never answered from. Fake providers only."""

import json
from pathlib import Path
import re
import unittest

from lifeos.platform import memory_router as r
from lifeos.platform.notion_ids import configured_id, notion_id

REF = json.loads((Path(__file__).resolve().parents[2] / "docs/platform/saturn-foundation.json").read_text())
ASK = "What does the doctrine say about my goals?"


def fact(subject, value, revision="2026-12-02T10:18:00+00:00", freshness="fresh"):
    return {"facts": [{"subject": subject, "value": value}], "freshness": freshness, "revision": revision}


class Reference(unittest.TestCase):
    def test_it_holds_stable_names_and_ids_only_with_no_private_identifier_or_snapshot(self):
        text = json.dumps(REF)
        self.assertIsNone(re.search(r"[0-9a-f]{32}|[0-9a-f]{8}-[0-9a-f]{4}-", text))
        self.assertNotIn("revision\":", text)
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


class Routing(unittest.TestCase):
    @staticmethod
    def allow(source, phase):
        return True

    def test_canonical_wins_over_a_derived_doctrine_fact_and_the_conflict_is_named(self):
        found = {"graph": lambda q: fact("goal", "derived"), "notion": lambda q: fact("goal", "canonical")}
        out = r.reason(ASK, found, self.allow, sources=("graph", "notion"))
        self.assertEqual([f["value"] for f in out["facts"]], ["canonical"])
        self.assertEqual(
            out["conflicts"], [{"subject": "goal", "derived_source": "graph", "canonical_source": "notion"}]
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
        for found in (stale, bare):
            out = r.reason(ASK, found, self.allow, sources=("notion",))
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
