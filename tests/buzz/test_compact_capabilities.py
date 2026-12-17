"""buzz_capabilities answers with one short line per read operation; names, parameters and the frozen fingerprint do not change."""

import json
import unittest
from types import SimpleNamespace

from lifeos.buzz import mcp
from lifeos.platform.gate import mcp_access

FINGERPRINT = "b1598dea4989b3fbe28616d46716dbab08443c85c08b75b83c06e5c7af75da6d"
WHO = {"client": "claude", "communities": (), "scopes": {"buzz:read", "buzz:write"}}


def caps():
    return mcp.capabilities(SimpleNamespace(keys={}, writes=set(), recipients=set(), may_address=False), WHO)


class CompactCapabilities(unittest.TestCase):
    def test_fingerprint_is_the_frozen_one(self):
        self.assertEqual(caps()["fingerprint"], FINGERPRINT)
        self.assertEqual(mcp.fingerprint(), FINGERPRINT)

    def test_every_operation_keeps_its_parameters_and_flags(self):
        c = caps()
        self.assertEqual(set(c["read"]), set(mcp.READ))
        self.assertEqual(set(c["publish"]), set(mcp.PUBLISH))
        for n, (_, params, _) in mcp.READ.items():
            if params:
                self.assertIn(f"({mcp.capability_args(params)})", c["read"][n])
            self.assertNotIn("unavailable", c["read"][n])
        for n, entry in c["publish"].items():
            for key in ("args", "available", "reason"):
                self.assertIn(key, entry, n)
        self.assertEqual(
            mcp.capability_args({"channel": ("str", True), "limit": ("int", False)}), "channel, limit?:int"
        )

    def test_every_summary_is_short(self):
        c = caps()
        for n, (d, _, _) in mcp.READ.items():
            self.assertTrue(c["read"][n].startswith(mcp_access.brief(d)), n)
        for n, v in c["publish"].items():
            self.assertLessEqual(len(v["summary"]), 64, n)
            self.assertTrue(v["summary"], n)
        self.assertIn("format", c)

    def test_size_fits_a_20000_character_tool_result_escaped_twice(self):
        # OpenClaw cuts an exec result at 20,000 characters; the report reaches it as JSON inside JSON inside JSON
        text = json.dumps(caps(), separators=(",", ":"))
        self.assertLess(len(json.dumps([{"text": json.dumps({"content": [{"text": text}]})}])), 17000)

    def test_tool_call_answers_in_compact_json(self):
        relay = SimpleNamespace(keys={}, writes=set(), recipients=set(), may_address=False)
        res = mcp.rpc(
            relay,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "buzz_capabilities", "arguments": {}},
            },
            WHO,
        )
        text = res["result"]["content"][0]["text"]
        self.assertNotIn('": ', text)
        self.assertEqual(json.loads(text)["data"]["fingerprint"], FINGERPRINT)

    def test_brief_cuts_at_the_first_sentence(self):
        self.assertEqual(mcp_access.brief("One thing. Another thing."), "One thing. Another thing.")
        long = "Short head. " + "x " * 100
        self.assertEqual(mcp_access.brief(long), "Short head")


if __name__ == "__main__":
    unittest.main()
