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
    return {"client": client, "store": store, "now": lambda: T0 + timedelta(hours=1)}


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
            target, ambiguous = gt._discover_target("What does Sam do?", st, {}, reader=True)
        self.assertIsNone(target)
        self.assertEqual(len(ambiguous), 2)
        self.assertTrue(all(set(c) <= {"key", "company"} and "summary" not in c for c in ambiguous))
        titled.assert_not_called()

    def test_a_read_that_fails_twice_in_transit_is_served_on_the_third_try(self):
        st = served(Flaky, ["Sam Alpha"])
        Flaky.fails = 2
        with mock.patch.object(gt.time, "sleep"):
            out = gt._served("graph_related", "Person:" + graph_life_key.key("person", "Sam Alpha"), st)
        self.assertIn("provenance", out)
        self.assertEqual(Flaky.fails, 0)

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


def graph(st, nodes, edges):
    gi.apply(st["client"], st["store"], gt.NS, nodes, edges, T0)
    return st


class NamedPeople(unittest.TestCase):
    """The live failures of Dec 16 2026: a bare full name, a lowercase one, a shared one and a topic people question."""

    def test_a_full_name_is_found_capitalized_bare_or_lowercase(self):
        st = served(gi.MemoryClient, ["Pat Quill", "Other Person"])
        for question in ("Pat Quill", "Who is Pat Quill?", "who is pat quill", "what does pat quill do"):
            target, ambiguous = gt._discover_target(question, st, None, reader=True)
            self.assertEqual((target, ambiguous), ({"entity": "Person:Pat Quill"}, False), question)

    def test_two_people_with_one_name_are_the_candidates_each_with_why(self):
        st = {"client": gi.MemoryClient(), "store": gi.MemoryStore(), "now": lambda: T0 + timedelta(hours=1)}
        nodes, edges = [], []
        for mark, company in (("a@example.com", "Acme 0"), ("b@example.com", "Acme 1")):
            who, co = graph_life_key.key("person", f"pat quill {mark}"), graph_life_key.key("co", company)
            nodes += [
                {"kind": "Person", "person": who, "name": "Pat Quill"},
                {"kind": "Company", "co": co, "name": company},
            ]
            edges.append({"type": "WORKS_AT", "src": f"Person:{who}", "dst": f"Company:{co}", **PROV})
        target, ambiguous = gt._discover_target("Who is Pat Quill?", graph(st, nodes, edges), None, reader=True)
        self.assertIsNone(target)
        self.assertEqual(sorted(c["company"] for c in ambiguous), ["Acme 0", "Acme 1"])
        self.assertTrue(all(c["name"] == "Pat Quill" and "Acme" in c["why"] and c["last_seen"] for c in ambiguous))

    def test_a_people_question_naming_no_one_returns_the_people_its_words_point_to(self):
        st = {"client": gi.MemoryClient(), "store": gi.MemoryStore(), "now": lambda: T0 + timedelta(hours=1)}
        pat, meet = "Person:" + graph_life_key.key("person", "Pat Quill"), graph_life_key.key("meet", "m1")
        nodes, edges = people(["Pat Quill", "Lee Ross", "Kim Vale"])
        nodes.append({"kind": "Meeting", "meet": meet, "name": "Harbor relocation prep"})
        edges.append({"type": "ATTENDED", "src": pat, "dst": f"Meeting:{meet}", **PROV})
        graph(st, nodes, edges)
        with (
            mock.patch.object(gt, "_canonical_allowed", return_value=True),
            mock.patch.object(gt, "_title_match") as titled,
        ):
            out = gt.ask_sources({"question": "people who could help with the Harbor move", "_client": "c"}, st)
        self.assertEqual(
            (out["status"], [p["name"] for p in out["people"]], out["matched"]), ("OK", ["Pat Quill"], ["harbor"])
        )
        self.assertIn("attended Harbor relocation prep", out["people"][0]["why"])
        self.assertEqual(
            (out["facts"][0]["cite"]["source"], out["people"][0]["last_seen"]), ("graph_index", "2026-11-30")
        )
        titled.assert_not_called()
        with mock.patch.object(gt, "_canonical_allowed", return_value=False):  # no live graph grant: no people
            self.assertNotIn("people", gt.ask_sources({"question": "people who know Harbor", "_client": "c"}, st))

    def test_an_ordinary_word_alone_is_not_a_people_question_and_memory_is_asked(self):
        st = {"client": gi.MemoryClient(), "store": gi.MemoryStore(), "now": lambda: T0 + timedelta(hours=1)}
        nodes, edges = people(["Pat Quill", "Lee Ross", "Kim Vale"])
        co = graph_life_key.key("co", "Harbor Records")
        nodes.append({"kind": "Company", "co": co, "name": "Harbor Records"})
        pat = "Person:" + graph_life_key.key("person", "Pat Quill")
        edges.append({"type": "WORKS_AT", "src": pat, "dst": f"Company:{co}", **PROV})
        meet = graph_life_key.key("meet", "m1")
        nodes.append({"kind": "Meeting", "meet": meet, "name": "Lead pipeline review"})
        edges.append({"type": "ATTENDED", "src": pat, "dst": f"Meeting:{meet}", **PROV})
        graph(st, nodes, edges)
        for question in (
            "Are two records with the same person name merged automatically?",
            "Who is the delivery lead?",
        ):
            with (
                mock.patch.object(gt, "_canonical_allowed", return_value=True),
                mock.patch.object(gt, "_asked", return_value=[]) as asked,
                mock.patch.object(gt, "_title_match", return_value=[]),
            ):
                out = gt.ask_sources({"question": question, "_client": "c"}, st)
            self.assertNotIn("people", out, question)
            self.assertIn("honcho", [c.args[0] for c in asked.call_args_list], question)
        for question in (
            "who do i know at harbor records",
            "anyone at Harbor?",
            "Who is the recruiter at Harbor?",
            "Who approved the move?",
            "who signed off the budget",
        ):
            self.assertTrue(gt.PEOPLE_QUESTION.search(question), question)
        for question in ("Who is the delivery lead?", "who", "Is anyone's lead merged?"):
            self.assertFalse(gt.PEOPLE_QUESTION.search(question), question)

    def test_a_question_whether_a_name_is_a_person_is_not_answered_by_a_company(self):
        st = {"client": gi.MemoryClient(), "store": gi.MemoryStore(), "now": lambda: T0 + timedelta(hours=1)}
        nodes, edges = people(["Pat Quill"])
        co = graph_life_key.key("co", "Harbor Records")
        nodes.append({"kind": "Company", "co": co, "name": "Harbor Records"})
        pat = "Person:" + graph_life_key.key("person", "Pat Quill")
        edges.append({"type": "WORKS_AT", "src": pat, "dst": f"Company:{co}", **PROV})
        graph(st, nodes, edges)
        with (
            mock.patch.object(gt, "_canonical_allowed", return_value=True),
            mock.patch.object(gt, "_asked", return_value=[]) as asked,
            mock.patch.object(gt, "_title_match", return_value=[]),
        ):
            gt.ask_sources({"question": "Is Harbor Records a person on the people list?", "_client": "c"}, st)
        self.assertEqual([c.args[0] for c in asked.call_args_list], ["honcho"])

    def test_a_person_is_kept_when_a_company_carries_the_same_or_a_named_name(self):
        st = {"client": gi.MemoryClient(), "store": gi.MemoryStore(), "now": lambda: T0 + timedelta(hours=1)}
        nodes, edges = people(["Pat Quill"])
        for name in ("Pat Quill", "Harbor Records"):
            nodes.append({"kind": "Company", "co": graph_life_key.key("co", name), "name": name})
        graph(st, nodes, edges)
        with (
            mock.patch.object(gt, "_canonical_allowed", return_value=True),
            mock.patch.object(gt, "_asked", return_value=[]) as asked,
        ):
            gt.ask_sources({"question": "Is Pat Quill at Harbor Records a person?", "_client": "c"}, st)
        read = [c.args[1].get("entity") for c in asked.call_args_list if c.args[0] == "graph"]
        self.assertEqual(read, ["Person:Pat Quill"])

    def test_other_ways_of_asking_whether_a_name_is_a_person_do_not_read_the_company(self):
        st = {"client": gi.MemoryClient(), "store": gi.MemoryStore(), "now": lambda: T0 + timedelta(hours=1)}
        nodes, edges = people(["Pat Quill"])
        nodes.append({"kind": "Company", "co": graph_life_key.key("co", "Harbor Records"), "name": "Harbor Records"})
        graph(st, nodes, edges)
        ends = ("a real person", "in the people list", "a contact", "one of the people I know")
        with (
            mock.patch.object(gt, "_canonical_allowed", return_value=True),
            mock.patch.object(gt, "_asked", return_value=[]) as asked,
            mock.patch.object(gt, "_title_match", return_value=[]),
        ):
            for end in ends:
                gt.ask_sources({"question": f"Is Harbor Records {end}?", "_client": "c"}, st)
        self.assertEqual({c.args[0] for c in asked.call_args_list}, {"honcho"})

    def test_a_lone_first_name_offers_the_people_and_still_reads_memory(self):
        st = served(gi.MemoryClient, ["Pat Quill", "Pat Ross"])
        memory = {"facts": [{"subject": "memory m1", "value": "Pat's numbers are entered by hand."}]}
        memory |= {"freshness": "fresh", "provenance": {"source": "honcho", "fetched_at": "Nov 28 2026, 1:00 PM CT"}}
        with (
            mock.patch.object(gt, "_canonical_allowed", return_value=True),
            mock.patch.object(gt, "_asked", return_value=memory),
            mock.patch.object(gt, "_title_match", return_value=[]),
        ):
            out = gt.ask_sources({"question": "How are Pat's numbers entered?", "_client": "c"}, st)
        self.assertEqual((out["status"], len(out["candidates"])), ("AMBIGUOUS", 2))
        self.assertEqual([f["subject"] for f in out["facts"]], ["memory m1"])

    def test_a_caller_without_the_graph_right_starts_no_people_read_from_a_first_name(self):
        st = served(gi.MemoryClient, ["Pat Quill", "Pat Ross"])
        memory = {"facts": [], "freshness": "fresh", "provenance": {"source": "honcho", "fetched_at": "Nov 28 2026"}}
        with (
            mock.patch.object(gt, "_canonical_allowed", return_value=False),
            mock.patch.object(gt, "_asked", return_value=memory),
            mock.patch.object(gt, "_title_match", return_value=[]),
            mock.patch.object(gt, "_people_named") as read,
        ):
            out = gt.ask_sources({"question": "How are Pat's numbers?", "_client": "c"}, st)
            self.assertEqual(gt._discover_target("How are Pat's numbers?", st, None), (None, False))
        read.assert_not_called()
        self.assertNotIn("candidates", out)

    def test_a_fact_that_only_matches_the_name_does_not_outrank_one_that_says_what_was_asked(self):
        def fact(subject, value, authority="derived"):
            return {"subject": subject, "value": value, "authority": authority}

        role, status = fact("AT in Role:1 (Builder)", "confirmed"), fact("status LOS8-1", "Done", "canonical")
        memory = fact("memory m1", "Harbor Works V8 is deferred to spring.")
        got = gt._asked_first("Is Harbor Works V8 deferred?", "Company:Harbor Works", [role, memory, status])
        self.assertEqual(got, [memory, status, role])
        self.assertEqual(
            gt._asked_first("Who is Harbor Works?", "Company:Harbor Works", [role, memory]), [role, memory]
        )

    def test_a_caller_without_the_right_starts_no_read_of_a_capitalized_name(self):
        nodes, edges = [{"kind": "Company", "co": graph_life_key.key("co", "Quill"), "name": "Quill"}], []
        client, store = gi.MemoryClient(), gi.MemoryStore()
        gi.apply(client, store, gt.NS, nodes, edges, T0)
        st = {"client": client, "store": store, "now": lambda: T0 + timedelta(hours=1)}
        real = gt._served
        with mock.patch.object(gt, "_served", side_effect=real) as read:
            self.assertEqual(gt._discover_target("Who is Quill?", st, None), (None, False))
            self.assertEqual(read.call_count, 0)  # no right: nothing is probed
            self.assertEqual(
                gt._discover_target("Who is Quill?", st, None, reader=True), ({"entity": "Company:Quill"}, False)
            )
            self.assertEqual(read.call_count, 2)

    def test_a_caller_without_the_people_right_sees_no_namesake_and_the_people_routes_are_kept(self):
        st = {"client": gi.MemoryClient(), "store": gi.MemoryStore(), "now": lambda: T0 + timedelta(hours=1)}
        nodes, edges = [], []
        for mark, company in (("a@example.com", "Acme 0"), ("b@example.com", "Acme 1")):
            who, co = graph_life_key.key("person", f"pat quill {mark}"), graph_life_key.key("co", company)
            nodes += [
                {"kind": "Person", "person": who, "name": "Pat Quill"},
                {"kind": "Company", "co": co, "name": company},
            ]
            edges.append({"type": "WORKS_AT", "src": f"Person:{who}", "dst": f"Company:{co}", **PROV})
        st = graph(st, nodes, edges)
        ask = "What did Pat Quill say?"
        self.assertEqual(gt._discover_target(ask, st, None), (None, False))  # no right: nothing of the two is shown
        self.assertEqual(len(gt._discover_target(ask, st, None, reader=True)[1]), 2)
        for question in ("Who is helping with records?", "Who was at Harbor?", "Who were at Harbor?"):
            self.assertTrue(gt.PEOPLE_QUESTION.search(question), question)
        self.assertFalse(gt.PEOPLE_QUESTION.search("Who is the delivery lead?"))
        self.assertFalse(gt.PEOPLE_QUESTION.search("Who is Sterling Bank?"))  # a name that ends in ing is not a verb


if __name__ == "__main__":
    unittest.main()
