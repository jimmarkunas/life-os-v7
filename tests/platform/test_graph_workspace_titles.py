"""Made-up title projection, exclusions and stable-id backfills for the workspace graph."""

import unittest

from lifeos.platform.graph import graph_index as gi, graph_workspace as gw, graph_workspace_sources as gws
from lifeos.sources.pipeline.graph_workspace_readers import Rows
from tests.platform.test_graph_workspace import FakeAura

DAY = "2026-12-25"


class Titles(unittest.TestCase):
    def setUp(self):
        self.nodes, _ = gw.fixture()

    def test_titles_are_optional_only_for_the_approved_kinds(self):
        named = ("Experience", "Evidence", "Outcome", "Asset", "Project", "Decision")
        for kind in named:
            node = next(n for n in self.nodes if n["kind"] == kind)
            gw.validate_node({**node, "name": "Made-up title"})
        for kind in ("Concept", "Commitment", "Place"):
            node = next(n for n in self.nodes if n["kind"] == kind)
            with self.assertRaisesRegex(gi.Refused, "PROPERTY_NOT_ALLOWED:name"):
                gw.validate_node({**node, "name": "Made-up"})

    def test_source_titles_are_copied_only_after_raw_exclusions(self):
        rows = [
            {
                "kind": kind,
                "ws": "Personal",
                "key": "made-up-project" if kind == "Project" else "DEC-made-up" if kind == "Decision" else f"{n:016x}",
                "source": "fixture:title",
                "source_version": "v1",
                "title": "Made-up title",
            }
            for n, kind in enumerate(("Experience", "Evidence", "Outcome", "Asset", "Project", "Decision"), 1)
        ]
        rows[-1].pop("title")
        rows[-1]["statement"] = "Made-up first sentence. Another sentence."
        unsafe = [
            {**rows[0], "key": "a" * 16, "title": "Made-up TGP item"},
            {**rows[0], "key": "b" * 16, "title": "Made-up TPG item"},
            {**rows[0], "key": "c" * 16, "title": "Subject: made-up email"},
            {**rows[0], "key": "d" * 16, "title": "Dummy account number placeholder"},
            {**rows[0], "key": "e" * 16, "title": "Bytalos"},
        ]
        made, _, rejected = gws.from_source_rows(rows + unsafe, [])
        self.assertEqual([row["name"] for row in made], ["Made-up title"] * 5 + ["Made-up first sentence."])
        self.assertEqual(
            [row["kind"] for row in made], ["Experience", "Evidence", "Outcome", "Asset", "Project", "Decision"]
        )
        self.assertEqual(
            [row["reason"] for row in rejected],
            ["TGP_LEFT_OUT", "TGP_LEFT_OUT", "EMAIL_TEXT_LEFT_OUT", "SECRET_LEFT_OUT", "WORKSPACE_UNCLEAR"],
        )
        self.assertNotIn("title", made[0])
        empty = {**rows[0]}
        empty.pop("title")
        merged, _, _, count = gws.combine([gws.from_source_rows([empty], []), gws.from_source_rows([rows[0]], [])])
        self.assertEqual((len(merged), count, merged[0]["name"]), (1, 1, "Made-up title"))

    def test_reader_title_projection_happens_after_every_raw_exclusion(self):
        rows = Rows("Personal", "fixture:title", DAY)
        made = rows.keep("Experience", "1" * 16, DAY, {"title": "Made-up raw source"}, title="X" * 250)
        decision = rows.keep(
            "Decision",
            "2" * 16,
            DAY,
            {"statement": "Made-up first thought. More text."},
            statement="Made-up first thought. More text.",
        )
        self.assertEqual(rows.records[made]["name"], "X" * gi.TEXT_LIMIT)
        self.assertNotIn("title", rows.records[made])
        self.assertEqual(rows.records[decision]["name"], "Made-up first thought.")
        self.assertIsNone(
            rows.keep("Outcome", "3" * 16, DAY, {"subject": "Subject: made-up email"}, title="Made-up title")
        )
        self.assertIsNone(rows.keep("Outcome", "4" * 16, DAY, {"title": "Bytalos"}, title="Made-up title"))
        self.assertIsNone(
            rows.keep("Commitment", "5" * 16, DAY, {"subject": "Subject: made-up email"}, title="Made-up title")
        )
        self.assertEqual(
            [item["reason"] for item in rows.left],
            ["EMAIL_TEXT_LEFT_OUT", "WORKSPACE_UNCLEAR", "EMAIL_TEXT_LEFT_OUT"],
        )

    def test_legacy_project_and_decision_reader_titles_are_normalized(self):
        nodes = [
            {"kind": "Project", "slug": "made-up-project", "ws": "Personal", "title": "Made-up project title"},
            {
                "kind": "Decision",
                "dec": "DEC-made-up-decision",
                "ws": "Personal",
                "title": "Made-up supplied decision title",
            },
            {
                "kind": "Decision",
                "dec": "DEC-made-up-fallback",
                "ws": "Personal",
                "statement": "Made-up decision first. Later detail.",
            },
        ]
        out, _, rejected = gws.from_reader_output(
            nodes, [], workspace="Personal", source="fixture:title", source_version="v1"
        )
        self.assertEqual(rejected, [])
        self.assertEqual(
            [row["name"] for row in out],
            ["Made-up project title", "Made-up supplied decision title", "Made-up decision first."],
        )

    def test_title_backfill_keeps_the_existing_record_id_and_link(self):
        aura = FakeAura()
        area = gw.AuraArea(aura)
        page = {
            "kind": "Page",
            "ws": "Personal",
            "key": "1" * 16,
            "source": "fixture:title",
            "source_version": "v1",
            "name": "Made-up page",
        }
        asset = {"kind": "Asset", "ws": "Personal", "key": "2" * 16, "source": "fixture:title", "source_version": "v1"}
        link = {
            "type": "DOCUMENTED_IN",
            "src": gw.record_id(asset),
            "dst": gw.record_id(page),
            "ws": "Personal",
            "source": "fixture:title",
            "source_version": "v1",
            "true_from": gw.UNKNOWN,
            "true_until": gw.UNKNOWN,
            "seen_on": DAY,
            "basis": "confirmed",
            "confidence": "high",
        }
        first, _, rejected = gws.from_source_rows([page, asset], [link])
        self.assertEqual(rejected, [])
        gw.apply(area, gw.NS_TEST, first, [link])
        before = set(aura.nodes)
        updated, links, rejected = gws.from_source_rows([page, {**asset, "title": "Made-up asset title"}], [link])
        self.assertEqual(rejected, [])
        result = gw.apply(area, gw.NS_TEST, updated, links)
        second = gw.apply(area, gw.NS_TEST, updated, links)
        self.assertEqual(aura.nodes[gw.record_id(asset)]["name"], "Made-up asset title")
        self.assertEqual(set(aura.nodes), before)
        self.assertEqual(
            (len(aura.links), result["records"], result["written_records"], second["written_records"]), (1, 2, 1, 0)
        )
