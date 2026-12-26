"""Engineering impact: the answer names what depends on a part, what it depends on, its tests and its release, each with a source, and never a personal record."""

import ast
import json
import pathlib
import unittest
from unittest import mock

from lifeos.platform.graph import graph_index as gi
from tools import engineering_impact as ei

PERSONAL = [
    {"kind": k, "name": "Jane Roe", **ids}
    for k, ids in (("Person", {"person": "p1"}), ("Company", {"co": "c1"}), ("Meeting", {"meet": "m1"}))
]
BUILD = [
    {"kind": "Tool", "slug": "buzz"},
    {"kind": "Agent", "slug": "app-cc"},
    {"kind": "Ticket", "key": "LOS8-1", "status": "Done"},
]


def edge(kind, src, dst):
    return {
        "type": "USES",
        "src": src,
        "dst": dst,
        "ws": "Personal",
        "evidence_at": "2026-12-25",
        "basis": "confirmed",
        "ref": "repo:x",
    }


class EngineeringImpact(unittest.TestCase):
    def test_a_file_answers_all_four_questions_each_with_a_source_and_the_release_is_named(self):
        answer = ei.impact("lifeos/buzz/mcp.py")
        self.assertEqual(answer["target"], "lifeos/buzz/mcp.py")
        for part in ("depends_on_it", "it_depends_on", "tests", "release"):
            self.assertGreater(answer[part]["total"], 0, part)
            self.assertTrue(all(i["source"].startswith("repo:") for i in answer[part]["items"]), part)
        carried = answer["release"]["items"] + answer["must_change_or_check"]["items"]
        self.assertIn(ei.MANIFEST, {i["item"] for i in carried})
        self.assertIn("tools/generate_gateway_ops.py", {i["item"] for i in answer["depends_on_it"]["items"]})

    def test_what_changes_together_by_habit_comes_first_short_with_its_reason_and_is_not_repeated(self):
        with mock.patch.object(ei, "_changed", return_value=True):  # an operation in it changes
            answer = ei.impact("lifeos/platform/graph/graph_tools.py")
        first = answer["must_change_or_check"]
        names = {i["item"] for i in first["items"]}
        self.assertLessEqual(first["total"], ei.FIRST_MAX)
        self.assertTrue(
            {"lifeos/buzz/gateway_ops.json", "lifeos/platform/mcp_access.json", "lifeos/platform/codes.json"} <= names
        )
        self.assertTrue(all(i["source"].startswith(("check:", "history:")) and i["kind"] for i in first["items"]))
        for part in ("depends_on_it", "tests"):  # the manifest is also said as shipped, under release
            self.assertFalse(names & {i["item"] for i in answer[part]["items"]}, part)
        with mock.patch.object(ei, "_changed", return_value=True):
            tests = ei.impact("lifeos/platform/graph/graph_tools.py", limit=500)["tests"]["items"]
        self.assertIn("tests/platform/test_mcp_access.py", {i["item"] for i in tests})

    def test_each_habit_rule_names_only_what_the_check_that_enforces_it_demands(self):
        def first(path):
            answer = ei.impact(path)
            return {
                i["item"]
                for i in answer["must_change_or_check"]["items"] + answer["may_be_affected"]["items"]
                if i["source"].startswith("check:")
            }

        graph = first("lifeos/platform/graph/graph_tools.py")
        self.assertFalse(
            graph & {"deploy/buzz-mcp/place-credentials", "lifeos/platform/credential_list.py", "INDEX.md"}
        )
        self.assertTrue(all(f.startswith("lifeos/") and f.endswith("codes.json") for f in graph if "codes" in f))
        self.assertEqual(first("tools/engineering_impact.py") & {"lifeos/platform/codes.json", ei.GATEWAY_OPS}, set())
        self.assertFalse(first("tests/platform/test_graph_tools.py") & {ei.GATEWAY_OPS})
        self.assertEqual(first("docs/platform/graph-index-ontology.md"), set())
        self.assertEqual(first("docs/index-source.json"), {"INDEX.md", "docs/index.json", "docs/README.md"})
        self.assertEqual(first("docs/DECISIONS.md"), {"docs/DECISIONS_INDEX.md"})

        def why(path, name):
            answer = ei.impact(path)
            both = answer["must_change_or_check"]["items"] + answer["may_be_affected"]["items"]
            return next(i["kind"] for i in both if i["item"] == name)

        for path, name in (("lifeos/platform/orchestrator.py", "docs/platform/module-index.json"),) + (
            (("docs/DECISIONS.md", "docs/DECISIONS_INDEX.md"),)
        ):
            with mock.patch.object(ei, "_changed", return_value=False):  # an edit the tool cannot see: "only if"
                self.assertIn("only if", why(path, name))
            with mock.patch.object(ei, "_changed", return_value=True):  # a new module, a changed heading: said plainly
                self.assertNotIn("only if", why(path, name))
        mod = '"""Doc one.\n\nMore."""\n\ndef f():\n    return 1\n'
        self.assertEqual((ei._doc_line(mod), ei._doc_line("x = 1")), ("Doc one.", None))
        self.assertEqual(ei._doc_line(mod.replace("return 1", "return 2")), "Doc one.")  # a body edit is not a change
        head = (ei.ROOT / "tools/module_index.py").read_text()
        self.assertFalse(ei._changed(ei.ROOT, "tools/module_index.py", head, "HEAD", ei._doc_line))
        self.assertTrue(ei._changed(ei.ROOT, "tools/not_a_file_yet.py", head, "HEAD", ei._doc_line))
        self.assertEqual(ei._decision_lines("## D1 A\nbody\n## D2 B\nAmends D1."), ["## D1 A", "## D2 B", "Amends D1."])
        with mock.patch.object(ei, "_changed", return_value=True):
            self.assertIn(ei.GATEWAY_OPS, first("lifeos/platform/orchestrator.py"))
        self.assertNotIn(ei.GATEWAY_OPS, first("lifeos/platform/memory_tools.py"))
        self.assertNotIn(ei.GATEWAY_OPS, first("lifeos/edge/concord/gateway.py"))

    def test_a_workflow_is_followed_the_registries_are_read_and_no_test_is_cut_unsaid(self):
        flow = ei.impact(".github/workflows/v3-pages.yml", limit=None)["it_depends_on"][
            "items"
        ]  # what it runs and passes
        self.assertLessEqual(
            {"lifeos/accountability/week.py", "lifeos/accountability/config.txt"}, {i["item"] for i in flow}
        )
        held = ei.impact("lifeos/platform/followup_threads.py")["may_be_affected"][
            "items"
        ]  # the operation and its grant
        self.assertLessEqual({ei.GATEWAY_OPS, "lifeos/platform/mcp_access.json"}, {i["item"] for i in held})
        job = ei.impact(".github/workflows/v3-pages.yml", limit=None)["tests"]["items"]  # a test that names its job
        self.assertIn("tests/platform/test_maintenance_status.py", {i["item"] for i in job})
        honcho = ei.impact("lifeos/platform/memory_honcho.py")  # no operation changes: no generated file, but shipped
        self.assertEqual(
            (
                ei.GATEWAY_OPS in {i["item"] for i in honcho["must_change_or_check"]["items"]},
                honcho["release"]["total"],
            ),
            (False, 1),
        )
        tests = ei.impact("lifeos/buzz/mcp.py", limit=5)["tests"]
        names = [i["item"] for i in ei.impact("lifeos/buzz/mcp.py", limit=None)["tests"]["items"]]
        self.assertEqual((len(tests["items"]) + tests["left"], len(names)), (tests["total"], len(set(names))))

    def test_a_workflow_follows_its_local_composite_action(self):
        flow = ei.impact(".github/workflows/parity.yml", limit=None)["it_depends_on"]["items"]
        self.assertLessEqual(
            {".github/actions/bws-plain/action.yml", ".github/actions/bws-plain/plain.py"},
            {item["item"] for item in flow},
        )

    def test_a_changed_local_action_names_the_workflows_that_use_it_and_a_dash_uses_is_followed(self):
        for changed in (".github/actions/bws-plain/plain.py", ".github/actions/bws-plain/action.yml"):
            used = {i["item"] for i in ei.impact(changed, limit=None)["depends_on_it"]["items"]}
            self.assertIn(".github/workflows/parity.yml", used, changed)
        self.assertEqual(
            ei._LOCAL_ACTION.findall("      - uses: ./.github/actions/job-start\n        uses: './.github/actions/x'"),
            ["./.github/actions/job-start", "./.github/actions/x"],
        )

    def test_an_old_commit_a_store_setting_and_the_modules_own_test_are_each_handled(self):
        with mock.patch.object(ei.buzz_release, "read_manifest", side_effect=FileNotFoundError):  # an old commit
            old = ei.impact("lifeos/platform/memory_honcho.py")
        self.assertEqual(old["release"]["total"], 0)
        with mock.patch.object(ei, "_changed", return_value=True):  # a store setting the file reads changed
            held = {
                i["item"]
                for i in ei.impact("lifeos/platform/followup_threads.py", limit=None)["must_change_or_check"]["items"]
            }
        self.assertLessEqual({ei.CREDENTIAL_LIST, ei.PLACE_CREDENTIALS}, held)
        own = ei.impact("lifeos/platform/google_read.py", limit=None)  # its own test is under tests, once
        self.assertIn("tests/platform/test_google_read.py", {i["item"] for i in own["tests"]["items"]})
        self.assertNotIn("tests/platform/test_google_read.py", {i["item"] for i in own["may_be_affected"]["items"]})

    def test_a_data_file_a_service_and_a_build_record_are_found_and_nothing_else_is(self):
        self.assertIn(
            "lifeos/buzz/gateway_ops.py",
            {i["item"] for i in ei.impact("lifeos/buzz/gateway_ops.json", limit=500)["depends_on_it"]["items"]},
        )
        self.assertEqual(ei.impact("buzz-gateway")["target"], "lifeos/buzz/mcp.py")
        self.assertEqual(ei.impact("Tool:buzz")["kind"], "record")
        self.assertIsNone(ei.impact("nothing-like-this"))

    def test_no_personal_record_and_no_ticket_is_ever_served(self):
        edges = [
            edge("USES", "Tool:buzz", "Person:p1"),
            edge("USES", "Agent:app-cc", "Tool:buzz"),
            edge("USES", "Ticket:LOS8-1", "Tool:buzz"),
        ]
        with mock.patch.object(ei.graph_repo_sources, "repo_records", return_value=(PERSONAL + BUILD, edges)):
            nodes, kept = ei.build_records(ei.ROOT)
            self.assertEqual({n["kind"] for n in nodes}, {"Tool", "Agent"})
            self.assertEqual([(e["src"], e["dst"]) for e in kept], [("Agent:app-cc", "Tool:buzz")])
            for target in ("Tool:buzz", "Person:p1", "Ticket:LOS8-1", "Jane Roe"):
                text = json.dumps(ei.impact(target))
                for leaked in ("Jane Roe", "Person:", "Company:", "Meeting:", "Ticket:", "LOS8-1", "p1"):
                    self.assertNotIn(leaked, text.replace("app-cc", ""), (target, leaked))
        self.assertIsNone(ei.impact("Person:p1"))

    def test_the_tool_reads_no_personal_source_and_the_build_kinds_hold_no_personal_kind(self):
        tree = ast.parse(pathlib.Path(ei.__file__).read_text())
        graph = {
            a.name
            for n in ast.walk(tree)
            if isinstance(n, ast.ImportFrom) and n.module == "lifeos.platform.graph"
            for a in n.names
        }
        self.assertEqual(
            graph, {"graph_index", "graph_repo_sources"}
        )  # the repository source holds agents, tools and hosts only
        personal = {"Company", "Role", "Person", "Meeting", "Page", "Goal", "Task", "Skill", "Industry"}
        self.assertFalse(personal & (gi.BUILD_KINDS - gi.ROUTINE_KINDS))


if __name__ == "__main__":
    unittest.main()
