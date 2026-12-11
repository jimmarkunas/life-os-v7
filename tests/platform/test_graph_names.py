"""The personal graph readers return each node's readable name next to its key, and a goal, task or any personal kind is
asked for by exact name or by key. Invented names only."""

from datetime import datetime, timedelta
import unittest

from lifeos.platform.graph import graph_index as gi, graph_tools as gt
from lifeos.platform.graph.graph_life_key import id_key

T0 = datetime(2026, 11, 28, 12, 0, 0)
REF = "jira:JFM"


def evidence():
    return {"ws": "Personal", "evidence_at": "2026-11-30", "basis": "confirmed", "ref": REF}


class Names(unittest.TestCase):
    def setUp(self):
        self.goal = {
            "kind": "Goal",
            "goal": id_key("goal", "JFM-1"),
            "name": "Plant the Zebra Garden",
            "status": "Open",
        }
        self.twin = {"kind": "Goal", "goal": id_key("goal", "JFM-2"), "name": "Plant the zebra garden!"}
        self.task = {"kind": "Task", "task": id_key("task", "JFM-11"), "name": "Buy Zebra Seeds"}
        self.bare = {"kind": "Task", "task": id_key("task", "JFM-12")}
        nodes = [self.goal, self.task, self.bare, {"kind": "SourceRef", "src": REF}]
        edges = [
            {"type": "PART_OF", "src": gi.node_id(t), "dst": gi.node_id(self.goal), **evidence()}
            for t in (self.task, self.bare)
        ]
        self.client, self.store = gi.MemoryClient(), gi.MemoryStore()
        gi.apply(self.client, self.store, gt.NS, nodes, edges, T0)

    def ask(self, entity, op="graph_related"):
        state = {
            "client": self.client,
            "store": self.store,
            "now": lambda: T0 + timedelta(hours=1),
            "switch": lambda: True,
        }
        return gt.run(op, {"entity": entity}, state)

    def test_a_goal_by_its_name_returns_its_tasks_with_their_names(self):
        for entity in ("Goal:Plant the Zebra Garden", "Goal:plant the zebra garden", "Goal:JFM-1"):
            got = self.ask(entity)
            self.assertEqual(got["name"], "Plant the Zebra Garden")
            self.assertEqual(sorted(r.get("name", "") for r in got["related"]), ["", "Buy Zebra Seeds"])
            self.assertTrue(all(r["direction"] == "in" and r["type"] == "PART_OF" for r in got["related"]))

    def test_a_task_by_name_key_or_jira_key_and_the_goal_comes_back_named(self):
        for entity in ("Task:Buy Zebra Seeds", "Task:jfm-11", "Task:" + self.task["task"]):
            got = self.ask(entity)
            self.assertEqual([(r["direction"], r["name"]) for r in got["related"]], [("out", "Plant the Zebra Garden")])

    def test_ask_sources_facts_carry_the_name(self):
        state = {
            "client": self.client,
            "store": self.store,
            "now": lambda: T0 + timedelta(hours=1),
            "switch": lambda: True,
        }
        facts = gt._asked("graph", {"entity": "Task:Buy Zebra Seeds", "question": "q"}, state, T0 + timedelta(hours=1))[
            "facts"
        ]
        self.assertTrue(any("(Plant the Zebra Garden)" in f["subject"] for f in facts))

    def test_an_unknown_name_is_not_found_and_two_equal_names_are_ambiguous(self):
        with self.assertRaises(gt.GraphError) as caught:
            self.ask("Goal:Nothing Like That")
        self.assertEqual(caught.exception.reason, "not_found")
        gi.apply(self.client, self.store, gt.NS, [self.goal, self.twin], [], T0 + timedelta(minutes=1))
        with self.assertRaises(gt.GraphError) as caught:
            self.ask("Goal:Plant the Zebra Garden")
        self.assertEqual(caught.exception.reason, "invalid_argument")

    def test_every_personal_kind_is_accepted_by_name(self):
        for kind in ("Company", "Person", "Goal", "Task", "Role", "Meeting", "Page"):
            self.assertTrue(gt.LIFE_ENTITY.match(f"{kind}:Some Name"), kind)
        for bad in ("Task:x", "Role:a\nb", "Ticket:Some Name"):
            self.assertFalse(gt.LIFE_ENTITY.match(bad), bad)
