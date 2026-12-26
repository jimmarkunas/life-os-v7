"""The governed graph questions: they answer only from a published, fresh checkpoint, with the switch on and a plain key,
and refuse everything else before the graph is read. Fabricated records and fake clients only."""

import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys
import unittest
import unittest.mock

from lifeos.platform import window_assertion  # noqa: F401  other test modules take it through `import *`
from lifeos.platform.gate import mcp_access
from lifeos.platform.graph import graph_index as gi, graph_life_key, graph_tools as gt
from tests.platform.mcp_access_fixture import CATALOG, DOC

ROOT = Path(__file__).resolve().parents[2]
T0 = datetime(2026, 11, 28, 12, 0, 0)
OPS = tuple(gt.OPS)


class Counting(gi.MemoryClient):
    """A fake Aura that counts every read."""

    reads = 0

    def read_namespace(self, ns):
        type(self).reads += 1
        return super().read_namespace(ns)


def loaded(now=T0, client_class=Counting):
    client_class.reads = 0
    client, store = client_class(), gi.MemoryStore()
    nodes, edges = gi.fixture()
    gi.apply(client, store, gt.NS_BUILD, nodes, edges, now)
    client_class.reads = 0
    return client, store


def state(client, store, when=T0 + timedelta(hours=1)):
    return {"client": client, "store": store, "now": lambda: when}


def ask(op, args, client, store, **kw):
    return gt.run(op, args, state(client, store, **kw))


class PerNamespace:
    """A fake Aura that keeps each namespace apart, as the real one does."""

    def __init__(self):
        self.spaces = {}

    def read_namespace(self, ns):
        return self.space(ns).read_namespace(ns)

    def write(self, ns, node_rows, edge_rows):
        self.space(ns).write(ns, node_rows, edge_rows)

    def space(self, ns):
        return self.spaces.setdefault(ns, gi.MemoryClient())


class _Namespaces(unittest.TestCase):
    """Build questions are served from the build area; every other question from the personal graph."""

    def test_a_ticket_or_tool_question_reads_the_build_area_and_a_decision_question_reads_the_personal_graph(self):
        prov = {"ws": "Personal", "evidence_at": "2026-11-30", "basis": "confirmed", "ref": "repo:docs/x.md"}
        client, store = PerNamespace(), gi.MemoryStore()
        gi.apply(client, store, gt.NS_BUILD, [{"kind": "Ticket", "key": "LIFE-9001", "status": "Done"}], [], T0)
        gi.apply(
            client,
            store,
            gt.NS,
            [{"kind": "Decision", "dec": "DEC-d1"}, {"kind": "Project", "slug": "p1"}],
            [{"type": "AFFECTS", "src": "Decision:DEC-d1", "dst": "Project:p1", **prov}],
            T0,
        )
        self.assertEqual(ask("graph_related", {"entity": "LIFE-9001"}, client, store)["provenance"]["ns"], gi.NS_BUILD)
        self.assertEqual(
            ask("graph_related", {"entity": "Decision:DEC-d1"}, client, store)["provenance"]["ns"], gi.NS_PROD
        )
        self.assertEqual(
            [k for k in client.read_namespace(gi.NS_PROD)[0] if k.startswith("Ticket:")], []
        )  # the personal graph holds no ticket
        with self.assertRaises(gt.GraphError):
            ask("graph_related", {"entity": "Tool:nothing"}, client, store)  # a build kind is never looked up in it


class _Related(unittest.TestCase):
    """graph_related: everything linked to one agent, tool, host, decision or ticket, each link with its evidence."""

    def setUp(self):
        prov = {
            "ws": "Personal",
            "evidence_at": "2026-11-30",
            "basis": "confirmed",
            "ref": "repo:docs/concord-oracle.md",
        }
        nodes = [
            {"kind": "Agent", "slug": "mc01"},
            {"kind": "Tool", "slug": "concord"},
            {"kind": "Host", "slug": "oracle-edge"},
            {"kind": "Ticket", "key": "LIFE-9001", "status": "Done"},
        ]
        edges = [
            {"type": "USES", "src": "Agent:mc01", "dst": "Tool:concord", **prov},
            {"type": "DEPENDS_ON", "src": "Tool:concord", "dst": "Host:oracle-edge", **prov, "basis": "inferred"},
        ]
        self.client, self.store = Counting(), gi.MemoryStore()
        gi.apply(self.client, self.store, gt.NS_BUILD, nodes, edges, T0)

    def test_a_tool_shows_who_uses_it_and_what_it_depends_on_with_evidence_both_directions(self):
        got = ask("graph_related", {"entity": "Tool:concord"}, self.client, self.store)
        self.assertEqual(
            [(r["type"], r["direction"], r["node"], r["basis"]) for r in got["related"]],
            [
                ("DEPENDS_ON", "out", "Host:oracle-edge", "inferred"),
                ("USES", "in", "Agent:mc01", "confirmed"),
            ],
        )
        self.assertEqual(got["related"][0]["ref"], "repo:docs/concord-oracle.md")
        self.assertEqual((got["truncated"], got["provenance"]["source"]), (False, "graph_index"))

    def test_a_repository_and_a_proof_are_valid_entities_even_though_their_ids_hold_a_slash_and_a_hash(self):
        for good in ("Repository:jimmarkunas/life-os-v7", "Proof:jimmarkunas/life-os-v7#1894"):
            self.assertTrue(gt.ENTITY.match(good), good)
        for bad in ("Repository:../x", "Repository:a/b/c", "Proof:a/b#", "Proof:a/b#12345678", "Tool:a/b", "Proof:a/b"):
            self.assertFalse(gt.ENTITY.match(bad), bad)

    def test_a_bad_or_unknown_entity_is_refused_and_a_ticket_key_is_accepted(self):
        for bad in ("concord", "Tool:con cord", "Secret:x", "Tool:" + "a" * 80, 5):
            self.refused("graph_related", {"entity": bad}, "invalid_argument")
        self.refused("graph_related", {"entity": "Tool:nothing"}, "not_found")
        self.assertEqual(ask("graph_related", {"entity": "LIFE-9001"}, self.client, self.store)["related"], [])

    def refused(self, op, args, reason):
        with self.assertRaises(gt.GraphError) as caught:
            ask(op, args, self.client, self.store)
        self.assertEqual(caught.exception.reason, reason)


