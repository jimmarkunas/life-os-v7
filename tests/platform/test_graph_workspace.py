"""The workspace graph model: what may be written, the limit for the whole database, and the two attacks on every read step."""

import contextlib
import io
import json
import logging
import os
import pathlib
import tempfile
import unittest
from datetime import datetime
from unittest import mock

from lifeos.platform.graph import graph_aura, graph_index as gi, graph_workspace as gw, graph_workspace_read as gwr
from lifeos.platform.graph import graph_career_sources, graph_jfm_sources, graph_people_sources
from lifeos.platform.graph import graph_workspace_exclude as gwx, graph_workspace_sources as gws
from lifeos.platform.graph.graph_sources import SourceError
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
            return [{**e, "ans": q["ns"], "bns": q["ns"]} for e in self.links.values() if e["p"]["ns"] == q["ns"]]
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
            nodes, edges, workspace="Personal", source="fixture:career", source_version="fixture-v1"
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
        self.assertEqual(next(row for row in out if row["kind"] == "Goal")["status"], "In Progress")

    def test_a_source_off_the_list_is_left_out_row_by_row_and_tgp_is_refused_whole(self):
        nodes, edges = self.sample()
        for edge in edges:
            edge["ref"] = "notion:directory"
        out, links, rejected = gws.from_reader_output(
            nodes, edges, workspace="Personal", source="notion:directory", source_version="v1"
        )
        self.assertEqual((out, links), ([], []))
        self.assertEqual({r["reason"] for r in rejected}, {"REAL_DATA_NOT_APPROVED"})
        with self.assertRaisesRegex(gi.Refused, "WORKSPACE_NOT_ALLOWED"):
            gws.from_reader_output(nodes, edges, workspace="TGP", source="fixture:career", source_version="v1")

    def test_source_rows_cover_the_complete_approved_model(self):
        nodes, links = gw.fixture()
        nodes, links = [n for n in nodes if n["ws"] != "TGP"], [e for e in links if e["ws"] != "TGP"]
        out, out_links, rejected = gws.from_source_rows(nodes, links)
        self.assertEqual(rejected, [])
        self.assertEqual((len(out), len(out_links)), (len(nodes), len(links)))
        tgp = [n for n in gw.fixture()[0] if n["ws"] == "TGP"]
        self.assertEqual({r["reason"] for r in gws.from_source_rows(tgp, [])[2]}, {"TGP_LEFT_OUT"})
        new_kinds = {"Concept", "Experience", "Evidence", "Outcome", "Commitment", "Asset", "Place"}
        self.assertTrue(new_kinds <= {row["kind"] for row in out})

    def test_source_rows_leave_out_a_real_source_and_source_text(self):
        node = {
            "kind": "Person",
            "ws": "Personal",
            "key": "4" * 16,
            "source": "notion:directory",
            "source_version": "v1",
        }
        fixture = {**node, "source": "fixture:person", "body": "made-up source text"}
        kept = {**node, "key": "5" * 16, "source": "fixture:person"}
        out, links, rejected = gws.from_source_rows([node, fixture, kept], [])
        self.assertEqual((out, links), ([kept], []))
        self.assertEqual(
            rejected,
            [
                {"source": "notion:directory", "kind": "Person", "reason": "REAL_DATA_NOT_APPROVED"},
                {"source": "fixture:person", "kind": "Person", "reason": "EMAIL_TEXT_LEFT_OUT"},
            ],
        )

    def test_one_bad_row_is_left_out_and_counted_and_the_rest_of_its_source_loads(self):
        nodes, edges = self.sample()
        role, company = gi.node_id(nodes[1]), gi.node_id(nodes[2])
        bad = {"type": "ADVISES", "src": role, "dst": company, "ref": "fixture:career", "basis": "confirmed"}
        odd = {"type": "DOCUMENTED_IN", "src": role, "dst": ["not text"], "ref": "fixture:career", "basis": "confirmed"}
        out, links, rejected = gws.from_reader_output(
            [*nodes, "not a row"],
            [*edges, {**bad, "ws": "Personal"}, {**odd, "ws": "Personal"}],
            workspace="Personal",
            source="fixture:career",
            source_version="fixture-v1",
        )
        self.assertEqual((len(out), len(links)), (3, 2))
        report = gws.counts(out, links, rejected)
        self.assertEqual(report["records_by_source"], {"fixture:career": 3})
        self.assertEqual(report["rejected"], 3)
        self.assertEqual(report["rejected_by_reason"], {"EDGE_NOT_ALLOWED": 1, "SOURCE_SHAPE": 2})
        self.assertEqual(report["rejected_by_source"], {"fixture:career": {"EDGE_NOT_ALLOWED": 1, "SOURCE_SHAPE": 2}})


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
            old_nodes, old_links, workspace="Personal", source="fixture:career", source_version="fixture-v1"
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
        self.assertEqual(preview["rejected"], 0)
        self.assertEqual(tool.main(["--apply"], lines.append), 0)
        self.assertEqual(len(lines), 2)
        self.assertEqual(tool.main(["--apply", "--live"], lines.append, self.area), 0)
        self.assertTrue(all(json.loads(lines[-1]).values()))


