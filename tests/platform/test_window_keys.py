"""Which key signs a window's Buzz post. Real client and signing; no relay is faked (the one network call hits a closed local port)."""

import unittest

from lifeos.buzz import nip98
from lifeos.buzz.relay import SIGNING, BuzzError, Relay
from lifeos.platform.buzz import window_keys as wk

SHARED, OWN = bytes([7]) * 32, bytes([9]) * 32
C, CHAN = wk.COMMUNITY, "11111111-2222-3333-4444-555555555555"
PLACED = {"BUZZ_KEY_WINDOW_VSC_CC1_PRODUCTION": OWN.hex()}


class WindowKey(unittest.TestCase):
    def post(self, env, window, send=lambda r: SIGNING.get() or r.keys[C]):
        relay = Relay({C: "http://127.0.0.1:9"}, {C: SHARED}, [(C, CHAN)])
        wk.wire(env, {"claude-code": relay}, nip98.secret_from, nip98.pubkey, {}, SIGNING)
        self.addCleanup(wk.KEYS.clear), self.addCleanup(wk.NAMES.clear)
        claim = {"credential": "mac-claude-code", "pid": 1, "start": "x", "thread": ""}
        wk.NAMES[tuple(claim.values())] = (float("inf"), window)  # the Mac's confirmed answer, as cached
        return wk.post(relay, {"client": "claude-code", "window": claim}, C, send, BuzzError)

    def test_a_window_signs_with_its_own_key_and_with_the_shared_key_when_it_has_none_or_it_is_removed(self):
        self.assertEqual(self.post(PLACED, "vsc-cc1"), OWN)
        self.assertEqual(self.post(PLACED, "app-cc1"), SHARED)  # a window with no key of its own
        self.assertEqual(self.post({}, "vsc-cc1"), SHARED)  # its credential removed and the service restarted

    def test_a_post_that_fails_with_the_window_key_is_tried_again_with_the_shared_one(self):
        used = []

        def send(relay):
            used.append(SIGNING.get() or relay.keys[C])
            return relay.post_message(C, CHAN, "synthetic", "key-turn-1")

        with self.assertRaises(BuzzError):  # nothing listens, so the shared key fails too
            self.post(PLACED, "vsc-cc1", send)
        self.assertEqual(used, [OWN, SHARED])