class _Cases(unittest.TestCase):
    """The three dependency cases of the first baseline, put on the synthetic graph (its kinds are requirement, ticket and
    pull request): impact, gaps and chain."""

    def setUp(self):
        self.client, self.store = loaded()

    def test_impact_gaps_and_chain_match_with_provenance_three_of_three(self):
        impact = ask("graph_requirements_for_ticket", {"ticket": "LIFE-9002"}, self.client, self.store)
        gaps = []
        for requirement in ("REQ-9001", "REQ-9002", "REQ-9003"):
            got = ask("graph_tickets_for_requirement", {"requirement": requirement}, self.client, self.store)
            if got["tickets"] and not any(t["pull_requests"] for t in got["tickets"]):
                gaps.append(requirement)
        chain = ask("graph_dependency_chain", {"ticket": "LIFE-9002"}, self.client, self.store)
        passed = [
            [r["key"] for r in impact["at_risk"]]
            == ["REQ-9001"],  # if the first ticket slips, the requirement behind what it blocks is at risk
            gaps == ["REQ-9002"],  # the one requirement whose tickets have no pull request
            chain["chain"] == [{"key": "LIFE-9004", "depth": 1}],  # what must finish first
        ]
        self.assertEqual(passed, [True, True, True])
        for result in (impact, chain):
            provenance = result["provenance"]
            self.assertEqual(provenance["source"], "graph_index")
            self.assertTrue(
                provenance["key"] and provenance["fetched_at"].endswith("CT") and provenance["generation"] == 1
            )

    def test_the_other_questions_read_the_same_active_records(self):
        self.assertEqual(
            ask("graph_blockers_of", {"ticket": "LIFE-9002"}, self.client, self.store)["blockers"],
            [{"key": "LIFE-9004"}],
        )
        delivered = ask("graph_delivered_by", {"ticket": "LIFE-9001"}, self.client, self.store)
        self.assertEqual(delivered["pull_requests"], [{"key": "example-owner/example-repo#9101", "state": "merged"}])
        direct = ask("graph_requirements_for_ticket", {"ticket": "LIFE-9001"}, self.client, self.store)
        self.assertEqual(direct["implements"], [{"key": "REQ-9001", "status": "approved"}])
        self.assertEqual(direct["at_risk"], [])

    def test_an_unknown_key_is_not_found_and_a_suppressed_record_is_gone(self):
        with self.assertRaises(gt.GraphError) as caught:
            ask("graph_blockers_of", {"ticket": "LIFE-9999"}, self.client, self.store)
        self.assertEqual(caught.exception.reason, "not_found")
        nodes, edges = gi.fixture()
        nodes = [n for n in nodes if n.get("key") != "LIFE-9004"]
        edges = [e for e in edges if "LIFE-9004" not in e["src"] + e["dst"]]
        gi.apply(self.client, self.store, gt.NS_BUILD, nodes, edges, T0 + timedelta(minutes=30))
        self.assertEqual(ask("graph_dependency_chain", {"ticket": "LIFE-9002"}, self.client, self.store)["chain"], [])


