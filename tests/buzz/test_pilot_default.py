"""a client that lives only on the pilot (Claude Code, OpenClaw) defaults to it and is not offered the hosted-only legacy tools."""

import unittest
from unittest import mock

from lifeos.buzz import mcp as buzz_mcp
from tests.buzz.test_contract import WHO, setUpModule, setup, tearDownModule, tool  # noqa: F401

PILOT = {
    "client": "claude-code",
    "communities": ("life-os", "pilot"),  # granted life-os too, as the real credential is, but keyed on the pilot only
    "scopes": {"buzz:read", "buzz:write"},
}
BOTH = {"client": "claude", "communities": ("life-os", "pilot"), "scopes": {"buzz:read", "buzz:write"}}


def names(who):
    _, relay = setup()
    out = buzz_mcp.rpc(relay, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, who)["result"]["tools"]
    return [t["name"] for t in out]


class PilotDefault(unittest.TestCase):
    def test_a_pilot_only_identity_is_not_offered_the_hosted_legacy_tools(self):
        self.assertEqual(names(PILOT), ["buzz_capabilities", "buzz_read", "buzz_publish"])
        self.assertIn("buzz_post_message", names(WHO))  # hosted identities keep them, unchanged

    def test_capabilities_name_the_default_community(self):
        _, relay = setup()
        data = tool(relay, "buzz_capabilities", PILOT)[1]["data"]
        self.assertEqual((data["default_community"], data["legacy_tools"]), ("buzz-production", []))
        self.assertIsNone(tool(relay, "buzz_capabilities", WHO)[1]["data"]["default_community"])

    def test_publish_without_a_community_posts_on_the_pilot(self):
        _, relay = setup()
        with mock.patch.object(relay, "post_message", return_value={"status": "sent_not_read_back"}) as post:
            err, out = tool(
                relay,
                "buzz_publish",
                PILOT,
                operation="message",
                arguments={"channel": "c", "text": "hello", "idempotency_key": "k1"},
            )
        self.assertFalse(err, out)
        self.assertEqual(post.call_args.args[0], "buzz-production")

    def test_the_old_name_pilot_is_still_accepted_and_means_buzz_production(self):
        """LIFE-1238: a client that still says community pilot reaches the same community; the answer uses the new name."""
        _, relay = setup()
        with mock.patch.object(relay, "post_message", return_value={"status": "sent_not_read_back"}) as post:
            err, out = tool(
                relay,
                "buzz_publish",
                PILOT,
                operation="message",
                community="pilot",
                arguments={"channel": "c", "text": "hello", "idempotency_key": "k2"},
            )
        self.assertFalse(err, out)
        self.assertEqual(post.call_args.args[0], "buzz-production")
        names_ = tool(relay, "buzz_capabilities", PILOT)[1]["data"]["identity"]["communities"]
        self.assertIn("buzz-production", names_)
        self.assertNotIn("pilot", names_)

    def test_a_client_that_is_not_pilot_only_still_must_name_a_community(self):
        _, relay = setup()
        err, out = tool(
            relay,
            "buzz_publish",
            BOTH,
            operation="message",
            arguments={"channel": "c", "text": "hello", "idempotency_key": "k2"},
        )
        self.assertEqual((err, out["error"]), (True, "community_required"))


if __name__ == "__main__":
    unittest.main()
