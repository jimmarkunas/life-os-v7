"""The real sources and the HTTPS Aura client, proven with fabricated Jira and GitHub replies and a fake Aura endpoint; and the
loader's real-data mode (count-only preview, approval gate, twin namespace, read-back). No network, no real record."""

from contextlib import redirect_stdout
from datetime import datetime, timedelta
import importlib.util
import io
import json
import os
from pathlib import Path
import unittest
import urllib.error

from lifeos.platform.graph import graph_aura as aura, graph_index as gi, graph_sources as src, graph_tools as gt
from tests.fakes.jira import FakeJira

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("graph_index_sync", ROOT / "tools" / "graph_index_sync.py")
sync = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sync)
T0 = datetime(2026, 11, 28, 18, 0, 0)


def issue(key, status="Done", links=(), parent=None, text=""):
    return {
        "key": key,
        "fields": {
            "summary": text,
            "description": None,
            "status": {"name": status},
            "issuelinks": list(links),
            **({"parent": {"key": parent}} if parent else {}),
        },
    }


def blocks(outward=None, inward=None):
    return {
        "type": {"name": "Blocks"},
        **({"outwardIssue": {"key": outward}} if outward else {"inwardIssue": {"key": inward}}),
    }


def pr(number, title, state="closed", merged=False):
    return {"number": number, "title": title, "state": state, "merged_at": "2026-11-01T00:00:00Z" if merged else None}


def paged(*pages):
    return lambda n: pages[n - 1] if n <= len(pages) else []


ISSUES = [
    issue("LIFE-1", "Done", [blocks(outward="LIFE-2")], text="Spec REQ-7 and REQ-9"),
    issue("LIFE-2", "Agent Go", [blocks(inward="LIFE-1")], parent="LIFE-1"),
    issue("LIFE-3", "Scoping", [blocks(outward="MEJ-5")], parent="OTHER-1", text="private words here"),
]


