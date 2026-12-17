"""The checked-in gateway operation source binds metadata, handlers, and grant identities."""

import json
import unittest
from pathlib import Path

from lifeos.buzz import mcp
from lifeos.buzz import gateway_ops

ROOT = Path(__file__).resolve().parents[2]


class GatewayOps(unittest.TestCase):
    def test_every_read_and_publish_handler_has_one_source_definition(self):
        source = gateway_ops.load()
        reads = {row["name"] for row in source["operations"] if row["kind"] == "read"}
        publishes = {row["name"] for row in source["operations"] if row["kind"] == "publish"}
        self.assertEqual(reads, set(mcp.READ))
        self.assertEqual(publishes, set(mcp.PUBLISH))
        self.assertNotIn("canon_revisions", mcp.ROUTES)  # covered by existing buzz_read grants; no grant expansion

    def test_source_grants_and_capability_catalog_are_exact_generated_tables(self):
        source = gateway_ops.load()
        access = json.loads((ROOT / "lifeos/platform/mcp_access.json").read_text())
        catalog = json.loads((ROOT / "lifeos/platform/capability_catalog.json").read_text())
        self.assertEqual(access["grants"], source["grants"])
        self.assertEqual(catalog["capabilities"], source["capabilities"])

    def test_every_grant_names_a_defined_gateway_operation(self):
        source = gateway_ops.load()
        names = {row["name"] for row in source["operations"]}
        self.assertTrue(all(row["tool"] in names for row in source["grants"]))


if __name__ == "__main__":
    unittest.main()
