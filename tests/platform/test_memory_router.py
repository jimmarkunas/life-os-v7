"""One question goes to one store; a graph answer that cannot be served falls back to the canonical source only under the
fallback rules. Fabricated corpus and fake providers only."""

import json
from pathlib import Path
import threading
import unittest

from lifeos.platform import memory_router as r

ROOT = Path(__file__).resolve().parents[2]
CORPUS = json.loads((ROOT / "tests/fixtures/unified_memory/corpus.json").read_text())
BEHAVIOR = (
    "Do I usually answer mail before noon?",
    "Did I decide to keep the weekly review on Mondays?",
    "What do I like for the Friday summary?",
    "How do I usually name branches?",
    "Last time I picked the smaller card, remind me what I said.",
)
GOOD = {"content": "a fact", "freshness": "fresh", "revision": {"commit_sha": "abc"}}


class Routing(unittest.TestCase):
    def test_the_corpus_routes_dependency_to_graph_fact_to_canonical_and_behavior_to_honcho(self):
        self.assertEqual([r.route(c["text"]) for c in CORPUS["dependency_cases"]], ["graph"] * 3)
        self.assertEqual({r.route(q["text"]) for q in CORPUS["questions"]}, {"canonical"})
        self.assertEqual(len(CORPUS["questions"]), 20)
        self.assertEqual([r.route(text) for text in BEHAVIOR], ["honcho"] * len(BEHAVIOR))

    def test_ambiguous_empty_and_non_text_questions_are_canonical(self):
        for text in ("Do I usually ask what blocks this?", "", "hello", None, 7):
            self.assertEqual(r.route(text), "canonical", text)


def providers(graph=None, honcho=None, canonical=None):
    calls = []

    def make(name, result):
        def provider(question):
            calls.append(name)
            if isinstance(result, Exception):
                raise result
            return result

        return provider

    return {
        "graph": make("graph", graph),
        "honcho": make("honcho", honcho),
        "canonical": make("canonical", canonical),
    }, calls


def allow(*refused):
    seen = []

    def authorize(store, phase):
        seen.append((store, phase))
        return store not in refused

    authorize.seen = seen
    return authorize


DEP, FACT, HABIT = (
    "Which ticket blocks the export bundle?",
    "What does the bundle requirement say?",
    "How do I usually name branches?",
)


class Answering(unittest.TestCase):
    def test_each_question_is_answered_from_exactly_one_store_and_authorized_before_and_after(self):
        for question, store in ((DEP, "graph"), (FACT, "canonical"), (HABIT, "honcho")):
            p, calls = providers(
                graph={"data": {"k": 1}, "provenance": {"source": "graph_index"}},
                honcho={"data": {"m": 1}},
                canonical=GOOD,
            )
            gate = allow()
            out = r.answer(question, p, gate)
            self.assertEqual((out["ok"], out["store"], calls), (True, store, [store]), question)
            self.assertNotIn("fallback", out)
            self.assertEqual(gate.seen, [(store, "before"), (store, "after")])

    def test_an_unauthorized_store_is_denied_with_no_provider_call_and_no_fallback(self):
        for question, store in ((DEP, "graph"), (HABIT, "honcho"), (FACT, "canonical")):
            p, calls = providers(graph={"data": 1}, honcho={"data": 1}, canonical=GOOD)
            out = r.answer(question, p, allow(store))
            self.assertEqual((out["ok"], out["status"], calls), (False, "denied", []), question)

    def test_a_grant_revoked_while_the_source_answered_gives_no_output(self):
        p, calls = providers(graph={"data": 1, "provenance": {"s": 1}})
        phases = iter([True, False])
        out = r.answer(DEP, p, lambda store, phase: next(phases))
        self.assertEqual((out["ok"], out["status"], calls), (False, "denied", ["graph"]))


