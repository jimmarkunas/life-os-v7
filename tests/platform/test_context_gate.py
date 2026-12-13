"""confidence gate, max three, dedupe, urgent Inbox row."""

import unittest

from lifeos.platform import context_gate as G


def it(subject, confidence=0.9, cite="c", kind="rec"):
    return {"subject": subject, "confidence": confidence, "cite": cite, "kind": kind}


class GateTests(unittest.TestCase):
    def test_max_three_best_first(self):
        out = G.gate([it(f"s{i}", 0.7 + i / 100) for i in range(6)])
        self.assertEqual(len(out["items"]), 3)
        self.assertEqual(out["items"][0]["subject"], "s5")

    def test_drops(self):
        out = G.gate([it("a", 0.2), it("b", cite=""), it("c")])
        self.assertEqual(out["dropped"], {"low_confidence": 1, "uncited": 1, "repeat": 0})
        self.assertEqual([i["subject"] for i in out["items"]], ["c"])

    def test_cross_turn_and_inbox_dedupe(self):
        first = G.gate([it("same thing")])
        again = G.gate([it("Same  thing")], shown=[first["items"][0]["key"]])
        self.assertEqual(again["items"], [])
        self.assertEqual(again["dropped"]["repeat"], 1)
        inbox = G.gate([it("other")], inbox_keys=[G.item_key(it("other"))])
        self.assertEqual(inbox["items"], [])

    def test_repeat_inside_one_batch(self):
        self.assertEqual(len(G.gate([it("x"), it("x")])["items"]), 1)


if __name__ == "__main__":
    unittest.main()
