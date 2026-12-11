"""The five fixed graph questions against canonical truth, on the shape of the original acceptance cases.

The cases are a four-ticket dependency chain (the 283, 282, 281, 280 chain), two requirements that list 26 and 28 tickets (the 85 and 7 cases) and four
tickets each delivered by one merged pull request. One set of fabricated Jira, GitHub and requirement replies is the canonical truth. Each question is
answered three ways from that same revision and the answers must agree: an independent oracle that reads only the raw replies, the graph route (a graph
loaded with every record, as the original graph held them) and the canonical route (a graph that holds no routine record, so the sources answer).
Fixture proof only: current production answers may differ from the historical counts because the sources changed."""

from datetime import datetime, timedelta
import re
import unittest

from lifeos.platform.gate import mcp_access
from lifeos.platform.graph import graph_canonical as canon, graph_index as gi, graph_sources as src, graph_tools as gt
from tests.platform.test_graph_real import FakeJira, blocks, issue, page, pr

T0 = datetime(2026, 12, 4, 12, 0, 0)
GOOD = "mac-claude-code"
REPO = "jimmarkunas/life-os-v7"

CHAIN = (280, 281, 282, 283)  # 280 blocks 281 blocks 282 blocks 283
REQ85 = [373, 1105, 1002] + list(range(3000, 3023))  # 26 tickets
REQ7 = [721, 1002, 282] + list(range(3100, 3125))  # 28 tickets; 1002 is on both, and 282 sits in the chain
PULLS = {842: 373, 1802: 1105, 1595: 1002, 1239: 721}
EVERY = sorted({*CHAIN, *REQ85, *REQ7, 284})


def key(n):
    return f"LIFE-{n}"


def issues():
    out = []
    for n in EVERY:
        links = []
        if n in CHAIN:
            at = CHAIN.index(n)
            if at + 1 < len(CHAIN):
                links.append(blocks(outward=key(CHAIN[at + 1])))
            if at:
                links.append(blocks(inward=key(CHAIN[at - 1])))
        out.append(issue(key(n), "Done", links))
    return out


ROWS = [page(85, "Approved", ", ".join(map(key, REQ85))), page(7, "Approved", ", ".join(map(key, REQ7)))]
PULL_PAGE = [pr(number, f"[{key(ticket)}] change", "closed", True) for number, ticket in PULLS.items()]


def fetch(url, headers):
    return 200, None, (PULL_PAGE if "page=1" in url else [])


def query(source_id, body):
    return {"results": ROWS, "has_more": False}


class Oracle:
    """Canonical truth read straight from the raw replies, without the loader or the graph code."""

    def __init__(self):
        self.blockers = {}  # ticket -> the tickets that block it
        for item in issues():
            for link in item["fields"]["issuelinks"]:
                if "outwardIssue" in link:  # this ticket blocks the outward one
                    self.blockers.setdefault(link["outwardIssue"]["key"], set()).add(item["key"])
                else:
                    self.blockers.setdefault(item["key"], set()).add(link["inwardIssue"]["key"])
        self.listed = {}  # requirement -> tickets
        for row in ROWS:
            number = row["properties"]["Requirement ID"]["unique_id"]["number"]
            text = row["properties"]["LIFE keys"]["rich_text"][0]["plain_text"]
            self.listed[f"REQ-{number}"] = sorted(re.findall(r"LIFE-\d+", text))
        self.pulls = {}
        for item in PULL_PAGE:
            self.pulls.setdefault(re.match(r"\[(LIFE-\d+)\]", item["title"]).group(1), []).append(
                (f"{REPO}#{item['number']}", "merged")
            )

    def blockers_of(self, ticket):
        return sorted(self.blockers.get(ticket, ()))

    def chain(self, ticket):
        seen, out, level, depth = {ticket}, [], [ticket], 0
        while level:
            depth += 1
            nxt = []
            for here in sorted(level):
                for blocker in sorted(self.blockers.get(here, ())):
                    if blocker not in seen:
                        seen.add(blocker)
                        nxt.append(blocker)
                        out.append((blocker, depth))
            level = nxt
        return sorted(out)

    def tickets_for(self, requirement):
        return sorted((t, "Done", tuple(p for p, _ in self.pulls.get(t, ()))) for t in self.listed[requirement])

    def requirements_for(self, ticket):
        direct = sorted(r for r, tickets in self.listed.items() if ticket in tickets)
        risk = {}
        blocks_map = {}
        for blocked, by in self.blockers.items():
            for b in by:
                blocks_map.setdefault(b, set()).add(blocked)
        seen, level, depth = {ticket}, [ticket], 0
        while level:
            depth += 1
            nxt = []
            for here in sorted(level):
                for blocked in sorted(blocks_map.get(here, ())):
                    if blocked not in seen:
                        seen.add(blocked)
                        nxt.append(blocked)
                        for r, tickets in self.listed.items():
                            if blocked in tickets and r not in direct and r not in risk:
                                risk[r] = (r, blocked, depth)
            level = nxt
        return direct, sorted(risk.values(), key=lambda x: (x[2], x[0]))

    def delivered_by(self, ticket):
        return sorted(self.pulls.get(ticket, ()))