def fake_jira(issues, receipts=False):
    def get(fake, path, params):
        if receipts and '"receipt"' in params["jql"]:

            def doc(text):
                return {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": text}]}]}

            comments = [
                {
                    "id": "15",
                    "created": "2026-11-29T10:00:00.000-0600",
                    "body": doc("[receipt] agent: merged, live, proved. Secret words here."),
                },
                {"id": "16", "created": "2026-11-29T11:00:00.000-0600", "body": doc("just a comment")},
                {
                    "id": "17",
                    "created": "2026-11-29T11:30:00.000-0600",
                    "body": doc("Receipt, Nov 29 2026: a spoken-style receipt"),
                },
                {"id": "18", "created": "2026-11-29T11:40:00.000-0600", "body": doc("No receipt word at the start")},
                {"id": "x7", "created": "2026-11-29T12:00:00.000-0600", "body": doc("[receipt] bad id")},
            ]
            return {
                "issues": [
                    {"key": "LIFE-1", "fields": {"comment": {"comments": comments}}},
                    {"key": "LIFE-77", "fields": {"comment": {"comments": comments}}},
                ],
                "isLast": True,
            }
        assert path == "/rest/api/3/search/jql" and params["jql"].startswith("project in (LIFE, LOS8)")
        return {"issues": issues, "isLast": True}

    return FakeJira(handlers={"get": get})


class Receipts(unittest.TestCase):
    def test_a_receipt_comment_is_a_confirmed_proof_of_its_ticket_with_only_its_id_and_day(self):
        excluded = {}
        nodes, edges = src.receipt_records(fake_jira(ISSUES, receipts=True), {"LIFE-1", "LIFE-2"}, excluded)
        self.assertEqual([n["proof"] for n in nodes], ["LIFE-1#15", "LIFE-1#17"])
        self.assertEqual(
            [(e["src"], e["dst"], e["basis"], e["ref"], e["evidence_at"]) for e in edges],
            [
                ("Proof:LIFE-1#15", "Ticket:LIFE-1", "confirmed", "jira:LIFE-1", "2026-11-29"),
                ("Proof:LIFE-1#17", "Ticket:LIFE-1", "confirmed", "jira:LIFE-1", "2026-11-29"),
            ],
        )
        self.assertEqual(
            excluded, {"receipts_skipped": 2}
        )  # the bad comment id, and a ticket that is not in the load (its comments are not read)
        self.assertNotIn("Secret words", json.dumps([nodes, edges]))
        gi.validate_all(nodes + [{"kind": "Ticket", "key": "LIFE-1", "status": "Done"}], edges)

    def test_the_real_load_carries_them_beside_the_pull_request_proofs(self):
        nodes, edges, excluded = src.real_records(
            fake_jira(ISSUES, receipts=True), paged([pr(10, "[LIFE-1] x", "closed", True)])
        )
        proofs = sorted(n["proof"] for n in nodes if n["kind"] == "Proof")
        self.assertEqual(proofs, ["LIFE-1#15", "LIFE-1#17", "jimmarkunas/life-os-v7#10"])
        self.assertIn("receipts_skipped", excluded)
        gi.validate_all(nodes, edges)


class Sources(unittest.TestCase):
    def test_tickets_links_and_requirement_numbers_become_ids_only(self):
        excluded = {}
        nodes, edges = src.jira_records(FakeJira(ISSUES), excluded)
        by = {gi.node_id(n): n for n in nodes}
        self.assertEqual(by["Ticket:LIFE-3"]["status"], "Other")  # a status outside the list is the word Other
        self.assertEqual(by["Requirement:REQ-7"]["status"], "unknown")
        self.assertEqual(
            sorted((e["type"], e["src"], e["dst"]) for e in edges),
            [
                ("BLOCKS", "Ticket:LIFE-1", "Ticket:LIFE-2"),
                ("CHILD_OF", "Ticket:LIFE-2", "Ticket:LIFE-1"),
                ("IMPLEMENTS", "Ticket:LIFE-1", "Requirement:REQ-7"),
                ("IMPLEMENTS", "Ticket:LIFE-1", "Requirement:REQ-9"),
            ],
        )
        self.assertEqual(excluded, {"links_outside_project": 2, "status_other": 1})
        implements = [e for e in edges if e["type"] == "IMPLEMENTS"]
        self.assertTrue(
            all((e["basis"], e["ws"], e["ref"]) == ("inferred", "Personal", "jira:LIFE-1") for e in implements)
        )
        self.assertTrue(all(e["type"] == "IMPLEMENTS" or "basis" not in e for e in edges))
        gi.validate_all(nodes, edges)
        self.assertNotIn("private words", json.dumps([nodes, edges]))

    def test_a_record_outside_the_project_or_with_a_bad_shape_stops_everything(self):
        for bad, code in (
            ([issue("MEJ-1")], "SOURCE_WORKSPACE"),
            ([{"key": "LIFE-1", "fields": {"status": {}}}], "SOURCE_SHAPE"),
            ([{"fields": {}}], "SOURCE_SHAPE"),
            ([], "SOURCE_INCOMPLETE"),
        ):
            with self.assertRaisesRegex(src.SourceError, code):
                src.jira_records(FakeJira(bad))

    def test_pull_requests_join_tickets_by_the_key_in_their_title(self):
        excluded = {}
        pages = paged(
            [
                pr(10, "[LIFE-1] first", "closed", True),
                pr(11, "[LIFE-2] second", "open"),
                pr(12, "no key"),
                pr(13, "[LIFE-99] unknown ticket"),
            ]
        )
        nodes, edges = src.github_records(pages, {"LIFE-1", "LIFE-2"}, excluded)
        self.assertEqual(
            [(n["number"], n["state"]) for n in nodes if n["kind"] == "PullRequest"], [(10, "merged"), (11, "open")]
        )
        self.assertEqual(
            [(e["src"], e["dst"]) for e in edges if e["type"] == "DELIVERED_BY"],
            [
                ("Ticket:LIFE-1", "PullRequest:jimmarkunas/life-os-v7#10"),
                ("Ticket:LIFE-2", "PullRequest:jimmarkunas/life-os-v7#11"),
            ],
        )
        # only the merged pull request is a proof, read from its title, so `inferred`, dated by its merge day
        self.assertEqual([n["proof"] for n in nodes if n["kind"] == "Proof"], ["jimmarkunas/life-os-v7#10"])
        verifies = [e for e in edges if e["type"] == "VERIFIES"]
        self.assertEqual(
            [(e["src"], e["dst"], e["basis"], e["ref"]) for e in verifies],
            [("Proof:jimmarkunas/life-os-v7#10", "Ticket:LIFE-1", "inferred", "jira:LIFE-1")],
        )
        self.assertEqual(excluded, {"pull_requests_without_ticket": 2})
        with self.assertRaisesRegex(src.SourceError, "SOURCE_SHAPE"):
            src.github_records(lambda n: [{"number": "x", "title": 3}], {"LIFE-1"})
        with self.assertRaisesRegex(src.SourceError, "SOURCE_INCOMPLETE"):
            src.github_records(lambda n: [pr(n, "no key")], {"LIFE-1"})  # never an empty page: past the bound

    def test_the_preview_is_counts_only(self):
        nodes, edges, excluded = src.real_records(FakeJira(ISSUES), paged([pr(10, "[LIFE-1] x", "closed", True)]))
        text = json.dumps(src.preview(nodes, edges, excluded))
        self.assertIn('"nodes": 7', text)
        for secret in ("LIFE-1", "REQ-7", "life-os-v7"):
            self.assertNotIn(secret, text)


def page(number, status="Approved", keys="", prefix="REQ", archived=False):
    return {
        "archived": archived,
        "properties": {
            "Name": {"title": [{"plain_text": "private requirement name"}]},
            "Requirement ID": {"unique_id": {"prefix": prefix, "number": number}},
            "Status": {"status": {"name": status}},
            "LIFE keys": {"rich_text": [{"plain_text": keys}]},
        },
    }


class Requirements(unittest.TestCase):
    def test_the_database_gives_every_requirement_its_status_and_its_listed_tickets(self):
        rows = [
            page(7, "Approved", "LIFE-1, LIFE-2, LIFE-777"),
            page(9, "Superseded"),
            page(11, "Researching", "LIFE-2"),
            page(12, "Draft", archived=True),
            page(13, prefix="OTHER"),
        ]
        excluded = {}
        nodes, edges = src.requirement_records(rows, {"LIFE-1", "LIFE-2"}, excluded)
        self.assertEqual(
            {(n["id"], n["status"]) for n in nodes}, {("REQ-7", "approved"), ("REQ-9", "retired"), ("REQ-11", "draft")}
        )
        self.assertEqual(
            sorted((e["src"], e["dst"]) for e in edges),
            [
                ("Ticket:LIFE-1", "Requirement:REQ-7"),
                ("Ticket:LIFE-2", "Requirement:REQ-11"),
                ("Ticket:LIFE-2", "Requirement:REQ-7"),
            ],
        )
        self.assertEqual(excluded, {"requirement_pages_skipped": 1, "requirement_keys_unknown": 1})
        self.assertEqual({(e["basis"], e["ref"][:7]) for e in edges}, {("confirmed", "notion:")})
        self.assertNotIn("private requirement name", json.dumps([nodes, edges]))
        gi.validate_all(
            nodes
            + [
                {"kind": "Ticket", "key": "LIFE-1", "status": "Done"},
                {"kind": "Ticket", "key": "LIFE-2", "status": "Done"},
            ],
            edges,
        )

    def test_a_status_the_list_does_not_know_or_a_page_of_the_wrong_shape_stops_the_load(self):
        for bad in ([page(7, "Whatever")], [{"properties": None}], ["x"]):
            with self.assertRaisesRegex(src.SourceError, "SOURCE_SHAPE"):
                src.requirement_records(bad, set())

    def test_paging_follows_the_cursor_and_stops_at_the_bound(self):
        calls = []

        def query(source, body):
            calls.append(body.get("start_cursor"))
            return {"results": [page(len(calls))], "has_more": len(calls) < 3, "next_cursor": f"c{len(calls)}"}

        self.assertEqual(len(src.requirement_rows(query, "s")), 3)
        self.assertEqual(calls, [None, "c1", "c2"])
        with self.assertRaisesRegex(src.SourceError, "SOURCE_INCOMPLETE"):
            src.requirement_rows(lambda s, b: {"results": [], "has_more": True, "next_cursor": "x"}, "s")
        with self.assertRaisesRegex(src.SourceError, "SOURCE_INCOMPLETE"):
            src.requirement_rows(lambda s, b: {"nope": 1}, "s")

    def test_a_requirement_only_a_ticket_mentions_keeps_unknown_and_a_listed_one_takes_the_databases_status(self):
        rows = [page(7, "Approved", "LIFE-3")]
        nodes, edges, excluded = src.real_records(FakeJira(ISSUES), paged([]), rows)
        status = {n["id"]: n["status"] for n in nodes if n["kind"] == "Requirement"}
        self.assertEqual(status, {"REQ-7": "approved", "REQ-9": "unknown"})
        self.assertEqual(excluded["requirements_only_mentioned"], 1)
        edge_set = {(e["type"], e["src"], e["dst"]) for e in edges}
        self.assertIn(("IMPLEMENTS", "Ticket:LIFE-1", "Requirement:REQ-7"), edge_set)  # named in the ticket
        self.assertIn(("IMPLEMENTS", "Ticket:LIFE-3", "Requirement:REQ-7"), edge_set)  # listed in the database
        self.assertEqual(len([n for n in nodes if n.get("id") == "REQ-7"]), 1)
        gi.validate_all(nodes, edges)


class FakeReply:
    def __init__(self, body):
        self.body = json.dumps(body).encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, limit=None):
        return self.body