DAY = "2026-12-25"


def people_output():
    """Made-up rows in the people table reader's shape: one person from contacts and memory, one from memory only, a
    company, a meeting, and a meeting whose title names care (kept: titles are stored as they are)."""
    person = {"kind": "Person", "person": "a" * 16, "name": "Made-up person", "alias": "Made-up alias"}
    person |= {"rel": "works at", "relc": "high"}
    remembered = {"kind": "Person", "person": "b" * 16, "name": "Made-up remembered person"}
    company = {"kind": "Company", "co": "c" * 16, "name": "Made-up company"}
    meeting = {"kind": "Meeting", "meet": "d" * 16, "name": "Made-up planning call"}
    care = {"kind": "Meeting", "meet": "e" * 16, "name": "Dentist visit"}
    ref = {s: f"{s}:people2-{DAY}" for s in ("contacts", "memory", "calendar")}
    a, b, co, meet, visit = map(gi.node_id, (person, remembered, company, meeting, care))

    def link(kind, src, dst, source):
        return {"type": kind, "src": src, "dst": dst, "ws": "Personal", "evidence_at": DAY, "basis": "confirmed"} | {
            "ref": ref[source]
        }

    nodes = [person, remembered, company, meeting, care, *({"kind": "SourceRef", "src": r} for r in ref.values())]
    links = [
        link("DOCUMENTED_IN", a, "SourceRef:" + ref["contacts"], "contacts"),
        link("DOCUMENTED_IN", a, "SourceRef:" + ref["memory"], "memory"),
        link("DOCUMENTED_IN", b, "SourceRef:" + ref["memory"], "memory"),
        link("WORKS_AT", a, co, "contacts"),
        link("WORKS_AT", b, co, "memory"),
        link("ATTENDED", a, meet, "calendar"),
        link("ATTENDED", a, visit, "calendar"),
        link("ATTENDED", b, meet, "calendar"),
        link("ADVISES", a, co, "contacts"),
    ]
    return nodes, links


def career_output():
    """Made-up rows in the Career Evidence reader's shape; the company has the people output's key."""
    company = {"kind": "Company", "co": "c" * 16, "name": "Made-up employer"}
    role = {"kind": "Role", "role": "f" * 16, "name": "Made-up role", "start": "2020-01-01"}
    link = {"type": "AT", "src": gi.node_id(role), "dst": gi.node_id(company), "ws": "Personal", "evidence_at": DAY}
    return [company, role], [link | {"basis": "confirmed", "ref": graph_career_sources.CAREER_REF}]


def people_rows():
    return gws.from_reader_output(*people_output(), workspace="Personal", source="contacts:people2", source_version=DAY)


def people_report(state="ok", rows=1):
    """The people table's per-source report, made up: every source in one state."""
    return [{"source": s, "state": state, "reason": "", "rows": rows} for s in graph_people_sources.SOURCES]


def people_read(state="ok"):
    return (*people_output(), tool.people_states(people_report(state)))


def career_read():
    return (*career_output(), {"career evidence": "read"})


class FakeServed:
    """The served areas as the backup reads them: empty."""

    def read_namespace(self, ns):
        return {}, {}, 0

    def _run(self, text, mode, **q):
        return [{"c": 0}] if text in (gi.READ_TOTAL_NODES, gi.READ_TOTAL_RELS) else []


