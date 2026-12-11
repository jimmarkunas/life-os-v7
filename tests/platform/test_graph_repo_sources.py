"""The graph's repository source: agents, tools, hosts and decisions read from this repo's own files and reduced to ids (fabricated files, plus the real ones)."""

import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
import unittest

from lifeos.platform.graph import graph_index as gi, graph_repo_sources as rs
from tests.platform.test_graph_index import T0, sync

ROOT = Path(__file__).resolve().parents[2]
TODAY = "2026-11-30"


def write(root, catalog=None, access=None, arch=None):
    docs = {
        rs.FILES["catalog"]: catalog or {"principals": [], "capabilities": []},
        rs.FILES["access"]: access or {"grants": []},
        rs.FILES["architecture"]: arch or {"as_of": TODAY, "nodes": [], "edges": []},
    }
    for name, doc in docs.items():
        path = Path(root, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(doc))


def cap(
    principal="claude-code",
    tool="jira",
    status="working",
    host="mac-worktree",
    as_of="2026-11-20",
    source="lifeos/platform/gate/access_policy.py",
):
    return {
        "principal": principal,
        "tool": tool,
        "action": "read",
        "status": status,
        "host": host,
        "as_of": as_of,
        "source": source,
    }


def grant(principal="claude-chat", tool="buzz_read", tenant="personal", revoked=False, expires="2027-02-22"):
    return {
        "id": f"g-{principal}-{tool}",
        "principal": principal,
        "tool": tool,
        "tenant": tenant,
        "revoked": revoked,
        "expires": expires,
    }


