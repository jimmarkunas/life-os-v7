"""JFM goals and tasks as one additive source, readable names, and the cleanup that runs on the refresh schedule. Invented names and keys only."""

from datetime import timedelta
import importlib.util
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import stat
import tempfile
import unittest

from lifeos.platform.graph import graph_index as gi, graph_jfm_sources as jfm, graph_life_sources as ls
from lifeos.platform.graph.graph_sources import SourceError
from tests.platform.test_graph_cleanup import Spaces, T0, edge, node, prove, put
from tests.fakes.jira import FakeJira

ROOT = Path(__file__).resolve().parents[2]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sync, scheduled = load("graph_index_sync"), load("graph_index_clean_scheduled")

TODAY = "2026-12-08"
EPIC_NAME, TASK_NAME, PAGE_TITLE = "Learn the cello", "Buy a metronome", "Q1 2027 Plan"


def fake_jira(epics, tasks, fail=False):
    errors = {"project = JFM": SourceError("SOURCE_INCOMPLETE")} if fail else {}
    return FakeJira(issues=tasks, searches={"issuetype = Epic": epics}, errors=errors)


def epic(n, labels=("goals-2027-q1",), status="In Progress", name=EPIC_NAME):
    return {"key": f"JFM-{n}", "fields": {"summary": name, "status": {"name": status}, "labels": list(labels)}}


def task(n, parent, due="2027-01-15", name=TASK_NAME):
    return {
        "key": f"JFM-{n}",
        "fields": {"summary": name, "status": {"name": "To Do"}, "duedate": due, "parent": {"key": f"JFM-{parent}"}},
    }