class RealArea(unittest.TestCase):
    def setUp(self):
        self.aura = FakeAura()
        self.area = gw.AuraArea(self.aura)

    def test_the_gate_names_the_list_and_the_present_readers_labels(self):
        self.assertEqual((len(gw.G2_LIST["Personal"]), len(gw.G2_LIST["Bytalos"])), (13, 7))
        self.assertNotIn("TGP", gw.G2_LIST)
        labels = [label for items in gw.G2_LIST.values() for found in items.values() for label in found]
        self.assertTrue(all(gw._SOURCE.match(label) for label in labels))
        self.assertFalse(any(gw.g2_approved("TGP", label) for label in labels))
        self.assertEqual(graph_people_sources.RUN, "people2")
        for source, prefix in graph_people_sources.PREFIX.items():
            self.assertEqual(gw.g2_approved("Personal", f"{prefix}:people2"), source != "memory")
        for label in (graph_career_sources.CAREER_REF, graph_jfm_sources.REF, graph_jfm_sources.QUARTER_REF):
            self.assertTrue(gw.g2_approved("Personal", label))

    def test_each_bad_row_is_left_out_with_its_reason(self):
        records, links, rejected = people_rows()
        by_kind = {r["kind"]: r for r in records}
        self.assertEqual(sorted(by_kind), ["Company", "Meeting", "Person"])
        self.assertEqual(by_kind["Person"]["source"], "contacts:people2")
        self.assertEqual(by_kind["Person"]["alias"], "Made-up alias")
        self.assertFalse({"rel", "relc"} & set(by_kind["Person"]))
        self.assertEqual(by_kind["Meeting"]["source"], "calendar:people2")
        self.assertEqual(sorted(e["type"] for e in links), ["ATTENDED", "ATTENDED", "WORKS_AT"])
        self.assertTrue(all(e["source_version"] == DAY and not e["source"].endswith(DAY) for e in links))
        report = gws.counts(records, links, rejected)
        self.assertEqual(
            report["rejected_by_reason"],
            {"EDGE_NOT_ALLOWED": 1, "ENDPOINT_LEFT_OUT": 1, "REAL_DATA_NOT_APPROVED": 2},
        )
        self.assertEqual(report["rejected_by_source"]["memory:people2"], {"REAL_DATA_NOT_APPROVED": 2})
        self.assertTrue(report["fits_area"])
        self.assertNotIn("Made-up", json.dumps(report))

    def test_a_record_two_sources_hold_is_kept_once(self):
        career = gws.from_reader_output(
            *career_output(), workspace="Personal", source="notion:career-evidence", source_version=DAY
        )
        records, links, rejected, merged = gws.combine([career, people_rows()])
        companies = [r for r in records if r["kind"] == "Company"]
        self.assertEqual((len(companies), merged), (1, 1))
        self.assertEqual(companies[0]["source"], "notion:career-evidence")
        self.assertEqual(next(r for r in records if r["kind"] == "Role")["start"], "2020-01-01")
        self.assertEqual(len(links), 4)

    def test_load_hide_and_load_again_and_nothing_is_deleted(self):
        records, links, _ = people_rows()
        self.assertEqual(gw.apply(self.area, gw.NS_REAL, records, links)["records"], 4)
        self.assertEqual({n["ns"] for n in self.aura.nodes.values()}, {gw.NS_REAL})
        hidden = gw.hide(self.area)
        self.assertEqual((hidden["records"], hidden["links"]), (0, 0))
        self.assertEqual((len(self.aura.nodes), len(self.aura.links)), (4, 3))
        self.assertTrue(all(n["suppressed"] for n in self.aura.nodes.values()))
        self.assertEqual(gw.apply(self.area, gw.NS_REAL, records, links)["links"], 3)

    def test_the_real_area_takes_only_listed_sources_and_no_other_area_is_written(self):
        records, links, _ = people_rows()
        tgp = {**records[0], "ws": "TGP"}
        for bad in ([*records, gw.fixture()[0][0]], [*records, tgp]):
            with self.assertRaisesRegex(gi.Refused, "REAL_DATA_NOT_APPROVED"):
                gw.apply(self.area, gw.NS_REAL, bad, links)
        with self.assertRaisesRegex(gi.Refused, "NAMESPACE_NOT_ALLOWED"):
            gw.apply(self.area, "gi3-prod-v1", records, links)
        with mock.patch.object(gi, "NODE_CAP", 2), self.assertRaisesRegex(gi.Refused, "CAP_EXCEEDED"):
            gw.apply(self.area, gw.NS_REAL, records, links)
        self.assertEqual(self.aura.writes, 0)

    def run_tool(self, argv, readers=None):
        lines = []
        readers = readers or {
            "career evidence": (career_read, "notion:career-evidence", "Personal"),
            "people table": (people_read, "contacts:people2", "Personal"),
        }
        code = tool.main(argv, lines.append, self.area, None, readers, FakeServed(), {}, datetime(2026, 12, 25, 18))
        return code, [json.loads(line) for line in lines]

    def test_the_command_is_a_dry_run_unless_told_and_backs_up_first(self):
        code, lines = self.run_tool(["--real"])
        self.assertEqual((code, lines[0]["mode"], lines[0]["records"]), (0, "dry-run", 5))
        people = {f"people: {name}": "read" for name in tool.PEOPLE.values()}
        self.assertEqual(lines[0]["sources"], {"career evidence": "read", **people})
        self.assertEqual(lines[0]["records_merged"], 1)
        self.assertEqual(lines[0]["on_the_list_without_a_reader"], {"Personal": [], "Bytalos": []})
        self.assertEqual(self.run_tool(["--real", "--apply", "--live"])[1][-1], {"refused": "BACKUP_REQUIRED"})
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "backup.json")

            def broken():
                raise SystemExit("secret_missing")

            code, lines = self.run_tool(
                ["--real", "--apply", "--live", "--backup", path],
                {"people table": (broken, "contacts:people2", "Personal")},
            )
            self.assertEqual(
                (code, lines[0]["sources"], lines[-1]),
                (2, {"people table": "unavailable:SOURCE_INCOMPLETE"}, {"refused": "SOURCE_INCOMPLETE"}),
            )
            self.assertFalse(os.path.exists(path))
            self.assertEqual(self.aura.writes, 0)
            code, lines = self.run_tool(["--real", "--apply", "--live", "--backup", path])
            self.assertEqual([line["mode"] for line in lines], ["dry-run", "backup", "live"])
            self.assertEqual((code, lines[-1]["records"], oct(os.stat(path).st_mode & 0o777)), (0, 5, "0o600"))
            with open(path) as saved:
                self.assertIn(gw.NS_REAL, json.load(saved)["workspace_areas"])
            self.assertEqual(
                self.run_tool(["--real", "--apply", "--live", "--backup", path])[1][-1],
                {"refused": "BACKUP_NOT_DURABLE"},
            )

    def test_one_command_hides_the_real_area(self):
        records, links, _ = people_rows()
        gw.apply(self.area, gw.NS_REAL, records, links)
        code, lines = self.run_tool(["--real", "--hide"])
        self.assertEqual((code, len(lines), lines[0]["action"]), (0, 1, "hide"))
        self.assertEqual(
            self.run_tool(["--real", "--hide", "--apply", "--live"])[1][-1], {"refused": "BACKUP_REQUIRED"}
        )
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "backup.json")
            code, lines = self.run_tool(["--real", "--hide", "--apply", "--live", "--backup", path])
            self.assertEqual([line["mode"] for line in lines], ["dry-run", "backup", "live"])
            self.assertEqual((code, lines[-1]["records"], lines[-1]["links"]), (0, 0, 0))
            self.assertEqual(oct(os.stat(path).st_mode & 0o777), "0o600")
            self.assertEqual(
                self.run_tool(["--real", "--hide", "--apply", "--live", "--backup", path])[1][-1],
                {"refused": "BACKUP_NOT_DURABLE"},
            )
        self.assertEqual(len(self.aura.nodes), 4)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            tool.main(["--hide"], lambda _: None)