class HttpClient(unittest.TestCase):
    URI = "neo4j+s://abcd1234.databases.neo4j.io"

    def test_the_address_must_be_an_aura_instance_and_the_database_is_its_name(self):
        self.assertEqual(aura.endpoint(self.URI), "https://abcd1234.databases.neo4j.io/db/abcd1234/query/v2")
        for bad in (
            "neo4j+s://evil.example.com",
            "bolt://localhost",
            "",
            "neo4j+s://a.b.databases.neo4j.io",
            "neo4j+s://.databases.neo4j.io",
        ):
            with self.assertRaisesRegex(aura.AuraHttpError, "AURA_REJECTED"):
                aura.endpoint(bad)

    def test_a_reader_cannot_send_a_write_or_anything_off_its_list_and_a_loader_can_send_writes(self):
        sent = []

        def opener(request, timeout=None):
            sent.append(json.loads(request.data))
            return FakeReply({"data": {"fields": ["c"], "values": [[7]]}})

        reader = aura.HttpDriver(self.URI, "u", "p", read_only=True, opener=opener)
        with reader.session() as s:
            self.assertEqual(s.run(gi.READ_TOTAL_NODES).data(), [{"c": 7}])
            for bad in (gi.NODE_WRITE["Ticket"], "MATCH (n) DETACH DELETE n", gi.READ_NODES + " "):
                with self.assertRaisesRegex(aura.AuraHttpError, "AURA_STATEMENT_REFUSED"):
                    s.run(bad, rows=[])
        self.assertEqual(len(sent), 1)
        loader = aura.HttpDriver(self.URI, "u", "p", read_only=False, opener=opener)
        loader.session().run(gi.NODE_WRITE["Ticket"], ns="x", rows=[])
        self.assertEqual(len(sent), 2)

    def test_failures_are_fixed_codes_and_the_server_text_is_never_repeated(self):
        def refused(request, timeout=None):
            raise urllib.error.HTTPError("u", 401, "secret words", {}, None)

        def down(request, timeout=None):
            raise OSError("host secret")

        def odd(request, timeout=None):
            return FakeReply({"data": []})

        for opener, code in ((refused, "AURA_REJECTED"), (down, "AURA_UNREACHABLE"), (odd, "AURA_BAD_REPLY")):
            driver = aura.HttpDriver(self.URI, "u", "p", opener=opener)
            with self.assertRaises(aura.AuraHttpError) as caught:
                driver.session().run(gi.READ_NODES, ns="x")
            self.assertEqual(str(caught.exception), code)

    def test_the_gateway_wires_a_read_only_aura_client_from_the_three_names(self):
        env = {"NEO4J_AURA_FREE_URI": self.URI, "NEO4J_AURA_FREE_USERNAME": "u", "NEO4J_AURA_FREE_PASSWORD": "p"}
        state = {"client": None, "store": None}
        gt.wire(env, state)
        self.assertIsInstance(state["client"], gi.AuraClient)
        with self.assertRaises(aura.AuraHttpError):
            state["client"].write(
                gi.NS_PROD, {}, {}
            )  # no write path: the statement is not on the reader's list... or empty rows send nothing
            state["client"].write(
                gi.NS_PROD, {"a": {"kind": "Ticket", "key": "LIFE-1", "status": "Done", "suppressed": False}}, {}
            )
        for missing in env:
            partial = {k: v for k, v in env.items() if k != missing}
            state2 = {"client": None, "store": None}
            gt.wire(partial, state2)
            self.assertIsNone(state2["client"], missing)
        state3 = {"client": None, "store": None}
        gt.wire({**env, "NEO4J_AURA_FREE_URI": "neo4j+s://evil.example.com"}, state3)
        self.assertIsNone(state3["client"])


