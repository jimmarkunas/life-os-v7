"""system_status: one fixed read per system, status words and counts only. Fabricated records and fake clients only."""

from datetime import datetime
import json
import unittest
from unittest import mock
import urllib.error

from lifeos.platform.graph import graph_aura, graph_index as gi, graph_tools as gt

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

    def test_graph_counts_are_reported_only_for_auradb(self):
        rows, out = self.status()
        self.assertEqual({k: v["reachable"] for k, v in rows.items()}, dict.fromkeys(("auradb", "honcho"), "yes"))
        self.assertEqual(set(rows), {"auradb", "honcho"})
        self.assertEqual(
            (rows["auradb"]["nodes"], rows["auradb"]["relationships"], rows["honcho"]["memories"]), (7, 9, 3)
        )
        self.assertRegex(rows["auradb"]["last_read"], r"CT$")
        self.assertEqual(set(rows["honcho"]), {"system", "reachable", "last_read", "memories"})

    def test_a_missing_connection_is_unknown_and_a_failed_read_is_no_without_repeating_the_failure(self):
        rows, out = self.status(client=self.Down(), honcho_client=None)
        self.assertEqual((rows["auradb"]["reachable"], rows["auradb"]["nodes"]), ("no", "unknown"))
        self.assertEqual((rows["honcho"]["reachable"], rows["honcho"]["memories"]), ("unknown", "unknown"))
        self.assertNotIn("oracle", rows)
        self.assertNotIn("secret", json.dumps(out))

    def test_every_host_of_the_service_owner_table_is_a_row_with_counts_and_every_service_has_a_known_owner(self):
        _rows, out = self.status()
        hosts = {row["host"]: row for row in out["hosts"]}
        self.assertEqual(set(hosts), {"oracle", "macbook-pro", "mac-mini", "tailscale"})
        self.assertTrue(all(row["reachable"] == "yes" and row["services"] > 0 for row in hosts.values()))
        self.assertEqual(sum(row["owners_unknown"] for row in hosts.values()), 0)
        self.assertEqual(out["owners_unknown"], [])
        self.assertRegex(out["provenance"]["service_owners_checked"], r"CT$")

    def test_an_unreadable_service_owner_table_is_unknown_and_the_rest_still_answers(self):
        with mock.patch.object(gt.service_owners, "SOURCE", gt.service_owners.SOURCE.with_name("missing.json")):
            rows, out = self.status()
        self.assertEqual((out["hosts"], out["provenance"]["service_owners_checked"]), ([], "unknown"))
        self.assertEqual(rows["auradb"]["reachable"], "yes")

    def test_details_read_fixed_statements_and_a_refused_one_is_unknown_not_down(self):
        answers = {
            gi.READ_TOTAL_NODES: (["c"], [[7]]),
            gi.READ_TOTAL_RELS: (["c"], [[9]]),
            gi.READ_VERSION: (["name", "version", "edition"], [["Neo4j Kernel", "5.27-aura", "enterprise"]]),
            gi.READ_AREA_NODES: (["area", "c"], [["gi3-prod-v1", 5], [None, 2]]),
            gi.READ_AREA_RELS: (["area", "c"], [["gi3-prod-v1", 9]]),
        }

        def opener(request, timeout):
            statement = json.loads(request.data)["statement"]
            if statement not in answers:  # the analytics read is refused by the server
                raise urllib.error.HTTPError(request.full_url, 403, "secret server text", {}, None)
            fields, values = answers[statement]
            return mock.MagicMock(**{"__enter__.return_value.read.return_value": json.dumps({"data": {"fields": fields, "values": values}}).encode()})  # fmt: skip

        driver = graph_aura.HttpDriver("neo4j+s://abc123.databases.neo4j.io", "u", "p", opener=opener)
        rows, out = self.status(client=gi.AuraClient(driver))
        details = out["auradb_details"]
        self.assertEqual((rows["auradb"]["reachable"], rows["auradb"]["nodes"]), ("yes", 7))
        self.assertEqual((details["version"], details["edition"]), ("5.27-aura", "enterprise"))
        self.assertEqual(details["records_by_area"], {"gi3-prod-v1": 5, "none": 2})
        self.assertEqual(details["links_by_area"], {"gi3-prod-v1": 9})
        self.assertEqual(
            (details["gds_procedures"], details["codes"]), ("unknown", {"gds_procedures": "AURA_REJECTED"})
        )
        self.assertRegex(details["last_read"], r"CT$")
        self.assertNotIn("secret", json.dumps(out))

    def test_the_switch_is_not_needed_and_the_operation_is_read_only_personal(self):
        self.assertEqual(gt.route("system_status", {}, None)[1], "read")
        self.assertRaises(gt.GraphError, gt.run, "system_status", {"workspace": "Bytalos"}, {})


if __name__ == "__main__":
    unittest.main()
