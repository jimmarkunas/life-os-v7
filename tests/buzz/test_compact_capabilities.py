"""buzz_capabilities answers with short summaries; names, parameters and the frozen fingerprint do not change."""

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
            self.assertEqual(
                c["read"][n]["parameters"], {k: {"type": t, "required": q} for k, (t, q) in params.items()}
            )
            for key in ("scope", "available", "reason"):
                self.assertIn(key, c["read"][n])

    def test_summaries_are_short_but_rule_heavy_ones_stay_whole(self):
        c = caps()
        for n, (full, _, _) in mcp.READ.items():
            got = c["read"][n]["summary"]
            if n in mcp_access.FULL_TEXT:
                self.assertEqual(got, full)
            else:
                self.assertLessEqual(len(got), 96)
                self.assertTrue(got and full.startswith(got.rstrip("…").rstrip()[:20]))
        self.assertTrue(set(mcp_access.FULL_TEXT) <= set(mcp.READ))
        self.assertIn("summaries", c)

    def test_size_is_well_under_the_old_43_kb(self):
        self.assertLess(len(json.dumps(caps(), separators=(",", ":"))), 34000)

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
        self.assertEqual(mcp_access.brief("x", "One thing. Another thing."), "One thing. Another thing.")
        long = "Short head. " + "x " * 100
        self.assertEqual(mcp_access.brief("x", long), "Short head")


if __name__ == "__main__":
    unittest.main()