def run_cli(argv, **kw):
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        code = sync.main(argv, now=lambda: T0, **kw)
    return code, [json.loads(line) for line in buffer.getvalue().splitlines() if line]


def records():
    return src.real_records(FakeJira(ISSUES), paged([pr(10, "[LIFE-1] x", "closed", True)]))


def arch_records():
    """The ticket, pull request and requirement records above plus one agent, one tool and the edge between them."""
    nodes, edges, excluded = records()
    link = {"type": "USES", "src": "Agent:agent-a", "dst": "Tool:tool-a", "ws": "Personal"}
    link.update(evidence_at="2026-12-01", basis="confirmed", ref="repo:docs/x.md")
    return [*nodes, {"kind": "Agent", "slug": "agent-a"}, {"kind": "Tool", "slug": "tool-a"}], [*edges, link], excluded


class Spaces:
    """One memory namespace per name: the twin and the build area must not share rows."""

    def __init__(self):
        self.ns = {}

    def space(self, ns):
        return self.ns.setdefault(ns, gi.MemoryClient())

    def read_namespace(self, ns):
        return self.space(ns).read_namespace(ns)

    def write(self, ns, nodes, edges):
        self.space(ns).write(ns, nodes, edges)


class RebuildProof(unittest.TestCase):
    def test_historical_suppressed_rows_in_the_twin_are_reported_apart_and_never_make_the_proof_false(self):
        spaces, store = Spaces(), gi.MemoryStore()
        old = {"kind": "Agent", "slug": "gone", "suppressed": True}
        spaces.write(gi.NS_REBUILD, {"Agent:gone": old}, {})  # a row an earlier load left in the twin only
        code, out = run_cli(
            ["--source", "real", "--apply", "--live", "--ns", "both"],
            client=spaces,
            store=store,
            records=arch_records,
            environ={"GI3_PROD_LOAD_APPROVED": "1"},
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            out[2],
            {"mode": "rebuild-proof", "active_parity": True, "physical_nodes_differ": -1, "physical_edges_differ": 0},
        )

    def test_the_proof_fails_when_the_active_records_differ(self):
        spaces, store = Spaces(), gi.MemoryStore()
        rows = {}
        for ns, extra in ((gi.NS_BUILD, 0), (gi.NS_REBUILD, 1)):
            nodes, edges, _ = arch_records()
            nodes, edges = gi.architecture_records(nodes, edges)
            if extra:
                edges = []  # the twin is asked to load without the relationship
            rows[ns] = gi.apply(spaces, store, ns, nodes, edges, T0, live=True)
        self.assertNotEqual(rows[gi.NS_BUILD]["membership16"], rows[gi.NS_REBUILD]["membership16"])


