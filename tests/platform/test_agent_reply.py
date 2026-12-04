"""(synthetic): agent_reply, a window's answer to one dispatch, as Chat and ChatGPT read it through the gateway."""

import subprocess
import unittest

from lifeos.platform import agent_start as A
from lifeos.platform import orchestrator as O
from tests.platform.test_agent_start import ENV, Ssh
from tests.platform.test_orchestrator import Gate, state

VSC = "vsc-cc1 - vscode registered 77440 - state=idle last=Dec 03, 09:12 PM CT"


class Turns(Ssh):
    """Answers `reply` from a list, one per call, the last one repeated."""

    def __init__(self, replies):
        super().__init__()
        self.replies = list(replies)

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        out = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return subprocess.CompletedProcess(argv, 0, out.encode(), b"")


def asked(ssh, client="chatgpt", **args):
    st = state(Gate())
    st["mac"] = A.make(ENV, run=ssh)
    now = [0.0]
    st["clock"], st["sleep"] = (lambda: now[0]), (lambda s: now.__setitem__(0, now[0] + s))
    return O.run("agent_reply", {"_client": client, "agent": "vsc-cc1", "dispatch_key": "k-1", **args}, st)


class Reply(unittest.TestCase):
    def test_a_replied_window_gives_its_text_and_time_and_the_mac_is_asked_for_that_key(self):
        ssh = Turns([VSC + "\nreply_state=replied\nat=Dec 03, 09:12 PM CT\nFirst line.\nSecond line."])
        out = asked(ssh, window="77440")
        self.assertEqual(
            out,
            {
                "agent": "vsc-cc1",
                "dispatch_key": "k-1",
                "window": "77440",
                "state": "replied",
                "text": "First line.\nSecond line.",
                "at": "Dec 03, 09:12 PM CT",
            },
        )
        self.assertEqual(ssh.calls[0][0][-1], "reply vsc-cc1 k-1 77440")

    def test_claude_chat_and_chatgpt_get_the_same_answer_shape(self):
        said = VSC + "\nreply_state=replied\nat=-\nok"
        self.assertEqual(asked(Turns([said]), client="claude"), asked(Turns([said]), client="chatgpt"))

    def test_a_window_still_working_says_working_and_never_its_text_so_far(self):
        out = asked(Turns([VSC + "\nreply_state=working"]))
        self.assertEqual(out["state"], "working")
        self.assertNotIn("text", out)

    def test_wait_seconds_asks_again_until_it_replies(self):
        ssh = Turns(
            [VSC + "\nreply_state=working", VSC + "\nreply_state=working", VSC + "\nreply_state=replied\nat=-\ndone"]
        )
        out = asked(ssh, wait_seconds=30)
        self.assertEqual((out["state"], out["text"], len(ssh.calls)), ("replied", "done", 3))

    def test_wait_seconds_stops_at_its_limit_and_answers_working(self):
        ssh = Turns([VSC + "\nreply_state=working"])
        out = asked(ssh, wait_seconds=12)
        self.assertEqual((out["state"], len(ssh.calls)), ("working", 3))  # at 0, 5 and 10 seconds

    def test_a_turn_with_no_text_is_no_reply_yet(self):
        self.assertEqual(asked(Turns([VSC + "\nreply_state=no_reply_yet"]))["state"], "no_reply_yet")

    def test_refusals_are_one_word(self):
        for said, reason in (
            (VSC + "\nreply_state=dispatch_not_found", "dispatch_not_found"),
            (VSC + "\ntranscript_not_found 77440", "transcript_not_found"),
            ("none_live vsc-cc1", "window_gone"),
        ):
            out = asked(Turns([said]))
            self.assertEqual((out["state"], out["reason"]), ("refused", reason))

    def test_a_reply_holding_a_secret_is_refused_whole(self):
        fake = "api_key: " + "x1" * 12
        out = asked(Turns([VSC + "\nreply_state=replied\nat=-\nfine\n" + fake]))
        self.assertEqual((out["state"], out["reason"]), ("refused", "output_has_secret"))
        self.assertNotIn("text", out)

    def test_bad_arguments_never_reach_the_mac(self):
        for extra in (
            {"dispatch_key": "a b"},
            {"agent": "claude"},
            {"window": "x1"},
            {"wait_seconds": 61},
            {"wait_seconds": -1},
            {"wait_seconds": True},
        ):
            ssh = Turns([VSC + "\nreply_state=working"])
            with self.assertRaises(O.OrchestratorError) as raised:
                asked(ssh, **extra)
            self.assertEqual((raised.exception.reason, ssh.calls), ("invalid_argument", []))

    def test_it_is_a_read_for_every_client_that_may_read_sessions(self):
        self.assertEqual(O.NEEDS["agent_reply"], "read")
        self.assertEqual(O.route("agent_reply", {}, "personal")[1], "read")


if __name__ == "__main__":
    unittest.main()
