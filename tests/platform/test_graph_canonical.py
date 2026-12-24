"""With the routine records out of the graph, the ticket, pull request and requirement questions still answer from the sources that own them,
under the caller's own grants, and say unavailable or denied instead of empty. Fabricated sources only."""

from datetime import datetime, timedelta
import json
from pathlib import Path
import threading
import unittest

from lifeos.platform.gate import mcp_access
from lifeos.platform.graph import graph_canonical as canon, graph_index as gi, graph_tools as gt
from tests.fakes.jira import FakeJira
from tests.platform.test_graph_real import ISSUES, issue, page, pr

ROOT = Path(__file__).resolve().parents[2]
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
        rows = [pr(10, "[LIFE-1] x", "closed", True)] if pulls is None else pulls
        if "/life-os-v8/" in url:
            rows = [pr(10, "LOS8-1: y", "closed", True), pr(4, "LOS8-2 z")]
        return 200, None, rows if "page=1" in url else []

    return jira or Counting(ISSUES), query, fetch


def state(build, clock=None):
    client, store = graph_without_routine()
    return {
        "client": client,
        "store": store,
        "now": lambda: T0 + timedelta(hours=1),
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

    def test_a_v8_ticket_answers_with_the_pull_requests_of_the_v8_repository(self):
        st = state(build_from(FakeJira([*ISSUES, issue("LOS8-1")])))
        out = run("graph_delivered_by", {"ticket": "LOS8-1"}, st)
        self.assertEqual(out["pull_requests"], [{"key": "jimmarkunas/life-os-v8#10", "state": "merged"}])
        same_number = run("graph_delivered_by", {"ticket": "LIFE-1"}, st)["pull_requests"]
        self.assertEqual(same_number, [{"key": "jimmarkunas/life-os-v7#10", "state": "merged"}])
        related = run("graph_related", {"entity": "LOS8-1"}, st)["related"]
        self.assertIn("Proof:jimmarkunas/life-os-v8#10", [r["node"] for r in related])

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

    def test_a_caller_without_the_jira_ticket_grant_is_denied_and_nothing_is_read(self):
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

    def test_a_slow_reload_answers_from_the_last_copy_and_a_failed_one_is_unavailable(self):
        jira, query, fetch = sources()
        gate, now, loads = threading.Event(), [0.0], []
        gate.set()

        def slow(source_id, body):
            loads.append(1)
            gate.wait(5)
            if len(loads) == 3:
                raise OSError("down")
            return query(source_id, body)

        build = canon.builder(jira, slow, "src", fetch, clock=lambda: now[0], wait=0.01)
        first = build()
        gate.clear()
        now[0] = 1000.0
        self.assertIs(build(), first)  # the reload is still running
        self.assertIs(build(), first)
        self.assertEqual(len(loads), 2)  # and every question shares it
        gate.set()
        build.start()[0].result(5)
        now[0] = 2000.0
        with self.assertRaises(OSError):
            build.start()[0].result(5)
        with self.assertRaises(OSError):  # no copy is left to answer from
            canon.builder(jira, lambda *_: (_ for _ in ()).throw(OSError("down")), "src", fetch)()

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


class FallbackCause(unittest.TestCase):
    """A fallback keeps its frozen `reason` and says in `cause` whether the graph was healthy and simply does not hold tickets, or could not be read."""

    def blockers(self, **over):
        st = {**state(None), "jira_read": lambda k: {"status": "x", "blocked_by": ["LIFE-1"]}, **over}
        return gt.run("graph_blockers_of", {"ticket": "LIFE-2", "_client": GOOD}, st)

    def test_a_healthy_graph_that_holds_no_ticket_falls_back_by_design_and_says_so(self):
        out = self.blockers()
        self.assertEqual((out["fallback"], out["reason"]), (True, "graph_unavailable"))  # the frozen field is unchanged
        self.assertEqual(out["cause"], "routine_record_not_stored")
        self.assertEqual(out["blockers"], [{"key": "LIFE-1"}])  # the canonical answer is the same

    def test_a_graph_that_cannot_be_read_or_is_stale_says_so_not_by_design(self):
        self.assertEqual(self.blockers(client=None)["cause"], "graph_not_served")
        self.assertEqual(self.blockers(now=lambda: T0 + timedelta(days=3))["cause"], "graph_stale")
        for out in (self.blockers(client=None), self.blockers(now=lambda: T0 + timedelta(days=3))):
            self.assertEqual((out["fallback"], out["reason"]), (True, "graph_unavailable"))

    def test_the_record_questions_name_the_same_design_cause_and_a_denied_caller_still_gets_nothing(self):
        out = run("graph_delivered_by", {"ticket": "LIFE-1"}, state(build_from()))
        self.assertEqual((out["reason"], out["cause"]), ("graph_unavailable", "routine_record_not_stored"))
        with self.assertRaises(gt.GraphError) as caught:
            gt.run(
                "graph_blockers_of",
                {"ticket": "LIFE-2", "_client": "duet-chat"},
                {**state(None), "jira_read": lambda k: {"blocked_by": []}},
            )
        self.assertNotEqual(caught.exception.reason, "")  # an error, never a fallback answer


def access_without(drop, how):
    """The real grant file with one of mac-claude-code's grants revoked or taken away."""
    doc = json.loads((ROOT / "lifeos/platform/mcp_access.json").read_text())
    kept = []
    for grant in doc["grants"]:
        if grant["principal"] == GOOD and grant["tool"] == drop:
            if how == "revoked":
                grant["revoked"] = True
            else:
                continue
        kept.append(grant)
    doc["grants"] = kept
    return mcp_access.load(json.dumps(doc), (ROOT / "lifeos/platform/capability_catalog.json").read_text())


class AskSourcesGrants(unittest.TestCase):
    """Both ask_sources paths that read the sources need the jira_ticket grant, live, before any read or cache and again after."""

    PATHS = (
        {"question": "Which active work has no requirement behind it?", "check": "untraced_work"},
        {"question": "Which pull requests and requirements relate to LIFE-1?", "entity": "LIFE-1"},
    )

    def setUp(self):
        self.calls = 0
        real = build_from()

        def counted():
            self.calls += 1
            return real()

        self.build = counted

    def ask(self, path, st):
        st.update(
            honcho=lambda r: {"items": []}, lookup=None
        )  # the same dict, so a test can change it while the read runs
        return gt.run("ask_sources", {**path, "_client": GOOD}, st)

    def test_each_missing_or_revoked_grant_gives_no_facts_and_no_read_even_with_a_warm_cache(self):
        for path in self.PATHS:
            warm = self.ask(path, state(self.build))
            self.assertTrue(warm["facts"], path)
            self.assertEqual({f["source"] for f in warm["facts"]} & {"graph"}, set())
            for tool in ("jira_ticket",):
                for how in ("revoked", "missing"):
                    before = self.calls
                    out = self.ask(path, {**state(self.build), "access": access_without(tool, how)})
                    self.assertEqual((out["facts"], out["status"]), ([], "denied"), (path, tool, how))
                    self.assertEqual(out["skipped"]["graph"], "denied")
                    self.assertEqual(self.calls, before, (path, tool, how))  # the cache was not even asked

    def test_a_caller_without_source_read_still_gets_ticket_and_requirement_answers(self):
        for path in self.PATHS:
            out = self.ask(path, {**state(self.build), "access": access_without("source_read", "missing")})
            self.assertTrue(out["facts"], path)
            self.assertEqual({f["source"] for f in out["facts"]}, {"jira"}, path)
        got = run(
            "graph_delivered_by",
            {"ticket": "LIFE-1"},
            {**state(build_from()), "access": access_without("source_read", "missing")},
        )
        self.assertEqual(got["pull_requests"], [{"key": "jimmarkunas/life-os-v7#10", "state": "merged"}])

    def test_a_grant_revoked_while_the_read_runs_gives_no_facts(self):
        for path in self.PATHS:
            st = state(self.build)
            revoked = access_without("jira_ticket", "revoked")

            def during(st=st, revoked=revoked):
                st["access"] = revoked
                return build_from()()

            st["canonical_records"] = during
            out = self.ask(path, st)
            self.assertEqual((out["facts"], out["status"]), ([], "denied"), path)

    def test_the_facts_read_from_the_sources_are_labelled_canonical_not_derived(self):
        out = self.ask(self.PATHS[1], state(self.build))
        self.assertTrue(out["facts"])
        self.assertEqual({f["source"] for f in out["facts"]}, {"jira"})
        # authority follows the evidence basis: an inferred link read from the sources is still only derived
        self.assertEqual(
            {(f.get("basis"), f["authority"]) for f in out["facts"]},
            {(f.get("basis"), "derived" if f.get("basis") == "inferred" else "canonical") for f in out["facts"]},
        )
        self.assertNotIn(("inferred", "canonical"), {(f.get("basis"), f["authority"]) for f in out["facts"]})

    def test_a_graph_answer_that_is_not_an_on_demand_read_stays_derived(self):
        out = self.ask({**self.PATHS[1], "entity": "Tool:tool-a"}, state(self.build))
        self.assertEqual({(f["source"], f["authority"]) for f in out["facts"]}, {("graph", "derived")})
        self.assertEqual(self.calls, 0)  # no read of the sources was needed or made


if __name__ == "__main__":
    unittest.main()