class RegistryConfig(unittest.TestCase):
    def test_a_missing_registry_id_is_incomplete_not_a_silent_skip_that_would_suppress_architecture_rows(self):
        from unittest import mock

        both = {"LIFEOS_NOTION_AGENT_DIRECTORY_SOURCE": "a" * 32, "LIFEOS_NOTION_SOFTWARE_REGISTRY_SOURCE": "b" * 32}
        for drop in (*both, None):
            env = {k: v for k, v in both.items() if k != drop} if drop else {}
            with mock.patch.object(sync, "load_secrets", return_value={"notion_token": "t"}):
                with self.assertRaises(src.SourceError) as caught:
                    sync.real_records_live(env)
            self.assertEqual(str(caught.exception), "SOURCE_INCOMPLETE")


class RealLoad(unittest.TestCase):
    def test_the_recurring_build_load_keeps_architecture_only_and_writes_no_twin(self):
        client, store = gi.MemoryClient(), gi.MemoryStore()
        code, out = run_cli(
            ["--source", "real", "--apply", "--live", "--ns", "build"],
            client=client,
            store=store,
            records=arch_records,
            environ={"GI3_PROD_LOAD_APPROVED": "1"},
        )
        self.assertEqual((code, [o["ns"] for o in out]), (0, [gi.NS_BUILD]))
        self.assertEqual(sorted(client.nodes), ["Agent:agent-a", "Tool:tool-a"])
        self.assertEqual(list(client.edges), [("USES", "Agent:agent-a", "Tool:tool-a")])
        self.assertEqual({ns for ns, _ in store.rows}, {gi.NS_BUILD})
        self.assertTrue(gi.ROUTINE_KINDS.isdisjoint({n["kind"] for n in client.nodes.values()}))

    def test_no_edge_with_a_routine_end_survives_the_filter(self):
        nodes, edges, _ = arch_records()
        kept_nodes, kept_edges = gi.architecture_records(nodes, edges)
        ids = {gi.node_id(n) for n in kept_nodes}
        self.assertEqual(ids, {"Agent:agent-a", "Tool:tool-a"})
        self.assertTrue(all(e["src"] in ids and e["dst"] in ids for e in kept_edges))
        self.assertEqual(len(kept_edges), 1)

    def test_a_preview_prints_counts_only_and_touches_no_store(self):
        code, out = run_cli(["--source", "real", "--preview"], records=records)
        self.assertEqual((code, out[0]["mode"], out[0]["nodes"], out[0]["under_caps"]), (0, "preview", 7, True))
        self.assertNotIn("LIFE-", json.dumps(out))

    def test_the_people_file_adds_people_to_the_personal_graph_only_and_prints_counts_only(self):
        import json as _json
        import tempfile

        with tempfile.NamedTemporaryFile("w", suffix=".jsonl") as f:
            f.write(
                _json.dumps({"s": "contacts", "name": "Alex Example", "company": "Acme", "day": "2026-12-12"}) + "\n"
            )
            f.flush()
            client, store = gi.MemoryClient(), gi.MemoryStore()
            code, out = run_cli(
                ["--source", "real", "--apply", "--people-file", f.name], client=client, store=store, records=records
            )
            self.assertEqual(code, 0)
            people = next(o for o in out if o.get("mode") == "people")
            self.assertEqual((people["people_rows"], people["people_clusters"], people["people"]), (1, 1, 1))
            self.assertNotIn("Alex", _json.dumps(out))
            self.assertTrue([n for n in client.nodes if n.startswith("Person:")])
            code, out = run_cli(["--people-file", f.name])
            self.assertEqual((code, out), (2, [{"refused": "PEOPLE_FILE_NEEDS_THE_PERSONAL_GRAPH"}]))

    def test_a_real_live_load_needs_the_flags_and_the_run_scoped_approval_and_the_flag_alone_is_nothing(self):
        client, store = gi.MemoryClient(), gi.MemoryStore()
        for argv, env in (
            (["--source", "real", "--apply", "--live"], {}),
            (["--source", "real", "--apply", "--live"], {"GI3_PROD_LOAD_APPROVED": "yes"}),
        ):
            code, out = run_cli(argv, client=client, store=store, records=records, environ=env)
            self.assertEqual((code, out), (2, [{"refused": "REAL_LOAD_NOT_APPROVED"}]))
        self.assertEqual((client.writes, store.rows), (0, {}))
        code, out = run_cli(
            ["--source", "real"], client=client, store=store, records=records
        )  # in memory: no approval needed
        self.assertEqual(code, 0)
        for argv in (
            ["--source", "real", "--ns", "fixture"],
            ["--ns", "prod"],
            ["--preview"],
            ["--source", "real", "--preview", "--live"],
        ):
            self.assertEqual(run_cli(argv, client=client, store=store, records=records)[0], 2, argv)

    def test_an_on_demand_both_load_writes_the_build_area_then_the_same_records_to_the_never_served_twin_and_a_second_load_changes_nothing(
        self,
    ):
        client, store = gi.MemoryClient(), gi.MemoryStore()
        env = {"GI3_PROD_LOAD_APPROVED": "1"}
        code, out = run_cli(
            ["--source", "real", "--apply", "--live", "--ns", "both"],
            client=client,
            store=store,
            records=arch_records,
            environ=env,
        )
        self.assertEqual(code, 0)
        self.assertEqual([o.get("ns") for o in out[:2]], [gi.NS_BUILD, gi.NS_REBUILD])
        self.assertEqual(
            out[2],
            {"mode": "rebuild-proof", "active_parity": True, "physical_nodes_differ": 0, "physical_edges_differ": 0},
        )
        again = run_cli(
            ["--source", "real", "--apply", "--live", "--ns", "both"],
            client=client,
            store=store,
            records=arch_records,
            environ=env,
        )[1]
        self.assertEqual([(o["written_nodes"], o["written_edges"]) for o in again[:2]], [(0, 0), (0, 0)])
        nodes, edges = gi.serve(client, store, gi.NS_BUILD, T0 + timedelta(hours=1))
        self.assertTrue(nodes and edges)
        with self.assertRaisesRegex(gi.Unserved, "NAMESPACE_NEVER_SERVED"):
            gi.serve(client, store, gi.NS_REBUILD, T0 + timedelta(hours=1))

    def test_a_record_that_leaves_the_source_is_suppressed_not_deleted_and_the_readback_matches_the_checkpoint(self):
        client, store = gi.MemoryClient(), gi.MemoryStore()
        env = {"GI3_PROD_LOAD_APPROVED": "1"}
        run_cli(
            ["--source", "real", "--apply", "--live", "--ns", "build"],
            client=client,
            store=store,
            records=arch_records,
            environ=env,
        )
        before = len(client.nodes)

        def fewer():
            nodes, edges, excluded = arch_records()
            return (
                [n for n in nodes if n.get("slug") != "agent-a"],
                [e for e in edges if "agent-a" not in e["src"] + e["dst"]],
                excluded,
            )

        run_cli(
            ["--source", "real", "--apply", "--live", "--ns", "build"],
            client=client,
            store=store,
            records=fewer,
            environ=env,
        )
        self.assertEqual(len(client.nodes), before)
        self.assertTrue(client.nodes["Agent:agent-a"]["suppressed"])
        code, out = run_cli(
            ["--source", "real", "--readback", "--live", "--ns", "build"],
            client=client,
            store=store,
            records=arch_records,
        )
        self.assertEqual((code, out[0]["equals_source"], out[0]["served"], out[0]["foreign"]), (0, True, True, 0))

    def test_the_personal_graph_load_holds_no_build_kind_and_an_earlier_build_record_in_it_is_suppressed_not_deleted(
        self,
    ):
        client, store = gi.MemoryClient(), gi.MemoryStore()
        env = {"GI3_PROD_LOAD_APPROVED": "1"}
        nodes, edges, _ = records()
        gi.apply(
            client, store, gi.NS_PROD, nodes, edges, T0, live=True
        )  # what the served namespace held before the split
        self.assertTrue(client.nodes)
        code, out = run_cli(
            ["--source", "real", "--apply", "--live", "--ns", "prod"],
            client=client,
            store=store,
            records=records,
            environ=env,
        )
        self.assertEqual(code, 0)
        served_nodes, served_edges = gi.serve(client, store, gi.NS_PROD, T0 + timedelta(hours=1))
        self.assertEqual((served_nodes, served_edges), ({}, {}))  # zero build nodes served from the personal graph
        self.assertTrue(client.nodes)  # nothing was deleted: the records are suppressed
        self.assertTrue(all(n["suppressed"] for n in client.nodes.values()))
        self.assertTrue(gi.BUILD_KINDS >= {n["kind"] for n in nodes})

    def test_incomplete_or_outside_input_publishes_nothing(self):
        client, store = gi.MemoryClient(), gi.MemoryStore()

        def broken():
            return src.real_records(FakeJira([issue("MEJ-1")]), paged([]))

        code, out = run_cli(
            ["--source", "real", "--apply", "--live"],
            client=client,
            store=store,
            records=broken,
            environ={"GI3_PROD_LOAD_APPROVED": "1"},
        )
        self.assertEqual((code, out, client.writes, store.rows), (2, [{"refused": "SOURCE_WORKSPACE"}], 0, {}))