class _Refusals(unittest.TestCase):
    def setUp(self):
        self.client, self.store = loaded()

    def refused(self, op, args, reason, **kw):
        Counting.reads = 0
        with self.assertRaises(gt.GraphError) as caught:
            ask(op, args, self.client, self.store, **kw)
        self.assertEqual(caught.exception.reason, reason, (op, args))
        self.assertEqual(Counting.reads, 0, "the graph must not be read")

    def test_malformed_cypher_and_wrong_workspace_are_refused_with_zero_reads(self):
        for bad in (
            "",
            "life-9002",
            "LIFE-",
            "LIFE-9002 ",
            "LIFE-9002; MATCH (n) DETACH DELETE n",
            "REQ-9001",
            "' OR 1=1 //",
            9002,
            None,
            "LIFE-1234567",
        ):
            self.refused("graph_blockers_of", {"ticket": bad}, "invalid_argument")
        for bad in ("LIFE-9002", "req-1", "REQ-1) RETURN 1 //", ""):
            self.refused("graph_tickets_for_requirement", {"requirement": bad}, "invalid_argument")
        self.refused("graph_blockers_of", {"ticket": "LIFE-9002", "workspace": "Bytalos"}, "invalid_argument")
        self.refused("graph_anything_else", {"ticket": "LIFE-9002"}, "unknown_operation")

    def test_the_wrong_workspace_routes_to_an_unknown_tenant(self):
        self.assertEqual(gt.route("graph_blockers_of", {"workspace": "Bytalos"}, "personal")[0], "unknown")
        self.assertEqual(gt.route("graph_blockers_of", {}, "personal"), ("personal", "read", "buzz", "buzz"))


NINE = (
    "claude-chat",
    "chatgpt-chat",
    "mac-claude-code",
    "oracle-claude-code",
    "openclaw",
    "hermes-librarian",
    "hermes-main",
    "hermes-writer",
    "hermes-claude-hermes",
    "muse-chat",
    "duet-chat",
    "codex",
)
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)


def gate(access, client, tenant, op, action="read", now=NOW):
    receipts = []
    out = mcp_access.call(access, client, tenant, op, action, "buzz", "buzz", lambda: "ran", receipts.append, now)
    return out, receipts


class _Activation(unittest.TestCase):
    """The nine memory clients hold the five Personal read grants, each for at most 90 days; nobody else does."""

    def setUp(self):
        self.access = mcp_access.load()
        self.clients = {c["id"]: c for c in self.access.clients}

    def test_exactly_the_nine_clients_hold_the_six_personal_read_grants_for_at_most_ninety_days(self):
        grants = [
            g for g in self.access.grants if g.tool in OPS and g.principal != "council-auditor"
        ]  # the Council Auditor is pinned by its own test
        self.assertEqual(sorted({g.principal for g in grants}), sorted(NINE))
        self.assertEqual(len(grants), 96)
        self.assertEqual(self.access.purpose["graph_blockers_of"], "graph-read")
        limit = datetime(2027, 2, 26, 23, 59, 59, tzinfo=timezone.utc)
        for g in grants:
            self.assertEqual(
                (g.tenant, g.actions, g.purpose, g.revoked), ("personal", ("read",), "graph-read", False), g.id
            )
            self.assertTrue(NOW < g.expires <= limit, g.id)
        self.assertEqual(sorted(a for a in self.access.purpose if a in OPS), sorted(OPS))
        for (
            client
        ) in NINE:  # each of the nine already holds Personal memory recall, and the graph adds nothing outside Personal
            self.assertTrue(
                any(
                    g.principal == client and g.tool == "memory_recall" and g.tenant == "personal"
                    for g in self.access.grants
                ),
                client,
            )

    def test_the_gate_allows_the_nine_in_personal_and_refuses_everyone_else_other_tenants_writes_and_expired_grants(
        self,
    ):
        for name in NINE:
            for op in OPS:
                out, _ = gate(self.access, self.clients[name], "personal", op)
                self.assertTrue(out.executed, (name, op))
                for refused in (
                    gate(self.access, self.clients[name], "bytalos", op),
                    gate(self.access, self.clients[name], "personal", op, "write"),
                ):
                    self.assertFalse(refused[0].executed, (name, op))
                    self.assertEqual(refused[1][-1]["outcome"], "deny")
                late = gate(
                    self.access,
                    self.clients[name],
                    "personal",
                    op,
                    now=datetime(2027, 2, 27, 1, 0, tzinfo=timezone.utc),
                )
                self.assertFalse(late[0].executed, (name, op, "expired"))
        for name, client in self.clients.items():
            if (
                name in NINE or name == "council-auditor"
            ):  # the Council Auditor: three graph reads, pinned in test_mcp_access
                continue
            for op in OPS:
                self.assertFalse(gate(self.access, client, "personal", op)[0].executed, (name, op))

    def test_a_revoked_grant_is_denied_without_running(self):
        doc, catalog = copy.deepcopy(DOC), copy.deepcopy(CATALOG)
        for grant in doc["grants"]:
            if grant["id"] == "g-claude-chat-personal-graph_blockers_of":
                grant["revoked"] = True
        access = mcp_access.load(json.dumps(doc), json.dumps(catalog))
        client = next(c for c in access.clients if c["id"] == "claude-chat")
        out, receipts = gate(access, client, "personal", "graph_blockers_of")
        self.assertFalse(out.executed)
        self.assertEqual(receipts[-1]["outcome"], "deny")
        self.assertTrue(
            gate(access, client, "personal", "graph_delivered_by")[0].executed
        )  # only that grant was revoked

    def test_each_client_row_resolves_from_its_own_trusted_fact(self):
        for name in NINE:
            row = self.clients[name]
            self.assertEqual(mcp_access.identify(self.access, "http", row["facts"])["id"], name)
        self.assertEqual(
            sorted(c["id"] for c in self.access.clients if c["id"] not in NINE),
            ["claude-code-mac", "claude-code-web", "council-auditor", "graph-refresh", "honcho-alerts", "jira-capture"],
        )