class Jfm(unittest.TestCase):
    def records(self, jira=None, pages=None):
        excluded = {}
        jira = jira or fake_jira([epic(1), epic(2, labels=())], [task(3, 1), task(4, 1, due=None), task(5, 2)])
        nodes, edges = jfm.jfm_records(jira, TODAY, excluded, pages)
        return nodes, edges, excluded

    def test_epics_become_goals_and_children_tasks_with_part_of_edges_and_every_record_is_valid(self):
        nodes, edges, excluded = self.records()
        by = {}
        for n in nodes:
            by.setdefault(n["kind"], []).append(n)
        self.assertEqual((len(by["Goal"]), len(by["Task"])), (2, 3))
        self.assertEqual(sum(e["type"] == "PART_OF" for e in edges), 3)
        self.assertEqual((excluded["jfm_goals"], excluded["jfm_tasks"]), (2, 3))
        goal = next(n for n in by["Goal"] if n.get("quarter"))
        self.assertEqual((goal["name"], goal["status"], goal["quarter"]), (EPIC_NAME, "In Progress", "goals-2027-q1"))
        self.assertTrue(all(len(n["goal"]) == 16 for n in by["Goal"]))  # hashed key, readable name beside it
        self.assertEqual(sorted(n.get("due", "") for n in by["Task"]), ["", "2027-01-15", "2027-01-15"])
        gi.validate_all(nodes, edges)

    def test_a_quarter_page_under_vision_master_is_linked_with_about_and_a_missing_one_is_counted(self):
        nodes, edges, excluded = self.records(pages=[("page-one", PAGE_TITLE), ("page-two", "Notes")])
        self.assertEqual(excluded["jfm_goals_with_quarter_page"], 1)
        page = next(n for n in nodes if n["kind"] == "Page")
        self.assertEqual(page["name"], PAGE_TITLE)
        about = [e for e in edges if e["type"] == "ABOUT"]
        self.assertEqual(len(about), 1)
        self.assertEqual(about[0]["src"], gi.node_id(page))
        gi.validate_all(nodes, edges)
        _, _, none = self.records(pages=[])
        self.assertEqual(
            none["jfm_quarter_page_missing"], 1
        )  # the labelled epic has no page; the unlabelled one needs none
        _, _, unconfigured = self.records(pages=None)
        self.assertEqual(unconfigured["jfm_quarter_pages_configured"], 0)

    def test_an_unreadable_source_or_a_bad_shape_loads_nothing(self):
        with self.assertRaises(SourceError):
            jfm.jfm_records(fake_jira([], [], fail=True), TODAY, {})
        with self.assertRaises(SourceError):
            jfm.jfm_records(fake_jira([{"key": "LIFE-1", "fields": {}}], []), TODAY, {})
        with self.assertRaises(SourceError):
            jfm.jfm_records(fake_jira([epic(1)], [task(3, 9)]), TODAY, {})  # a child of an epic that was not read

    def test_workspace_mode_excludes_raw_epic_and_task_text_before_projection(self):
        blocked_epic = epic(1)
        blocked_epic["fields"]["description"] = "TGP made-up description"
        blocked_task = task(4, 2)
        blocked_task["fields"]["description"] = "Secret: made-up value"
        nodes, edges, excluded = {}, {}, {}
        clean_epic = epic(2, labels=())
        got_nodes, got_edges = jfm.jfm_records(
            fake_jira([blocked_epic, clean_epic], [blocked_task]), TODAY, excluded, workspace_g2=True
        )
        self.assertEqual([node["kind"] for node in got_nodes].count("Goal"), 1)
        self.assertFalse(any(node["kind"] == "Task" for node in got_nodes))
        self.assertFalse(any(edge["type"] == "PART_OF" for edge in got_edges))
        self.assertEqual(
            excluded["jfm_g2_tgp_left_out"],
            1,
        )
        self.assertEqual(excluded["jfm_g2_secret_left_out"], 1)

    def test_workspace_mode_keeps_existing_jfm_rows_with_parent_and_icon_addresses(self):
        clean_epic = epic(6, labels=())
        notion_address = "https://www.notion.so/Made-up-project-title-1234567890abcdef1234567890abcdef"
        clean_epic["fields"]["description"] = "Background " + notion_address + " retained"
        clean_epic["fields"]["issuetype"] = {"iconUrl": "https://jira.example/type/" + "a" * 48}
        clean_epic["self"] = "https://jira.example/issue/" + "b" * 48
        child = task(7, 6)
        child["fields"]["description"] = (
            "Reference https://drive.google.com/file/d/1234567890abcdef1234567890abcdef/view remains"
        )
        child["fields"]["parent"]["self"] = "https://jira.example/issue/" + "c" * 48
        excluded = {}
        nodes, edges = jfm.jfm_records(fake_jira([clean_epic], [child]), TODAY, excluded, workspace_g2=True)
        self.assertEqual({row["kind"] for row in nodes}, {"Goal", "Task", "SourceRef"})
        self.assertEqual(sum(edge["type"] == "PART_OF" for edge in edges), 1)
        self.assertFalse(any(key.startswith("jfm_g2_") for key in excluded))

    def test_a_name_is_optional_one_line_and_bounded(self):
        base = {"kind": "Company", "co": "a" * 16, "suppressed": False}
        gi.validate_node(dict(base))
        gi.validate_node({**base, "name": "Acme Fiddles"})
        for bad in ("", "two\nlines", "x" * 201, 5):
            with self.assertRaises(gi.Refused):
                gi.validate_node({**base, "name": bad})
        with self.assertRaises(gi.Refused):
            gi.validate_node(
                {"kind": "Ticket", "key": "LIFE-1", "status": "Done", "name": "no"}
            )  # build kinds carry no name

    def test_life_nodes_carry_their_readable_name_and_a_later_nameless_call_keeps_it(self):
        graph = ls._Graph()
        who = graph.node("Company", "co", "b" * 16, "  Acme   Fiddles ")
        graph.node("Company", "co", "b" * 16)
        self.assertEqual(graph.nodes[who]["name"], "Acme Fiddles")
        gi.validate_all(list(graph.nodes.values()), [])

    def test_names_round_trip_through_a_load_and_a_second_load_writes_nothing(self):
        nodes, edges, _ = self.records(pages=[("page-one", PAGE_TITLE)])
        client, store = gi.MemoryClient(), gi.MemoryStore()
        first = gi.apply(client, store, gi.NS_PROD, nodes, edges, T0)
        second = gi.apply(client, store, gi.NS_PROD, nodes, edges, T0 + timedelta(hours=4))
        self.assertGreater(first["written_nodes"], 0)
        self.assertEqual((second["written_nodes"], second["written_edges"]), (0, 0))
        held, _, foreign = client.read_namespace(gi.NS_PROD)
        self.assertEqual(foreign, 0)
        self.assertIn(EPIC_NAME, {n.get("name") for n in held.values()})
        self.assertNotIn(EPIC_NAME, json.dumps(first) + json.dumps(second))  # a run's output is counts and checksums

    def test_a_node_statement_sets_the_optional_names(self):
        self.assertIn("n.name = row.name", gi.NODE_WRITE["Goal"])
        self.assertIn("n.due = row.due", gi.NODE_WRITE["Task"])
        self.assertNotIn("n.name", gi.NODE_WRITE["Ticket"])


class SyncLoad(unittest.TestCase):
    def test_the_prod_load_adds_jfm_beside_the_other_records_and_prints_counts_only(self):
        nodes, edges = jfm.jfm_records(fake_jira([epic(1)], [task(3, 1)]), TODAY, {})
        client, store = gi.MemoryClient(), gi.MemoryStore()
        out = io.StringIO()
        with redirect_stdout(out):
            code = sync.main(
                ["--source", "real", "--apply", "--live", "--ns", "prod"],
                client=client,
                store=store,
                records=lambda: ([], [], {}),
                environ={"GI3_PROD_LOAD_APPROVED": "1"},
                jfm=lambda environ, excluded, now: (nodes, edges),
            )
        self.assertEqual(code, 0)
        held, _, _ = client.read_namespace(gi.NS_PROD)
        self.assertEqual(sorted(n["kind"] for n in held.values()), ["Goal", "SourceRef", "Task"])
        self.assertNotIn(EPIC_NAME, out.getvalue())
        self.assertNotIn(TASK_NAME, out.getvalue())


