"""Bounded AuraDB relation reads use the published, fresh graph only."""

from datetime import datetime, timedelta
import unittest

from lifeos.buzz import mcp
from lifeos.platform.gate import mcp_access
from lifeos.platform.graph import auradb_tools, graph_index

T0 = datetime(2026, 12, 14, 12, 0)
PERSON = "0123456789abcdef"
COMPANY = "fedcba9876543210"


class AuraRelated(unittest.TestCase):
    def setUp(self):
        auradb_tools._HELD.clear()
        self.client, self.store = graph_index.MemoryClient(), graph_index.MemoryStore()
        nodes = [
            {"kind": "Person", "person": PERSON, "name": "Jordan Example"},
            {"kind": "Company", "co": COMPANY, "name": "Example Works"},
            {"kind": "Company", "co": "aaaaaaaaaaaaaaaa", "name": "Jordan Example"},
        ]
        edges = [
            {
                "type": "WORKS_AT",
                "src": f"Person:{PERSON}",
                "dst": f"Company:{COMPANY}",
                "ws": "Personal",
                "evidence_at": "2026-12-13",
                "basis": "confirmed",
                "ref": "notion:example-record",
            }
        ]
        graph_index.apply(self.client, self.store, graph_index.NS_PROD, nodes, edges, T0)
        self.state = {"client": self.client, "store": self.store, "now": lambda: T0 + timedelta(hours=1)}

    def test_name_lookup_returns_bounded_related_nodes_and_provenance(self):
        result = auradb_tools.run("auradb_related", {"node": "Jordan Example", "limit": 1}, self.state)

        self.assertEqual(result["target"]["node_id"], f"Person:{PERSON}")
        self.assertEqual(len(result["related"]), 1)
        self.assertEqual(result["related"][0]["node_id"], f"Company:{COMPANY}")
        self.assertEqual(result["related"][0]["relationship_type"], "WORKS_AT")
        self.assertEqual(result["related"][0]["source"], "notion:example-record")
        self.assertEqual(result["related"][0]["evidence_day"], "2026-12-13")
        self.assertEqual(result["provenance"]["source"], "auradb")
        self.assertTrue(result["provenance"]["read_at"])

    def test_typed_node_id_uses_the_same_read_path(self):
        result = auradb_tools.run("auradb_related", {"node": f"Person:{PERSON}"}, self.state)

        self.assertEqual(result["target"]["name"], "Jordan Example")
        self.assertEqual(result["related"][0]["source"], "notion:example-record")

    def test_a_person_asked_for_by_kind_and_name_is_answered_from_the_people_namespace(self):
        result = auradb_tools.run("auradb_related", {"node": "Person:Jordan Example"}, self.state)

        self.assertEqual(result["target"]["node_id"], f"Person:{PERSON}")
        self.assertEqual(result["related"][0]["node_id"], f"Company:{COMPANY}")
        self.assertEqual(result["related"][0]["source"], "notion:example-record")
        self.assertEqual(result["provenance"]["namespace"], graph_index.NS_PROD)
        self.assertEqual(result["provenance"]["namespace"], "gi3-prod-v1")

    def test_plain_and_person_prefixed_names_resolve_identically(self):
        plain = auradb_tools.run("auradb_related", {"node": "Jordan Example"}, self.state)
        prefixed = auradb_tools.run("auradb_related", {"node": "Person:Jordan Example"}, self.state)

        self.assertEqual(plain, prefixed)

    def test_an_unknown_person_is_not_found(self):
        with self.assertRaises(auradb_tools.AuraRelatedError) as error:
            auradb_tools.run("auradb_related", {"node": "Person:Nobody Here"}, self.state)
        self.assertEqual(error.exception.reason, "not_found")

    def test_an_agent_id_is_answered_from_the_build_namespace(self):
        graph_index.apply(
            self.client, self.store, graph_index.NS_BUILD, [{"kind": "Agent", "slug": "example-agent"}], [], T0
        )

        result = auradb_tools.run("auradb_related", {"node": "Agent:example-agent"}, self.state)

        self.assertEqual(result["target"]["node_id"], "Agent:example-agent")
        self.assertEqual(result["provenance"]["namespace"], graph_index.NS_BUILD)

    def test_ambiguous_names_return_candidate_ids_and_no_related_nodes(self):
        client, store = graph_index.MemoryClient(), graph_index.MemoryStore()
        others = [f"{n}{n}{n}{n}{n}{n}{n}{n}{n}{n}{n}{n}{n}{n}{n}{n}" for n in "1234"]
        graph_index.apply(
            client,
            store,
            graph_index.NS_PROD,
            [
                {"kind": "Person", "person": PERSON, "name": "Jordan Example", "rel": "advises", "relc": "high"},
                *({"kind": "Person", "person": key, "name": "Jordan Example"} for key in others),
                {"kind": "Company", "co": COMPANY, "name": "Example Works"},
                {"kind": "Company", "co": "aaaaaaaaaaaaaaaa", "name": "Second Works"},
                {"kind": "SourceRef", "src": "contacts:fixture-one"},
                {"kind": "SourceRef", "src": "gmail:fixture-two"},
            ],
            [
                {
                    "type": "WORKS_AT",
                    "src": f"Person:{PERSON}",
                    "dst": f"Company:{COMPANY}",
                    "ws": "Personal",
                    "evidence_at": "2026-12-13",
                    "basis": "confirmed",
                    "ref": "notion:example-record",
                },
                {
                    "type": "WORKS_AT",
                    "src": f"Person:{PERSON}",
                    "dst": "Company:aaaaaaaaaaaaaaaa",
                    "ws": "Personal",
                    "evidence_at": "2026-12-12",
                    "basis": "confirmed",
                    "ref": "gmail:fixture-two",
                },
                *(
                    {
                        "type": "DOCUMENTED_IN",
                        "src": f"Person:{PERSON}",
                        "dst": f"SourceRef:{ref}",
                        "ws": "Personal",
                        "evidence_at": "2026-12-13",
                        "basis": "confirmed",
                        "ref": ref,
                    }
                    for ref in ("contacts:fixture-one", "gmail:fixture-two")
                ),
            ],
            T0,
        )
        state = {"client": client, "store": store, "now": lambda: T0 + timedelta(hours=1)}

        answers = []
        for node in ("Jordan Example", "Person:Jordan Example"):
            with self.subTest(node=node):
                result = auradb_tools.run("auradb_related", {"node": node}, state)
                answers.append(result)
                self.assertIsNone(result["target"])
                self.assertEqual(result["related"], [])
                self.assertEqual(result["ambiguous"]["matches"], 5)
                self.assertEqual(len(result["ambiguous"]["candidates"]), auradb_tools.MAX_CANDIDATES)
                first = result["ambiguous"]["candidates"][0]
                self.assertEqual(first["node_id"], f"Person:{PERSON}")
                self.assertEqual(first["name"], "Jordan Example")
                self.assertEqual(first["companies"], ["Example Works", "Second Works"])
                self.assertEqual(
                    first["link_to_jim"],
                    [
                        {"source": "contacts:fixture-one", "how": "recorded in Jim's source"},
                        {"source": "gmail:fixture-two", "how": "recorded in Jim's source"},
                    ],
                )
                self.assertEqual(
                    first["sources"], ["contacts:fixture-one", "gmail:fixture-two", "notion:example-record"]
                )
                self.assertEqual(first["relationship"], {"description": "advises", "confidence": "high"})
                self.assertTrue(
                    all(c["name"] == "Jordan Example" and "sources" in c for c in result["ambiguous"]["candidates"])
                )
                self.assertEqual(result["provenance"]["namespace"], graph_index.NS_PROD)
        self.assertEqual(answers[0], answers[1])

    def test_a_person_with_many_meetings_still_shows_the_company_first(self):
        meetings = [{"kind": "Meeting", "meet": f"{n:016x}", "name": f"Sync {n:02d}"} for n in range(30)]
        attended = [
            {
                "type": "ATTENDED",
                "src": f"Person:{PERSON}",
                "dst": f"Meeting:{n:016x}",
                "ws": "Personal",
                "evidence_at": f"2026-11-{n % 28 + 1:02d}",
                "basis": "inferred",
                "ref": "calendar:example",
            }
            for n in range(30)
        ]
        works_at = {
            "type": "WORKS_AT",
            "src": f"Person:{PERSON}",
            "dst": f"Company:{COMPANY}",
            "ws": "Personal",
            "evidence_at": "2026-12-13",
            "basis": "confirmed",
            "ref": "notion:example-record",
        }
        people = [
            {"kind": "Person", "person": PERSON, "name": "Jordan Example"},
            {"kind": "Company", "co": COMPANY, "name": "Example Works"},
        ]
        graph_index.apply(self.client, self.store, graph_index.NS_PROD, people + meetings, [*attended, works_at], T0)

        first = auradb_tools.run("auradb_related", {"node": "Jordan Example"}, self.state)

        self.assertEqual(first["related"][0]["relationship_type"], "WORKS_AT")
        self.assertEqual(first["related"][0]["name"], "Example Works")
        self.assertEqual(len(first["related"]), 25)
        self.assertEqual(first["meetings"]["count"], 30)
        newest = [row["evidence_day"] for row in first["meetings"]["latest"]]
        self.assertEqual(newest, sorted(newest, reverse=True))
        self.assertEqual(newest[0], "2026-11-28")
        self.assertEqual(first["next_cursor"], "25")

        rest = auradb_tools.run("auradb_related", {"node": "Jordan Example", "cursor": "25"}, self.state)

        self.assertEqual(len(rest["related"]), 6)
        self.assertIsNone(rest["next_cursor"])
        seen = {row["node_id"] for row in first["related"] + rest["related"]}
        self.assertEqual(len(seen), 31)

    def test_raw_query_arguments_and_limits_above_25_are_refused(self):
        for args in (
            {"node": "Jordan Example", "query": "MATCH (n) RETURN n"},
            {"node": "Jordan Example", "limit": 26},
            {"node": "Jordan Example", "cursor": "-1"},
            {"node": "Jordan Example", "cursor": 25},
        ):
            with self.subTest(args=args), self.assertRaises(auradb_tools.AuraRelatedError) as error:
                auradb_tools.run("auradb_related", args, self.state)
            self.assertEqual(error.exception.reason, "invalid_argument")

    def test_stale_checkpoint_is_not_served(self):
        self.state["now"] = lambda: T0 + timedelta(hours=graph_index.FRESH_HOURS + 1)

        with self.assertRaises(auradb_tools.AuraRelatedError) as error:
            auradb_tools.run("auradb_related", {"node": "Jordan Example"}, self.state)
        self.assertEqual(error.exception.reason, "stale_source")

    def test_capability_descriptions_link_to_the_single_graph_and_auradb_section(self):
        for operation in (*[op for op in mcp.graph_tools.OPS if op.startswith("graph_")], "auradb_related"):
            with self.subTest(operation=operation):
                self.assertIn("docs/agent/commands.md#graph-and-auradb", mcp.READ[operation][0])

    def test_ticket_identities_have_all_memory_tools_and_only_read_only_auradb_grants(self):
        access = mcp_access.load()
        principals = {
            "claude-chat",
            "chatgpt-chat",
            "duet-chat",
            "hermes-main",
            "openclaw",
            "muse-chat",
            "codex",
            "claude-code-web",
            "mac-claude-code",
            "oracle-claude-code",
        }
        aura = [grant for grant in access.grants if grant.tool == "auradb_related"]
        self.assertEqual({grant.principal for grant in aura}, principals)
        self.assertTrue(
            all(
                (grant.tenant, grant.account, grant.purpose, grant.actions)
                == ("personal", "buzz", "graph-read", ("read",))
                for grant in aura
            )
        )
        memory = [
            grant for grant in access.grants if grant.principal in principals and grant.tool.startswith("memory_")
        ]
        self.assertEqual(
            {(grant.principal, grant.tool) for grant in memory},
            {
                (principal, tool)
                for principal in principals
                for tool in ("memory_ask", "memory_correct", "memory_recall", "memory_revoke", "memory_store")
            },
        )


