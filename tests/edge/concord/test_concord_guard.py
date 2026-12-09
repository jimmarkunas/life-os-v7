"""the Oracle guard refuses a claim-changing Concord call with no session id or a window name, and passes everything else."""

import importlib.util
import json
import os
import pathlib
import stat
import subprocess
import sys
import tempfile
import unittest

GUARD = pathlib.Path(__file__).resolve().parents[3] / "lifeos/edge/concord/oracle/concord_guard.py"
spec = importlib.util.spec_from_file_location("concord_guard", GUARD)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


def call(tool, **args):
    return {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": tool, "arguments": args}}


class RefusalTests(unittest.TestCase):
    def test_a_missing_or_window_name_agent_id_is_refused_on_every_claim_changing_tool(self):
        for tool in guard.WRITERS:
            for bad in (
                {},
                {"agent_id": ""},
                {"agent_id": "vsc-cc1"},
                {"agent_id": "codex"},
                {"agent_id": "claude-code:xyz"},
            ):
                reply = guard.refusal(call(tool, task_id="LIFE-1", **bad))
                self.assertTrue(reply["result"]["isError"], (tool, bad))
                self.assertEqual(reply["id"], 7)
                self.assertIn("agent_name.sh --concord-id", reply["result"]["content"][0]["text"])

    def test_a_session_id_an_orchestrator_and_jim_pass(self):
        for ok in (
            "claude-code:85373b09",
            "codex:35508686",
            "orchestrator-claude",
            "orchestrator-chatgpt",
            "human:jim",
        ):
            self.assertIsNone(guard.refusal(call("start_work", agent_id=ok)), ok)

    def test_reads_and_other_methods_pass_without_an_id(self):
        self.assertIsNone(guard.refusal(call("inspect_work", task_id="LIFE-1")))
        self.assertIsNone(guard.refusal({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}))
        self.assertIsNone(guard.refusal({"jsonrpc": "2.0", "method": "notifications/initialized"}))


class ProcessTests(unittest.TestCase):
    def run_guard(self, lines, env=None):
        with tempfile.TemporaryDirectory() as d:
            fake = pathlib.Path(d, "real")
            fake.write_text("#!/bin/sh\nwhile IFS= read -r l; do printf 'REAL:%s\\n' \"$l\"; done\n")
            fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
            e = {"PATH": os.environ["PATH"], "CONCORD_REAL": str(fake), **(env or {})}
            return subprocess.run(
                [sys.executable, "-I", str(GUARD)], input="".join(json.dumps(x) + "\n" for x in lines),
                capture_output=True, text=True, env=e, timeout=20,
            )  # fmt: skip

    def test_a_refused_call_never_reaches_concord_and_a_good_one_does(self):
        out = self.run_guard(
            [
                call("start_work", task_id="A", agent_id="vsc-cc1"),
                call("start_work", task_id="B", agent_id="claude-code:85373b09"),
            ]
        )
        lines = out.stdout.splitlines()
        self.assertEqual(len(lines), 2, out.stderr)
        self.assertTrue(
            json.loads(lines[0])["result"]["isError"]
            if not lines[0].startswith("REAL:")
            else json.loads(lines[1])["result"]["isError"]
        )
        real = [x for x in lines if x.startswith("REAL:")]
        self.assertEqual(len(real), 1)
        self.assertIn("claude-code:85373b09", real[0])
        self.assertNotIn("vsc-cc1", real[0])

    def test_a_server_side_caller_with_a_bad_env_id_does_not_start(self):
        out = self.run_guard([], env={"CONCORD_AGENT_ID": "vsc-cc1"})
        self.assertEqual(out.returncode, 2)


if __name__ == "__main__":
    unittest.main()
