"""(synthetic): the orchestrator starts an offline agent through one restricted ssh call (fake transport), and every refusal or failure keeps the inbox fallback."""

import subprocess
import unittest

from lifeos.platform import agent_start as A
from lifeos.platform import orchestrator as O
from tests.platform.test_orchestrator import ARGS, Gate, state

OFFLINE = {"delivered": False, "reason": "agent_offline", "state": "not_delivered", "agent": "mc02"}
ENV = {
    "AGENT_START_HOST": "100.64.0.9",
    "AGENT_START_USER": "someone",
    "AGENT_START_KNOWN_HOSTS": "/etc/example/known_hosts",
    "CREDENTIALS_DIRECTORY": "/run/credentials/x",
}


class Ssh:
    def __init__(self, code=0, error=None):
        self.calls, self.code, self.error = [], code, error

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        if self.error:
            raise self.error
        return subprocess.CompletedProcess(argv, self.code, b"", b"")


def wired(ssh, on=True, **extra):
    st = state(Gate(data=OFFLINE), **extra)
    st["env"] = {"ORCHESTRATOR_CAN_START": "on" if on else "off"}
    st["starter"] = A.make(ENV, run=ssh)
    return st


class Starter(unittest.TestCase):
    def test_the_call_is_one_fixed_ssh_with_a_pinned_host_key_and_the_text_on_stdin(self):
        ssh = Ssh()
        out = O.run("agent_dispatch", {**ARGS, "agent": "mc02", "text": "Please do the test."}, wired(ssh))
        self.assertEqual((out["started"], out["can_start"]), (True, True))
        self.assertNotIn("start_item", out)
        argv, kwargs = ssh.calls[0]
        self.assertEqual(argv[0], "/usr/bin/ssh")
        self.assertEqual(
            argv[-2:], ["@".join((ENV["AGENT_START_USER"], ENV["AGENT_START_HOST"])), "mc02 LIFE-987 idem-1"]
        )
        for needed in (
            "BatchMode=yes",
            "StrictHostKeyChecking=yes",
            "UserKnownHostsFile=/etc/example/known_hosts",
            "IdentitiesOnly=yes",
        ):
            self.assertIn(needed, argv)
        self.assertEqual(argv[argv.index("-i") + 1], "/run/credentials/x/agent_start_key")
        self.assertEqual(kwargs["input"], b"Please do the test.")
        self.assertNotIn("shell", kwargs)

    def test_a_live_session_is_refused_and_no_inbox_item_is_made(self):
        st = wired(Ssh(code=3))
        out = O.run("agent_dispatch", {**ARGS, "agent": "mc02"}, st)
        self.assertEqual(out["start_refused"], "session_live")
        self.assertNotIn("started", out)
        self.assertNotIn("start_item", out)
        self.assertEqual(len(st["inbox"]["client"].rows), 0)

    def test_no_sign_in_an_ended_session_or_the_mac_kill_switch_each_give_the_inbox_item(self):
        for code in (4, 5, 6):
            out = O.run("agent_dispatch", {**ARGS, "agent": "mc02"}, wired(Ssh(code=code)))
            self.assertEqual((out.get("started"), out["start_item"]), (None, "created"), code)

    def test_the_switch_off_never_calls_ssh_and_gives_the_inbox_item(self):
        ssh = Ssh()
        st = wired(ssh, on=False)
        out = O.run("agent_dispatch", {**ARGS, "agent": "mc02"}, st)
        self.assertEqual((out["can_start"], out["start_item"], ssh.calls), (False, "created", []))

    def test_a_failed_ssh_falls_back_to_the_inbox_item(self):
        for ssh in (Ssh(code=255), Ssh(error=subprocess.TimeoutExpired("ssh", 12)), Ssh(error=OSError())):
            out = O.run("agent_dispatch", {**ARGS, "agent": "mc02"}, wired(ssh))
            self.assertEqual(out["start_item"], "created")
            self.assertNotIn("started", out)

    def test_an_unreleased_ticket_never_reaches_ssh(self):
        ssh = Ssh()
        with self.assertRaises(O.OrchestratorError) as raised:
            O.run("agent_dispatch", {**ARGS, "agent": "mc02"}, wired(ssh, ticket="To Do"))
        self.assertEqual(raised.exception.reason, "ticket_not_released")
        self.assertEqual(ssh.calls, [])

    def test_an_unknown_agent_never_reaches_ssh(self):
        ssh = Ssh()
        with self.assertRaises(O.OrchestratorError):
            O.run("agent_dispatch", {**ARGS, "agent": "root"}, wired(ssh))
        self.assertEqual(ssh.calls, [])
        self.assertEqual(A.make(ENV, run=ssh)("root", "LIFE-1", "k", "t")["reason"], "invalid_argument")

    def test_it_is_not_placed_unless_every_name_is_set(self):
        for name in ENV:
            self.assertIsNone(A.make({k: v for k, v in ENV.items() if k != name}))
        self.assertIsNone(A.make({**ENV, "AGENT_START_HOST": "a b; ls"}))

    def test_a_delivered_dispatch_never_starts_anything(self):
        ssh = Ssh()
        st = wired(ssh)
        st["gateway"] = Gate()
        out = O.run("agent_dispatch", ARGS, st)
        self.assertEqual((out["delivered"], ssh.calls), (True, []))


if __name__ == "__main__":
    unittest.main()
