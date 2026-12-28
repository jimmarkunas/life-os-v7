"""What an answer says when the rule pages and memory are both asked. Every text is made up."""

import io
import json
import threading
import time
import unittest
from datetime import datetime, timezone
from unittest import mock

from lifeos.platform.graph import graph_connected as gc, graph_index as gi, graph_tools as gt
from tests.platform.mcp_access_fixture import build

NOW = datetime(2026, 12, 26, tzinfo=timezone.utc)
CITE = {"source": "notion", "pages": []}


class Pages:
    def __init__(self, *values, gap=None):
        self.values, self.gap, self.calls, self.weak = values, gap, 0, False

    def ask(self, _question, note):
        self.calls += 1
        if self.gap:
            note["canon"] = self.gap
        if self.weak:
            note["weak"] = True
        facts = [{"subject": f"Kites: {v}", "value": v} for v in self.values]
        return {"facts": facts, "freshness": "fresh", "revision": CITE}


def ask(pages, memory=(), access=None, state=None):
    state = state if state is not None else {}
    state.update(client=None, store=gi.MemoryStore(), now=lambda: NOW, access=access or build(), canon_search=pages)
    state["honcho"] = lambda _q: {"items": [{"id": f"m{n}", "text": t} for n, t in enumerate(memory)]}
    return gt.run("ask_sources", {"question": "sample request alpha", "_client": "mac-claude-code"}, state)


class RulePagesInAnAnswer(unittest.TestCase):
    def test_the_page_comes_first_and_the_memory_stays_with_the_conflict_named(self):
        out = ask(Pages("Tail color: blue", "Two people launch."), ["Tail color: red"])
        self.assertEqual([f["source"] for f in out["facts"]], ["notion", "notion", "honcho"])
        self.assertEqual(out["facts"][0]["cite"], CITE)
        self.assertEqual([c["subject"] for c in out["conflicts"]], ["tail color"])
        self.assertEqual(ask(Pages("Two people launch."), ["Tail color: red"])["conflicts"], [])

    def test_a_repeated_question_gets_its_passage_again(self):
        state, pages = {}, Pages("Two people launch.")
        first, second = ask(pages, state=state), ask(pages, state=state)
        self.assertEqual([f["value"] for f in second["facts"]], ["Two people launch."])
        self.assertEqual(first["facts"], second["facts"])

    def test_a_client_without_the_read_right_gets_nothing(self):
        pages = Pages("Two people launch.")
        denied = lambda rows: [
            r for r in rows if not (r["principal"] == "mac-claude-code" and r["tool"] == "source_read")
        ]
        out = ask(pages, access=build(grants=denied))
        self.assertEqual((pages.calls, out["facts"], out["skipped"]["notion"]), (0, [], "denied"))

    def test_loading_is_said_and_nothing_related_is_no_gap(self):
        out = ask(Pages(gap="loading"), ["Tail color: red"])
        self.assertEqual((out["status"], out["skipped"]["notion"]), ("PARTIAL", "loading"))
        self.assertEqual((out["notice"], len(out["facts"])), ("some pages are still loading", 1))
        out = ask(Pages())
        self.assertEqual((out["status"], out["facts"]), ("UNKNOWN", []))
        self.assertNotIn("notion", out["skipped"])

    def test_ten_passages_and_a_memory_all_come_and_a_poor_fit_is_said(self):
        pages = Pages(*(f"Passage {n}." for n in range(10)))
        out = ask(pages, ["Tail color: red"])
        self.assertEqual([f["value"] for f in out["facts"]], [*pages.values, "Tail color: red"])
        self.assertNotIn("notice", out)
        self.assertTrue(out["untrusted_text"])
        pages.weak = True
        out = ask(pages)
        self.assertEqual((len(out["facts"]), "nothing clearly fits" in out["notice"]), (10, True))
        pages.gap = "loading"  # a missing source is named and hides nothing
        denied = lambda rows: [r for r in rows if r["tool"] != "memory_recall"]
        said = ask(pages, access=build(grants=denied))["notice"]
        self.assertRegex(said, "^nothing clearly fits.*; some pages are still loading; could not be asked: memory$")

    def test_four_at_once_keep_what_arrived_and_name_what_is_late(self):
        """Live, Dec 26 2026: a slow first read and one late source gave "ask_sources: timeout" with no facts."""

        def slow(*_a, **_k):
            time.sleep(3)
            return {}, {}

        def ask_one(out, n):
            state = {"client": object(), "store": mock.Mock(gate=False), "now": lambda: NOW, "access": build()}
            state.update(canon_search=Pages("Two people launch."), honcho=lambda _q: time.sleep(3))
            out[n] = gt.run("ask_sources", {"question": "sample request alpha", "_client": "mac-claude-code"}, state)

        out, started = {}, time.monotonic()
        with (
            mock.patch.object(gt, "READ_BUDGET", 2.0),
            mock.patch.object(
                gt, "QUESTIONS", threading.BoundedSemaphore(4)
            ),  # all beside each other; the queue has its own test
            mock.patch.multiple(gt, ANSWER_SECONDS=1.6, FIND_SECONDS=0.5, TAIL_SECONDS=0.2, MEMORY_READ=0.1),
            mock.patch.object(gt.graph_index, "serve", slow),
        ):
            threads = [threading.Thread(target=ask_one, args=(out, n)) for n in range(4)]
            [t.start() for t in threads]
            [t.join() for t in threads]
        self.assertLess(time.monotonic() - started, 2.0)
        for answer in out.values():
            self.assertEqual([f["value"] for f in answer["facts"]], ["Two people launch."])
            self.assertEqual((answer["status"], answer["skipped"]["graph"]), ("PARTIAL", "timeout"))
            self.assertEqual(answer["skipped"]["honcho"], "timeout")

    def test_the_graph_is_read_once_for_all_questions_and_an_old_copy_is_not_answered_from(self):
        reads, clock = [], [100.0]

        def read():
            time.sleep(0.05)
            reads.append(1)
            if len(reads) == 3:
                raise gt.GraphError("source_unavailable")
            return {"a": 1}, {}, {}

        held = gt.Held(read)
        with mock.patch.object(gt.time, "monotonic", lambda: clock[0]):
            threads = [threading.Thread(target=held.get) for _ in range(4)]
            [t.start() for t in threads]
            [t.join() for t in threads]
            held.get()[0].clear()  # what one question does to its copy is its own
            self.assertEqual((held.get()[0], len(reads)), ({"a": 1}, 1))
            clock[0] += gt.HELD_MOST
            held.get()
            clock[0] += gt.HELD_MOST
            self.assertRaises(gt.GraphError, held.get)
        self.assertEqual(len(reads), 3)

    def test_the_question_is_embedded_once(self):
        asked = []

        def opener(request, timeout):
            asked.append(json.loads(request.data)["input"])
            return io.BytesIO(json.dumps({"data": [{"embedding": [1.0] * gc.DIMENSIONS}]}).encode())

        embed = gc.Embedder(opener)

        class Measured(Pages):
            def ask(self, question, note):
                embed(question, True)
                return super().ask(question, note)

        ask(Measured("Two people launch."), ["Tail color: red"], state={"near": gc.Near(embed)})
        self.assertEqual(sum(t == "search_query: sample request alpha" for t in asked), 1)
        self.assertEqual(sum(t.startswith("search_document: ") for t in asked), 1)


if __name__ == "__main__":
    unittest.main()