def full_graph():
    """The graph as the original acceptance held it: every record of the one revision."""
    nodes, edges, _ = src.real_records(FakeJira(issues()), lambda n: PULL_PAGE if n == 1 else [], ROWS, receipts=False)
    client, store = gi.MemoryClient(), gi.MemoryStore()
    gi.apply(client, store, gt.NS_BUILD, nodes, edges, T0)
    return client, store


def sources_only():
    """A graph that holds no routine record: the five questions are answered from the sources."""
    client, store = gi.MemoryClient(), gi.MemoryStore()
    gi.apply(client, store, gt.NS_BUILD, [{"kind": "Agent", "slug": "agent-a"}], [], T0)
    return client, store


def jira_read(ticket):
    return {"status": "Done", "blocked_by": sorted(Oracle().blockers.get(ticket, ()))}


def ask(op, args, route):
    client, store = full_graph() if route == "graph" else sources_only()
    state = {
        "client": client,
        "store": store,
        "now": lambda: T0 + timedelta(hours=1),
        "switch": lambda: True,
        "access": mcp_access.load(),
        "jira_read": jira_read,
        "canonical_records": canon.builder(FakeJira(issues()), query, "src", fetch),
    }
    return gt.run(op, {**args, "_client": GOOD}, state)


def normal(op, out):
    if op == "graph_blockers_of":
        return sorted(b["key"] for b in out["blockers"])
    if op == "graph_dependency_chain":
        return sorted((c["key"], c["depth"]) for c in out["chain"])
    if op == "graph_tickets_for_requirement":
        return sorted((t["key"], t["status"], tuple(sorted(t["pull_requests"]))) for t in out["tickets"])
    if op == "graph_requirements_for_ticket":
        return sorted(r["key"] for r in out["implements"]), [
            (r["key"], r["through"], r["depth"]) for r in out["at_risk"]
        ]
    return sorted((p["key"], p["state"]) for p in out["pull_requests"])


class FiveQuestions(unittest.TestCase):
    truth = Oracle()

    def agree(self, op, args, expected):
        got = {}
        for route in ("graph", "canonical"):
            out = ask(op, args, route)
            got[route] = normal(op, out)
            self.assertEqual(
                bool(out.get("fallback")), route == "canonical", (op, route)
            )  # the route taken is the one named
            self.assertTrue(out["provenance"]["fetched_at"])
        self.assertEqual(got["graph"], expected, (op, "graph"))
        self.assertEqual(got["canonical"], expected, (op, "canonical"))

    def test_blockers_of_each_ticket_in_the_chain(self):
        for n, blocker in ((283, [key(282)]), (282, [key(281)]), (281, [key(280)]), (280, [])):
            self.assertEqual(self.truth.blockers_of(key(n)), blocker)
            self.agree("graph_blockers_of", {"ticket": key(n)}, blocker)

    def test_the_whole_dependency_chain_with_depths(self):
        expected = [(key(282), 1), (key(281), 2), (key(280), 3)]
        self.assertEqual(self.truth.chain(key(283)), sorted(expected))
        self.agree("graph_dependency_chain", {"ticket": key(283)}, sorted(expected))
        self.agree("graph_dependency_chain", {"ticket": key(284)}, [])  # a ticket outside the chain has none

    def test_the_tickets_of_each_requirement_with_their_pull_requests(self):
        for requirement, count in (("REQ-85", 26), ("REQ-7", 28)):
            expected = self.truth.tickets_for(requirement)
            self.assertEqual(len(expected), count)
            self.agree("graph_tickets_for_requirement", {"requirement": requirement}, expected)
        merged = {t: p for t, _s, p in self.truth.tickets_for("REQ-85") if p}
        self.assertEqual(merged[key(373)], (f"{REPO}#842",))  # the named pull requests ride on their tickets

    def test_the_requirements_of_a_ticket_and_those_put_at_risk_through_the_tickets_it_blocks(self):
        for ticket in (key(1002), key(280), key(281), key(283), key(373)):
            direct, risk = self.truth.requirements_for(ticket)
            self.agree("graph_requirements_for_ticket", {"ticket": ticket}, (direct, risk))
        self.assertEqual(
            self.truth.requirements_for(key(280))[1], [("REQ-7", key(282), 2)]
        )  # at risk through 282, two hops on

    def test_the_pull_requests_that_deliver_each_ticket(self):
        for number, ticket in PULLS.items():
            expected = [(f"{REPO}#{number}", "merged")]
            self.assertEqual(self.truth.delivered_by(key(ticket)), expected)
            self.agree("graph_delivered_by", {"ticket": key(ticket)}, expected)
        self.agree("graph_delivered_by", {"ticket": key(284)}, [])  # a genuine empty answer


class SourceChanged(unittest.TestCase):
    def test_a_source_that_changed_changes_the_answer_and_both_routes_follow_the_new_revision_not_the_old_count(self):
        global ROWS
        old = ROWS
        try:
            ROWS = [
                page(85, "Approved", ", ".join(map(key, REQ85[:-1]))),
                page(7, "Approved", ", ".join(map(key, REQ7))),
            ]
            truth = Oracle()
            self.assertEqual(len(truth.tickets_for("REQ-85")), 25)
            for route in ("graph", "canonical"):
                got = normal(
                    "graph_tickets_for_requirement",
                    ask("graph_tickets_for_requirement", {"requirement": "REQ-85"}, route),
                )
                self.assertEqual(got, truth.tickets_for("REQ-85"), route)
        finally:
            ROWS = old


if __name__ == "__main__":
    unittest.main()
