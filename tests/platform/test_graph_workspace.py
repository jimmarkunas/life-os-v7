"""The workspace graph model: what may be written, the limit for the whole database, and the two attacks on every read step."""

import json
import unittest

from lifeos.platform.graph import graph_aura, graph_index as gi, graph_workspace as gw, graph_workspace_read as gwr
from lifeos.platform.graph import graph_workspace_sources as gws
from tools import graph_workspace as tool

LOGIN = ("neo4j+s://abc123.databases.neo4j.io", "u", "p")
ALLOWED = gwr.Driver(*LOGIN)._allowed | tool.LoaderDriver(*LOGIN)._allowed


class FakeAura:
    """Stands in for the driver: the few fixed statements over plain dicts. The live run proves the real ones."""

    def __init__(self):
        self.nodes, self.links, self.load, self.other, self.writes = {}, {}, 0, (0, 0), 0

    def session(self, **_):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def run(self, text, **q):
        if text not in ALLOWED:
            raise AssertionError("statement is not on the allowlist")
        rows = self._rows(text, q)
        return type("Result", (), {"data": staticmethod(lambda: json.loads(json.dumps(rows)))})

    def _rows(self, text, q):
        seen = [n for n in self.nodes.values() if n["ws"] in q.get("ws", ()) and not n["suppressed"]]
        if text == gwr.SEARCH:
            return [{"p": n} for n in seen if n["kind"] == q["kind"] and q["word"] in n.get("name", "").lower()]
        if text == gwr.COUNT:
            kinds = [n["ws"] for n in seen if n["kind"] == q["kind"]]
            return [{"ws": ws, "c": kinds.count(ws)} for ws in sorted(set(kinds))]
        if text == gwr.STEP:
            ids, rows = {n["id"] for n in seen}, []
            for link in self.links.values():
                for a, b in ((link["src"], link["dst"]), (link["dst"], link["src"])):
                    if a in q["ids"] and {a, b} <= ids and not link["p"]["suppressed"] and link["t"] != "MAY_RELATE_TO":
                        rows.append({"at": a, "link": link["p"]["id"], "ws": link["p"]["ws"], "to": b})
            return rows
        if text == gwr.LOAD:
            return [{"load": self.load}]
        if text == gi.READ_TOTAL_NODES:
            return [{"c": self.other[0] + len(self.nodes)}]
        if text == gi.READ_TOTAL_RELS:
            return [{"c": self.other[1] + len(self.links)}]
        if text in (tool.LEFT, tool.REMOVE):  # the area is in the statement itself
            marked = [i for i, n in self.nodes.items() if n["ns"] == gw.NS_TEST and n["source"].startswith("fixture:")]
            if text == tool.LEFT:
                return [{"c": len(marked) + bool(self.load)}]
            self.load = 0
            self.nodes = {i: n for i, n in self.nodes.items() if i not in marked}
            self.links = {i: e for i, e in self.links.items() if not {e["src"], e["dst"]} & set(marked)}
            return []
        if text == gw.READ_AREA_NODES:
            return [{"labels": ["WsRecord", n["kind"]], "p": n} for n in self.nodes.values() if n["ns"] == q["ns"]]
        if text == gw.READ_AREA_LINKS:
            return [{**link, "ans": q["ns"], "bns": q["ns"]} for link in self.links.values()]
        self.writes += 1
        if text == gw.LOAD_BUMP:
            self.load += 1
        for row in q.get("rows", ()):
            p = {**row["p"], "ns": q["ns"], "id": row["id"]}
            if "src" in row:
                kind = next(k for k, s in gw.LINK_WRITE.items() if s == text)
                self.links[row["id"]] = {"t": kind, "p": p, "src": row["src"], "dst": row["dst"]}
            else:
                self.nodes[row["id"]] = p
        return []