def documented(rows, ref, ws="Personal"):
    """Made-up reader output: each row documented in `ref`, as the present readers write it."""
    links = [
        {"type": "DOCUMENTED_IN", "src": gi.node_id(r), "dst": "SourceRef:" + ref, "ref": ref, "basis": "confirmed"}
        | ({"ws": ws} if ws else {})
        for r in rows
    ]
    return [*rows, {"kind": "SourceRef", "src": ref}], links


def reasons(nodes, links, workspace="Personal", source="jira:jfm"):
    out, _, rejected = gws.from_reader_output(nodes, links, workspace=workspace, source=source, source_version=DAY)
    return [r.get("name") for r in out], [r["reason"] for r in rejected]


class G2Exclusions(unittest.TestCase):
    """Each example of the review, made up, against the readers' own shapes."""

    def test_titles_that_speak_of_health_or_money_are_kept(self):
        """Jim, Dec 26 2026: titles are stored as they are. The graph may hold them; GitHub and every place others reach may not."""
        goal = {"kind": "Goal", "goal": "1" * 16, "name": "Lower A1C", "status": "In Progress"}
        task = {"kind": "Task", "task": "2" * 16, "name": "Book colonoscopy $500", "status": "To Do"}
        meet = {"kind": "Meeting", "meet": "4" * 16, "name": "Oncology consult, invoice due"}
        self.assertEqual(reasons(*documented([goal, task], "jira:jfm")), (["Lower A1C", "Book colonoscopy $500"], []))
        found = reasons(*documented([meet], f"calendar:people2-{DAY}"), source="calendar:people2")
        self.assertEqual(found, (["Oncology consult, invoice due"], []))
        self.assertFalse({"HEALTH_LEFT_OUT", "MONEY_LEFT_OUT"} & set(gwx.CODES))

    def test_tgp_and_client_words_are_left_out_of_every_source(self):
        task = {"kind": "Task", "task": "6" * 16, "name": "TGP: confidential Acme renewal $12,000", "status": "To Do"}
        meeting = {"kind": "Meeting", "meet": "7" * 16, "name": "Acme invoice $12,000"}
        secret = {"kind": "Goal", "goal": "8" * 16, "name": "Made-up confidential client plan"}
        self.assertEqual(
            reasons(*documented([task, secret], "jira:jfm")), ([], ["TGP_LEFT_OUT", "CLIENT_RECORD_LEFT_OUT"])
        )
        found = reasons(*documented([meeting], f"calendar:people2-{DAY}"), source="calendar:people2")
        self.assertEqual(found, (["Acme invoice $12,000"], []))
        # A row in the model's own shape meets the same step, in any field.
        row = {"kind": "Commitment", "ws": "Personal", "key": "9" * 16, "source": "fixture:c", "source_version": "v1"}
        rows = [row | {"status": "open", "note": "see TGP file"}, row | {"key": "a" * 16, "status": "open"}]
        out, _, rejected = gws.from_source_rows(rows, [])
        self.assertEqual(([r["key"] for r in out], [r["reason"] for r in rejected]), (["a" * 16], ["TGP_LEFT_OUT"]))
        self.assertIsNone(gwx.left_out({"name": "Made-up weekly sync", "industry": "Healthcare"}))

    def test_a_memory_fact_never_rides_onto_a_person(self):
        nodes, links = people_output()
        person = next(n for n in nodes if n.get("person") == "a" * 16)
        person.update(rel="co-founder at Made-up Co", relc="high")
        records, _, _ = gws.from_reader_output(
            nodes, links, workspace="Personal", source="contacts:people2", source_version=DAY
        )
        loaded = next(r for r in records if r["kind"] == "Person")
        self.assertEqual(loaded["source"], "contacts:people2")
        self.assertNotIn("co-founder", json.dumps(records))

    def test_each_source_is_read_empty_or_unavailable_and_one_unavailable_stops_the_load(self):
        states = tool.people_states(people_report("ok", 0))
        self.assertEqual(set(states.values()), {"read, empty"})
        self.assertNotIn("people: memory", states)
        for state in ("unavailable", "error", "stale", "partial"):
            self.assertTrue(
                all(v.startswith("unavailable:") for v in tool.people_states(people_report(state)).values())
            )
        self.assertEqual(set(tool.people_states([]).values()), {"unavailable:SOURCE_INCOMPLETE"})
        self.assertEqual(set(tool.people_states(people_report("partial")).values()), {"unavailable:SOURCE_PARTIAL"})
        aura = FakeAura()
        area, lines = gw.AuraArea(aura), []
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "backup.json")
            readers = {"people table": (lambda: people_read("unavailable"), "contacts:people2", "Personal")}
            code = tool.main(
                ["--real", "--apply", "--live", "--backup", path], lines.append, area, None, readers, FakeServed(), {}
            )
            self.assertFalse(os.path.exists(path))
        first, last = json.loads(lines[0]), json.loads(lines[-1])
        self.assertEqual((code, last), (2, {"refused": "SOURCE_INCOMPLETE"}))
        self.assertEqual(len(first["sources"]), 5)
        self.assertTrue(all(v == "unavailable:SOURCE_INCOMPLETE" for v in first["sources"].values()))
        self.assertEqual(aura.writes, 0)

    def test_no_career_evidence_row_is_read_and_empty(self):
        excluded = {}
        nodes, links = graph_career_sources.career_records([], DAY, excluded)
        self.assertEqual([n["kind"] for n in nodes], ["Goal"])  # the reader's own job-search goal
        self.assertEqual(tool.career_result(nodes, links, excluded), ([], [], {"career evidence": "read, empty"}))

    def test_a_row_whose_workspace_is_unclear_is_left_out(self):
        goal = {"kind": "Goal", "goal": "b" * 16, "name": "Made-up goal"}
        nodes, links = documented([goal], "jira:jfm", ws=None)
        self.assertEqual(reasons(nodes, links), ([], ["WORKSPACE_UNCLEAR"]))
        nodes, links = documented([goal], "jira:jfm", ws="Bytalos")
        self.assertEqual(reasons(nodes, links), ([], ["WORKSPACE_UNCLEAR"]))
        nodes, links = documented([goal], "jira:jfm")
        both = links + [{**links[0], "ws": "Bytalos", "dst": "SourceRef:other"}]
        self.assertEqual(reasons(nodes, both), ([], ["WORKSPACE_UNCLEAR"]))
        self.assertEqual(reasons([{**goal, "ws": "Bytalos"}, nodes[1]], links), ([], ["WORKSPACE_UNCLEAR"]))
        # A Personal source cannot be read as Bytalos, and a model row must name a workspace.
        self.assertEqual(
            reasons(*documented([goal], "jira:jfm", ws="Bytalos"), workspace="Bytalos")[1], ["WORKSPACE_UNCLEAR"]
        )
        row = {"kind": "Goal", "key": "c" * 16, "source": "jira:jfm", "source_version": "v1"}
        self.assertEqual([r["reason"] for r in gws.from_source_rows([row], [])[2]], ["WORKSPACE_UNCLEAR"])

    def test_a_failed_read_prints_a_fixed_code_only(self):
        self.assertEqual(tool._code(ValueError("Madeup")), "SOURCE_INCOMPLETE")
        self.assertEqual(tool._code(gi.Refused("Madeup")), "SOURCE_INCOMPLETE")
        self.assertEqual(tool._code(SystemExit("secret_missing")), "SOURCE_INCOMPLETE")
        self.assertEqual(tool._code(SourceError("SOURCE_SHAPE")), "SOURCE_SHAPE")
        for code in gwx.CODES + ("WORKSPACE_UNCLEAR", "SOURCE_STALE"):
            self.assertIn(code, tool._registered())


