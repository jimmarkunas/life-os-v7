"""(synthetic): the Mac reads a window's answer to one dispatch from its own transcript, Claude or Codex."""

import json
import os
import tempfile
import unittest

from lifeos.edge.agent_start.mac import agent_sessions as S

TASK = "New task from Chat for LIFE-9 (dispatch key k-1). Do it.\n\nDispatch text:\nsay hi"


def user(text, **extra):
    return {
        "type": "user",
        "timestamp": "2026-12-04T03:10:00.000Z",
        "message": {"role": "user", "content": text},
        **extra,
    }


def said(text, stop="end_turn", at="2026-12-04T03:12:00.000Z"):
    return {
        "type": "assistant",
        "timestamp": at,
        "message": {"role": "assistant", "stop_reason": stop, "content": [{"type": "text", "text": text}]},
    }


def tool():
    return {
        "type": "assistant",
        "timestamp": "2026-12-04T03:11:00.000Z",
        "message": {"role": "assistant", "stop_reason": "tool_use", "content": [{"type": "tool_use", "name": "Bash"}]},
    }


def result():
    return {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": "x"}]}}


def codex(kind, inner, **payload):
    return {"type": kind, "timestamp": "2026-12-04T03:12:00.000Z", "payload": {"type": inner, **payload}}


class Files:
    @staticmethod
    def write(*entries, name="s.jsonl"):
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, name)
        with open(path, "w") as f:
            f.write("\n".join(json.dumps(e) for e in entries) + "\n")
        return path


class Claude(Files, unittest.TestCase):
    def test_the_answer_is_the_text_after_the_last_tool_call_of_that_turn(self):
        path = self.write(user(TASK), said("Looking.", stop=None), tool(), result(), said("Hi. Done."))
        state, text, at = S.reply_of(path, "k-1")
        self.assertEqual((state, text, S.when_iso(at)), ("replied", "Hi. Done.", "Dec 03, 09:12 PM CT"))

    def test_the_turn_ends_at_the_next_prompt_so_a_later_answer_is_never_returned(self):
        path = self.write(user(TASK), said("First answer."), user("something else"), said("Later answer."))
        self.assertEqual(S.reply_of(path, "k-1")[:2], ("replied", "First answer."))

    def test_the_next_dispatch_ends_the_turn_even_when_it_arrives_wrapped(self):
        other = "<cross-session-message>New task from Chat for LIFE-9 (dispatch key k-2).</cross-session-message>"
        path = self.write(user(TASK), said("One."), user(other), said("Two."))
        self.assertEqual(S.reply_of(path, "k-1")[:2], ("replied", "One."))
        self.assertEqual(S.reply_of(path, "k-2")[:2], ("replied", "Two."))

    def test_a_window_still_working_is_working_with_no_text(self):
        path = self.write(user(TASK), said("Looking.", stop=None), tool())
        self.assertEqual(S.reply_of(path, "k-1"), ("working", "", None))

    def test_a_task_delivered_but_not_begun_is_working_even_while_the_window_reads_idle(self):
        path = self.write(said("Earlier."), user(TASK))
        self.assertEqual(S.reply_of(path, "k-1"), ("working", "", None))
        with_meta = self.write(said("Earlier."), user(TASK), user("<system-reminder>x</system-reminder>"))
        self.assertEqual(S.reply_of(with_meta, "k-1")[0], "working")

    def test_a_key_that_only_shares_a_prefix_or_only_shows_in_output_is_not_found(self):
        path = self.write(user(TASK.replace("k-1", "k-10")), said("x"), said("the dispatch key k-1 was mentioned"))
        self.assertEqual(S.reply_of(path, "k-1")[0], "dispatch_not_found")

    def test_a_window_started_for_that_dispatch_is_found_by_its_marker(self):
        path = self.write(user("lifeos-agent=orca-cc1:LIFE-9:k-1 lifeos-surface=orca start"), said("Started."))
        self.assertEqual(S.reply_of(path, "k-1")[:2], ("replied", "Started."))

    def test_meta_messages_do_not_end_the_turn(self):
        path = self.write(user(TASK), tool(), user("<system-reminder>x</system-reminder>"), said("Answer."))
        self.assertEqual(S.reply_of(path, "k-1")[:2], ("replied", "Answer."))

    def test_the_summary_a_compacted_session_writes_back_does_not_end_the_turn(self):
        summary = user("This session is being continued from a previous conversation that ran out of context.")
        path = self.write(user(TASK), summary, tool(), result(), said("Built."))
        self.assertEqual(S.reply_of(path, "k-1")[:2], ("replied", "Built."))
        flagged = user("Summary: earlier work.", isCompactSummary=True)
        self.assertEqual(S.reply_of(self.write(user(TASK), flagged, said("Built.")), "k-1")[:2], ("replied", "Built."))

    def test_a_summary_that_quotes_the_dispatch_is_not_the_dispatch(self):
        quoted = user("This session is being continued from a previous conversation. " + TASK)
        path = self.write(user(TASK), said("Answer."), user("next thing"), quoted, said("Later."))
        self.assertEqual(S.reply_of(path, "k-1")[:2], ("replied", "Answer."))

    def test_a_long_reply_is_cut_and_says_so(self):
        path = self.write(user(TASK), said("y" * 7000))
        text = S.reply_of(path, "k-1")[1]
        self.assertTrue(text.endswith("[cut: the reply is longer]"))
        self.assertLess(len(text), 6100)

    def test_no_file_is_transcript_not_found(self):
        self.assertEqual(S.reply_of("/no/such/file.jsonl", "k-1")[0], "transcript_not_found")

    def test_reply_lines_give_the_state_then_the_time_and_text(self):
        path = self.write(user(TASK), said("Hi.\nBye."))
        row = {"agent": "vsc-cc1", "id": "77440", "path": path}
        self.assertEqual(S.reply_lines(row, "k-1"), ["reply_state=replied", "at=Dec 03, 09:12 PM CT", "Hi.", "Bye."])
        self.assertEqual(S.reply_lines(row, "k-9"), ["reply_state=dispatch_not_found"])