class Model(unittest.TestCase):
    def setUp(self):
        self.nodes, self.links = gw.fixture()

    def refuses(self, code, nodes=None, links=None):
        with self.assertRaisesRegex(gi.Refused, code):
            gw.validate_all(nodes or self.nodes, links or self.links)

    def test_the_approved_model(self):
        self.assertEqual((len(gw.KINDS), len(gw.LINKS), len(gw.NAMED)), (22, 26, 9))
        self.assertNotIn(("Person", "Goal"), {pair for pairs in gw.LINKS.values() for pair in pairs})
        gw.validate_all(self.nodes, self.links)

    def test_the_new_kinds_take_no_name(self):
        for kind in ("Concept", "Experience", "Evidence", "Outcome", "Commitment", "Asset", "Place"):
            node = next(n for n in self.nodes if n["kind"] == kind)
            self.refuses("PROPERTY_NOT_ALLOWED:name", nodes=[{**node, "name": "Made-up"}])

    def test_a_link_stays_in_its_workspace(self):
        link, other = self.links[0], next(e for e in self.links if e["ws"] == "Bytalos")
        self.refuses("EDGE_CROSSES_WORKSPACES", links=[{**link, "dst": other["dst"]}])
        self.refuses("EDGE_CROSSES_WORKSPACES", links=[{**link, "ws": "Bytalos"}])
        self.refuses("WORKSPACE_NOT_ALLOWED", links=[{**other, "type": "CONTACT_FOR"}])

    def test_a_skill_is_confirmed_only_with_evidence(self):
        self.refuses("SKILL_WITHOUT_EVIDENCE", links=[e for e in self.links if e["type"] != "SUPPORTED_BY"])


class ReaderAdapter(unittest.TestCase):
    def sample(self):
        goal = {"kind": "Goal", "goal": "1" * 16, "name": "Made-up goal", "status": "In Progress"}
        role = {"kind": "Role", "role": "2" * 16, "name": "Made-up role"}
        company = {"kind": "Company", "co": "3" * 16, "name": "Made-up company"}
        source_ref = {"kind": "SourceRef", "src": "fixture:career"}
        goal_id, role_id, company_id = map(gi.node_id, (goal, role, company))
        edges = [
            {
                "type": "AT",
                "src": role_id,
                "dst": company_id,
                "ws": "Personal",
                "evidence_at": "2026-12-25",
                "basis": "confirmed",
                "ref": "fixture:career",
            },
            {
                "type": "SUPPORTS",
                "src": role_id,
                "dst": goal_id,
                "ws": "Personal",
                "evidence_at": "",
                "basis": "inferred",
                "ref": "fixture:career",
            },
            {
                "type": "DOCUMENTED_IN",
                "src": role_id,
                "dst": "SourceRef:fixture:career",
                "ws": "Personal",
                "evidence_at": "2026-12-25",
                "basis": "confirmed",
                "ref": "fixture:career",
            },
        ]
        return [goal, role, company, source_ref], edges

    def test_existing_reader_rows_gain_only_approved_record_and_link_fields(self):
        nodes, edges = self.sample()
        out, links, rejected = gws.from_reader_output(
            nodes, edges, source="fixture:career", source_version="fixture-v1"
        )
        self.assertEqual(rejected, [])
        self.assertEqual(len(out), 3)  # SourceRef is replaced by inline provenance.
        self.assertEqual(len(links), 2)
        self.assertTrue(all(row["ws"] == "Personal" for row in out + links))
        self.assertTrue(all(row["source"] == "fixture:career" for row in out + links))
        self.assertTrue(all(row["source_version"] == "fixture-v1" for row in out + links))
        self.assertTrue(all("seen_on" not in row and "basis" not in row for row in out))
        by_type = {row["type"]: row for row in links}
        self.assertEqual(by_type["AT"]["seen_on"], "2026-12-25")
        self.assertEqual(by_type["AT"]["basis"], "confirmed")
        self.assertEqual(by_type["AT"]["confidence"], "high")
        self.assertEqual(by_type["SUPPORTS"]["seen_on"], gw.UNKNOWN)
        self.assertEqual(by_type["SUPPORTS"]["true_from"], gw.UNKNOWN)
        self.assertEqual(by_type["SUPPORTS"]["basis"], "inferred")
        self.assertEqual(by_type["SUPPORTS"]["confidence"], "medium")
        self.assertNotIn("status", next(row for row in out if row["kind"] == "Goal"))

    def test_real_source_rows_are_closed_until_reviewed_g2_code_change(self):
        nodes, edges = self.sample()
        with self.assertRaisesRegex(gi.Refused, "REAL_DATA_NOT_APPROVED"):
            gws.from_reader_output(nodes, edges, source="notion:career-evidence", source_version="v1")

    def test_source_rows_cover_the_complete_approved_model(self):
        nodes, links = gw.fixture()
        out, out_links, rejected = gws.from_source_rows(nodes, links)
        self.assertEqual(rejected, [])
        self.assertEqual((len(out), len(out_links)), (len(nodes), len(links)))
        new_kinds = {"Concept", "Experience", "Evidence", "Outcome", "Commitment", "Asset", "Place"}
        self.assertTrue(new_kinds <= {row["kind"] for row in out})

    def test_source_rows_reject_real_source_and_source_text_without_partial_output(self):
        node = {
            "kind": "Person",
            "ws": "Personal",
            "key": "4" * 16,
            "source": "notion:directory",
            "source_version": "v1",
        }
        out, links, rejected = gws.from_source_rows([node], [])
        self.assertEqual((out, links), ([], []))
        self.assertEqual(rejected, [{"row": "record:0", "reason": "SOURCE_ROW_REJECTED"}])
        fixture = {**node, "source": "fixture:person", "body": "made-up source text"}
        out, links, rejected = gws.from_source_rows([fixture], [])
        self.assertEqual((out, links), ([], []))
        self.assertEqual(rejected[0]["reason"], "SOURCE_ROW_REJECTED")

    def test_bad_row_rejects_the_whole_batch_without_partial_output(self):
        nodes, edges = self.sample()
        edges.append(
            {
                "type": "ADVISES",
                "src": gi.node_id(nodes[1]),
                "dst": gi.node_id(nodes[2]),
                "ref": "fixture:career",
                "basis": "confirmed",
            }
        )
        out, links, rejected = gws.from_reader_output(
            nodes, edges, source="fixture:career", source_version="fixture-v1"
        )
        self.assertEqual((out, links), ([], []))
        self.assertEqual(rejected[-1], {"row": "link:3", "reason": "SOURCE_ROW_REJECTED"})
        report = gws.counts(out, links, rejected)
        self.assertEqual(report["records_by_source"], {})
        self.assertEqual(report["rejected_rows"], rejected)


