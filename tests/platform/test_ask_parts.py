"""A question of several parts: each part has its own targets, reads and evidence; an empty read is no gap. Made-up data only."""

import threading
import time
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from lifeos.platform import memory_router as mr
from lifeos.platform.graph import graph_index as gi, graph_life_key, graph_tools as gt
from lifeos.platform.jira import jira_ticket
from tests.platform.mcp_access_fixture import build
from tests.platform.test_graph_tools import Counting

NOW = datetime(2026, 12, 26, tzinfo=timezone.utc)
CITE = {"source": "notion", "pages": 1, "fetched_at": "2026-12-26"}
KITES, LANTERNS = "What are the goals for kites", "what are the goals for lanterns"
BOTH = f"{KITES}; {LANTERNS}?"


class Pages:
    def __init__(self, answer):
        self.ask = answer


def found(*values):
    facts = [{"subject": f"Page: {v}", "value": v} for v in values]
    return {"facts": facts, "freshness": "fresh", "revision": CITE}


def ask(question, pages, memory=(), **over):
    items = [{"id": "m1", "text": m, "source": "s", "stored_at_ct": "Dec 1 2026, 1:00 AM CT"} for m in memory]
    state = {
        "client": None,
        "store": gi.MemoryStore(),
        "now": lambda: NOW,
        "access": build(),
        "canon_search": Pages(pages),
        "honcho": lambda _q: {"items": items},
        **over,
    }
    return gt.run("ask_sources", {"question": question, "_client": "mac-claude-code"}, state)


def backed(out):
    return [p["supported_by"] for p in out["parts"]]


class Split(unittest.TestCase):
    def test_clauses_split_and_what_is_unsure_stays_whole(self):
        for text, parts in (
            ("What did we decide on kites; who owns the lantern plan?", 2),
            ("What did we decide on kites, who owns the lantern plan, and what is blocked?", 3),
            ("Tell me the kite rule and the owner of the lantern plan", 2),
            ("When is the kite launch?", 1),
            ("Compare the kite plan and the lantern plan", 1),
            ("What did Pat, who works at Kite Co, decide?", 1),
            ("Who is Pat Sample and what does she do?", 1),
            ("Who is the manager and the owner of the kite plan?", 1),
        ):
            self.assertEqual(len(mr.split_parts(text)), parts, text)

    def test_github_is_planned_only_for_a_part_that_names_code(self):
        self.assertNotIn("github", mr.plan_part("when is the lantern launch"))
        self.assertIn("github", mr.plan_part("which pull request holds the lantern"))
        self.assertIn("graph", mr.plan_part("the owner of the lantern plan"))


def people():
    """A served graph of two made-up people, each at a company of their own."""
    prov = {"ws": "Personal", "evidence_at": "2026-11-30", "basis": "confirmed", "ref": "repo:docs/x.md"}
    nodes, edges = [], []
    for name, firm in (("Pat Sample", "Kite Co"), ("Sam Example", "Lantern Co")):
        person, company = graph_life_key.key("person", name), graph_life_key.key("co", firm)
        nodes += [{"kind": "Person", "person": person, "name": name}, {"kind": "Company", "co": company, "name": firm}]
        edges.append({"type": "WORKS_AT", "src": f"Person:{person}", "dst": f"Company:{company}", **prov})
    client, store = Counting(), gi.MemoryStore()
    gi.apply(client, store, gt.NS, nodes, edges, NOW)
    return {"client": client, "store": store}


class EmptyRead(unittest.TestCase):
    def read(self, result):
        return mr.reason("q", {"jira": lambda _q: result}, lambda *_: True, sources=["jira"])

    def test_a_dated_empty_read_is_no_match_not_incomplete(self):
        out = self.read({"facts": [], "freshness": "fresh", "provenance": {"fetched_at": "2026-12-26"}})
        self.assertEqual((out["skipped"], out["read_no_match"]), ({}, ["jira"]))

    def test_broken_stale_or_undated_reads_stay_gaps(self):
        self.assertEqual(self.read(None)["skipped"], {"jira": "unavailable"})
        self.assertEqual(
            self.read({"facts": [], "freshness": "stale", "provenance": {"fetched_at": "x"}})["skipped"],
            {"jira": "stale"},
        )
        self.assertEqual(self.read({"facts": [], "freshness": "fresh"})["skipped"], {"jira": "incomplete"})