class _AskSources(unittest.TestCase):
    """ask_sources: the fewest authorized sources, each checked against the caller's own grant; canonical wins; gaps are named."""

    def setUp(self):
        prov = {
            "ws": "Personal",
            "evidence_at": "2026-11-30",
            "basis": "confirmed",
            "ref": "repo:docs/concord-oracle.md",
        }
        self.client, self.store = Counting(), gi.MemoryStore()
        gi.apply(
            self.client,
            self.store,
            gt.NS_BUILD,
            [{"kind": "Ticket", "key": "LIFE-9001", "status": "Done"}, {"kind": "Tool", "slug": "concord"}],
            [{"type": "DEPENDS_ON", "src": "Tool:concord", "dst": "Tool:concord", **prov}],
            T0,
        )
        self.args = {
            "question": "Which tools apply to LIFE-9001, what instructions exist, and how do I usually hand off?",
            "entity": "LIFE-9001",
            "_client": "mac-claude-code",
        }
        self.lookups = []

    def st(self, access=None, **over):
        def lookup(target):
            self.lookups.append(target)
            return {"content": "Concord handoff steps", "freshness": "fresh", "revision": {"commit_sha": "abc"}}

        base = {
            **state(self.client, self.store),
            "access": access or mcp_access.load(),
            "jira_read": lambda key: {"status": "In Progress"},
            "honcho": lambda recall: {"items": [{"id": "m1", "text": "LIFE-9001 status is Done."}]},
            "lookup": lookup,
        }
        return {**base, **over}

    def people(self, same=2):
        """A served personal graph where `same` different synthetic people share one name, each a contact for its own company."""
        prov = {"ws": "Personal", "evidence_at": "2026-11-30", "basis": "confirmed", "ref": "repo:docs/x.md"}
        nodes, edges = [], []
        for i in range(same):
            person, company = graph_life_key.key("person", f"Pat Sample {i}"), graph_life_key.key("co", f"Acme {i}")
            nodes += [
                {"kind": "Person", "person": person, "name": "Pat Sample"},
                {"kind": "Company", "co": company, "name": f"Acme {i}"},
            ]
            edges.append({"type": "CONTACT_FOR", "src": f"Person:{person}", "dst": f"Company:{company}", **prov})
        client, store = Counting(), gi.MemoryStore()
        gi.apply(client, store, gt.NS, nodes, edges, T0)
        return {**self.st(honcho=lambda recall: {"items": []}), **state(client, store)}

    def ask_person(self, entity, **kw):
        return gt.run("ask_sources", {**self.args, "entity": entity, "question": "Who is that?"}, self.people(**kw))

    def test_a_name_two_people_share_is_ambiguous_with_key_and_company_only_and_at_most_three(self):
        for same, shown in ((2, 2), (4, 3)):
            out = self.ask_person("Person:Pat Sample", same=same)
            self.assertEqual((out["status"], out["matches"], out["skipped"]), ("AMBIGUOUS", same, {}))
            self.assertEqual(len(out["candidates"]), shown)
            for c in out["candidates"]:
                self.assertEqual(sorted(c), ["company", "key"])
                self.assertRegex(c["key"], "^[0-9a-f]{16}$")

    def test_a_person_is_found_by_an_alias_and_answers_with_relationship_and_confidence(self):
        who = "Person:" + graph_life_key.key("person", "Pat Sample")
        person = {
            "kind": "Person",
            "person": who[7:],
            "name": "Pat Sample",
            "alias": "P. Sample; Patrick Sample",
            "rel": "advises",
            "relc": "high",
        }
        self.assertEqual(gt._resolve("x", "Person:patrick sample", {who: person}), who)
        found = gt.answer("graph_related", who, {who: person}, {})
        self.assertEqual((found["rel"], found["relc"]), ("advises", "high"))

    def test_a_person_answers_with_the_whole_dated_record_first_so_the_fact_cap_hides_no_company(self):
        who = graph_life_key.key("person", "Pat Sample")
        nodes = [{"kind": "Person", "person": who, "name": "Pat Sample", "rel": "co-founder", "relc": "high"}]
        edges = []
        for name, day, kind in (
            ("Acme", "2024-05-01", "WORKS_AT"),
            ("Beta", "2026-02-01", "WORKS_AT"),
            ("Gamma", "2025-03-01", "CO_FOUNDER_OF"),
        ):
            company = graph_life_key.key("co", name)
            nodes.append({"kind": "Company", "co": company, "name": name})
            edges.append(
                {
                    "type": kind,
                    "src": f"Person:{who}",
                    "dst": f"Company:{company}",
                    "ws": "Personal",
                    "evidence_at": day,
                    "basis": "confirmed",
                    "ref": "repo:docs/x.md",
                }
            )
        client, store = Counting(), gi.MemoryStore()
        gi.apply(client, store, gt.NS, nodes, edges, T0)
        have = {**self.st(honcho=lambda recall: {"items": []}), **state(client, store)}
        out = gt.run("ask_sources", {**self.args, "entity": "Person:Pat Sample"}, have)
        self.assertEqual(
            out["facts"][0]["value"],
            "co-founder (high confidence); WORKS_AT Beta 2026-02-01; CO_FOUNDER_OF Gamma 2025-03-01; WORKS_AT Acme 2024-05-01",
        )

    def test_a_name_nobody_carries_is_unknown_and_unavailable_stays_for_a_real_outage(self):
        for entity in ("Person:Nobody Here", "Goal:No Such Goal"):
            out = self.ask_person(entity)
            self.assertEqual((out["status"], out["facts"], "graph" in out["skipped"]), ("UNKNOWN", [], False))
        out = gt.run("ask_sources", {**self.args, "entity": "Person:Pat Sample"}, {**self.people(), "client": None})
        self.assertEqual(out["skipped"].get("graph"), "unavailable")

    def test_a_graph_link_carries_its_evidence_day(self):
        out = gt.run("ask_sources", {**self.args, "entity": "Tool:concord"}, self.st())
        links = [f["value"] for f in out["facts"] if f["source"] == "graph"]
        self.assertIn("confirmed repo:docs/concord-oracle.md 2026-11-30", links)

    def test_an_inferred_graph_edge_is_derived_and_the_status_is_shown_once(self):
        client, store = Counting(), gi.MemoryStore()
        edge = {
            "type": "DEPENDS_ON",
            "src": "Tool:concord",
            "dst": "Tool:concord",
            "ws": "Personal",
            "evidence_at": "2026-11-30",
            "basis": "inferred",
            "ref": "repo:docs/concord-oracle.md",
        }
        gi.apply(
            client,
            store,
            gt.NS_BUILD,
            [{"kind": "Ticket", "key": "LIFE-9001", "status": "Done"}, {"kind": "Tool", "slug": "concord"}],
            [edge],
            T0,
        )
        out = gt.run("ask_sources", {**self.args, "entity": "Tool:concord"}, {**self.st(), **state(client, store)})
        edges = [f for f in out["facts"] if f["source"] == "graph" and f.get("basis")]
        self.assertEqual([(f["basis"], f["authority"]) for f in edges], [("inferred", "derived")])
        out = gt.run("ask_sources", {**self.args, "ticket": "LIFE-9001"}, self.st())
        self.assertEqual(len([f for f in out["facts"] if f["subject"] == "status LIFE-9001"]), 1)

    def natural(self, question, **over):
        return gt.run("ask_sources", {"question": question, "_client": "mac-claude-code"}, self.st(**over))

    def test_an_untargeted_question_searches_current_canon_and_returns_its_revision(self):
        class Search:
            def search(self, question):
                return {
                    "facts": [{"subject": "Fixture A — Access", "value": "Records must not be retained."}],
                    "freshness": "fresh",
                    "revision": {"page": "Fixture A", "last_edited_time": "2026-12-26T00:00:00+00:00"},
                }

        out = self.natural("sample request alpha", canon_search=Search(), honcho=lambda _q: {"items": []})
        self.assertIn("notion", out["used"])
        self.assertEqual(out["facts"][0]["cite"]["last_edited_time"], "2026-12-26T00:00:00+00:00")

    def test_a_canonical_rule_overrides_an_opposing_memory_and_no_match_is_unknown(self):
        class Search:
            def __init__(self, matched):
                self.matched = matched

            def search(self, question):
                if not self.matched:
                    return {"facts": [], "freshness": "fresh", "revision": {"pages": []}}
                return {
                    "facts": [{"subject": "Fixture A — Retention", "value": "Records must not be retained."}],
                    "freshness": "fresh",
                    "revision": {"page": "Fixture A", "last_edited_time": "2026-12-26T00:00:00+00:00"},
                }

        recall = lambda _q: {"items": [{"id": "sample", "text": "records may be retained"}]}
        out = self.natural("sample request beta", canon_search=Search(True), honcho=recall)
        self.assertEqual([f["source"] for f in out["facts"]], ["notion"])
        self.assertEqual(out["conflicts"][0]["canonical_source"], "notion")
        unknown = self.natural("sample request gamma", canon_search=Search(False), honcho=lambda _q: {"items": []})
        self.assertEqual((unknown["status"], unknown["facts"]), ("UNKNOWN", []))

    def test_untargeted_canon_search_checks_the_live_source_read_grant(self):
        from tests.platform.mcp_access_fixture import build

        calls = []

        class Search:
            def search(self, question):
                calls.append(question)
                return {"facts": [], "freshness": "fresh", "revision": {"pages": []}}

        access = build(grants=lambda rows: [
            row for row in rows if not (row["principal"] == "mac-claude-code" and row["tool"] == "source_read")
        ])
        out = self.natural(
            "sample request delta", canon_search=Search(), access=access, honcho=lambda _q: {"items": []}
        )
        self.assertEqual(calls, [])
        self.assertEqual(out["skipped"].get("notion"), "denied")

    def test_a_natural_question_names_its_ticket_and_runs_under_the_manifest_skill(self):
        out = self.natural("what is the status of LIFE-9001 right now")
        self.assertIn("status LIFE-9001", [f["subject"] for f in out["facts"]])
        self.assertEqual(out["skill"], {"id": "context-discovery", "version": 1})
        self.assertNotIn(
            "skill", gt.run("ask_sources", {**self.args}, self.st())
        )  # an explicit target is not discovery

    def test_the_same_natural_question_again_shows_nothing_already_shown_and_a_targeted_call_still_answers(self):
        st = {"shown": {}}  # the service state is one dict for the process, so what was shown stays shown
        first = self.natural("what is the status of LIFE-9001 right now", **st)
        again = self.natural("what is the status of LIFE-9001 right now", **st)
        self.assertTrue(first["facts"])
        self.assertEqual([f["subject"] for f in again["facts"]], ["status LIFE-9001"])  # only the restated status
        self.assertEqual(again["dropped"]["repeat"], len(first["facts"]))
        for _ in range(2):  # a poll that names the ticket is never deduplicated
            self.assertTrue(gt.run("ask_sources", {**self.args, "ticket": "LIFE-9001"}, self.st())["facts"])

    def titled(self, question, rows, **over):

        calls = []
        find = lambda words: calls.append(words) or rows  # noqa: E731
        out = self.natural(question, jira_find=find, **over)
        return out, calls

    def test_a_title_names_its_ticket_close_titles_are_ambiguous_and_no_title_is_unknown(self):
        from tests.platform.test_jira_ticket import ROWS

        out, calls = self.titled("What is the status of the shared intelligence build?", ROWS)
        self.assertEqual(
            (out["plan"], "status LIFE-9001" in [f["subject"] for f in out["facts"]]),
            (["graph", "honcho", "jira"], False),
        )
        self.assertIn("status LIFE-1148", [f["subject"] for f in out["facts"]])
        self.assertEqual(calls, [["shared", "intelligence", "build"]])
        out, _ = self.titled("the Todoist build", ROWS, honcho=lambda recall: {"items": []})
        self.assertEqual(
            (out["status"], out["facts"], len(out["candidates"]), out["untrusted_text"]), ("AMBIGUOUS", [], 3, True)
        )
        out, _ = self.titled("the quarterly bonus plan", ROWS, honcho=lambda recall: {"items": []})
        self.assertEqual((out["status"], out["facts"]), ("UNKNOWN", []))
        out, calls = self.titled("what is the status of LIFE-9001", ROWS)
        self.assertEqual(calls, [])  # a key in the question needs no title search

    def test_a_title_search_needs_the_callers_own_grant_and_a_failing_search_is_no_match(self):
        from tests.platform.test_graph_canonical import access_without
        from tests.platform.test_jira_ticket import ROWS
        from lifeos.platform.jira import jira_ticket as jt

        none = {"honcho": lambda recall: {"items": []}}
        out, calls = self.titled(
            "the shared intelligence build", ROWS, access=access_without("jira_ticket", "revoked"), **none
        )
        self.assertEqual((calls, out["facts"]), ([], []))

        def down(_words):
            raise jt.TicketError("source_unavailable")

        self.assertEqual(
            self.natural("the shared intelligence build", jira_find=down, honcho=lambda recall: {"items": []})[
                "status"
            ],
            "UNKNOWN",
        )

    def test_a_repeated_question_shows_its_canonical_status_again_once_and_a_changed_status_is_new(self):
        st = {"shown": {}}
        first = self.natural("what is the status of LIFE-9001 right now", **st)
        again = self.natural("what is the status of LIFE-9001 right now", **st)
        status = [f for f in again["facts"] if f["subject"] == "status LIFE-9001"]
        self.assertEqual((len(status), again["restated"], len(again["facts"]) <= 3), (1, "status LIFE-9001", True))
        self.assertNotIn("restated", first)

    def test_at_most_three_cited_facts_come_back(self):
        out = gt.run("ask_sources", {**self.args, "entity": "Tool:concord", "ticket": "LIFE-9001"}, self.st())
        self.assertLessEqual(len(out["facts"]), 3)
        self.assertTrue(all(f["cite"] for f in out["facts"]))

    def test_two_targets_are_ambiguous_and_a_name_the_graph_does_not_hold_is_unknown(self):
        out = self.natural("does LIFE-9001 block LIFE-9002")
        self.assertEqual((out["status"], out["facts"]), ("AMBIGUOUS", []))
        out = self.natural("What do I owe Matt?", honcho=lambda recall: {"items": []})
        self.assertEqual((out["status"], out["facts"]), ("UNKNOWN", []))

    def test_a_name_that_is_both_a_person_and_a_company_is_ambiguous_and_one_kind_resolves(self):
        from unittest import mock

        def served(kinds):
            def fake(op, start, state, entity=None):
                if start.split(":", 1)[0] in kinds:
                    return {"related": []}
                raise gt.GraphError("not_found")

            return fake

        with mock.patch.object(gt, "_served", served(("Person", "Company"))):
            self.assertEqual(gt._discover_target("Who is Pat Lee?", {}, None, reader=True), (None, True))
        with mock.patch.object(gt, "_served", served(("Person",))):
            self.assertEqual(
                gt._discover_target("Who is Pat Lee?", {}, None, reader=True), ({"entity": "Person:Pat Lee"}, False)
            )

    def test_ticket_status_reads_memory_and_flags_its_conflict_with_jira(self):
        self.args.update(question="What is the status of LIFE-9001?", ticket="LIFE-9001")
        out = gt.run("ask_sources", self.args, self.st())
        self.assertEqual((out["plan"], out["conflicts"][-1]["derived_source"]), (["graph", "honcho", "jira"], "honcho"))
        self.assertEqual([f["value"] for f in out["facts"] if f["subject"] == "status LIFE-9001"], ["In Progress"])
        self.assertTrue(
            all(
                f["cite"].get("commit_sha") or f["cite"].get("fetched_at")
                for f in out["facts"]
                if isinstance(f.get("cite"), dict)
            )
        )
        honcho = gt._asked("honcho", self.args, self.st(), T0)
        self.assertTrue(honcho["provenance"]["fetched_at"])

    def test_a_source_the_caller_holds_no_grant_for_is_named_and_gives_nothing(self):
        import json as _json

        doc = _json.loads((ROOT / "lifeos/platform/mcp_access.json").read_text())
        doc["grants"] = [
            g for g in doc["grants"] if not (g["principal"] == "mac-claude-code" and g["tool"] == "source_read")
        ]
        catalog = (ROOT / "lifeos/platform/capability_catalog.json").read_text()
        out = gt.run(
            "ask_sources",
            {**self.args, "github_path": "docs/concord-oracle.md"},
            self.st(mcp_access.load(_json.dumps(doc), catalog)),
        )
        self.assertEqual((out["status"], out["skipped"]), ("DEGRADED", {"github": "denied"}))
        self.assertEqual(self.lookups, [])  # the source was never called

    def test_a_source_that_is_down_is_named_and_nothing_at_all_is_unknown(self):
        out = gt.run("ask_sources", self.args, self.st(honcho=lambda recall: None, client=None))
        self.assertEqual(out["skipped"], {"graph": "unavailable", "honcho": "unavailable", "github": "no_target"})
        self.assertEqual((out["status"], out["facts"]), ("DEGRADED", []))
        none = gt.run(
            "ask_sources",
            {"question": "What is the plan for hello?", "_client": "mac-claude-code"},
            self.st(honcho=lambda r: {"items": []}, lookup=lambda t: None),
        )
        self.assertIn(none["status"], ("UNKNOWN", "DEGRADED"))
        self.assertEqual(none["facts"], [])

    def test_bad_input_and_the_wrong_workspace_are_refused_before_any_source_is_asked(self):
        for bad in (
            {"question": "hi"},
            {**self.args, "github_path": "../secret"},
            {**self.args, "notion_page": "not-an-id"},
            {**self.args, "entity": "Agent:" + "x" * 90},
            {**self.args, "ticket": "MEJ-1"},
            {**self.args, "workspace": "Bytalos"},
        ):
            with self.assertRaises(gt.GraphError, msg=bad) as caught:
                gt.run("ask_sources", bad, self.st())
            self.assertEqual(caught.exception.reason, "invalid_argument")
        self.assertEqual(self.lookups, [])

    def test_a_caller_with_no_verified_identity_is_denied_every_source(self):
        out = gt.run("ask_sources", {"question": self.args["question"], "entity": "LIFE-9001"}, self.st())
        self.assertEqual((out["status"], out["facts"]), ("denied", []))


