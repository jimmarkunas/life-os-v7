"""A natural question naming only a first name resolves to people, never ticket titles; a graph read that fails in transit
is tried again before the graph is called unavailable. Fabricated records and fake clients only."""

from datetime import datetime, timedelta
import unittest
from unittest import mock

from lifeos.platform.graph import graph_index as gi, graph_life_key, graph_tools as gt

T0 = datetime(2026, 11, 28, 12, 0, 0)
PROV = {"ws": "Personal", "evidence_at": "2026-11-30", "basis": "confirmed", "ref": "repo:docs/x.md"}


def people(names):
    nodes, edges = [], []
    for i, name in enumerate(names):
        person, company = graph_life_key.key("person", name), graph_life_key.key("co", f"Acme {i}")
        nodes += [
            {"kind": "Person", "person": person, "name": name},
            {"kind": "Company", "co": company, "name": f"Acme {i}"},
        ]
        edges.append({"type": "CONTACT_FOR", "src": f"Person:{person}", "dst": f"Company:{company}", **PROV})
    return nodes, edges


def served(client_class, names):
    Flaky.fails = 0
    client, store = client_class(), gi.MemoryStore()
    nodes, edges = people(names)
    gi.apply(client, store, gt.NS, nodes, edges, T0)
    return {"client": client, "store": store, "now": lambda: T0 + timedelta(hours=1), "switch": lambda: True}


class Flaky(gi.MemoryClient):
    """Fails the first `fails` reads, then answers."""

    fails = 0

    def read_namespace(self, ns):
        if type(self).fails > 0:
            type(self).fails -= 1
            raise OSError("timed out")
        return super().read_namespace(ns)


class PersonRouting(unittest.TestCase):
    def test_a_first_name_shared_by_two_people_is_ambiguous_between_those_people(self):
        st = served(gi.MemoryClient, ["Sam Alpha", "Sam Beta", "Other Person"])
        titled = mock.Mock(return_value=[{"key": "LIFE-1", "summary": "Sam ticket"}])
        with mock.patch.object(gt, "_title_match", titled):
            target, ambiguous = gt._discover_target("What does Sam do?", st, {})
        self.assertIsNone(target)
        self.assertEqual(len(ambiguous), 2)
        self.assertTrue(all(set(c) <= {"key", "company"} and "summary" not in c for c in ambiguous))
        titled.assert_not_called()

    def test_one_first_name_match_is_unknown_not_a_guess_and_not_a_ticket(self):
        st = served(gi.MemoryClient, ["Sam Alpha"])
        with mock.patch.object(gt, "_title_match", mock.Mock(return_value=[{"key": "LIFE-1", "summary": "x"}])):
            self.assertEqual(gt._discover_target("What does Sam do?", st, {}), (None, True))

    def test_no_person_with_that_name_keeps_the_ticket_title_fallback(self):
        st = served(gi.MemoryClient, ["Pat Alpha"])
        rows = [{"key": "LIFE-1", "summary": "Sam ticket"}]
        with mock.patch.object(gt, "_title_match", mock.Mock(return_value=rows)):
            self.assertEqual(
                gt._discover_target("What about Sam?", st, {}), ({"ticket": "LIFE-1", "entity": "LIFE-1"}, False)
            )

    def test_the_answer_lists_people_and_no_ticket_titles(self):
        st = {**served(gi.MemoryClient, ["Sam Alpha", "Sam Beta"]), "access": None}
        with mock.patch.object(gt, "_title_match", mock.Mock(return_value=[])):
            out = gt.run("ask_sources", {"question": "What does Sam do?", "_client": "c"}, st)
        self.assertEqual(out["status"], "AMBIGUOUS")
        self.assertEqual(len(out["candidates"]), 2)
        self.assertNotIn("untrusted_text", out)

    def test_a_read_that_fails_twice_in_transit_is_served_on_the_third_try(self):
        st = served(Flaky, ["Sam Alpha"])
        Flaky.fails = 2
        with mock.patch.object(gt.time, "sleep"):
            out = gt._served("graph_related", "Person:" + graph_life_key.key("person", "Sam Alpha"), st)
        self.assertIn("provenance", out)
        self.assertEqual(Flaky.fails, 0)

    def test_a_read_that_always_fails_is_unavailable_after_three_tries(self):
        st = served(Flaky, ["Sam Alpha"])
        Flaky.fails = 99
        with mock.patch.object(gt.time, "sleep"), self.assertRaises(gt.GraphError) as why:
            gt._served("graph_related", "Person:x", st)
        self.assertEqual(str(why.exception), "source_unavailable")
        self.assertEqual(99 - Flaky.fails, gt.READ_TRIES)

    def test_a_building_checkpoint_is_tried_again_then_fails_closed_and_a_stale_one_is_not_tried_again(self):
        st = served(gi.MemoryClient, ["Sam Alpha"])
        for word, tries in (("CHECKPOINT_BUILDING", gt.READ_TRIES), ("CHECKPOINT_STALE", 1)):
            calls = []

            def unserved(*_a, _w=word, _c=calls):
                _c.append(1)
                raise gi.Unserved(_w)

            with mock.patch.object(gt.time, "sleep"), mock.patch.object(gi, "serve", unserved):
                with self.assertRaises(gt.GraphError):
                    gt._served("graph_related", "Person:x", st)
            self.assertEqual(len(calls), tries, word)

    def test_each_failed_read_leaves_one_journal_line_with_the_class_only(self):
        st = served(Flaky, ["Sam Alpha"])
        Flaky.fails = 1
        with mock.patch.object(gt.time, "sleep"), mock.patch.object(gt.sys, "stderr") as err:
            gt._served("graph_related", "Person:" + graph_life_key.key("person", "Sam Alpha"), st)
        written = "".join(c.args[0] for c in err.write.call_args_list)
        self.assertIn("graph_read_failed ns=gi3-prod-v1 try=1/3 class=OSError", written)
        self.assertNotIn("timed out", written)


if __name__ == "__main__":
    unittest.main()