class Answer(unittest.TestCase):
    def test_a_part_with_nothing_of_its_own_is_never_ok(self):
        def one_side(question, _note):
            return found("kite goal") if "kites" in question else found()

        out = ask(BOTH, one_side)
        self.assertEqual((out["status"], backed(out)), ("DEGRADED", [["notion"], []]))
        self.assertEqual(out["parts"][1]["not_supported"]["notion"], "read_no_match")
        out = ask(BOTH, lambda _q, _n: found(), memory=["likes green tea"])
        self.assertEqual((out["status"], backed(out)), ("DEGRADED", [[], []]))

    def test_a_part_that_fails_or_hangs_is_named_and_the_other_keeps_its_pages(self):
        def crash(question, _note):
            if "lanterns" in question:
                raise RuntimeError
            return found("kite goal")

        def unreadable(question, note):
            if "kites" in question:
                note["canon"] = "could_not_be_read"
                return {"facts": []}
            return found("lantern goal")

        def hang(question, _note):
            time.sleep(1.5 if "lanterns" in question else 0)
            return found("kite goal")

        out = ask(BOTH, crash)
        self.assertEqual((out["status"], backed(out)), ("DEGRADED", [["notion"], []]))
        self.assertEqual(out["skipped"], {"notion": "unavailable"})
        out = ask(BOTH, unreadable)
        self.assertEqual((out["status"], backed(out)), ("PARTIAL", [[], ["notion"]]))
        with patch.object(gt, "ANSWER_SECONDS", 1.4):
            out = ask(BOTH, hang)
        self.assertEqual((out["status"], backed(out)), ("PARTIAL", [["notion"], []]))

    def test_each_part_keeps_a_place_within_the_places_of_one_answer(self):
        out = ask(BOTH, lambda q, _n: found("kite goal") if "kites" in q else found("lantern goal"))
        self.assertEqual((out["status"], [f["value"] for f in out["facts"]]), ("OK", ["kite goal", "lantern goal"]))
        many = [f"goal {n}" for n in range(gt.PAGE_PLACES)]
        out = ask(BOTH, lambda q, _n: found(*(f"{q[-8:]} {m}" for m in many)))
        self.assertEqual((out["status"], len(out["facts"])), ("OK", gt.PAGE_PLACES))

    def test_a_part_with_only_nearest_pages_is_not_supported_whichever_ends_last(self):
        for slow in ("kites", "lanterns"):

            def weak(question, note, slow=slow):
                time.sleep(0.1 if slow in question else 0)
                if "lanterns" in question:
                    note["weak"] = True
                return found(f"passage {question[-8:]}")

            out = ask(BOTH, weak)
            self.assertEqual((out["status"], backed(out)), ("DEGRADED", [["notion"], []]))

    def test_a_failed_jira_search_or_a_loading_index_is_not_no_match(self):
        def fails(_words, _most):
            raise jira_ticket.TicketError("unavailable")

        hidden = {"key": "LIFE-1", "title": "TGP kite", "passage": "x", "status": "Open", "due": None, "updated": "x"}
        jira = {"jira_text": fails, "jira_read": lambda _k: {}, "jira_meaning": lambda _q: [hidden]}
        out = ask(KITES, lambda _q, _n: found("kite goal"), **jira)
        self.assertEqual((out["status"], out["skipped"]), ("DEGRADED", {"jira": "unavailable"}))

        def loading(_question, note):
            note["canon"] = "loading"
            return found()

        self.assertNotIn("notion", ask(KITES, loading)["read_no_match"])

    def test_two_tickets_or_two_people_in_two_parts_are_each_read(self):
        read = []

        def ticket(key):
            read.append(key)
            return {"status": "Done", "summary": "kite", "blocked_by": []}

        out = ask(
            "What is the status of LIFE-1 and what is the status of LIFE-2?", lambda _q, _n: found(), jira_read=ticket
        )
        self.assertEqual((backed(out), sorted(read)), ([["jira"], ["jira"]], ["LIFE-1", "LIFE-2"]))
        out = ask("Where does Pat Sample work and where does Sam Example work?", lambda _q, _n: found(), **people())
        self.assertEqual((out["status"], backed(out)), ("OK", [["graph"], ["graph"]]))

    def test_a_record_that_only_holds_the_name_or_a_fifth_question_is_not_ok(self):
        out = ask("What did Pat Sample promise and where does Sam Example work?", lambda _q, _n: found(), **people())
        self.assertEqual((out["status"], backed(out)), ("DEGRADED", [[], ["graph"]]))
        five = "; ".join(f"what is the {thing} rule" for thing in ("kite", "lantern", "drum", "flute", "harp"))
        out = ask(five, lambda q, _n: found(q))
        self.assertEqual((out["status"], len(out["parts"]), backed(out)[-1]), ("DEGRADED", 4, []))

    def test_questions_of_four_parts_at_once_keep_their_parts_and_stay_under_the_thread_limit(self):
        def slow(question, _note):
            time.sleep(0.1)
            return found(question)

        four = "; ".join(f"what is the {thing} rule" for thing in ("kite", "lantern", "drum", "flute"))
        outs, before = [], threading.active_count()
        with patch.multiple(gt, PARTS_WAIT=0.02, PARTS_ROOM=before + 40):
            asked = [threading.Thread(target=lambda: outs.append(ask(four, slow))) for _ in range(3)]
            [t.start() for t in asked]
            most = 0
            while any(t.is_alive() for t in asked):
                most = max(most, threading.active_count() - before)
                time.sleep(0.002)
        self.assertEqual([backed(o) for o in outs], [[["notion"]] * 4] * 3)
        self.assertLess(most, 34)  # all three side by side take 42
        self.assertTrue(gt.PARTS_TURN.acquire(timeout=1))  # the turn is given back
        gt.PARTS_TURN.release()

    def test_the_same_people_question_asked_again_keeps_its_evidence(self):
        state = {**people(), "shown": {}}
        for _ in range(2):
            out = ask("Who knows anyone at kite and what did we decide on lanterns?", lambda _q, _n: found(), **state)
            self.assertEqual(backed(out), [["graph"], []])

    def test_a_question_about_jim_falls_back_to_his_goals(self):
        goals = {"status": "ok", "goals": "fly more kites", "quarter": "Q4", "source": "notion", "revision_ct": "x"}
        out = ask("What are my goals?", lambda _q, _n: found(), jim_context=lambda: {"goals": goals})
        self.assertEqual((out["status"], out["facts"][0]["source"]), ("OK", "jim_context"))

    def test_every_source_asked_three_times_is_ok_with_facts_each_time(self):
        goals = {"status": "ok", "goals": "fly more kites", "quarter": "Q4", "source": "notion", "revision_ct": "x"}
        state = {**people(), "shown": {}, "jim_context": lambda: {"goals": goals}}
        for question in ("What are my goals?", "Who knows anyone at kite?"):
            for _ in range(3):
                out = ask(question, lambda _q, _n: found(), **state)
                self.assertEqual((out["status"], len(out["facts"])), ("OK", 1), question)
        for source in (*mr.SOURCES, "jim_context"):
            fact = {"subject": "kite", "value": "red", "source": source, "authority": "derived", "cite": CITE}
            state = {}
            for _ in range(3):
                out = gt._gate({"status": "OK", "facts": [fact]}, state, {"_client": "c"}, True)
                self.assertEqual((out["status"], len(out["facts"])), ("OK", 1), source)

    def test_a_people_question_does_not_answer_for_the_other_part(self):
        out = ask("Who works at Kite Co and what did we decide on lanterns?", lambda _q, _n: found(), **people())
        self.assertEqual((out["status"], backed(out)), ("DEGRADED", [["graph"], []]))


if __name__ == "__main__":
    unittest.main()