if __name__ == "__main__":
    unittest.main()


class IncrementalGithubReads(unittest.TestCase):
    """The pull-request read costs one call when nothing changed, because it stops at the first page older than the last sync."""

    def setUp(self):
        import tempfile

        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = self.dir.name + "/github-pulls.json"
        self.prs = [  # 250 pull requests, newest update first
            {
                "number": 250 - i,
                "title": f"[LIFE-{i}] x",
                "state": "closed",
                "merged_at": "2026-11-01T00:00:00Z",
                "updated_at": f"2026-11-{30 - i // 10:02d}T{23 - i % 10:02d}:00:00Z",
                "body": "never kept",
                "user": {"login": "x"},
            }
            for i in range(250)
        ]
        self.urls = []

    def fetch(self, url, headers):
        self.urls.append(url)
        page = int(url.rsplit("page=", 1)[1])
        return 200, None, self.prs[(page - 1) * 100 : page * 100]

    def read(self):
        pages = src.github_pages(self.fetch, self.path)
        return [pr for n in range(1, 6) for pr in pages(n)]

    def test_a_first_read_takes_every_page_and_a_second_takes_one(self):
        first = self.read()
        self.assertEqual((len(first), len(self.urls)), (250, 3))
        self.urls.clear()
        second = self.read()
        self.assertEqual(len(self.urls), 1)  # nothing changed since the last sync: one call
        self.assertEqual(sorted(p["number"] for p in second), sorted(p["number"] for p in first))

    def test_a_pull_request_updated_since_the_last_sync_is_picked_up(self):
        self.read()
        self.urls.clear()
        self.prs[0] = {
            **self.prs[0],
            "state": "open",
            "merged_at": None,
            "updated_at": "2026-12-01T10:00:00Z",
            "number": 250,
        }
        self.prs.insert(0, {**self.prs.pop(0)})
        got = {p["number"]: p for p in self.read()}
        self.assertEqual((got[250]["state"], len(self.urls)), ("open", 1))

    def test_only_the_five_fields_a_record_needs_are_kept_and_the_file_is_private(self):
        self.read()
        with open(self.path) as f:
            text = f.read()
        self.assertNotIn("never kept", text)
        self.assertNotIn("login", text)
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)

    def test_no_state_folder_an_unreadable_or_old_format_cache_and_a_bad_reply_are_safe(self):
        plain = src.github_pages(self.fetch)
        self.assertEqual(len([p for n in range(1, 4) for p in plain(n)]), 250)  # plain full read
        for text in ("not json", '{"https://x": {"etag": "a", "rows": []}}'):  # unreadable, or the earlier ETag format
            open(self.path, "w").write(text)
            self.urls.clear()
            pages = src.github_pages(self.fetch, self.path)
            self.assertEqual(len([p for n in range(1, 4) for p in pages(n)]), 250)
            self.assertEqual(len(self.urls), 3)
        with self.assertRaises(src.SourceError):
            src.github_pages(lambda u, h: (200, None, "not a list"), self.path)
        with self.assertRaises(src.SourceError):
            src.github_pages(lambda u, h: (200, None, [{"title": "no number"}]), self.path)


class OptionalGithubToken(unittest.TestCase):
    """An optional secret: returned when Bitwarden has it, absent (not an error) when it does not, never printed."""

    def secrets(self, present):
        import subprocess
        import tempfile
        from unittest import mock

        rows = [{"key": "a", "value": "1"}, {"key": "b", "value": "2"}] + (
            [{"key": "x/y", "value": "tok-123"}] if present else []
        )
        with tempfile.NamedTemporaryFile("w", suffix=".env") as env:
            env.write("export BWS_ACCESS_TOKEN='machine'\n")
            env.flush()
            done = subprocess.CompletedProcess([], 0, stdout=json.dumps(rows), stderr="")
            with mock.patch.object(sync.subprocess, "run", return_value=done):
                return sync.load_secrets({"x": "a", "y": "b"}, env.name, optional={"github_token": "x/y"})

    def test_the_token_is_returned_when_present_and_simply_absent_when_missing(self):
        self.assertEqual(self.secrets(True), {"x": "1", "y": "2", "github_token": "tok-123"})
        self.assertEqual(self.secrets(False), {"x": "1", "y": "2"})
