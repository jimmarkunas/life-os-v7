"""the private Buzz Production relay is one more community of the governed MCP service, only behind BUZZ_RELAY=production, with the
production Relay client and a.
"""

import hashlib
import json
import unittest

from lifeos.buzz import nip98
from lifeos.buzz.relay import BuzzError, Relay
from lifeos.platform.buzz import buzz_production, relay_choice, window_keys

CHANNEL = "11111111-2222-4333-8444-555555555555"
CLAUDE_KEY, CHATGPT_KEY, HOSTED_KEY = "21" * 32, "22" * 32, "23" * 32


def relays(calls):
    def transport(method, url, headers, body, timeout=15):
        calls.append((url, headers["Authorization"]))
        return 200, json.dumps([]).encode()

    hosted = {"life-os": "https://x.communities.buzz.xyz"}
    return {
        i: Relay(dict(hosted), {"life-os": nip98.secret_from(HOSTED_KEY)}, transport=transport)
        for i in ("claude", "chatgpt")
    }


class DispatchCompleted(unittest.TestCase):
    def test_a_dispatch_is_completed_only_by_that_windows_own_signed_completion_of_that_key(self):
        seen, secret = [], nip98.secret_from(CLAUDE_KEY)
        who_is = "key:" + nip98.pubkey(secret)[:16]
        ident = hashlib.sha256(f"buzz-production|{CHANNEL}|{who_is}|k-1-turn-1".encode()).hexdigest()[:32]

        def transport(method, url, headers, body, timeout=15):
            seen.append(json.loads(body)[0])
            return 200, json.dumps([{"pubkey": "aa" * 32, "tags": [["t", "completion"], ["k", ident]]}]).encode()

        who = {("buzz-production", "vsc-cc1"): "aa" * 32, ("buzz-production", "app-cc1"): "bb" * 32}
        relay = Relay({"buzz-production": "https://x"}, {"buzz-production": secret}, {("buzz-production", CHANNEL)}, transport=transport, recipients=who)  # fmt: skip
        got = [window_keys.completed(relay, "buzz-production", "LIFE-1", "k-1", w) for w in ("vsc-cc1", "app-cc1", "app-cc9")]  # fmt: skip
        self.assertEqual(
            got, [True, False, False]
        )  # another window's event, or a window with no key of its own, is none
        self.assertEqual((seen[0]["#c"], "#k" in seen[0], "#t" in seen[0]), (["LIFE-1"], False, False))


