"""A harness credential's startup call opens one run; the model's own calls under it pass the startup gate, and a call with no run is refused."""

import json
import unittest

from lifeos.buzz import startup_rule
from tests.buzz.test_remote_mcp import Credentials


class StartupRun(Credentials):
    CALL = {"jsonrpc": "2.0", "id": 1, "method": "tools/call"}

    def say(self, tok, name, arguments=None, run=None):
        params = {"name": name, "arguments": arguments or {}}
        if run:
            params["_meta"] = {"openai/session": run}
        _status, raw, _ = self.req("POST", "/mcp", {**self.CALL, "params": params}, tok, prime=False)
        return json.loads(json.loads(raw)["result"]["content"][0]["text"])

    def test_the_run_opened_by_the_startup_call_covers_the_models_own_calls(self):
        self.start(access=self.access())
        tok = self.tok("hermes-main")
        read = {"operation": "list_communities"}
        self.assertEqual(self.say(tok, "buzz_read", read)["error"], "startup_required")
        first = self.say(tok, "buzz_capabilities", run="run-one")
        self.assertTrue(first["ok"])
        self.assertTrue(self.say(tok, "buzz_read", read)["ok"])
        self.assertEqual(self.say(tok, "buzz_read", read, run="run-two")["error"], "startup_required")

    def test_a_credential_that_is_not_a_harness_still_keys_on_its_token(self):
        self.start(access=self.access())
        tok = self.tok("mac-claude-code")
        self.say(tok, "buzz_capabilities")
        self.assertTrue(self.say(tok, "buzz_read", {"operation": "list_communities"})["ok"])

    def test_capabilities_carries_the_start_order_and_the_exact_sources_line(self):
        self.start(access=self.access())
        data = self.say(self.tok("hermes-main"), "buzz_capabilities", run="run-one")["data"]
        rule = data["startup_rule"]
        sources = data["startup_sources"]
        self.assertEqual(rule["start_order"], list(startup_rule.START_ORDER))
        self.assertEqual(
            rule["sources_line"],
            startup_rule.sources_line(sources["agent_bootstrap"]["revision"], sources["memory_md"]["revision"]),
        )


if __name__ == "__main__":
    unittest.main()