if __name__ == "__main__":
    unittest.main()


class FreeText(unittest.TestCase):
    """Words a person wrote are not stored; fixed-list names stay; contact data is no name (Dec 26 2026)."""

    TITLES = ("Knee MRIs", "Offer is 180k base", "Acme client deck", "Re: your question", "12 Maple Street")

    def made(self, rows, source):
        return gws.from_reader_output(
            *documented(rows, f"{source}-{DAY}"), workspace="Personal", source=source, source_version=DAY
        )

    def test_titles_are_stored_as_they_are(self):
        for title in self.TITLES[:3]:
            task = {"kind": "Task", "task": "6" * 16, "name": title, "status": "To Do", "due": "2026-12-30"}
            meet = {"kind": "Meeting", "meet": "7" * 16, "name": title, "next": "2027-01-04"}
            page = {"kind": "Page", "page": "8" * 16, "name": title}
            rows = self.made([task, meet, page], "jira:jfm")[0]
            self.assertEqual([r["name"] for r in rows], [title] * 3)
        self.assertFalse(hasattr(gw, "STORE_FREE_TEXT") or hasattr(gw, "neutral_name"))

    def test_email_text_subject_lines_and_secrets_are_left_out(self):
        for row in (
            {"kind": "Meeting", "meet": "1" * 16, "name": "Made-up sync", "subject": "Made-up"},
            {"kind": "Meeting", "meet": "2" * 16, "name": "Re: made-up thread"},
            {"kind": "Task", "task": "3" * 16, "name": "Subject: made-up", "status": "To Do"},
        ):
            self.assertEqual(self.made([row], "jira:jfm")[2][0]["reason"], "EMAIL_TEXT_LEFT_OUT")
        card = "4012 8888 " + "8888 1881"
        for text in (
            "my password is madeup",
            "api key madeup",
            f"card {card}",
            "4012888888881881",
            "Account number 000123456",
            "GB82" + "WEST12345698765432",
            "-----BEGIN PRIVATE KEY-----",
            "tok_" + "aZ9" * 15,
        ):
            row = {"kind": "Task", "task": "4" * 16, "name": text, "status": "To Do"}
            self.assertEqual(self.made([row], "jira:jfm")[2][0]["reason"], "SECRET_LEFT_OUT", text)
        # Dates, ids and hashes are not secrets.
        for text in ("2026-12-25 2026-12-26", "ab12cd34ef56ab78", "notion:career-evidence", "a" * 32, "Plan 2026"):
            self.assertIsNone(gwx.left_out({"name": text}), text)

    def test_the_two_workspaces_never_mix_and_an_unclear_row_stays_out(self):
        task = {"kind": "Task", "task": "5" * 16, "name": "Made-up", "status": "To Do"}
        out, _, rejected = gws.from_reader_output(
            *documented([task], "jira:jfm", ws="Bytalos"), workspace="Bytalos", source="jira:jfm", source_version=DAY
        )
        self.assertEqual(([r["name"] for r in out], [r["reason"] for r in rejected]), ([], ["WORKSPACE_UNCLEAR"]))

    def test_a_name_that_is_contact_data_is_left_out_and_counted(self):
        names = ("jo@example.com", "(000) 000" + "-0000", "12 Maple Street", "P.O. Box 7", "Jo Example")
        rows = [{"kind": "Person", "person": f"{i}" * 16, "name": n} for i, n in enumerate(names)]
        rows.append({"kind": "Company", "co": "a" * 16, "name": "42 Main Ave"})
        out, _, rejected = self.made(rows, "contacts:people2")
        self.assertEqual([r["name"] for r in out], ["Jo Example"])
        self.assertEqual([r["reason"] for r in rejected], ["NAME_IS_CONTACT_DATA"] * 5)

    def test_no_jira_issue_or_no_quarter_page_is_unavailable_not_empty(self):
        from tools import graph_index_sync as sync

        goal = {"kind": "Goal", "goal": "b" * 16, "name": "Made-up goal"}
        page = {"kind": "Page", "page": "c" * 16, "name": "Q1"}
        env, key = {"LIFEOS_NOTION_VISION_MASTER_PAGE_ID": "made-up-page"}, "goals, quarter pages and Jira tickets"
        for environ, found, want in (
            ({}, ([goal], []), "unavailable:SOURCE_NOT_CONFIGURED"),
            (env, ([page], []), "unavailable:SOURCE_NO_ISSUES"),
            (env, ([], []), "unavailable:SOURCE_NO_ISSUES"),
            (env, ([goal], []), "read"),
        ):
            readers = tool.personal_readers(environ, datetime(2026, 12, 25, 18))
            with mock.patch.object(sync, "jfm_records_live", return_value=found):
                self.assertEqual(tool.real_rows({key: readers[key]}, DAY)[-2], {key: want})


