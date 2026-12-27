"""The existing workspace refresh syncs vector state only under its current switch."""

import unittest
from datetime import date
from unittest import mock

from lifeos.platform.graph import graph_workspace as gw
from tools import graph_workspace as refresh


class Area:
    def __init__(self, nodes):
        self.nodes = nodes
        self.reads = 0

    def read_area(self, _ns):
        self.reads += 1
        return {gw.record_id(node): node for node in self.nodes}, {}, 0

    def run(self, *_args, **_kwargs):
        return []


class GraphRefreshVectorTests(unittest.TestCase):
    def test_off_switch_skips_vector_reads(self):
        area = Area([])
        with mock.patch.object(refresh.gc, "sync") as sync:
            result = refresh.sync_vectors(area, gw.NS_REAL, "off")
        self.assertEqual(result, {"wanted": 0, "embedded": 0, "removed": 0})
        self.assertEqual(area.reads, 0)
        sync.assert_not_called()

    def test_vector_switch_passes_hidden_rows_in_the_post_load_snapshot(self):
        node = {
            "kind": "Tool",
            "ws": "Personal",
            "key": "a" * 16,
            "name": "Made-up tool",
            "source": "fixture:refresh",
            "source_version": "v2",
            "suppressed": True,
        }
        area, embed, today = Area([node]), object(), date(2026, 12, 27)
        with mock.patch.object(refresh.gc, "sync", return_value={"wanted": 0, "embedded": 0, "removed": 1}) as sync:
            result = refresh.sync_vectors(area, gw.NS_REAL, "vectors", embed=embed, today=today)
        self.assertEqual(result["removed"], 1)
        args = sync.call_args.args
        self.assertEqual(args[1], gw.NS_REAL)
        self.assertEqual(args[2], {gw.record_id(node): node})  # suppressed records are needed to retire stale vectors
        self.assertEqual(args[4:], (embed, today))


if __name__ == "__main__":
    unittest.main()