class Records(unittest.TestCase):
    def read(self, **files):
        with tempfile.TemporaryDirectory() as root:
            write(root, **files)
            excluded = {}
            nodes, edges = rs.repo_records(root, TODAY, excluded, code=False)
        return nodes, edges, excluded

    def test_a_working_capability_gives_an_agent_a_tool_a_host_and_dated_evidence(self):
        nodes, edges, _ = self.read(catalog={"capabilities": [cap()]})
        ids = {gi.node_id(n) for n in nodes}
        self.assertEqual(
            ids,
            {
                "Agent:claude-code",
                "Tool:jira",
                "Host:mac-worktree",
                "SourceRef:repo:lifeos/platform/capability_catalog.json",
                "Workspace:personal",
            },
        )
        owned = {e["dst"] for e in edges if e["type"] == "OWNS"}
        self.assertEqual(
            owned, {"Agent:claude-code", "Tool:jira", "Host:mac-worktree"}
        )  # the workspace owns what is read in it: an inference
        self.assertEqual({e["basis"] for e in edges if e["type"] == "OWNS"}, {"inferred"})
        used = next(e for e in edges if (e["type"], e["dst"]) == ("USES", "Tool:jira"))
        self.assertEqual(
            (used["ws"], used["evidence_at"], used["basis"], used["ref"]),
            ("Personal", "2026-11-20", "confirmed", "repo:lifeos/platform/gate/access_policy.py"),
        )

    def test_other_workspaces_unproven_capabilities_and_odd_names_are_left_out_and_counted(self):
        _, edges, excluded = self.read(
            catalog={
                "capabilities": [
                    cap("hermes-bytalos"),
                    cap(status="synthetic"),
                    cap(status="missing"),
                    cap(tool="Not A Slug"),
                    cap(),
                ]
            }
        )
        self.assertEqual((excluded["other_workspace"], excluded["not_working"], excluded["bad_slug"]), (1, 2, 1))
        self.assertEqual({e["dst"] for e in edges if e["type"] == "USES"}, {"Tool:jira", "Host:mac-worktree"})

    def test_only_live_personal_grants_count_and_they_are_dated_today(self):
        nodes, edges, excluded = self.read(
            access={
                "grants": [
                    grant(),
                    grant(tool="buzz_publish", revoked=True),
                    grant(tool="old", expires="2026-01-01"),
                    grant("claude-chat-bytalos"),
                    grant(tenant="bytalos"),
                ]
            }
        )
        self.assertEqual(
            [(e["src"], e["dst"], e["evidence_at"]) for e in edges if e["type"] == "USES"],
            [("Agent:claude-chat", "Tool:buzz_read", TODAY)],
        )
        self.assertEqual((excluded["expired_or_revoked"], excluded["other_workspace"]), (2, 2))

    def test_the_curated_architecture_adds_its_nodes_and_edges_and_the_source_refs_they_name(self):
        arch = {
            "as_of": "2026-11-30",
            "nodes": [{"kind": "Tool", "slug": "concord"}, {"kind": "Host", "slug": "oracle-edge"}],
            "edges": [
                {
                    "type": "DEPENDS_ON",
                    "src": "Tool:concord",
                    "dst": "Host:oracle-edge",
                    "ref": "repo:docs/concord-oracle.md",
                },
                {
                    "type": "DOCUMENTED_IN",
                    "src": "Tool:concord",
                    "dst": "SourceRef:repo:docs/concord-oracle.md",
                    "ref": "repo:docs/concord-oracle.md",
                },
            ],
        }
        nodes, edges, _ = self.read(arch=arch)
        self.assertIn("SourceRef:repo:docs/concord-oracle.md", {gi.node_id(n) for n in nodes})
        self.assertEqual({e["type"] for e in edges}, {"DEPENDS_ON", "DOCUMENTED_IN", "OWNS"})

    def test_a_bad_file_or_record_stops_the_read_with_a_fixed_code(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaisesRegex(rs.RepoSourceError, "REPO_SOURCE_MISSING"):
                rs.repo_records(root, TODAY)
            write(root, arch={"as_of": TODAY, "nodes": [{"kind": "Tool", "slug": "a title with spaces"}], "edges": []})
            with self.assertRaisesRegex(rs.RepoSourceError, "REPO_SOURCE_SHAPE"):
                rs.repo_records(root, TODAY)
            write(root)
            with self.assertRaisesRegex(rs.RepoSourceError, "REPO_SOURCE_SHAPE"):
                rs.repo_records(root, "yesterday")


class RealFiles(unittest.TestCase):
    def test_this_repos_own_files_read_into_a_valid_graph_with_only_ids(self):
        excluded = {}
        nodes, edges = rs.repo_records(ROOT, TODAY, excluded)
        gi.validate_all(nodes, edges)
        kinds = {n["kind"] for n in nodes}
        self.assertLessEqual({"Agent", "Tool", "Host", "Decision", "SourceRef", "Project", "Repository"}, kinds)
        self.assertIn(("DEPENDS_ON", "Project:life-os", "Tool:jira"), {(e["type"], e["src"], e["dst"]) for e in edges})
        self.assertEqual({e["ws"] for e in edges}, {"Personal"})
        for text in [gi.node_id(n) for n in nodes] + [e["ref"] for e in edges]:
            self.assertNotRegex(text, r"https?:|@|\s|[0-9a-f]{32}")
        for e in edges:
            if e["ref"].startswith("repo:"):
                self.assertTrue(
                    os.path.exists(ROOT / e["ref"][5:]), e["ref"]
                )  # every repo reference names a file that exists

    def test_the_curated_architecture_names_only_files_that_exist(self):
        arch = json.loads((ROOT / rs.FILES["architecture"]).read_text())
        for e in arch["edges"]:
            for ref in (e["ref"], *(e[k] for k in ("src", "dst") if e[k].startswith("SourceRef:"))):
                ref = ref.split("SourceRef:")[-1]
                if ref.startswith("repo:"):
                    self.assertTrue(os.path.exists(ROOT / ref[5:]), ref)


class Cli(unittest.TestCase):
    def run_cli(self, argv, client=None, store=None):
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = sync.main(argv, client=client, store=store, now=lambda: T0)
        return code, [json.loads(x) for x in buffer.getvalue().splitlines()]

    def test_the_preview_prints_counts_only(self):
        code, out = self.run_cli(["--source", "repo", "--preview"])
        self.assertEqual((code, out[0]["mode"]), (0, "preview"))
        self.assertGreater(out[0]["nodes"], 50)
        self.assertNotIn("Agent:", json.dumps(out))

    def test_a_repo_only_load_is_never_live_and_a_memory_load_is_repeatable(self):
        for flags in (["--live", "--apply"], ["--readback", "--live"]):
            self.assertEqual(self.run_cli(["--source", "repo", *flags])[0], 2)
        code, out = self.run_cli(["--source", "repo", "--live", "--apply"])
        self.assertEqual(out, [{"refused": "REPO_SOURCE_NOT_LIVE"}])
        client, store = gi.MemoryClient(), gi.MemoryStore()
        _, first = self.run_cli(["--source", "repo", "--apply", "--times", "2"], client, store)
        self.assertEqual(first[0]["checksum16"], first[1]["checksum16"])


if __name__ == "__main__":
    unittest.main()
