"""With the routine records out of the graph, the ticket, pull request and requirement questions still answer from the sources that own them,
under the caller's own grants, and say unavailable or denied instead of empty. Fabricated sources only."""

from datetime import datetime, timedelta
import unittest

from lifeos.platform import graph_canonical as canon, graph_index as gi, graph_tools as gt, mcp_access
from tests.platform.test_graph_real import ISSUES, FakeJira, issue, page, pr

T0 = datetime(2026, 12, 4, 12, 0, 0)
GOOD = "mac-claude-code"


class Counting(FakeJira):
    reads = 0

    def get(self, path, params):
        type(self).reads += 1
        return super().get(path, params)


def graph_without_routine():
    client, store = gi.MemoryClient(), gi.MemoryStore()
    nodes = [{"kind": "Agent", "slug": "agent-a"}, {"kind": "Tool", "slug": "tool-a"}]
    link = {"type": "USES", "src": "Agent:agent-a", "dst": "Tool:tool-a", "ws": "Personal"}
    link.update(evidence_at="2026-12-04", basis="confirmed", ref="repo:docs/x.md")
    gi.apply(client, store, gi.NS_BUILD, nodes, [link], T0)
    return client, store


def sources(jira=None, rows=None, pulls=None):
    rows = [page(7, "Approved", "LIFE-1"), page(8, "Draft", "LIFE-2")] if rows is None else rows

    def query(source_id, body):
        return {"results": rows, "has_more": False}

    def fetch(url, headers):
        return 200, None, ([pr(10, "[LIFE-1] x", "closed", True)] if "page=1" in url and pulls is None else pulls or [])

    return jira or Counting(ISSUES), query, fetch


def state(build, clock=None):
    client, store = graph_without_routine()
    return {
        "client": client,
        "store": store,
        "now": lambda: T0 + timedelta(hours=1),
        "switch": lambda: True,
        "access": mcp_access.load(),
        "jira_read": lambda key: {"status": "Done", "blocked_by": []},
        "canonical_records": build,
    }


def build_from(jira=None, **kw):
    jira, query, fetch = sources(jira, **kw)
    return canon.builder(jira, query, "src", fetch)


def run(op, args, st, who=GOOD):
    return gt.run(op, {**args, "_client": who}, st)


class Answers(unittest.TestCase):
    def test_the_pull_requests_of_a_ticket_come_from_the_sources_with_provenance_though_the_graph_holds_no_ticket(self):
        out = run("graph_delivered_by", {"ticket": "LIFE-1"}, state(build_from()))
        self.assertEqual(out["pull_requests"], [{"key": "jimmarkunas/life-os-v7#10", "state": "merged"}])
        self.assertTrue(out["fallback"])
        self.assertEqual(out["provenance"]["source"], "jira+github+notion")
        self.assertTrue(out["provenance"]["fetched_at"])

    def test_the_two_requirement_link_questions_answer_both_ways(self):
        st = state(build_from())
        tickets = run("graph_tickets_for_requirement", {"requirement": "REQ-7"}, st)["tickets"]
        self.assertEqual([(t["key"], t["status"]) for t in tickets], [("LIFE-1", "Done")])
        implements = run("graph_requirements_for_ticket", {"ticket": "LIFE-1"}, st)["implements"]
        self.assertEqual([r["key"] for r in implements], ["REQ-7", "REQ-9"])

    def test_untraced_work_is_listed_from_the_sources_and_never_reported_as_zero_when_the_graph_holds_no_tickets(self):
        args = {
            "question": "Which active work has no requirement behind it?",
            "check": "untraced_work",
            "_client": GOOD,
        }
        active = Counting([issue("LIFE-1", "Done"), issue("LIFE-2", "Agent Go")])
        out = gt.run(
            "ask_sources",
            args,
            {
                **state(build_from(active, rows=[page(7, "Approved", "LIFE-1")])),
                "honcho": lambda r: {"items": []},
                "lookup": None,
            },
        )
        facts = {f["subject"]: f["value"] for f in out["facts"]}
        self.assertEqual(
            facts["untraced active tickets"], "1 of 1"
        )  # the one active ticket has no requirement naming it
        bare = {**state(None), "canonical_records": None, "honcho": lambda r: {"items": []}, "lookup": None}
        out = gt.run("ask_sources", args, bare)
        self.assertEqual(out["facts"], [])  # the graph has no tickets: unknown, not "0 of 0"

    def test_a_genuine_empty_answer_is_distinct_from_a_missing_key_and_from_an_unavailable_source(self):
        st = state(build_from())
        self.assertEqual(run("graph_delivered_by", {"ticket": "LIFE-2"}, st)["pull_requests"], [])
        with self.assertRaises(gt.GraphError) as missing:
            run("graph_delivered_by", {"ticket": "LIFE-999"}, st)
        self.assertEqual(missing.exception.reason, "not_found")

        def broken(*_):
            raise OSError("down")

        for build in (canon.builder(FakeJira(ISSUES), broken, "src", sources()[2]), None):
            with self.assertRaises(gt.GraphError) as caught:
                run("graph_delivered_by", {"ticket": "LIFE-1"}, state(build))
            self.assertEqual(caught.exception.reason, "source_unavailable")

    def test_a_caller_without_the_source_read_grant_is_denied_and_nothing_is_read(self):
        jira = Counting(ISSUES)
        Counting.reads = 0
        with self.assertRaises(gt.GraphError) as caught:
            run("graph_delivered_by", {"ticket": "LIFE-1"}, state(build_from(jira)), who="duet-chat")
        self.assertEqual(caught.exception.reason, "access_denied")
        self.assertEqual(Counting.reads, 0)

    def test_the_reads_are_bounded_one_read_of_each_source_per_window(self):
        Counting.reads = 0
        build = build_from(Counting(ISSUES))
        st = state(build)
        run("graph_delivered_by", {"ticket": "LIFE-1"}, st)
        first = Counting.reads
        run("graph_requirements_for_ticket", {"ticket": "LIFE-1"}, st)
        self.assertEqual(Counting.reads, first)

    def test_an_incomplete_requirement_read_is_unavailable_never_a_partial_answer(self):
        def partial(source_id, body):
            return {"results": [page(7, "Approved", "LIFE-1")], "has_more": True, "next_cursor": "more"}

        build = canon.builder(FakeJira(ISSUES), partial, "src", sources()[2])
        with self.assertRaises(gt.GraphError) as caught:
            run("graph_tickets_for_requirement", {"requirement": "REQ-7"}, state(build))
        self.assertEqual(caught.exception.reason, "source_unavailable")

    def test_blockers_keep_their_jira_fallback(self):
        out = gt.run(
            "graph_blockers_of",
            {"ticket": "LIFE-2", "_client": GOOD},
            {**state(None), "jira_read": lambda k: {"status": "x", "blocked_by": ["LIFE-1"]}},
        )
        self.assertEqual(out["blockers"], [{"key": "LIFE-1"}])


if __name__ == "__main__":
    unittest.main()
