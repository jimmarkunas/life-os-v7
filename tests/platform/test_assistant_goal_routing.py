"""Every assistant is told, at connect, where Jim's goals live and how to reach them: by navigation, never by a generic search, with no private identifier in the rules."""

from pathlib import Path
import re
import unittest

from lifeos.platform import memory_tools

RULES = (Path(memory_tools.__file__).parent / "assistant_rules.md").read_text(encoding="utf-8")


class GoalRouting(unittest.TestCase):
    def line(self):
        return next(x for x in RULES.splitlines() if x.startswith("Goals and vision:"))

    def test_the_rules_name_the_canonical_path_and_forbid_a_generic_search(self):
        text = self.line()
        for part in ("Vision Master (Jim)", "current quarter", "never by a generic Notion search", "Jira (JFM) tracks"):
            self.assertIn(part, text)

    def test_an_unreadable_source_is_unknown_not_a_guess(self):
        self.assertIn("say unknown and name Notion", self.line())

    def test_no_private_identifier_is_in_the_rules(self):
        self.assertIsNone(re.search(r"[0-9a-f]{32}|[0-9a-f]{8}-[0-9a-f]{4}-|notion\.so", RULES))

    def test_tool_order_is_referenced_not_gateway_first(self):
        self.assertIn("AGENTS.md (Tool order)", RULES)
        self.assertNotIn("Do not use a built-in Calendar or Todoist connector", RULES)

    def test_paste_block_is_stable_and_points_at_rules_and_bootstrap(self):
        doc = (Path(__file__).parents[2] / "docs/platform/assistant-instructions.md").read_text(encoding="utf-8")
        block = re.search(r"## Shared block.*?```text\n(.*?)```", doc, re.S).group(1)
        for part in ("lifeos-buzz", "LIFE OS — Agent Bootstrap", '"unknown"', "— Claude, — ChatGPT, — Muse or — Duet"):
            self.assertIn(part, block)
        self.assertLess(len(block.encode()), 1000)
        self.assertIsNone(re.search(r"[0-9a-f]{32}|[0-9a-f]{8}-[0-9a-f]{4}-|notion\.so", doc))

    def test_the_rules_name_one_buzz_channel_per_project_with_no_silent_fallback(self):
        self.assertIn("One project, one Buzz channel", RULES)
        self.assertIn("fall back silently", RULES)

    def test_the_memory_page_rule_reads_on_demand_and_says_unknown(self):
        rule = next(x for x in RULES.splitlines() if x.startswith("12. "))
        for part in (
            '"MEMORY.md"',
            "on demand",
            "never paste or inject the whole page",
            "say UNKNOWN and name Notion",
            "the page wins",
        ):
            self.assertIn(part, rule)

    def test_an_unknown_source_on_a_notion_page_means_use_your_own_notion_tool_and_not_retry(self):
        rule = next(x for x in RULES.splitlines() if x.startswith("13. "))
        for part in ("unknown_source", "Notion page", "your own Notion tool", "do not retry"):
            self.assertIn(part, rule)
        self.assertLessEqual(len(rule.encode()) + 1, 90)

    def test_the_rules_stay_small(self):
        self.assertLess(len(RULES.encode()), 3000)

    def test_the_rules_carry_the_canon_first_line_and_point_to_its_child(self):
        line = next(x for x in RULES.splitlines() if x.startswith("14. "))
        self.assertIn(
            "Canon first: read the routed canon (Notion Agent Bootstrap) before any design or plan and cite it; an uncited plan is invalid.",
            line,
        )
        self.assertIn("docs/agent/canon-first.md", line)


class TestPings(unittest.TestCase):
    def test_a_test_ping_on_a_released_ticket_may_be_answered_once_on_buzz_and_nothing_more(self):
        self.assertIn(
            "acknowledge a test (for example PONG), you may post one reply on Buzz to the requester, same case", RULES
        )
        self.assertIn("no dispatch, approval, write or ticket change", RULES)


if __name__ == "__main__":
    unittest.main()
