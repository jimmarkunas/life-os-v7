"""The twin comparison counts a changed record and never asks about a suppressed one."""

import sys
import unittest

from lifeos.platform.graph import graph_index as gi

sys.path.insert(0, "tools")
import graph_index_queries as q  # noqa: E402


def two(hide=()):
    n, e = gi.fixture()[:2]
    n = {gi.node_id(x): {**x, "suppressed": gi.node_id(x) in hide} for x in n}
    e = {gi.edge_key(x): {**x, "suppressed": False} for x in e}
    left = type(
        "C",
        (),
        {
            "read_namespace": lambda self, ns: (
                *(({k: {**v, "suppressed": False} for k, v in n.items()}, e) if ns == gi.NS_BUILD else (n, e)),
                0,
            )
        },
    )
    return left()


class Twin(unittest.TestCase):
    def test_equal_records_answer_alike_and_a_suppressed_one_changes_the_answers(self):
        self.assertEqual(set(q.compare(two())["differ"].values()), {0})
        self.assertTrue(any(q.compare(two({"Requirement:REQ-9001"}))["differ"].values()))