class _UntracedWork(unittest.TestCase):
    """check=untraced_work: active tickets with no requirement evidence in the graph; absence of evidence, never a verdict or an invented goal."""

    def setUp(self):
        tickets = [
            ("LIFE-1", "In Progress"),
            ("LIFE-2", "Agent Go"),
            ("LIFE-3", "In Progress"),
            ("LIFE-4", "Done"),
            ("LIFE-5", "Human UAT"),
            ("LIFE-6", "To Do"),
        ]
        nodes = [{"kind": "Ticket", "key": k, "status": s} for k, s in tickets]
        nodes += [
            {"kind": "Requirement", "id": "REQ-7", "status": "approved"},
            {"kind": "Requirement", "id": "REQ-8", "status": "retired"},
            {"kind": "Workspace", "slug": "personal"},
        ]
        edges = [
            {"type": "IMPLEMENTS", "src": "Ticket:LIFE-1", "dst": "Requirement:REQ-7"},
            {"type": "CHILD_OF", "src": "Ticket:LIFE-3", "dst": "Ticket:LIFE-1"},
            {"type": "IMPLEMENTS", "src": "Ticket:LIFE-5", "dst": "Requirement:REQ-8"},
        ]
        self.client, self.store = Counting(), gi.MemoryStore()
        gi.apply(self.client, self.store, gt.NS_BUILD, nodes, edges, T0)

    def run_check(self, **over):
        st = {
            **state(self.client, self.store),
            "access": mcp_access.load(),
            "honcho": lambda r: {"items": []},
            "lookup": lambda t: None,
            "jira_read": lambda k: {"status": "x"},
        }
        return gt.run(
            "ask_sources",
            {
                "question": "Which active work has no requirement behind it?",
                "check": "untraced_work",
                "_client": "mac-claude-code",
                **over,
            },
            st,
        )

    def test_active_tickets_with_no_requirement_on_them_or_above_them_are_listed_and_nothing_else(self):
        out = self.run_check()
        facts = {f["subject"]: f["value"] for f in out["facts"]}
        self.assertEqual(
            sorted(k for k in facts if k.startswith("no requirement evidence")),
            [
                "no requirement evidence LIFE-2",
                "no requirement evidence LIFE-5",
            ],  # 5 only implements a retired requirement
        )
        self.assertEqual(
            facts["untraced active tickets"], "2 of 4"
        )  # 1 and 3 are traced (3 through its parent); 4 and 6 are not active
        self.assertEqual((out["used"], out["plan"], out["skipped"], out["status"]), (["graph"], ["graph"], {}, "OK"))
        self.assertTrue(all(f["authority"] == "derived" and f["cite"] for f in out["facts"]))

    def test_an_unknown_check_is_refused_and_an_unserved_graph_says_so_instead_of_listing(self):
        with self.assertRaises(gt.GraphError) as caught:
            self.run_check(check="what_is_wrong")
        self.assertEqual(caught.exception.reason, "invalid_argument")
        out = gt.run(
            "ask_sources",
            {
                "question": "Which active work has no requirement behind it?",
                "check": "untraced_work",
                "_client": "mac-claude-code",
            },
            {**state(self.client, self.store), "client": None, "access": mcp_access.load()},
        )
        self.assertEqual((out["facts"], out["skipped"].get("graph")), ([], "unavailable"))


