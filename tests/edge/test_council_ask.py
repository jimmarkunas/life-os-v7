"""(synthetic): the council trigger posts one tagged question per agent, refuses a repeated key and any other community or channel, and adds no timer or loop.
A fake `buzz` binary records its calls and plays the channel."""

import json
import os
import pathlib
import stat
import subprocess
import sys
import tempfile
import unittest

TOOL = pathlib.Path(__file__).resolve().parents[2] / "tools" / "council_ask.py"
sys.path.insert(0, str(TOOL.parent))
import council_ask  # noqa: E402

FAKE = """#!/usr/bin/env python3
import json, os, sys
state = os.environ["FAKE_STATE"]
log = json.load(open(state)) if os.path.exists(state) else {"calls": [], "msgs": []}
a = sys.argv[1:]
log["calls"].append({"args": a, "relay": os.environ.get("BUZZ_RELAY_URL")})
if a[:2] == ["channels", "search"]:
    out = [{"channel_id": "chan-1", "name": "life-os-llm-council"}]
elif a[:2] == ["messages", "get"]:
    out = log["msgs"]
else:
    text = a[a.index("--content") + 1]; pk = a[a.index("--mention") + 1]
    log["msgs"].append({"id": "e%d" % len(log["msgs"]), "pubkey": "jim", "created_at": 100 + len(log["msgs"]), "content": text})
    if pk.startswith("73b7"):
        log["msgs"].append({"id": "r-aud", "pubkey": pk, "created_at": 200, "content": "auditor answer"})
    out = {"accepted": True, "event_id": "e%d" % (len(log["msgs"]) - 1)}
json.dump(log, open(state, "w"))
print(json.dumps(out))
"""


class Council(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        fake = pathlib.Path(d.name) / "buzz"
        fake.write_text(FAKE)
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        self.state = pathlib.Path(d.name) / "state.json"
        self.env = dict(
            os.environ, BUZZ_BIN=str(fake), FAKE_STATE=str(self.state), RELAY_URL="wss://relay.example.invalid:3100"
        )

    def run_tool(self, *args):
        return subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True, env=self.env)

    def sends(self):
        calls = json.loads(self.state.read_text())["calls"]
        return [c for c in calls if c["args"][:2] == ["messages", "send"]]

    def test_one_tagged_question_per_agent_on_buzz_production_in_the_fixed_channel(self):
        done = self.run_tool("ask", "--key", "k1", "--question", "Pause Hermes?", "--agent", "APP-CC1")
        self.assertEqual(done.returncode, 0, done.stderr)
        sends = self.sends()
        self.assertEqual(len(sends), 2)
        for call, (name, pubkey, _) in zip(sends, council_ask.AGENTS):
            a = call["args"]
            self.assertEqual(a[a.index("--channel") + 1], "chan-1")
            self.assertEqual(a[a.index("--mention") + 1], pubkey)
            self.assertEqual(call["relay"], "https://relay.example.invalid:3100")
            text = a[a.index("--content") + 1]
            self.assertTrue(text.startswith(f"@{name} [council:k1] Pause Hermes?"))
            self.assertIn("300 words", text)
            self.assertIn("Verdict:", text)
            self.assertTrue(text.endswith("— APP-CC1"))

    def test_a_repeated_key_refuses_before_sending_anything(self):
        self.run_tool("ask", "--key", "k2", "--question", "q")
        before = len(self.sends())
        again = self.run_tool("ask", "--key", "k2", "--question", "q")
        self.assertNotEqual(again.returncode, 0)
        self.assertIn("already asked", again.stderr)
        self.assertEqual(len(self.sends()), before)

    def test_read_returns_each_agents_answer_after_the_question_in_one_read(self):
        self.run_tool("ask", "--key", "k3", "--question", "q")
        calls_before = len(json.loads(self.state.read_text())["calls"])
        done = self.run_tool("read", "--key", "k3")
        self.assertEqual(done.returncode, 0, done.stderr)
        got = {r["agent"]: [a["text"] for a in r["answers"]] for r in json.loads(done.stdout)}
        self.assertEqual(got["Council Auditor"], ["auditor answer"])
        self.assertEqual(got["Council Challenger"], [])
        self.assertEqual(
            len(json.loads(self.state.read_text())["calls"]), calls_before + 2
        )  # one channel lookup, one read

    def test_no_flag_changes_the_community_or_channel(self):
        for flag in ("--relay", "--channel", "--community"):
            done = self.run_tool("ask", "--key", "k4", "--question", "q", flag, "x")
            self.assertNotEqual(done.returncode, 0)
        self.assertFalse(self.state.exists())
        self.env.pop("RELAY_URL")
        unset = self.run_tool("read", "--key", "k4")
        self.assertNotEqual(unset.returncode, 0)
        self.assertIn("RELAY_URL is not set", unset.stderr)

    def test_the_tool_adds_no_timer_loop_or_daemon(self):
        src = TOOL.read_text()
        code = "\n".join(line for line in src.splitlines() if not line.lstrip().startswith("#"))
        body = code.split('"""', 2)[2]
        for banned in ("while ", "sleep", "threading", "sched", "cron", "daemon", "Timer", "launchd", "asyncio"):
            self.assertNotIn(banned, body, banned)


if __name__ == "__main__":
    unittest.main()