class Scheduled(unittest.TestCase):
    def seeded(self):
        spaces, store = Spaces(), gi.MemoryStore()
        put(spaces, gi.NS_PROD, [node("Company", "a" * 16), node("Ticket", "LIFE-1", True)], [])
        put(spaces, gi.NS_BUILD, [node("Agent", "agent-a"), node("Ticket", "LIFE-9", True)], [])
        prove(spaces, store, T0)
        return spaces, store

    def run_it(self, spaces, store, state, environ):
        out = io.StringIO()
        with redirect_stdout(out):
            code = scheduled.main(
                ["--state-dir", str(state)],
                client=spaces,
                store=store,
                now=lambda: T0 + timedelta(minutes=5),
                environ=environ,
            )
        return code, [json.loads(line) for line in out.getvalue().splitlines()]

    def test_unarmed_it_only_reports_the_plan_for_build_then_prod_and_deletes_nothing(self):
        spaces, store = self.seeded()
        with tempfile.TemporaryDirectory() as state:
            code, lines = self.run_it(spaces, store, state, {"GI3_CLEANUP_APPROVED": "1"})
        self.assertEqual(code, 0)
        self.assertEqual(
            [(x["area"], x["mode"], x["delete_nodes"]) for x in lines],
            [("build", "dry-run", 1), ("prod", "dry-run", 1)],
        )
        self.assertIn("Ticket:LIFE-1", spaces.read_namespace(gi.NS_PROD)[0])

    def test_armed_it_writes_a_private_backup_first_then_applies_the_digest_it_planned(self):
        spaces, store = self.seeded()
        with tempfile.TemporaryDirectory() as state:
            (Path(state) / "cleanup-armed").write_text("")
            code, lines = self.run_it(spaces, store, state, {"GI3_CLEANUP_APPROVED": "1"})
            backups = sorted((Path(state) / "backups").glob("*.json"))
            self.assertEqual(len(backups), 2)
            self.assertTrue(all(stat.S_IMODE(b.stat().st_mode) == 0o600 for b in backups))
        applied = [x for x in lines if x["mode"] == "applied"]
        self.assertEqual(
            (code, [x["area"] for x in applied], [x["backup_written"] for x in applied]),
            (0, ["build", "prod"], [True, True]),
        )
        self.assertNotIn("Ticket:LIFE-1", spaces.read_namespace(gi.NS_PROD)[0])
        self.assertIn("Company:" + "a" * 16, spaces.read_namespace(gi.NS_PROD)[0])  # the personal record stays

    def test_armed_without_the_approval_value_it_refuses_and_a_refusal_never_fails_the_load(self):
        spaces, store = self.seeded()
        with tempfile.TemporaryDirectory() as state:
            (Path(state) / "cleanup-armed").write_text("")
            code, lines = self.run_it(spaces, store, state, {})
        self.assertEqual((code, lines), (0, [{"refused": "CLEANUP_NOT_APPROVED"}]))
        self.assertIn("Ticket:LIFE-1", spaces.read_namespace(gi.NS_PROD)[0])

    def test_an_active_selected_relationship_stops_that_namespace_only(self):
        spaces, store = self.seeded()
        put(
            spaces,
            gi.NS_PROD,
            [node("Workspace", "personal"), node("Agent", "x", True)],
            [edge("OWNS", "Workspace:personal", "Agent:x")],
        )
        prove(spaces, store, T0)
        with tempfile.TemporaryDirectory() as state:
            (Path(state) / "cleanup-armed").write_text("")
            _, lines = self.run_it(spaces, store, state, {"GI3_CLEANUP_APPROVED": "1"})
        self.assertEqual(
            [x for x in lines if "refused" in x], [{"area": "prod", "refused": "ACTIVE_INCIDENT_RELATIONSHIP"}]
        )
        self.assertTrue(any(x.get("area") == "build" and x.get("mode") == "applied" for x in lines))

    def test_only_the_newest_fourteen_backups_of_a_namespace_are_kept(self):
        with tempfile.TemporaryDirectory() as folder:
            for i in range(20):
                (Path(folder) / f"prod-202612{i + 1:02d}T000000.json").write_text("{}")
            (Path(folder) / "build-20261201T000000.json").write_text("{}")
            scheduled.prune(folder, "prod")
            names = sorted(p.name for p in Path(folder).iterdir())
        self.assertEqual(len(names), 15)
        self.assertNotIn("prod-20261201T000000.json", names)
        self.assertIn("build-20261201T000000.json", names)


if __name__ == "__main__":
    unittest.main()