class Codex(Files, unittest.TestCase):
    def rollout(self, *entries):
        return self.write(*entries, name="rollout-2026-12-04T03-00-00-abc.jsonl")

    @staticmethod
    def msg(role, text):
        kind = "input_text" if role == "user" else "output_text"
        return codex("response_item", "message", role=role, content=[{"type": kind, "text": text}])

    def test_a_codex_rollout_kept_anywhere_gives_the_same_answer(self):
        path = self.rollout(
            self.msg("user", TASK),
            self.msg("assistant", "Checking."),
            codex("response_item", "function_call", name="exec"),
            self.msg("assistant", "Codex done."),
            codex("event_msg", "task_complete"),
        )
        self.assertEqual(S.reply_of(path, "k-1")[:2], ("replied", "Codex done."))

    def test_a_codex_turn_not_complete_is_working(self):
        path = self.rollout(
            self.msg("user", TASK), codex("event_msg", "task_started"), self.msg("assistant", "Checking.")
        )
        self.assertEqual(S.reply_of(path, "k-1")[0], "working")


class StartAgent(unittest.TestCase):
    def test_start_agent_has_a_read_only_reply_verb_that_checks_the_name_and_key(self):
        text = open("lifeos/edge/agent_start/mac/start-agent").read()
        verb = text.split("  reply)")[1].split("\n  start) ;;")[0]
        self.assertIn('name_ok "$2"', verb)
        self.assertIn("refused bad_key", verb)
        self.assertIn('sessions reply "$2" "$3"', verb)
        self.assertNotIn("deliver", verb)


if __name__ == "__main__":
    unittest.main()
