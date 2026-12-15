"""system_status: one fixed read per system, status words and counts only. Fabricated records and fake clients only."""

from datetime import datetime
import json
import unittest
from unittest import mock

from lifeos.platform.graph import graph_index as gi, graph_tools as gt

T0 = datetime(2026, 11, 28, 12, 0, 0)


class _Status(unittest.TestCase):
    """system_status: one fixed read per system, status words and counts only, an unreadable one named unknown or no."""

    class Aura:
        def totals(self):
            return 7, 9

    class Down:
        def totals(self):
            raise OSError("secret host name")

    class Memory:
        def listing(self, workspace):
            return [{}, {}, {}]

    def status(self, **parts):
        client, store = gi.MemoryClient(), gi.MemoryStore()
        nodes, edges = gi.fixture()
        gi.apply(client, store, gt.NS, nodes, edges, T0)
        have = {"store": store, "client": self.Aura(), "honcho_client": self.Memory(), **parts}
        out = gt.run("system_status", {}, {k: v for k, v in have.items() if v is not None})
        return {row["system"]: row for row in out["systems"]}, out

    def test_all_three_answer_with_counts_and_no_other_text(self):
        rows, out = self.status()
        self.assertEqual(
            {k: v["reachable"] for k, v in rows.items()}, dict.fromkeys(("oracle", "auradb", "honcho"), "yes")
        )
        self.assertEqual(
            (rows["auradb"]["nodes"], rows["auradb"]["relationships"], rows["honcho"]["memories"]), (7, 9, 3)
        )
        self.assertEqual(rows["oracle"]["graph_generation"], 1)
        self.assertRegex(rows["auradb"]["last_read"], r"CT$")
        self.assertEqual(set(rows["honcho"]), {"system", "reachable", "last_read", "memories"})

    def test_a_missing_connection_is_unknown_and_a_failed_read_is_no_without_repeating_the_failure(self):
        rows, out = self.status(client=self.Down(), honcho_client=None)
        self.assertEqual((rows["auradb"]["reachable"], rows["auradb"]["nodes"]), ("no", "unknown"))
        self.assertEqual((rows["honcho"]["reachable"], rows["honcho"]["memories"]), ("unknown", "unknown"))
        self.assertEqual(rows["oracle"]["reachable"], "yes")
        self.assertNotIn("secret", json.dumps(out))

    def test_every_host_of_the_service_owner_table_is_a_row_with_counts_and_the_unknown_owners_are_named(self):
        _rows, out = self.status()
        hosts = {row["host"]: row for row in out["hosts"]}
        self.assertEqual(set(hosts), {"oracle", "macbook-pro", "mac-mini", "tailscale"})
        self.assertTrue(all(row["reachable"] == "yes" and row["services"] > 0 for row in hosts.values()))
        self.assertEqual(hosts["tailscale"]["owners_unknown"], 1)
        self.assertEqual([row["host"] for row in out["owners_unknown"]], ["tailscale"])
        self.assertRegex(out["provenance"]["service_owners_checked"], r"CT$")

    def test_an_unreadable_service_owner_table_is_unknown_and_the_rest_still_answers(self):
        with mock.patch.object(gt.service_owners, "SOURCE", gt.service_owners.SOURCE.with_name("missing.json")):
            rows, out = self.status()
        self.assertEqual((out["hosts"], out["provenance"]["service_owners_checked"]), ([], "unknown"))
        self.assertEqual(rows["auradb"]["reachable"], "yes")

    def test_the_switch_is_not_needed_and_the_operation_is_read_only_personal(self):
        self.assertEqual(gt.route("system_status", {}, None)[1], "read")
        self.assertRaises(gt.GraphError, gt.run, "system_status", {"workspace": "Bytalos"}, {})


if __name__ == "__main__":
    unittest.main()