class _Unserved(unittest.TestCase):
    def refused(self, client, store, reason, when=T0 + timedelta(hours=1)):
        with self.assertRaises(gt.GraphError) as caught:
            ask("graph_blockers_of", {"ticket": "LIFE-9002"}, client, store, when=when)
        self.assertEqual(caught.exception.reason, reason)

    def test_building_stale_mismatched_cross_tenant_and_unreadable_states_are_never_answered_from(self):
        client, store = loaded()
        self.refused(client, store, "stale_source", when=T0 + timedelta(hours=25))
        client, store = loaded()
        store.begin(gt.NS_BUILD, T0 + timedelta(hours=2))  # a newer run is still building
        self.refused(client, store, "source_unavailable", when=T0 + timedelta(hours=2, minutes=1))
        client, store = loaded()
        client.nodes["Ticket:LIFE-9004"] = {
            **client.nodes["Ticket:LIFE-9004"],
            "status": "Cancelled",
        }  # changed behind the checkpoint
        self.refused(client, store, "source_unavailable")
        client, store = loaded()
        client.foreign = 1  # a record that is not this namespace's
        self.refused(client, store, "source_unavailable")
        client, store = loaded()
        store.rows.clear()  # no checkpoint at all
        self.refused(client, store, "source_unavailable")

        class Broken:
            def latest(self, ns):
                raise OSError("down")

        self.refused(client, Broken(), "source_unavailable")
        with self.assertRaises(gt.GraphError):
            gt.run("graph_blockers_of", {"ticket": "LIFE-9002"}, {"switch": lambda: True})  # nothing wired: unavailable