class NoLeak(unittest.TestCase):
    """Sensitive rows may sit in AuraDB and Honcho, never in the repository, a log, a printed line or an error (Dec 26 2026)."""

    MARK = "Zq9Sentinel"
    ROWS = (
        {"kind": "Task", "task": "d" * 16, "name": f"{MARK} colonoscopy $500", "status": "To Do"},
        {"kind": "Person", "person": "e" * 16, "name": f"{MARK} 12 Maple Street"},
        {"kind": "Meeting", "meet": "f" * 16, "name": f"{MARK} password hunter2"},
    )

    def readers(self, fail=None):
        def read():
            if fail:
                raise fail
            nodes, links = documented(list(self.ROWS), "jira:jfm")
            return nodes, links, {"goals, quarter pages and Jira tickets": "read"}

        return {"goals, quarter pages and Jira tickets": (read, "jira:jfm", "Personal")}

    def run_all(self, argv, readers, **kw):
        """Run the command with every output channel watched. -> (printed lines, everything else it wrote)."""
        lines, other = [], io.StringIO()
        handler = logging.StreamHandler(other)
        logging.getLogger().addHandler(handler)
        try:
            with contextlib.redirect_stdout(other), contextlib.redirect_stderr(other):
                code = tool.main(
                    argv,
                    lines.append,
                    gw.AuraArea(FakeAura()),
                    None,
                    readers,
                    FakeServed(),
                    {},
                    datetime(2026, 12, 25, 18),
                )
        finally:
            logging.getLogger().removeHandler(handler)
        return code, lines, other.getvalue()

    def test_a_dry_run_prints_counts_and_fixed_codes_only(self):
        code, lines, other = self.run_all(["--real"], self.readers())
        self.assertEqual(code, 0)
        printed = json.loads(lines[0])
        self.assertEqual(
            (printed["records"], printed["rejected_by_reason"]), (1, {"SECRET_LEFT_OUT": 1, "NAME_IS_CONTACT_DATA": 1})
        )
        for text in (*lines, other):
            self.assertNotIn(self.MARK, text)
            self.assertNotIn("hunter2", text)
            self.assertNotIn("Maple", text)
            self.assertNotIn("colonoscopy", text)

    def test_a_failing_reader_or_an_unexpected_fault_prints_no_row_content(self):
        for fail in (ValueError(self.MARK), KeyError(self.MARK), SystemExit(self.MARK)):
            code, lines, other = self.run_all(["--real"], self.readers(fail))
            self.assertEqual(code, 0)
            self.assertIn("unavailable:SOURCE_INCOMPLETE", lines[0])
            self.assertNotIn(self.MARK, "".join((*lines, other)))
        with mock.patch.object(gws, "combine", side_effect=KeyError(self.MARK)):
            code, lines, other = self.run_all(["--real"], self.readers())
        self.assertEqual((code, json.loads(lines[-1])), (1, {"failed": "UNEXPECTED:KeyError"}))
        self.assertNotIn(self.MARK, "".join((*lines, other)))

    def test_a_refusal_names_a_code_never_a_value(self):
        for row in (*self.ROWS, {"kind": "Task", "task": "1" * 16, "name": self.MARK, "color": self.MARK}):
            _, _, rejected = gws.from_reader_output(
                *documented([row], "jira:jfm"), workspace="Personal", source="jira:jfm", source_version=DAY
            )
            for found in rejected:
                self.assertNotIn(self.MARK, json.dumps(found))
        with self.assertRaises(gi.Refused) as caught:
            gw.validate_node({"kind": "Task", "ws": "Personal", "key": "a" * 16, "color": self.MARK})
        self.assertNotIn(self.MARK, str(caught.exception))

    def test_the_backup_never_lands_in_the_repository_and_is_the_owners_only(self):
        inside = os.path.join(os.path.dirname(tool.__file__), "backup-made-up.json")
        for path in (inside, "backup-made-up.json", os.path.join(os.path.dirname(tool.__file__), "..", "x.json")):
            code, lines, _ = self.run_all(["--real", "--apply", "--live", "--backup", path], self.readers())
            self.assertEqual((code, json.loads(lines[-1])), (2, {"refused": "BACKUP_NOT_DURABLE"}))
            self.assertFalse(os.path.exists(path))
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "backup.json")
            self.assertEqual(self.run_all(["--real", "--apply", "--live", "--backup", path], self.readers())[0], 0)
            self.assertEqual(oct(os.stat(path).st_mode & 0o777), "0o600")

    def test_nothing_that_a_caller_reaches_reads_the_real_area(self):
        """Who can read gi4-real-v1 (Dec 26 2026): the gateway's connected reader opens the test area only, and no other
        file under lifeos names the real one, so no gateway caller reaches it. The loader runs on Oracle with the login."""
        root = pathlib.Path(tool.__file__).resolve().parents[1]
        naming = {
            str(path.relative_to(root))
            for path in (*root.glob("lifeos/**/*.py"), *root.glob("tools/*.py"))
            if "NS_REAL" in path.read_text() or "gi4-real-v1" in path.read_text()
        }
        self.assertEqual(naming, {"lifeos/platform/graph/graph_workspace.py", "tools/graph_workspace.py"})
        self.assertIn("gw.NS_TEST", pathlib.Path(root, "lifeos/platform/graph/graph_connected.py").read_text())
