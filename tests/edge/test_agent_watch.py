"""(synthetic): what a session's screen or transcript says about its state, as the Mac script reads it."""

import json
import os
import tempfile
import unittest

from lifeos.edge.agent_start.mac import agent_sessions as S

CODEX_DONE = [
    "• LIFE-1166 is Done. I posted the signed tables.",
    "  Worked for 14m 41s • 5:36 PM",
    "› Ask Codex to do anything",
    "  GPT-6-Luna medium · ~/Developer/LIFEOS/life-os-v7 · Read LIFE-1166 ticket",
]
CLAUDE_DONE = ["✻ Crunched for 1m 30s · done 3:50 PM", "❯", "  ⏵⏵ don't ask on"]


class Screen(unittest.TestCase):
    def test_a_turn_summary_above_an_empty_prompt_is_finished(self):
        self.assertEqual(S.screen_state(CODEX_DONE), "finished")
        self.assertEqual(S.screen_state(CLAUDE_DONE), "finished")

    def test_an_empty_prompt_with_no_summary_is_idle_and_esc_to_interrupt_is_working(self):
        self.assertEqual(S.screen_state(["some output", "❯", "status"]), "idle")
        self.assertEqual(
            S.screen_state(["• Working (12s • esc to interrupt)", "› Ask Codex to do anything"]), "working"
        )
        self.assertEqual(S.screen_state(["* Thinking... (esc to interrupt)", "❯"]), "working")

    def test_a_screen_that_shows_neither_is_unknown_not_a_guess(self):
        self.assertEqual(S.screen_state(["Allow this command? [y/n]"]), "unknown")
        self.assertEqual(S.screen_state([]), "unknown")


class Transcript(unittest.TestCase):
    def write(self, *entries):
        f = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
        f.write("\n".join(json.dumps(e) for e in entries) + "\n")
        f.close()
        return f.name

    def test_an_ended_turn_is_idle_and_an_unanswered_message_or_a_tool_call_is_working(self):
        ended = {
            "type": "assistant",
            "message": {"role": "assistant", "stop_reason": "end_turn", "content": [{"type": "text", "text": "done"}]},
        }
        tool = {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "stop_reason": "tool_use",
                "content": [{"type": "tool_use", "name": "Bash"}],
            },
        }
        asked = {"type": "user", "message": {"role": "user", "content": "do it"}}
        self.assertEqual(S.transcript_state(self.write(asked, ended)), "idle")
        self.assertEqual(S.transcript_state(self.write(ended, asked)), "working")
        self.assertEqual(S.transcript_state(self.write(asked, tool)), "working")
        self.assertEqual(S.transcript_state("/no/such/file"), "unknown")

    def test_working_only_while_the_transcript_is_still_being_written_and_an_interrupted_turn_is_idle(self):
        asked = {"type": "user", "message": {"role": "user", "content": "do it"}}
        stopped = {
            "type": "user",
            "message": {"role": "user", "content": [{"type": "text", "text": "[Request interrupted by user]"}]},
        }
        old = self.write(asked)
        past = os.path.getmtime(old) - S.STALE_SECONDS - 60
        os.utime(old, (past, past))
        self.assertEqual(
            S.transcript_state(old), "idle"
        )  # a turn that never ended and wrote nothing for ten minutes is not in progress
        self.assertEqual(S.transcript_state(self.write(asked)), "working")
        self.assertEqual(S.transcript_state(self.write(asked, stopped)), "idle")
