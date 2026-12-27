"""Read receipts: an addressed post is `sent_not_read_back` until the addressed client reads it. Synthetic only."""

import os
import tempfile
import unittest

from lifeos.platform.buzz import buzz_receipts as br

PK_GPT, PK_CODE = "aa" * 32, "bb" * 32
POST = {"id": "e1" * 8, "sender": "claude-code", "recipient": PK_GPT}


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, "receipts.json")
        self.now = [100.0]
        self.build()

    def build(self):
        pubkeys = {("chatgpt", "c"): PK_GPT, ("claude-code", "c"): PK_CODE}
        self.ledger = br.Ledger(self.path, ["chatgpt", "claude-code"], pubkeys, clock=lambda: self.now[0])

    def event(self):
        return {"event_id": POST["id"], "untrusted_text": "x"}

    def test_a_post_is_not_read_until_the_addressed_client_reads_it(self):
        self.ledger.record(POST)
        data, _ = self.ledger.seen("claude-code", (self.event(), None))
        self.assertEqual(data["delivery"], "sent_not_read_back")  # the sender reading its own post never counts
        data, _ = self.ledger.seen("claude", (self.event(), None))
        self.assertEqual(data["delivery"], "sent_not_read_back")
        self.now[0] = 160.0
        data, _ = self.ledger.seen("chatgpt", ([self.event()], "cur"))
        self.assertEqual((data[0]["delivery"], data[0]["read_at"]), ("read", 160.0))
        again, _ = self.ledger.seen("claude-code", (self.event(), None))
        self.assertEqual((again["delivery"], again["read_at"]), ("read", 160.0))

    def test_events_with_no_receipt_are_untouched_and_nothing_stores_text(self):
        other = {"event_id": "f" * 16, "untrusted_text": "y"}
        self.assertEqual(self.ledger.seen("chatgpt", (other, None))[0], {"event_id": "f" * 16, "untrusted_text": "y"})
        self.ledger.record(POST)
        self.ledger.record({**POST, "id": "z" * 16, "recipient": "cc" * 32})  # not a known client
        with open(self.path) as f:
            text = f.read()
        self.assertIn(POST["id"], text)
        self.assertNotIn("z" * 16, text)
        self.assertNotIn("untrusted", text)

    def test_a_read_survives_a_restart_and_the_ledger_is_bounded(self):
        self.ledger.record(POST)
        self.ledger.seen("chatgpt", (self.event(), None))
        self.build()
        self.assertEqual(self.ledger.seen("claude-code", (self.event(), None))[0]["delivery"], "read")
        self.ledger.rows = {
            f"{i:016x}": {"to": "chatgpt", "from": "claude-code", "at": 100.0, "read_at": None}
            for i in range(br.MAX + 5)
        }
        self.ledger.record({**POST, "id": "c" * 16})
        self.build()
        self.assertLessEqual(len(self.ledger.rows), br.MAX)

    def test_off_means_a_read_is_unchanged(self):
        br.STATE["ledger"] = None
        self.assertEqual(br.seen({"client": "chatgpt"}, ({"event_id": "a"}, None)), ({"event_id": "a"}, None))


if __name__ == "__main__":
    unittest.main()