class Fallback(unittest.TestCase):
    def test_a_graph_that_cannot_be_served_falls_back_to_a_verified_canonical_answer_after_fresh_authorization(self):
        for broken in (None, OSError("down")):
            p, calls = providers(graph=broken, canonical=GOOD)
            gate = allow()
            out = r.answer(DEP, p, gate)
            self.assertEqual(
                (out["ok"], out["store"], out["fallback"], out["reason"]),
                (True, "canonical", True, "graph_unavailable"),
            )
            self.assertEqual(calls, ["graph", "canonical"])  # the graph failed, so it is not a second answering store
            self.assertEqual(gate.seen, [("graph", "before"), ("canonical", "before"), ("canonical", "after")])

    def test_canonical_unavailable_incomplete_or_unauthorized_is_degraded_or_a_denial_never_an_invented_answer(self):
        for bad in (
            None,
            OSError("down"),
            {"content": "x"},
            {"content": "x", "freshness": "stale", "revision": {"a": 1}},
            {"freshness": "fresh", "revision": {"a": 1}},
        ):
            p, _ = providers(graph=None, canonical=bad)
            out = r.answer(DEP, p, allow())
            self.assertEqual((out["ok"], out["status"]), (False, "DEGRADED"), bad)
        p, calls = providers(graph=None, canonical=GOOD)
        out = r.answer(DEP, p, allow("canonical"))
        self.assertEqual((out["ok"], out["status"], calls), (False, "denied", ["graph"]))
        p, calls = providers(graph=None, canonical=GOOD)
        phases = iter([True, True, False])
        out = r.answer(DEP, p, lambda store, phase: next(phases))
        self.assertEqual((out["ok"], out["status"]), (False, "denied"))

    def test_honcho_and_canonical_failures_are_degraded_without_a_second_store(self):
        p, calls = providers(honcho=None, canonical=GOOD)
        self.assertEqual(r.answer(HABIT, p, allow())["status"], "DEGRADED")
        self.assertEqual(calls, ["honcho"])
        p, calls = providers(canonical={"content": "x"})
        self.assertEqual(r.answer(FACT, p, allow())["status"], "DEGRADED")
        self.assertEqual(calls, ["canonical"])


def fact(subject, value, source_key="rev1"):
    return {
        "facts": [{"subject": subject, "value": value}],
        "freshness": "fresh",
        "provenance": {"ref": source_key, "fetched_at": "Dec 12 2026, 3:40 AM CT"},
    }