class ProductionCommunity(unittest.TestCase):
    def test_hosted_is_the_default_and_the_buzz_production_is_refused(self):
        for env in (
            {},
            {"BUZZ_RELAY": ""},
            {"BUZZ_RELAY": "hosted", "BUZZ_PRODUCTION_CHANNEL": CHANNEL, "BUZZ_KEY_CLAUDE_PRODUCTION": CLAUDE_KEY},
        ):
            calls, rs = [], None
            rs = relays(calls)
            self.assertEqual(buzz_production.wire(env, rs, nip98.secret_from), ())
            with self.assertRaises(BuzzError) as caught:
                rs["claude"].get_messages("buzz-production", CHANNEL)
            self.assertEqual((caught.exception.code, calls), ("community_not_authorized", []))

    def test_production_mode_wires_only_the_identity_that_has_a_key_to_the_relay_address_and_one_channel(self):
        calls = []
        rs = relays(calls)
        env = {
            "BUZZ_RELAY": "production",
            "RELAY_URL": "wss://relay.example.invalid:3100",
            "BUZZ_PRODUCTION_CHANNEL": CHANNEL.upper(),
            "BUZZ_KEY_CLAUDE_PRODUCTION": CLAUDE_KEY,
        }
        self.assertEqual(buzz_production.wire(env, rs, nip98.secret_from), ("claude",))
        rs["claude"].get_messages("buzz-production", CHANNEL)
        self.assertEqual(calls[0][0], "https://relay.example.invalid:3100/query")
        self.assertTrue(calls[0][1].startswith("Nostr "))
        self.assertEqual(rs["claude"].writes, {("buzz-production", CHANNEL)})
        with self.assertRaises(BuzzError) as caught:
            rs["chatgpt"].get_messages("buzz-production", CHANNEL)
        self.assertEqual(caught.exception.code, "community_not_authorized")
        calls.clear()
        rs["claude"].get_messages("life-os", CHANNEL)  # a hosted community is untouched
        self.assertEqual(calls[0][0], "https://x.communities.buzz.xyz/query")

    def test_the_retired_names_are_not_read(self):
        rs = relays([])
        env = {
            "BUZZ_RELAY": "production",
            "RELAY_URL": "wss://relay.example.invalid:3100",
            "BUZZ_PILOT_CHANNEL": CHANNEL,
            "BUZZ_KEY_CLAUDE_PILOT": CLAUDE_KEY,
        }
        with self.assertRaises(ValueError) as caught:
            buzz_production.wire(env, rs, nip98.secret_from)
        self.assertEqual(str(caught.exception), "BUZZ_PRODUCTION_CHANNEL")
        with self.assertRaises(ValueError):
            relay_choice.mode({"BUZZ_RELAY": "pilot"})

    def test_a_bad_mode_or_channel_stops_the_service_naming_only_the_setting(self):
        for env, name in (
            ({"BUZZ_RELAY": "Pilot2"}, "BUZZ_RELAY"),
            ({"BUZZ_RELAY": "production"}, "BUZZ_PRODUCTION_CHANNEL"),
            (
                {
                    "BUZZ_RELAY": "production",
                    "RELAY_URL": "wss://relay.example.invalid:3100",
                    "BUZZ_PRODUCTION_CHANNEL": "not-a-uuid",
                    "BUZZ_KEY_CLAUDE_PRODUCTION": CLAUDE_KEY,
                },
                "BUZZ_PRODUCTION_CHANNEL",
            ),
        ):
            with self.assertRaises(ValueError) as caught:
                buzz_production.wire(env, relays([]), nip98.secret_from)
            self.assertEqual(str(caught.exception), name)

    def test_the_relay_address_comes_from_relay_url_and_a_missing_one_is_named(self):
        self.assertEqual(
            relay_choice.relay_url({"RELAY_URL": "wss://r.example.invalid:3100/"}), "https://r.example.invalid:3100"
        )
        for bad in ({}, {"RELAY_URL": "https://"}, {"RELAY_URL": "http://127.0.0.1:3100"}):
            with self.assertRaises(ValueError) as caught:
                relay_choice.relay_url(bad)
            self.assertEqual(str(caught.exception), "RELAY_URL")


class SeveralChannels(unittest.TestCase):
    """the four channels that match the hosted names are writable beside the production channel"""

    def test_a_comma_list_wires_every_channel_and_one_bad_entry_refuses_the_whole_setting(self):
        second = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
        relay = type("R", (), {"urls": {}, "keys": {}, "writes": set()})()
        wired = buzz_production.wire(
            {
                "BUZZ_RELAY": "production",
                "RELAY_URL": "wss://relay.example.invalid:3100",
                "BUZZ_PRODUCTION_CHANNEL": f"{CHANNEL}, {second.upper()}",
                "BUZZ_KEY_CLAUDE_PRODUCTION": CLAUDE_KEY,
            },
            {"claude": relay},
            lambda v: v,
        )
        self.assertEqual(
            (wired, relay.writes), (("claude",), {("buzz-production", CHANNEL), ("buzz-production", second)})
        )
        with self.assertRaises(ValueError) as caught:
            buzz_production.wire(
                {
                    "BUZZ_RELAY": "production",
                    "RELAY_URL": "wss://relay.example.invalid:3100",
                    "BUZZ_PRODUCTION_CHANNEL": f"{CHANNEL},nope",
                    "BUZZ_KEY_CLAUDE_PRODUCTION": CLAUDE_KEY,
                },
                {"claude": relay},
                lambda v: v,
            )
        self.assertEqual(str(caught.exception), "BUZZ_PRODUCTION_CHANNEL")


if __name__ == "__main__":
    unittest.main()