class Load(unittest.TestCase):
    def setUp(self):
        gwr._HELD.clear()
        self.aura = FakeAura()
        self.area = gw.AuraArea(self.aura)

    def load(self, records=None, ns=gw.NS_TEST):
        return gw.apply(self.area, ns, *(records or gw.fixture()))

    def test_twice_is_the_same_and_a_left_out_link_is_hidden(self):
        nodes, links = gw.fixture()
        self.load()
        again = self.load()
        self.assertEqual((again["written_records"], again["written_links"]), (0, 0))
        self.assertEqual(self.load((nodes, links[1:]))["links"], len(links) - 1)
        self.assertEqual(len(self.aura.links), len(links))

    def test_a_withdrawn_source_record_is_hidden_on_the_next_run(self):
        old_nodes, old_links = ReaderAdapter().sample()
        nodes, links, rejected = gws.from_reader_output(
            old_nodes, old_links, source="fixture:career", source_version="fixture-v1"
        )
        self.assertEqual(rejected, [])
        gw.apply(self.area, gw.NS_TEST, nodes, links)
        result = gw.apply(self.area, gw.NS_TEST, [], [])
        self.assertEqual((result["records"], result["links"]), (0, 0))
        self.assertTrue(all(row["suppressed"] for row in self.aura.nodes.values()))
        self.assertTrue(all(row["p"]["suppressed"] for row in self.aura.links.values()))

    def test_nothing_is_written_over_the_limit_or_with_real_data(self):
        nodes, links = gw.fixture()
        for other in ((gw.TOTAL_NODES - len(nodes), 0), (0, gw.TOTAL_LINKS - len(links) + 1)):
            self.aura.other = other
            with self.assertRaisesRegex(gi.Refused, "DATABASE_LIMIT"):
                self.load()
        self.aura.other = (0, 0)
        with self.assertRaisesRegex(gi.Refused, "REAL_DATA_NOT_APPROVED"):
            self.load(([{**nodes[0], "source": "notion:page"}, *nodes[1:]], links))
        with self.assertRaisesRegex(gi.Refused, "NAMESPACE_NOT_ALLOWED"):
            self.load(ns="gi3-prod-v1")
        self.assertEqual(self.aura.writes, 0)

    def test_a_removal_leaves_other_areas_alone(self):
        self.load()
        other = {"ns": "gi3-prod-v1", "id": "x", "ws": "Personal", "source": "fixture:other", "suppressed": False}
        self.aura.nodes["x"] = other
        self.assertEqual(tool.remove(self.area)["left"], 0)
        self.assertEqual((self.aura.nodes, self.aura.links), ({"x": other}, {}))
        for text in (tool.REMOVE, tool.LEFT):
            self.assertIn(f"n.ns = '{gw.NS_TEST}' AND", text)
            self.assertNotIn("$", text)