class CountingClient(graph_index.MemoryClient):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.reads = 0

    def read_namespace(self, ns):
        self.reads += 1
        return super().read_namespace(ns)


class HeldRead(unittest.TestCase):
    """Parallel person questions share one Aura read while the checkpoint is unchanged (they ran the gateway out of memory)."""

    def setUp(self):
        auradb_tools._HELD.clear()
        self.client, self.store = CountingClient(), graph_index.MemoryStore()
        nodes = [{"kind": "Person", "person": PERSON, "name": "Jordan Example"}]
        graph_index.apply(self.client, self.store, graph_index.NS_PROD, nodes, [], T0)
        self.client.reads = 0
        self.state = {"client": self.client, "store": self.store, "now": lambda: T0 + timedelta(hours=1)}

    def ask(self):
        return auradb_tools.run("auradb_related", {"node": "Jordan Example"}, self.state)

    def test_repeated_and_parallel_questions_read_aura_once(self):
        import threading

        results = []
        threads = [threading.Thread(target=lambda: results.append(self.ask())) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.ask()

        self.assertEqual(len(results), 6)
        self.assertTrue(all(r["target"]["node_id"] == f"Person:{PERSON}" for r in results))
        self.assertEqual(self.client.reads, 1)

    def test_a_new_checkpoint_is_read_again(self):
        self.ask()
        nodes = [{"kind": "Person", "person": "aaaaaaaaaaaaaaaa", "name": "Casey Example"}]
        graph_index.apply(self.client, self.store, graph_index.NS_PROD, nodes, [], T0 + timedelta(minutes=30))
        before = self.client.reads
        found = auradb_tools.run("auradb_related", {"node": "Casey Example"}, self.state)

        self.assertEqual(found["target"]["name"], "Casey Example")
        self.assertEqual(self.client.reads, before + 1)

    def test_an_expired_checkpoint_is_never_served_from_the_held_copy(self):
        self.ask()
        self.state["now"] = lambda: T0 + timedelta(hours=graph_index.FRESH_HOURS + 1)

        with self.assertRaises(auradb_tools.AuraRelatedError) as raised:
            self.ask()
        self.assertEqual(raised.exception.reason, "stale_source")


if __name__ == "__main__":
    unittest.main()
