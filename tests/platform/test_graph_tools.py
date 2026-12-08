"""The governed graph questions: they answer only from a published, fresh checkpoint, with the switch on and a plain key,
and refuse everything else before the graph is read. Fabricated records and fake clients only."""

import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from lifeos.platform import graph_index as gi, graph_tools as gt, mcp_access, window_assertion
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


def state(client, store, when=T0 + timedelta(hours=1), on=True):
    return {"client": client, "store": store, "now": lambda: when, "switch": lambda: on}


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


class Namespaces(unittest.TestCase):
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


class Related(unittest.TestCase):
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


class Cases(unittest.TestCase):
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


class Refusals(unittest.TestCase):
    def setUp(self):
        self.client, self.store = loaded()

    def refused(self, op, args, reason, **kw):
        Counting.reads = 0
        with self.assertRaises(gt.GraphError) as caught:
            ask(op, args, self.client, self.store, **kw)
        self.assertEqual(caught.exception.reason, reason, (op, args))
        self.assertEqual(Counting.reads, 0, "the graph must not be read")

    def test_switch_off_malformed_cypher_and_wrong_workspace_are_refused_with_zero_reads(self):
        self.refused("graph_blockers_of", {"ticket": "LIFE-9002"}, "operation_disabled", on=False)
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

    def test_the_switch_file_reads_on_and_a_missing_or_broken_file_is_off(self):
        self.assertEqual(json.loads((ROOT / "lifeos/platform/graph_switch.json").read_text()), {"enabled": True})
        self.assertTrue(gt.enabled())
        with tempfile.TemporaryDirectory() as folder:
            on, broken = Path(folder, "on.json"), Path(folder, "broken.json")
            on.write_text('{"enabled": true}')
            broken.write_text("{")
            self.assertEqual(
                (gt.enabled(on), gt.enabled(broken), gt.enabled(Path(folder, "none.json"))), (True, False, False)
            )
            on.write_text('{"enabled": "yes"}')
            self.assertFalse(gt.enabled(on))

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
    "muse-chat",
    "duet-chat",
    "codex",
)
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)


def gate(access, client, tenant, op, action="read", now=NOW):
    receipts = []
    out = mcp_access.call(access, client, tenant, op, action, "buzz", "buzz", lambda: "ran", receipts.append, now)
    return out, receipts


class Activation(unittest.TestCase):
    """The nine memory clients hold the five Personal read grants, each for at most 90 days; nobody else does."""

    def setUp(self):
        self.access = mcp_access.load()
        self.clients = {c["id"]: c for c in self.access.clients}

    def test_exactly_the_nine_clients_hold_the_six_personal_read_grants_for_at_most_ninety_days(self):
        grants = [
            g for g in self.access.grants if g.tool in OPS and g.principal != "council-auditor"
        ]  # the Council Auditor is pinned by its own test
        self.assertEqual(sorted({g.principal for g in grants}), sorted(NINE))
        self.assertEqual(len(grants), 63)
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


class AskSources(unittest.TestCase):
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
            "honcho": lambda recall: {"items": [{"id": "m1", "text": "Jim prefers handoffs on Buzz"}]},
            "lookup": lookup,
        }
        return {**base, **over}

    def test_a_graph_link_carries_its_evidence_day(self):
        out = gt.run("ask_sources", {**self.args, "entity": "Tool:concord"}, self.st())
        links = [f["value"] for f in out["facts"] if f["source"] == "graph"]
        self.assertIn("confirmed repo:docs/concord-oracle.md 2026-11-30", links)

    def test_every_source_answers_and_canonical_wins_over_the_stale_graph_status(self):
        out = gt.run(
            "ask_sources", {**self.args, "github_path": "docs/concord-oracle.md", "ticket": "LIFE-9001"}, self.st()
        )
        self.assertEqual(out["plan"], ["graph", "honcho", "github", "jira"])
        self.assertEqual(out["status"], "OK")
        self.assertEqual(
            out["conflicts"], [{"subject": "status LIFE-9001", "derived_source": "graph", "canonical_source": "jira"}]
        )
        self.assertEqual([f["value"] for f in out["facts"] if f["subject"] == "status LIFE-9001"], ["In Progress"])
        self.assertTrue(all(f["cite"] and f["source"] for f in out["facts"]))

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
        out = gt.run("ask_sources", self.args, self.st(honcho=lambda recall: None, switch=lambda: False))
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


