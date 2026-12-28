"""(synthetic fixtures): one rule of the doctrine is read by three assistants only."""

import unittest
from datetime import datetime, timezone

from lifeos.platform import source_lookup as S


class TheRuleForThreeAssistants(unittest.TestCase):
    """SAT-P15 is for Claude chat, ChatGPT and Duet; every other caller reads the page without it."""

    TEXT = (
        "SAT-P14 Saturday Audit\nOne action.\nSAT-P15 The Well Test (internal calibration)\nA kite of steel.\n1. A second kite.\n"
        "Never SAT-P15 in a score.\nSAT-P16 Respond\nOffer options.\n3. Terms\nSAT-P15 only where allowed."
    )

    def read(self, text=TEXT, **who):
        when = datetime(2026, 12, 1, tzinfo=timezone.utc)
        page = {"id": "a" * 32, "title": "T", "modified": when, "text": text}
        args = {"source": "notion", "page_id": "a" * 32, **who}
        return S.read_source(args, {"notion": lambda key: page}, when)

    def test_only_the_three_get_it(self):
        for client in ("claude", "claude-chat", "chatgpt", "chatgpt-chat", "duet", "duet-chat"):
            got = self.read(_client=client)
            self.assertEqual(got["content"], self.TEXT)
            self.assertNotIn("left_out", got)
        for who in (
            {},
            *({"_client": c} for c in ("codex", "hermes", "mac-claude-code", "openclaw", "muse", "unknown")),
        ):
            got = self.read(**who)
            self.assertNotIn("kite", got["content"], who)
            self.assertNotIn("in a score", got["content"])
            for kept in ("SAT-P14", "One action.", "SAT-P16 Respond", "3. Terms", "only where allowed"):
                self.assertIn(kept, got["content"])
            self.assertIn("SAT-P15", got["left_out"])
            self.assertEqual(got["total_chars"], len(got["content"]))

    def test_a_rule_at_the_end_of_a_page_goes_too_and_other_pages_are_whole(self):
        self.assertNotIn("kite", self.read("Intro\nSAT-P15 The Well Test\nA kite of steel.")["content"])
        self.assertNotIn("left_out", self.read("Plain page"))

    def test_the_server_says_who_asks(self):
        with open("lifeos/buzz/mcp.py", encoding="utf-8") as code:
            self.assertIn('if op in (*MEMORY_OPS, "source_read",', code.read())


if __name__ == "__main__":
    unittest.main()