class _Wiring(unittest.TestCase):
    def test_the_one_store_is_aura_and_the_old_checkpoint_names_wire_nothing(self):
        names = ("URI", "USERNAME", "PASSWORD")
        wired = {"client": None, "store": None}
        gt.wire({f"NEO4J_AURA_FREE_{n}": "neo4j+s://abcd1234.databases.neo4j.io" for n in names}, wired)
        self.assertIsInstance(wired["store"], gi.AuraStore)
        old = {"client": None, "store": None}
        gt.wire({f"CKPT_DB_{n}": "x" for n in ("HOST", "NAME", "USER", "PASSWORD")}, old)
        self.assertIsNone(old["store"])

    def test_the_vendored_driver_imports_alone_and_is_the_pinned_version(self):
        done = subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                "import sys; sys.path.insert(0, 'deploy/buzz-mcp/vendor'); import pymysql; print('.'.join(map(str, pymysql.VERSION[:3])), pymysql.__file__)",
            ],
            capture_output=True,
            text=True,
            cwd=ROOT,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        version, path = done.stdout.split(" ", 1)
        self.assertEqual(version, "1.1.1")
        self.assertIn("deploy/buzz-mcp/vendor/pymysql", path)
        pinned = (ROOT / "requirements.txt").read_text()
        self.assertIn("PyMySQL==1.1.1", pinned)


if __name__ == "__main__":
    unittest.main()