class Reasoning(unittest.TestCase):
    QUESTION = "Which agents and tools apply to this new initiative, where are their instructions, and what does the requirement say?"

    def test_the_plan_is_the_fewest_sources_and_jira_is_never_a_default(self):
        self.assertEqual(r.plan(self.QUESTION), ("graph", "notion", "github"))
        self.assertEqual(r.plan("What does the registry say?"), ("notion",))
        self.assertEqual(r.plan("What does the Drive document say?"), ("drive",))
        self.assertEqual(r.plan("hello"), ("notion", "github"))
        self.assertNotIn("jira", r.plan(self.QUESTION))
        self.assertEqual(r.plan(None), ("notion", "github"))

    def test_sources_agree_every_fact_is_cited_and_only_planned_sources_are_asked(self):
        p, calls = providers(graph=fact("agent", "hermes"), canonical=fact("req", "x"))
        found = {
            "graph": p["graph"],
            "notion": lambda q: fact("req", "text", "n1"),
            "github": lambda q: fact("agent", "hermes", "g1"),
            "honcho": p["honcho"],
        }
        gate = allow()
        out = r.reason(self.QUESTION, found, gate)
        self.assertEqual(
            (out["status"], out["used"], out["skipped"], out["conflicts"]),
            ("OK", ["graph", "notion", "github"], {}, []),
        )
        self.assertTrue(all(f["cite"] and f["source"] and f["authority"] for f in out["facts"]))
        self.assertEqual(calls, ["graph"])  # Honcho was not planned, so not called
        self.assertIn(("notion", "after"), gate.seen)

    def test_canonical_wins_over_a_derived_fact_and_the_conflict_is_reported(self):
        found = {"graph": lambda q: fact("owner", "mc01"), "notion": lambda q: fact("owner", "oc")}
        out = r.reason("Which agents own this requirement?", found, allow(), sources=("graph", "notion"))
        self.assertEqual([f["value"] for f in out["facts"]], ["oc"])
        self.assertEqual(
            out["conflicts"],
            [
                {
                    "subject": "owner",
                    "derived_source": "graph",
                    "canonical_source": "notion",
                    "correct": "the wrong fact is in Notion: correct that page",
                }
            ],
        )
        self.assertEqual(out["status"], "OK")

    def test_a_denied_down_stale_or_revoked_source_is_named_and_adds_nothing(self):
        stale = {"facts": [{"subject": "a", "value": 1}], "freshness": "stale", "provenance": {"r": 1}}
        found = {"graph": lambda q: fact("a", 1), "notion": lambda q: None, "github": lambda q: stale}
        out = r.reason(self.QUESTION, found, allow())
        self.assertEqual(out["status"], "DEGRADED")
        self.assertEqual(out["skipped"], {"notion": "unavailable", "github": "stale"})
        calls = []
        out = r.reason(
            self.QUESTION,
            {"graph": lambda q: calls.append(1) or fact("a", 1), "notion": lambda q: fact("b", 2)},
            allow("graph"),
        )
        self.assertEqual(
            (calls, out["skipped"]["graph"], [f["source"] for f in out["facts"]]), ([], "denied", ["notion"])
        )
        phases = iter([True, False])
        out = r.reason("hello", {"notion": lambda q: fact("a", 1)}, lambda s, ph: next(phases), sources=("notion",))
        self.assertEqual((out["status"], out["facts"], out["skipped"]), ("denied", [], {"notion": "denied"}))

    def test_a_slow_source_does_not_use_up_the_time_of_the_others(self):
        release = threading.Event()
        found = {"notion": lambda q: release.wait(5) and None, "github": lambda q: fact("a", 1)}
        out = r.reason("hello", found, allow(), sources=("notion", "github"), budget=0.2)
        release.set()
        self.assertEqual((out["used"], out["skipped"]), (["github"], {"notion": "timeout"}))

    def test_drive_runs_in_parallel_with_the_other_planned_sources(self):
        ready = threading.Barrier(2)

        def source(name):
            ready.wait(1)
            return fact(name, "answer", name)

        out = r.reason(
            "What does the document say about implemented code?",
            {"notion": lambda _q: source("notion"), "drive": lambda _q: source("drive")},
            allow(),
            sources=("notion", "drive"),
        )
        self.assertEqual(out["used"], ["notion", "drive"])
        self.assertEqual(out["skipped"], {})

    def test_a_source_label_without_a_date_or_revision_is_incomplete_not_a_citation(self):
        unlabeled = {"facts": [{"subject": "x", "value": 1}], "freshness": "fresh", "provenance": {"source": "jira"}}
        out = r.reason("hello", {"notion": lambda q: unlabeled}, allow(), sources=("notion",))
        self.assertEqual((out["status"], out["facts"], out["skipped"]), ("DEGRADED", [], {"notion": "incomplete"}))

    def test_item_level_stale_facts_are_excluded_and_reported_as_stale(self):
        old = {
            "facts": [{"subject": "meeting", "value": "old", "stale": True}],
            "freshness": "fresh",
            "provenance": {"fetched_at": "Dec 15 2026, 4:30 PM CT"},
        }
        out = r.reason("hello", {"notion": lambda q: old}, allow(), sources=("notion",))
        self.assertEqual((out["status"], out["facts"], out["skipped"]), ("DEGRADED", [], {"notion": "stale"}))

        mixed = {
            **old,
            "facts": [
                {"subject": "meeting", "value": "old", "stale": True},
                {"subject": "meeting", "value": "recent"},
            ],
        }
        out = r.reason("hello", {"notion": lambda q: mixed}, allow(), sources=("notion",))
        self.assertEqual(([f["value"] for f in out["facts"]], out["skipped"]), (["recent"], {"notion": "stale"}))

    def test_nothing_found_is_unknown_and_everything_down_is_degraded_never_invented(self):
        self.assertEqual(r.reason("hello", {}, allow(), sources=())["status"], "UNKNOWN")
        out = r.reason("hello", {"notion": lambda q: None, "github": lambda q: None}, allow())
        self.assertEqual((out["status"], out["facts"]), ("DEGRADED", []))
        out = r.reason("hello", {"notion": lambda q: None}, allow(), sources=("notion", "jira"))
        self.assertEqual(out["skipped"], {"notion": "unavailable", "jira": "unavailable"})

    def test_the_same_subject_and_value_from_two_sources_is_one_cited_fact_and_the_canonical_citation_stays(self):
        status = {"subject": "status LIFE-1", "value": "Human UAT"}
        providers = {
            "graph": lambda q: fact(status["subject"], status["value"], "graph-cite"),
            "jira": lambda q: fact(status["subject"], status["value"], "jira-cite"),
        }
        for order in (("graph", "jira"), ("jira", "graph")):
            out = r.reason("hello", providers, allow(), sources=order)
            self.assertEqual(len(out["facts"]), 1)
            self.assertEqual(out["facts"][0]["authority"], "canonical")
            self.assertEqual(out["facts"][0]["cite"]["ref"], "jira-cite")
            self.assertTrue(out["facts"][0]["cite"]["fetched_at"])

    def test_two_canonical_sources_with_the_same_fact_collapse(self):
        a, b = fact("x", 1, "a"), fact("x", 1, "b")
        out = r.reason("hello", {"notion": lambda q: a, "github": lambda q: b}, allow(), sources=("notion", "github"))
        self.assertEqual([(f["value"], f["cite"]["ref"]) for f in out["facts"]], [(1, "a")])

    def test_the_newest_fetch_of_a_subject_is_the_answer_and_the_older_is_listed_as_a_conflict(self):
        def read(value, at, as_source=None):
            cite = {"fetched_at": at}
            return {
                "facts": [{"subject": "status T", "value": value}],
                "freshness": "fresh",
                "provenance": cite,
                **({"as_source": as_source} if as_source else {}),
            }

        newer, older = "Dec 12 2026, 3:40 AM CT", "Dec 12 2026, 1:10 AM CT"
        for first, second in (
            (("Human UAT", newer), ("In Progress", older)),
            (("In Progress", older), ("Human UAT", newer)),
        ):
            providers = {"notion": lambda q, f=first: read(*f), "github": lambda q, g=second: read(*g)}
            out = r.reason("hello", providers, allow(), sources=("notion", "github"))
            self.assertEqual([f["value"] for f in out["facts"]], ["Human UAT"])
            self.assertEqual(len(out["conflicts"]), 1)
            self.assertEqual(out["conflicts"][0]["subject"], "status T")

    def test_a_graph_served_fact_is_never_canonical_when_another_source_has_the_subject(self):
        def graph(q):  # the graph path's on-demand read claims jira, from a snapshot taken earlier
            return {
                "facts": [{"subject": "status T", "value": "In Progress"}],
                "freshness": "fresh",
                "provenance": {"fetched_at": "Dec 12 2026, 3:35 AM CT"},
                "as_source": "jira",
            }

        def jira(q):
            return {
                "facts": [{"subject": "status T", "value": "Human UAT"}],
                "freshness": "fresh",
                "provenance": {"fetched_at": "Dec 12 2026, 3:36 AM CT"},
            }

        for order in (("graph", "jira"), ("jira", "graph")):
            out = r.reason("hello", {"graph": graph, "jira": jira}, allow(), sources=order)
            self.assertEqual([(f["value"], f["authority"]) for f in out["facts"]], [("Human UAT", "canonical")])
            self.assertEqual([c["derived_source"] for c in out["conflicts"]], ["jira"])
        alone = r.reason("hello", {"graph": graph}, allow(), sources=("graph",))  # nothing else has it: stays as read
        self.assertEqual([f["authority"] for f in alone["facts"]], ["canonical"])

    def test_authority_follows_the_basis_so_an_inferred_or_derived_edge_is_never_canonical(self):
        facts = [
            {"subject": "e1", "value": "inferred x", "basis": "inferred"},
            {"subject": "e2", "value": "derived x", "basis": "derived"},
            {"subject": "e3", "value": "confirmed x", "basis": "confirmed"},
            {"subject": "e4", "value": "no basis"},
        ]
        # a provider that read the owner just now (as_source jira) still cannot make an inferred edge canonical
        got = {
            "facts": facts,
            "freshness": "fresh",
            "provenance": {"source": "jira", "fetched_at": "Dec 12 2026, 3:40 AM CT"},
            "as_source": "jira",
        }
        out = r.reason("hello", {"graph": lambda q: got}, allow(), sources=("graph",))
        self.assertEqual(
            {f["subject"]: f["authority"] for f in out["facts"]},
            {"e1": "derived", "e2": "derived", "e3": "canonical", "e4": "canonical"},
        )


if __name__ == "__main__":
    unittest.main()
