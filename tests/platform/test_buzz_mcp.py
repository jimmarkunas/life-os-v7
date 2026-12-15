"""(synthetic) Provider identity context is bound only from the verified gateway client."""

import unittest
from unittest.mock import patch

from lifeos.buzz import mcp


class ProviderIdentity(unittest.TestCase):
    def test_calendar_and_granola_receive_the_verified_client_label(self):
        seen = []

        def capture(relay, community, args):
            seen.append((community, args.copy()))
            return args, None

        readers = {
            "calendar_events": ("calendar", {"account": ("str", True)}, capture),
            "granola_search": ("granola", {"account": ("str", True)}, capture),
        }
        actor = {
            "client": "codex",
            "facts": {"credential": "graph-refresh"},
            "communities": ("life-os",),
            "scopes": {"buzz:read"},
        }
        with (
            patch.object(mcp, "native_first", None),
            patch.object(mcp, "READ", {**mcp.READ, **readers}),
            patch.object(mcp.buzz_channel, "with_channel", side_effect=lambda r, c, a, p, e: a),
            patch.object(mcp.buzz_receipts, "seen", side_effect=lambda w, result: result),
        ):
            for operation in readers:
                mcp.dispatch(
                    relay=type("Relay", (), {"keys": {}})(),
                    name="buzz_read",
                    args={"operation": operation, "community": "life-os", "arguments": {"account": "personal"}},
                    who=actor,
                )
        self.assertEqual([args["_client"] for _, args in seen], ["graph-refresh", "graph-refresh"])


if __name__ == "__main__":
    unittest.main()
