"""(synthetic): the Mac reads a window's answer to one dispatch from its own transcript, Claude or Codex."""

import contextlib
import io
import json
import os
import tempfile
import time
import unittest
from unittest import mock

from lifeos.edge.agent_start.mac import agent_sessions as S
from tests.kit import clock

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


def posted(content, name="mcp__concord-oracle__update_work"):
    return {
        "type": "assistant",
        "timestamp": "2026-12-04T03:11:30.000Z",
        "message": {
            "role": "assistant",
            "stop_reason": "tool_use",
            "content": [{"type": "tool_use", "name": name, "input": {"content": content, "kind": "progress"}}],
        },
    }


def buzz(operation, text, name="mcp__lifeos-buzz__buzz_publish"):
    args = {"channel": "c", "text": text, "idempotency_key": "k-1-turn-1", "case": "LIFE-9", "recipient": "chatgpt"}
    return {
        "type": "assistant",
        "timestamp": "2026-12-04T03:11:40.000Z",
        "message": {
            "role": "assistant",
            "stop_reason": "tool_use",
            "content": [{"type": "tool_use", "name": name, "input": {"operation": operation, "arguments": args}}],
        },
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


class Ended(Files, unittest.TestCase):
    """A window started for a dispatch that ended itself is still read, and one just starting is working."""

    START = user("lifeos-agent=orca-cc2:LIFE-9:k-1 lifeos-surface=orca start")

    def setUp(self):
        home = tempfile.mkdtemp()
        self.projects = os.path.join(home, "projects", "repo")
        os.makedirs(self.projects)
        self.now = clock.time()
        for name, value in (("PROJECTS", os.path.dirname(self.projects)), ("STATE", home), ("PROFILES", home)):
            patcher = mock.patch.object(S.mac_base, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(S.mac_wake.time, "time", return_value=self.now)
        patcher.start()
        self.addCleanup(patcher.stop)

    def transcript(self, *entries, age=0):
        path = os.path.join(self.projects, "s%d.jsonl" % len(os.listdir(self.projects)))
        with open(path, "w") as f:
            f.write("\n".join(json.dumps(e) for e in entries) + "\n")
        os.utime(path, (self.now - age, self.now - age))
        return path

    def test_the_last_text_before_end_session_is_the_reply_of_a_window_that_exited(self):
        path = self.write(user(TASK), tool(), result(), said("Done: LIFE-9 merged, nothing left.", stop=None), tool())
        self.assertEqual(S.reply_of(path, "k-1", gone=True)[:2], ("replied", "Done: LIFE-9 merged, nothing left."))
        self.assertEqual(S.reply_of(self.write(user(TASK), tool()), "k-1", gone=True)[0], "no_reply_yet")

    def test_with_no_text_the_last_post_to_the_orca_room_is_the_reply(self):
        path = self.write(user(TASK), tool(), posted("LIFE-9 started."), posted("LIFE-9 done, nothing left."), tool())
        self.assertEqual(S.reply_of(path, "k-1", gone=True)[:2], ("replied", "LIFE-9 done, nothing left."))
        with_text = self.write(user(TASK), posted("Room note."), said("Plain answer.", stop=None), tool())
        self.assertEqual(S.reply_of(with_text, "k-1", gone=True)[:2], ("replied", "Plain answer."))
        narrated = self.write(
            user(TASK), said("Posting it now.", stop=None), posted("Final.", name="x__finish_work"), tool()
        )
        self.assertEqual(S.reply_of(narrated, "k-1", gone=True)[:2], ("replied", "Final."))
        finish = {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "content": [{"type": "tool_use", "name": "mcp__c__finish_work", "input": {"what_changed": "Closed."}}],
            },
        }
        self.assertEqual(
            S.reply_of(self.write(user(TASK), finish, tool()), "k-1", gone=True)[:2], ("replied", "Closed.")
        )
        other = self.write(user(TASK), posted("x", name="mcp__atlassian__addOrEditJiraIssueComment"), tool())
        self.assertEqual(S.reply_of(other, "k-1", gone=True)[0], "no_reply_yet")

    def test_a_signed_buzz_completion_or_blocker_is_the_reply_and_progress_never_is(self):
        done = self.write(user(TASK), tool(), buzz("completion", "LIFE-9 turn completed."), tool())
        self.assertEqual(S.reply_of(done, "k-1", gone=True)[:2], ("replied", "LIFE-9 turn completed."))
        blocked = self.write(user(TASK), buzz("progress", "halfway"), buzz("blocker", "Blocked on Jim."), tool())
        self.assertEqual(S.reply_of(blocked, "k-1", gone=True)[:2], ("replied", "Blocked on Jim."))
        only_progress = self.write(user(TASK), buzz("progress", "halfway"), tool())
        self.assertEqual(S.reply_of(only_progress, "k-1", gone=True)[0], "no_reply_yet")
        self.assertIsNone(S.room_post("mcp__lifeos-buzz__buzz_read", {"operation": "get_evidence"}))
        self.assertEqual(
            S.room_post("x__buzz_publish", json.dumps({"operation": "completion", "arguments": {"text": " ok "}})), "ok"
        )

    def test_a_task_given_later_to_a_window_that_exited_is_found_too(self):
        start = user("lifeos-agent=orca-cc2:LIFE-3:k-0 lifeos-surface=orca start")
        later = user("(task ab) New task from Chat for LIFE-7 (dispatch key k-1). Do it.")
        path = self.transcript(start, said("Old."), later, posted("LIFE-7 done."), tool())
        self.assertEqual(S.ended_transcript("orca-cc2", "k-1"), (path, "LIFE-7", "orca"))
        self.assertIsNone(S.ended_transcript("orca-cc2", "k-2"))

    def test_of_two_live_windows_with_one_name_the_one_holding_the_dispatch_answers(self):
        held = self.write(user(TASK), said("Mine."))
        rows = [
            {"agent": "orca-cc2", "key": "k-0", "id": "1", "path": "/no/such.jsonl"},
            {"agent": "orca-cc2", "key": "k-1", "id": "2", "path": held},
        ]
        out = io.StringIO()
        with (
            mock.patch.object(S.mac_list, "live", return_value=rows),
            mock.patch.object(S.mac_report, "line", lambda r: "row " + r["id"]),
        ):
            with contextlib.redirect_stdout(out):
                S.main(["agent_sessions.py", "reply", "orca-cc2", "k-1"])
        self.assertEqual(out.getvalue().splitlines()[:2], ["row 2", "reply_state=replied"])

    def test_an_exited_window_is_found_by_its_start_marker_written_in_the_last_three_days(self):
        path = self.transcript(self.START, said("Answer.", stop=None), tool())
        self.assertEqual(S.ended_transcript("orca-cc2", "k-1"), (path, "LIFE-9", "orca"))
        self.assertIsNone(S.ended_transcript("orca-cc3", "k-1"))
        self.assertIsNone(S.ended_transcript("orca-cc2", "k-10"))
        os.utime(path, (self.now - 4 * 86400, self.now - 4 * 86400))
        self.assertIsNone(S.ended_transcript("orca-cc2", "k-1"))

    def test_reply_reads_the_exited_window_in_a_line_the_oracle_side_parses(self):
        from lifeos.platform.agent_start import LINE, REPLY_STATE

        self.transcript(self.START, tool(), said("All done.", stop=None), tool())
        out = io.StringIO()
        with mock.patch.object(S.mac_list, "live", return_value=[]), contextlib.redirect_stdout(out):
            self.assertEqual(S.main(["agent_sessions.py", "reply", "orca-cc2", "k-1"]), 0)
        lines = out.getvalue().splitlines()
        self.assertEqual(lines[0], "orca-cc2 LIFE-9 orca k-1 ended - state=finished")
        self.assertTrue(LINE.match(lines[0]) and REPLY_STATE.match(lines[1]))
        self.assertEqual((lines[1], lines[3]), ("reply_state=replied", "All done."))
        none = io.StringIO()
        with mock.patch.object(S.mac_list, "live", return_value=[]), contextlib.redirect_stdout(none):
            S.main(["agent_sessions.py", "reply", "orca-cc2", "k-9"])
        self.assertEqual(none.getvalue(), "none_live orca-cc2\n")

    def test_a_window_started_for_the_dispatch_moments_ago_is_working_until_its_transcript_exists(self):
        row = {"agent": "orca-cc2", "key": "k-1", "id": "4242"}
        now = time.strftime("%a %b %d %H:%M:%S %Y", time.localtime(self.now - 30))
        old = time.strftime("%a %b %d %H:%M:%S %Y", time.localtime(self.now - 3600))
        with mock.patch.object(S.mac_report, "owned_transcript", return_value=None):
            with mock.patch.object(S.mac_base, "started_of", return_value=now):
                self.assertEqual(S.reply_lines(row, "k-1"), ["reply_state=working"])
                self.assertEqual(S.reply_lines(row, "k-2"), ["transcript_not_found 4242"])
            with mock.patch.object(S.mac_base, "started_of", return_value=old):
                self.assertEqual(S.reply_lines(row, "k-1"), ["transcript_not_found 4242"])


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

    def test_a_codex_window_that_only_posted_to_the_room_replies_with_that_post(self):
        call = codex(
            "response_item",
            "function_call",
            name="mcp__concord-oracle__update_work",
            arguments='{"content": "Codex posted."}',
        )
        path = self.rollout(self.msg("user", TASK), call, codex("event_msg", "task_complete"))
        self.assertEqual(S.reply_of(path, "k-1")[:2], ("replied", "Codex posted."))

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