class Read(unittest.TestCase):
    def setUp(self):
        gwr._HELD.clear()
        self.aura = FakeAura()
        self.area = gw.AuraArea(self.aura)
        gw.apply(self.area, gw.NS_TEST, *gw.fixture())
        self.access = tool.made_up_access(owner=("personal", "bytalos"))

    def reader(self, run=None, **kw):
        facts = {"credential": "owner"}
        return gwr.Reader(run or self.area.run, gw.NS_TEST, "http", facts, access=lambda: self.access, **kw)

    def test_the_reader_refuses_every_loader_statement(self):
        session = gwr.Driver(*LOGIN, opener=None).session()
        for text in gw.LOADER | {tool.REMOVE, tool.LEFT}:
            with self.assertRaisesRegex(graph_aura.AuraHttpError, "AURA_STATEMENT_REFUSED"):
                session.run(text)

    def test_both_attacks_on_every_step(self):
        result = tool.checks(self.area.run)
        self.assertEqual([name for name, passed in result.items() if not passed], [])

    def test_every_statement_filters_by_workspace(self):
        for text, ends in ((gwr.SEARCH, "n"), (gwr.COUNT, "n"), (gwr.STEP, "abr")):
            for end in ends:
                self.assertIn(f"{end}.ns = $ns AND {end}.ws IN $ws AND {end}.suppressed = false", text)
        self.assertFalse((gw.LOADER | gwr.STATEMENTS) & (graph_aura.READS | graph_aura.WRITES))  # the gateway has none

    def test_a_row_the_database_should_not_return_is_refused(self):
        def leaky(text, mode, **q):
            return self.area.run(text, mode, **{**q, "ws": list(gw.WORKSPACES)} if "ws" in q else q)

        for step in (lambda r: r.search("Person"), lambda r: r.count("Person")):
            with self.assertRaisesRegex(gi.Failed, "ROW_OUTSIDE_SCOPE"):
                step(self.reader(leaky, want=["Personal"]))
        with self.assertRaisesRegex(gi.Failed, "ROW_OUTSIDE_SCOPE"):
            self.reader(want=["Personal"]).per_workspace(lambda ws: [{"ws": "TGP"}])

    def test_a_held_answer_ends_with_the_grant_and_with_the_load(self):
        reader, made = self.reader(), []

        def answer(_):
            return made.append(1) or len(made)

        self.assertEqual([reader.cached("q", answer), reader.cached("q", answer)], [1, 1])
        nodes, links = gw.fixture()
        gw.apply(self.area, gw.NS_TEST, nodes, links[1:])
        self.assertEqual(reader.cached("q", answer), 2)
        self.access = tool.made_up_access(owner=("personal",))
        self.assertEqual(reader.cached("q", answer), 3)
        self.access = tool.made_up_access(owner=())
        with self.assertRaisesRegex(gi.Refused, "NOT_ALLOWED"):
            reader.cached("q", answer)

    def test_the_command_sends_nothing_without_both_flags(self):
        lines = []
        self.assertEqual(tool.main([], lines.append), 0)
        preview = json.loads(lines[-1])
        self.assertEqual(preview["mode"], "dry-run")
        self.assertIn("records_by_source", preview)
        self.assertIn("records_by_kind", preview)
        self.assertIn("links_by_source", preview)
        self.assertEqual(preview["rejected_rows"], [])
        self.assertEqual(tool.main(["--apply"], lines.append), 0)
        self.assertEqual(len(lines), 2)
        self.assertEqual(tool.main(["--apply", "--live"], lines.append, self.area), 0)
        self.assertTrue(all(json.loads(lines[-1]).values()))


if __name__ == "__main__":
    unittest.main()
