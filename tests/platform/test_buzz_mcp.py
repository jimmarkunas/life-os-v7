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

    def test_a_null_optional_field_is_read_as_omitted_and_a_null_required_one_is_still_refused(self):
        seen = []

        def capture(relay, community, args):
            seen.append(args.copy())
            return args, None

        params = {**mcp.READ["granola_search"][1], "id": ("str", True)}
        readers = {"granola_search": ("granola", params, capture)}
        actor = {"client": "duet", "facts": {}, "communities": ("life-os",), "scopes": {"buzz:read"}}
        with (
            patch.object(mcp, "native_first", None),
            patch.object(mcp, "READ", {**mcp.READ, **readers}),
            patch.object(mcp.buzz_channel, "with_channel", side_effect=lambda r, c, a, p, e: a),
            patch.object(mcp.buzz_receipts, "seen", side_effect=lambda w, result: result),
        ):
            call = lambda a: mcp.dispatch(
                relay=type("Relay", (), {"keys": {}})(),
                name="buzz_read",
                args={"operation": "granola_search", "community": "life-os", "arguments": a},
                who=actor,
            )
            call({"id": "x", "query": None, "from_date": "2026-09-01", "to_date": None})
            with self.assertRaises(mcp.BuzzError):
                call({"id": None})
        self.assertEqual([sorted(a) for a in seen], [["_client", "from_date", "id"]])


if __name__ == "__main__":
    unittest.main()
