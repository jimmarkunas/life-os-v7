"""the start-of-session Buzz self-check prints one OK or MISSING line and never posts."""

import importlib.util
import io
import json
import pathlib
import unittest

PATH = pathlib.Path(__file__).resolve().parents[2] / "lifeos" / "edge" / "agent_start" / "mac" / "buzz_selfcheck.py"
spec = importlib.util.spec_from_file_location("buzz_selfcheck", PATH)
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)

CAPS = {
    "identity": {"client": "claude-code", "communities": {"buzz-production": "key:x"}},
    "publish": {"message": {"available": True, "reason": None}},
    "writable_channels": {"buzz-production": ["a", "b"]},
}


class Bridge:
    def __init__(self, caps=None, secret=True, reply=None):
        self.caps, self.secret, self.reply, self.sent = caps, secret, reply, []

    def keychain_secret(self, credential):
        if not self.secret:
            raise SystemExit("no Keychain item")
        return "lm1.secret"

    def relay_line(self, line, token, control, run=None):
        self.sent.append(json.loads(line)["params"]["name"])
        if self.reply is not None:
            return self.reply
        return json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "result": {
                    "isError": False,
                    "content": [{"type": "text", "text": json.dumps({"ok": True, "data": self.caps})}],
                },
            }
        )


def run(bridge, *argv):
    out = io.StringIO()
    code = S.main(list(argv), bridge=bridge, out=out)
    return code, out.getvalue()


class SelfCheck(unittest.TestCase):
    def test_ok_is_one_line_and_only_reads_capabilities(self):
        bridge = Bridge(CAPS)
        code, line = run(bridge)
        self.assertEqual((code, line.count("\n"), line.startswith("OK Buzz buzz-production writable")), (0, 1, True))
        self.assertEqual(bridge.sent, ["buzz_capabilities"])  # nothing is posted
        self.assertNotIn("lm1.secret", line)

    def test_each_missing_item_is_named_exactly(self):
        cases = [
            (Bridge(secret=False), "MISSING Keychain item lifeos-mcp-mac-claude-code"),
            (
                Bridge(
                    reply=json.dumps(
                        {"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": "lifeos_mcp_unreachable"}}
                    )
                ),
                "MISSING the Oracle Buzz MCP",
            ),
            (
                Bridge({**CAPS, "identity": {"client": "x", "communities": {"life-os": "k"}}}),
                "MISSING community buzz-production for credential mac-claude-code (it holds: life-os)",
            ),
            (
                Bridge({**CAPS, "publish": {"message": {"available": False, "reason": "write_disabled"}}}),
                "MISSING write on buzz-production: write_disabled",
            ),
            (
                Bridge({**CAPS, "writable_channels": {"buzz-production": []}}),
                "MISSING a writable buzz-production channel",
            ),
            (Bridge(reply="not json"), "MISSING a readable buzz_capabilities answer"),
        ]
        for bridge, expected in cases:
            code, line = run(bridge)
            self.assertEqual((code, line.count("\n")), (1, 1), expected)
            self.assertTrue(line.startswith(expected), (line, expected))

    def test_no_bridge_is_named(self):
        S.load_bridge, real = (lambda: None), S.load_bridge
        try:
            self.assertTrue(run(None)[1].startswith("MISSING lifeos_mcp_stdio.py"))
        finally:
            S.load_bridge = real


if __name__ == "__main__":
    unittest.main()