class UntracedWork(unittest.TestCase):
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
            {**state(self.client, self.store), "switch": lambda: False, "access": mcp_access.load()},
        )
        self.assertEqual((out["facts"], out["skipped"].get("graph")), ([], "unavailable"))


class EligibleOwner(unittest.TestCase):
    """check=eligible_owner: the graph finds candidates, the live grant file decides who may be routed, Concord's claims say who is free."""

    def setUp(self):
        window_assertion.forget_all()
        clock = window_assertion.clock
        window_assertion.clock = lambda: 1_800_000_000
        self.addCleanup(setattr, window_assertion, "clock", clock)
        prov = {
            "ws": "Personal",
            "evidence_at": "2026-11-30",
            "basis": "confirmed",
            "ref": "repo:lifeos/platform/mcp_access.json",
        }
        nodes = [{"kind": "Tool", "slug": "memory_recall"}, {"kind": "Workspace", "slug": "personal"}] + [
            {"kind": "Agent", "slug": a} for a in ("mac-claude-code", "codex", "ghost-agent")
        ]
        edges = [
            {"type": "USES", "src": f"Agent:{a}", "dst": "Tool:memory_recall", **prov}
            for a in ("mac-claude-code", "codex", "ghost-agent")
        ]
        self.client, self.store = Counting(), gi.MemoryStore()
        gi.apply(self.client, self.store, gt.NS_BUILD, nodes, edges, T0)

    def ask(self, caller="mac-claude-code", access=None, claims=None, attest=None, **over):
        st = {
            **state(self.client, self.store),
            "access": access or mcp_access.load(),
            "claims": claims,
            "attest": attest,
        }
        args = {
            "question": "Who can be routed memory recall?",
            "check": "eligible_owner",
            "entity": "Tool:memory_recall",
            "_client": caller,
            **over,
        }
        return gt.run("ask_sources", args, st)

    def test_grants_are_checked_live_and_an_agent_the_graph_lists_without_a_grant_is_not_eligible(self):
        out = self.ask()
        grants = {c["agent"]: c["grant"] for c in out["candidates"]}
        self.assertEqual(grants, {"codex": "live", "ghost-agent": "none", "mac-claude-code": "live"})
        self.assertEqual((out["eligible"], out["route"]), ([], []))  # a live grant alone is a candidate, never eligible
        self.assertEqual(
            (out["status"], out["claims"], out["skipped"]), ("DEGRADED", "unknown", {"claims": "unknown"})
        )  # the caller holds agent_status (Dec 2 2026), so claims are asked for; none are wired here
        raw = json.loads(mcp_access.FILE.read_text())
        raw["grants"] = [g for g in raw["grants"] if (g["principal"], g["tool"]) != ("mac-claude-code", "agent_status")]
        out = self.ask(access=mcp_access.load(json.dumps(raw)))
        self.assertEqual((out["claims"], out["skipped"]), ("denied", {"claims": "denied"}))  # no agent_status grant

    def test_a_write_grant_counts_as_holding_the_tool(self):
        """routing asks who holds the tool, not which verb: a dispatch tool is granted as a write"""
        self.assertTrue(
            gt._grant_live(
                mcp_access.load(), "claude-chat", "agent_dispatch", datetime(2026, 12, 1, tzinfo=timezone.utc)
            )
        )
        self.assertFalse(
            gt._grant_live(mcp_access.load(), "openclaw", "agent_dispatch", datetime(2026, 12, 1, tzinfo=timezone.utc))
        )

    def test_a_revoked_grant_removes_the_agent_even_though_the_graph_still_lists_it(self):
        doc = json.loads((ROOT / "lifeos/platform/mcp_access.json").read_text())
        for grant in doc["grants"]:
            if grant["principal"] == "codex" and grant["tool"] == "memory_recall":
                grant["revoked"] = True
        access = mcp_access.load(json.dumps(doc), (ROOT / "lifeos/platform/capability_catalog.json").read_text())
        free = {
            "agents": [{"agent": a, "claim": "", "online": True} for a in ("codex", "mac-claude-code", "ghost-agent")]
        }
        out = self.ask(access=access, claims=lambda a: free)
        self.assertEqual(out["eligible"], ["mac-claude-code"])
        self.assertEqual({c["agent"]: c["grant"] for c in out["candidates"]}["codex"], "none")

    def test_a_caller_with_the_claim_grant_gets_free_and_claimed_and_a_claimed_agent_is_not_routed(self):
        rows = {
            "agents": [
                {"agent": "codex", "claim": "LIFE-9 build", "online": True},
                {"agent": "mac-claude-code", "claim": "", "online": True},
            ]
        }
        out = self.ask(caller="claude", claims=lambda a: rows)
        claims = {c["agent"]: c["claim"] for c in out["candidates"]}
        self.assertEqual(claims, {"codex": "claimed", "ghost-agent": "unknown", "mac-claude-code": "free"})
        self.assertEqual(
            (out["eligible"], out["route"], out["status"], out["claims"]),
            (["mac-claude-code"], ["mac-claude-code"], "OK", "checked"),
        )

    def rows(self, **by):
        return {"agents": [{"agent": a, **v} for a, v in by.items()]}

    def test_only_a_live_grant_with_an_online_unclaimed_status_row_is_eligible_and_routed(self):
        free = {"claim": "", "online": True}
        cases = {
            "free": ({"codex": free, "mac-claude-code": free}, ["codex", "mac-claude-code"], "OK"),
            "busy": ({"codex": {**free, "claim": "x"}, "mac-claude-code": free}, ["mac-claude-code"], "OK"),
            "offline": ({"codex": {**free, "online": False}, "mac-claude-code": free}, ["mac-claude-code"], "OK"),
            "online not stated": ({"codex": {"claim": ""}, "mac-claude-code": free}, ["mac-claude-code"], "OK"),
            "everyone busy": (
                {"codex": {**free, "claim": "x"}, "mac-claude-code": {**free, "claim": "y"}},
                [],
                "UNKNOWN",
            ),
        }
        for name, (rows, eligible, status) in cases.items():
            out = self.ask(caller="claude", claims=lambda a, r=rows: self.rows(**r))
            self.assertEqual((out["eligible"], out["route"], out["status"]), (eligible, eligible, status), name)

    def test_a_missing_or_ambiguous_status_row_is_unknown_with_a_reason_never_eligible_never_ok(self):
        free = {"claim": "", "online": True}
        out = self.ask(caller="claude", claims=lambda a: self.rows(**{"mac-claude-code": free}))  # codex has no row
        claims = {c["agent"]: (c["claim"], c.get("reason")) for c in out["candidates"]}
        self.assertEqual(claims["codex"], ("unknown", "no_status_row_for_principal"))
        self.assertEqual(
            (out["eligible"], out["status"], out["skipped"]),
            (["mac-claude-code"], "DEGRADED", {"claims": "no_status_row_for_principal"}),
        )
        twice = {
            "agents": [{"agent": "codex", **free}, {"agent": "codex", **free}, {"agent": "mac-claude-code", **free}]
        }
        out = self.ask(caller="claude", claims=lambda a: twice)
        self.assertEqual({c["agent"]: c["claim"] for c in out["candidates"]}["codex"], "ambiguous")
        self.assertNotIn("codex", out["eligible"] + out["route"])

    def test_window_names_are_never_matched_to_principals_by_similarity(self):
        # the live status lists windows by their own names; a principal with only window rows is unknown, so nothing is routed
        windows = self.rows(**{"vsc-cc3": {"claim": "", "online": True}, "orca-cc1": {"claim": "", "online": True}})
        out = self.ask(caller="claude", claims=lambda a: windows)
        self.assertEqual((out["eligible"], out["route"], out["status"]), ([], [], "DEGRADED"))
        self.assertEqual({c["claim"] for c in out["candidates"] if c["grant"] == "live"}, {"unknown"})

    def test_a_denied_or_unreadable_claim_source_routes_nothing(self):
        raw = json.loads(mcp_access.FILE.read_text())
        raw["grants"] = [g for g in raw["grants"] if (g["principal"], g["tool"]) != ("mac-claude-code", "agent_status")]
        out = self.ask(access=mcp_access.load(json.dumps(raw)))
        self.assertEqual((out["eligible"], out["route"], out["status"], out["claims"]), ([], [], "DEGRADED", "denied"))

    def test_graph_relevance_is_not_a_grant_even_with_a_free_status_row(self):
        free = {"claim": "", "online": True}
        out = self.ask(
            caller="claude", claims=lambda a: self.rows(**{"ghost-agent": free, "codex": free, "mac-claude-code": free})
        )
        self.assertEqual({c["agent"]: c["grant"] for c in out["candidates"]}["ghost-agent"], "none")
        self.assertNotIn("ghost-agent", out["eligible"] + out["route"])

    # --- a window the Mac itself confirmed for the caller's credential (a signed claim, then the Mac's own process table) ---

    def sign_in(self, cred="mac-claude-code", pid=4242, n=1):
        token = f"lm1.{cred}." + "A" * 43
        message = {"jsonrpc": "2.0", "id": n, "method": "tools/call", "params": {"name": "buzz_read"}}
        claim = window_assertion.sign(
            token, cred, pid, "Fri_Dec_4_20:58:10_2026", 1_800_000_000, f"{pid + n:032x}", message
        )
        window_assertion.check(claim, token, cred, message)

    def mac(self, by_pid):
        """a fake Mac: {pid: window name and id}, or {pid: a refusal word}"""

        def attest(cred, pid, start):
            got = by_pid.get(pid, "no_window")
            if isinstance(got, str):
                return {"refused": got}
            return {
                "agent": got[0],
                "id": got[1],
                "surface": "vscode",
                "window_start": "Fri_Dec_4_20:00:00_2026",
                "concord": got[2] if len(got) > 2 else "-",
            }

        return attest

    def window_row(self, name="vsc-cc3", ident="61803", **over):
        return {"agent": name, "window": ident, "online": True, "ticket": "-", "state": "idle", "claim": "", **over}

    def test_a_verified_idle_window_with_no_claim_is_the_only_target_and_nothing_is_dispatched(self):
        self.sign_in()
        rows = {"agents": [self.window_row(), self.window_row("vsc-cc2", "63086", state="working")]}
        out = self.ask(caller="claude", claims=lambda a: rows, attest=self.mac({4242: ("vsc-cc3", "61803")}))
        self.assertEqual(out["targets"], [{"agent": "mac-claude-code", "window": "vsc-cc3", "id": "61803"}])
        self.assertEqual((out["eligible"], out["route"]), (["mac-claude-code"], ["vsc-cc3"]))
        mine = next(c for c in out["candidates"] if c["agent"] == "mac-claude-code")
        self.assertEqual((mine["claim"], mine["windows"][0]["state"]), ("free", "free"))
        self.assertNotIn("dispatch", json.dumps(out))  # the resolver reads; it never sends

    def test_a_shared_principal_counts_only_its_separately_verified_windows_and_never_another_windows_claim(self):
        self.sign_in(pid=4242)
        self.sign_in(pid=4343, n=2)
        rows = {
            "agents": [
                self.window_row("vsc-cc3", "61803", ticket="LIFE-9", state="working"),
                self.window_row("vsc-cc2", "63086"),
                self.window_row("vsc-cc1", "77440"),  # idle, but nobody verified it
            ]
        }
        attest = self.mac({4242: ("vsc-cc3", "61803"), 4343: ("vsc-cc2", "63086")})
        out = self.ask(caller="claude", claims=lambda a: rows, attest=attest)
        mine = next(c for c in out["candidates"] if c["agent"] == "mac-claude-code")
        self.assertEqual({w["window"]: w["state"] for w in mine["windows"]}, {"vsc-cc3": "busy", "vsc-cc2": "free"})
        self.assertEqual(
            out["route"], ["vsc-cc2"]
        )  # the busy window's claim is not the free window's, and vsc-cc1 is unverified

    def test_busy_offline_missing_or_ambiguous_windows_are_never_free(self):
        self.sign_in()
        attest = self.mac({4242: ("vsc-cc3", "61803")})
        cases = {
            "claimed": ([self.window_row(claim="LIFE-9 build")], "claimed"),
            "ticket": ([self.window_row(ticket="LIFE-9")], "claimed"),
            "working": ([self.window_row(state="working")], "claimed"),
            "offline": ([self.window_row(online=False)], "offline"),
            "no row": ([], "unknown"),
            "wrong id": (
                [self.window_row(ident="99999")],
                "unknown",
            ),  # a spoofed or reused name with another window id
            "two rows": ([self.window_row(), self.window_row()], "unknown"),
        }
        for name, (agents, claim) in cases.items():
            out = self.ask(caller="claude", claims=lambda a, r={"agents": agents}: r, attest=attest)
            mine = next(c for c in out["candidates"] if c["agent"] == "mac-claude-code")
            self.assertEqual((mine["claim"], out["route"], out["targets"]), (claim, [], []), name)

    def test_a_status_row_without_concords_claim_field_is_never_free_whatever_else_it_says(self):
        self.sign_in()
        attest = self.mac({4242: ("vsc-cc3", "61803")})
        mac_only = self.window_row()
        mac_only.pop("claim")  # what the Mac's own list gives for a window Concord does not list: no claim field at all
        for label, row in (
            ("omitted", mac_only),
            ("none", self.window_row(claim=None)),
            ("number", self.window_row(claim=0)),
            ("list", self.window_row(claim=[])),
        ):
            out = self.ask(caller="claude", claims=lambda a, r={"agents": [row]}: r, attest=attest)
            mine = next(c for c in out["candidates"] if c["agent"] == "mac-claude-code")
            self.assertEqual(
                (
                    mine["claim"],
                    mine.get("reason"),
                    mine["windows"][0]["state"],
                    out["route"],
                    out["targets"],
                    out["status"],
                ),
                ("unknown", "no_claim_evidence", "no_claim_evidence", [], [], "DEGRADED"),
                label,
            )
        out = self.ask(caller="claude", claims=lambda a: {"agents": [self.window_row()]}, attest=attest)
        self.assertEqual(out["route"], ["vsc-cc3"])  # with Concord's own empty claim it is free

    def test_the_real_status_shape_gives_a_claim_field_only_to_a_row_concord_itself_lists(self):
        from lifeos.platform import orchestrator

        class Mac:
            @staticmethod
            def sessions():
                row = {"surface": "vscode", "ticket": "-", "key": "-", "started": "x", "screen": "idle"}
                return {
                    "sessions": [{**row, "agent": "vsc-cc3", "id": "61803"}, {**row, "agent": "vsc-cc2", "id": "63086"}]
                }

        data = {"agents": [{"agent": "vsc-cc2", "id": "c-2", "online": False, "claim": ""}]}
        out = orchestrator._with_windows(data, {"_client": "mac-claude-code"}, {"mac": Mac})
        rows = {r["agent"]: r for r in out["agents"]}
        self.assertNotIn("claim", rows["vsc-cc3"])  # Mac only: no claim evidence of any kind
        self.assertEqual(rows["vsc-cc2"]["claim"], "")  # Concord's own empty claim survives the merge
        self.assertEqual(
            (
                gt._window_state("checked", out["agents"], "vsc-cc3", "61803"),
                gt._window_state("checked", out["agents"], "vsc-cc2", "63086"),
            ),
            ("no_claim_evidence", "free"),
        )

    # --- a window bound to its own per-session Concord agent id ---

    CID = "claude-code:1fa45d5b"

    def bound_rows(self, claim="", **mac):
        """a Mac-only live row for the window, and Concord's own id row for the id the window recorded"""
        live = self.window_row()
        live.pop("claim")
        live.update(mac)
        return {"agents": [live, {"agent": "", "id": self.CID, "online": True, "claim": claim, "last": ""}]}

    def test_a_window_bound_to_its_own_concord_id_is_free_only_when_concords_list_holds_nothing_for_that_id(self):
        self.sign_in()
        attest = self.mac({4242: ("vsc-cc3", "61803", self.CID)})
        out = self.ask(caller="claude", claims=lambda a: self.bound_rows(), attest=attest)
        self.assertEqual(out["targets"], [{"agent": "mac-claude-code", "window": "vsc-cc3", "id": "61803"}])
        self.assertEqual(
            (out["route"], out["status"]), (["vsc-cc3"], "DEGRADED")
        )  # the other principals remain unresolved, as they should
        for label, rows in (
            ("held", self.bound_rows(claim="LIFE-9")),
            ("ticketed", self.bound_rows(ticket="LIFE-9")),
            ("working", self.bound_rows(state="working")),
            ("offline", self.bound_rows(online=False)),
        ):
            out = self.ask(caller="claude", claims=lambda a, r=rows: r, attest=attest)
            self.assertEqual((out["route"], out["targets"]), ([], []), label)

    def test_an_idle_window_whose_concord_presence_expired_is_judged_by_the_registry_and_the_complete_active_list(self):
        self.sign_in()
        attest = self.mac({4242: ("vsc-cc3", "61803", self.CID)})
        live = self.bound_rows()["agents"][0]
        for label, registered, mac, want in (
            ("registered, holds nothing", [{"id": self.CID, "claim": ""}], {}, ("free", ["vsc-cc3"])),
            ("registered, holds a task", [{"id": self.CID, "claim": "LIFE-9"}], {}, ("claimed", [])),
            (
                "registered but the Mac says working",
                [{"id": self.CID, "claim": ""}],
                {"state": "working"},
                ("claimed", []),
            ),
            ("no active list, so no claim text", [{"id": self.CID}], {}, ("unknown", [])),
            ("never registered", [{"id": "codex:other", "claim": ""}], {}, ("unknown", [])),
            ("registered twice", [{"id": self.CID, "claim": ""}] * 2, {}, ("unknown", [])),
        ):
            rows = {"agents": [{**live, **mac}], "registered": registered}
            out = self.ask(caller="claude", claims=lambda a, r=rows: r, attest=attest)
            mine = next(c for c in out["candidates"] if c["agent"] == "mac-claude-code")
            self.assertEqual((mine["claim"], out["route"]), want, label)

    def test_the_concord_binding_is_never_guessed_missing_or_duplicate_ids_give_no_evidence(self):
        self.sign_in()
        for label, concord, rows in (
            ("not recorded", "-", self.bound_rows()),
            ("ambiguous", "ambiguous", self.bound_rows()),
            (
                "concord presence is away",
                self.CID,
                {"agents": [self.bound_rows()["agents"][0], {**self.bound_rows()["agents"][1], "online": False}]},
            ),
            ("no concord row for the id", self.CID, {"agents": [self.bound_rows()["agents"][0]]}),
            (
                "two concord rows",
                self.CID,
                {"agents": [*self.bound_rows()["agents"], {"agent": "", "id": self.CID, "claim": ""}]},
            ),
            (
                "no claim field on the id row",
                self.CID,
                {"agents": [self.bound_rows()["agents"][0], {"agent": "", "id": self.CID}]},
            ),
            (
                "the shared generic id",
                "-",
                {"agents": [self.bound_rows()["agents"][0], {"agent": "", "id": "codex", "claim": ""}]},
            ),
        ):
            out = self.ask(
                caller="claude", claims=lambda a, r=rows: r, attest=self.mac({4242: ("vsc-cc3", "61803", concord)})
            )
            mine = next(c for c in out["candidates"] if c["agent"] == "mac-claude-code")
            self.assertEqual(
                (mine["windows"][0]["state"], out["route"], out["targets"]), ("no_claim_evidence", [], []), label
            )

    def test_two_windows_of_one_principal_with_their_own_ids_are_judged_independently(self):
        self.sign_in(pid=4242)
        self.sign_in(pid=4343, n=2)
        other = "claude-code:2bb2bb22"
        rows = {
            "agents": [
                {**self.window_row("vsc-cc3", "61803"), "claim": None},
                {**self.window_row("vsc-cc2", "63086"), "claim": None},
                {"agent": "", "id": self.CID, "online": True, "claim": "LIFE-1150"},  # this window's id holds a task
                {"agent": "", "id": other, "online": True, "claim": ""},
            ]
        }
        for r in rows["agents"][:2]:
            r.pop("claim")
        attest = self.mac({4242: ("vsc-cc3", "61803", self.CID), 4343: ("vsc-cc2", "63086", other)})
        out = self.ask(caller="claude", claims=lambda a: rows, attest=attest)
        mine = next(c for c in out["candidates"] if c["agent"] == "mac-claude-code")
        self.assertEqual({w["window"]: w["state"] for w in mine["windows"]}, {"vsc-cc3": "busy", "vsc-cc2": "free"})
        self.assertEqual(out["route"], ["vsc-cc2"])

    def test_a_window_started_for_a_ticket_is_free_only_when_finished_and_its_concord_claim_is_empty(self):
        self.sign_in()
        attest = self.mac({4242: ("vsc-cc3", "61803", self.CID)})
        for label, mac, claim, want in (
            ("finished and no claim", {"ticket": "LIFE-9", "state": "finished"}, "", ["vsc-cc3"]),
            ("finished but Concord holds a task", {"ticket": "LIFE-9", "state": "finished"}, "LIFE-9", []),
            ("idle with a ticket may be mid-ticket", {"ticket": "LIFE-9", "state": "idle"}, "", []),
            ("still working", {"ticket": "LIFE-9", "state": "working"}, "", []),
            ("a ticketless window must be idle, not finished", {"ticket": "-", "state": "finished"}, "", []),
        ):
            out = self.ask(caller="claude", claims=lambda a, r=self.bound_rows(claim=claim, **mac): r, attest=attest)
            self.assertEqual(out["route"], want, label)

    def test_incomplete_or_failed_claim_evidence_is_not_free_for_a_verified_window_or_an_exact_name_row(self):
        self.sign_in()
        attest = self.mac({4242: ("vsc-cc3", "61803")})

        def failing(_a):
            raise OSError("concord down")

        out = self.ask(caller="claude", claims=failing, attest=attest)
        self.assertEqual((out["claims"], out["route"], out["targets"]), ("unknown", [], []))
        by_name = {
            "agents": [{"agent": "codex", "online": True, "ticket": "-"}]
        }  # an exact-name row with no claim field
        out = self.ask(caller="claude", claims=lambda a: by_name)
        codex = next(c for c in out["candidates"] if c["agent"] == "codex")
        self.assertEqual(
            (codex["claim"], codex["reason"], "codex" in out["route"]), ("unknown", "no_claim_evidence", False)
        )

    def test_an_unverified_session_is_unknown_with_the_macs_reason_and_is_never_eligible(self):
        for word in (
            "proxy_reused",
            "credential_mismatch",
            "no_window",
            "ambiguous_window",
            "proxy_gone",
            "attest_unavailable",
        ):
            window_assertion.forget_all()
            self.sign_in()  # a gone or reused client is forgotten once the Mac says so, so each word needs its own signed call
            out = self.ask(
                caller="claude", claims=lambda a: {"agents": [self.window_row()]}, attest=self.mac({4242: word})
            )
            mine = next(c for c in out["candidates"] if c["agent"] == "mac-claude-code")
            self.assertEqual(
                (mine["claim"], mine["reason"], out["route"], out["status"]),
                ("unknown", "session_unverified:" + word, [], "DEGRADED"),
                word,
            )

            def down(cred, pid, start):
                raise OSError("down")

        window_assertion.forget_all()
        self.sign_in()
        out = self.ask(caller="claude", claims=lambda a: {"agents": [self.window_row()]}, attest=down)
        self.assertEqual((out["route"], out["targets"]), ([], []))

    def test_a_window_verified_for_one_principal_never_counts_for_another_and_a_revoked_grant_removes_it(self):
        self.sign_in("mac-claude-code")
        rows = {"agents": [self.window_row()]}
        attest = self.mac({4242: ("vsc-cc3", "61803")})
        out = self.ask(caller="claude", claims=lambda a: rows, attest=attest)
        codex = next(c for c in out["candidates"] if c["agent"] == "codex")
        self.assertNotIn("windows", codex)  # no signed claim of its own
        self.assertEqual({t["agent"] for t in out["targets"]}, {"mac-claude-code"})
        doc = json.loads(mcp_access.FILE.read_text())
        for grant in doc["grants"]:
            if grant["principal"] == "mac-claude-code" and grant["tool"] == "memory_recall":
                grant["revoked"] = True
        access = mcp_access.load(json.dumps(doc), (ROOT / "lifeos/platform/capability_catalog.json").read_text())
        out = self.ask(caller="claude", access=access, claims=lambda a: rows, attest=attest)
        self.assertEqual((out["targets"], "mac-claude-code" in out["route"]), ([], False))

    def test_without_the_attest_path_or_a_claim_source_nothing_is_a_target_and_the_workspace_stays_personal(self):
        self.sign_in()
        rows = {"agents": [self.window_row()]}
        out = self.ask(caller="claude", claims=lambda a: rows)  # an older gateway wiring: no attest
        self.assertEqual((out["targets"], out["route"]), ([], []))
        out = self.ask(caller="claude", attest=self.mac({4242: ("vsc-cc3", "61803")}))  # no readable claims
        self.assertEqual((out["targets"], out["route"], out["claims"]), ([], [], "unknown"))
        with self.assertRaises(gt.GraphError):
            self.ask(caller="claude", workspace="Bytalos", claims=lambda a: rows)

    def test_an_unreadable_claim_source_is_unknown_never_free_and_bad_input_or_no_grant_is_refused(self):
        def down(_a):
            raise OSError("down")

        out = self.ask(caller="claude", claims=down)
        self.assertEqual((out["claims"], {c["claim"] for c in out["candidates"]}), ("unknown", {"unknown"}))
        with self.assertRaises(gt.GraphError):
            self.ask(entity="Agent:codex")
        self.assertEqual(self.ask(caller="nobody")["status"], "denied")


class Unserved(unittest.TestCase):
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


class Wiring(unittest.TestCase):
    def test_the_store_is_wired_only_when_all_four_names_are_present_and_no_client_is(self):
        full = {"CKPT_DB_HOST": "h", "CKPT_DB_NAME": "n", "CKPT_DB_USER": "u", "CKPT_DB_PASSWORD": "p"}
        wired = {"client": None, "store": None}
        gt.wire(full, wired)
        self.assertIsInstance(wired["store"], gi.CheckpointStore)
        self.assertIsNone(wired["client"])
        for missing in full:
            partial = {k: v for k, v in full.items() if k != missing}
            state_ = {"client": None, "store": None}
            gt.wire(partial, state_)
            self.assertIsNone(state_["store"], missing)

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
