import json
import os
import sys
import tempfile
import threading
import time
import textwrap
import unittest
from pathlib import Path

from lifeos.codex_app_server.orchestrator import CodexAppServerOrchestrator, OrchestrationError


FAKE_SERVER = textwrap.dedent(
    r"""
    import json
    import sys
    import threading
    import time
    from pathlib import Path

    mode, calls_path, thread_path = sys.argv[1:]
    calls = Path(calls_path)
    thread_file = Path(thread_path)

    for line in sys.stdin:
        request = json.loads(line)
        method = request["method"]
        request_id = request.get("id")
        params = request.get("params", {})
        if method == "initialize":
            result = {"serverInfo": {"name": "fixture", "version": "1"}}
        elif method == "account/read":
            result = {"account": {"type": mode, "planType": "plus"}, "requiresOpenaiAuth": True}
        elif method == "account/rateLimits/read":
            result = {"rateLimits": {"limitId": "codex", "primary": {"usedPercent": 12}}}
        elif method == "thread/start":
            thread_file.write_text("thread-fixture")
            result = {"thread": {"id": "thread-fixture", "modelProvider": "openai"}}
        elif method == "thread/resume":
            result = {"thread": {"id": params["threadId"], "modelProvider": "openai"}}
        elif method == "turn/start":
            with calls.open("a") as stream:
                stream.write("turn\n")
            result = {"turn": {"id": f"turn-{calls.read_text().count('turn')}", "status": "inProgress"}}
            def complete(status="completed"):
                time.sleep(0.5)
                if status == "completed":
                    text = params["input"][0]["text"]
                    output = text.split("Reply exactly with ", 1)[1].split(".", 1)[0] if "Reply exactly with " in text else f"fixture:{text}"
                    print(json.dumps({"method": "item/agentMessage/delta", "params": {
                        "threadId": params["threadId"],
                        "turnId": result["turn"]["id"],
                        "delta": output
                    }}), flush=True)
                print(json.dumps({"method": "turn/completed", "params": {
                    "threadId": params["threadId"],
                    "turn": {"id": result["turn"]["id"], "status": status}
                }}), flush=True)
            threading.Thread(target=complete, daemon=True).start()
        elif method == "turn/steer":
            with calls.open("a") as stream:
                stream.write("steer\n")
            result = {"turnId": params["expectedTurnId"]}
        elif method == "turn/interrupt":
            with calls.open("a") as stream:
                stream.write("interrupt\n")
            result = {}
            def interrupted():
                time.sleep(0.1)
                print(json.dumps({"method": "turn/completed", "params": {
                    "threadId": params["threadId"],
                    "turn": {"id": params["turnId"], "status": "interrupted"}
                }}), flush=True)
            threading.Thread(target=interrupted, daemon=True).start()
        else:
            print(json.dumps({"id": request_id, "error": {"code": -32601, "message": "unknown"}}), flush=True)
            continue
        print(json.dumps({"id": request_id, "result": result}), flush=True)
    """
)


class CodexAppServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.state = self.root / "state.json"
        self.calls = self.root / "calls.log"
        self.thread = self.root / "thread.txt"
        self.server = self.root / "server.py"
        self.server.write_text(FAKE_SERVER)

    def tearDown(self):
        self.temp.cleanup()

    def orchestrator(self, mode="chatgpt", max_turns=3):
        command = [sys.executable, str(self.server), mode, str(self.calls), str(self.thread)]
        return CodexAppServerOrchestrator(
            command=command,
            workspace=self.workspace,
            state_path=self.state,
            max_turns=max_turns,
        )

    def event(self, event_id, *, workspace=None, case="case-1"):
        return {
            "event_id": event_id,
            "case": case,
            "workspace": str(workspace or self.workspace),
            "accepted": True,
            "text": f"synthetic task {event_id}",
        }

    def test_three_synthetic_events_roundtrip_resume_and_dedupe_after_restart(self):
        first = self.orchestrator().run([self.event("e1"), self.event("e2")], live=True)
        self.assertEqual([row["status"] for row in first], ["completed", "completed"])
        self.assertEqual(first[0]["output"], "fixture:synthetic task e1")
        self.assertEqual(first[0]["thread_id"], first[1]["thread_id"])

        restarted = self.orchestrator().run([self.event("e2"), self.event("e3")], live=True)
        self.assertEqual([row["status"] for row in restarted], ["duplicate", "completed"])
        self.assertEqual(restarted[1]["thread_id"], first[0]["thread_id"])
        self.assertEqual(self.calls.read_text().splitlines(), ["turn", "turn", "turn"])
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o600)

    def test_wrong_workspace_is_rejected_before_a_turn(self):
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        with self.assertRaisesRegex(OrchestrationError, "workspace_mismatch"):
            self.orchestrator().run([self.event("e1", workspace=elsewhere)], live=True)
        self.assertFalse(self.calls.exists())

    def test_api_key_auth_fails_closed_before_a_turn(self):
        with self.assertRaisesRegex(OrchestrationError, "subscription_auth_required"):
            self.orchestrator(mode="apiKey").run([self.event("e1")], live=True)
        self.assertFalse(self.calls.exists())

    def test_turn_cap_stops_without_sending_a_fourth_unique_event(self):
        orchestrator = self.orchestrator(max_turns=2)
        result = orchestrator.run([self.event("e1"), self.event("e2")], live=True)
        self.assertEqual(len(result), 2)
        with self.assertRaisesRegex(OrchestrationError, "turn_cap_reached"):
            self.orchestrator(max_turns=2).run([self.event("e3")], live=True)
        self.assertEqual(self.calls.read_text().splitlines(), ["turn", "turn"])

    def test_turn_cap_counts_events_in_the_same_batch(self):
        with self.assertRaisesRegex(OrchestrationError, "turn_cap_reached"):
            self.orchestrator(max_turns=1).run([self.event("e1"), self.event("e2")], live=True)
        self.assertFalse(self.calls.exists())

    def test_a_repeated_event_id_in_one_batch_runs_once(self):
        result = self.orchestrator().run([self.event("e1"), self.event("e1")], live=True)
        self.assertEqual(sorted(row["status"] for row in result), ["completed", "duplicate"])
        self.assertEqual(self.calls.read_text().splitlines(), ["turn"])

    def test_unaccepted_event_is_ignored_and_never_persisted(self):
        event = self.event("e1")
        event["accepted"] = False
        self.assertEqual(self.orchestrator().run([event], live=True), [{"event_id": "e1", "status": "ignored"}])
        self.assertFalse(self.state.exists())

    def test_default_mode_is_dry_run(self):
        self.assertEqual(self.orchestrator().run([self.event("e1")]), [{"event_id": "e1", "status": "planned"}])
        self.assertFalse(self.calls.exists())
        self.assertFalse(self.state.exists())

    def test_active_turn_can_be_steered_and_interrupted_by_event_handler(self):
        orchestrator = self.orchestrator()
        result = []
        failure = []

        def run():
            try:
                result.extend(orchestrator.run([self.event("e1")], live=True))
            except OrchestrationError as exc:
                failure.append(str(exc))

        worker = threading.Thread(target=run)
        worker.start()
        deadline = time.monotonic() + 5
        while orchestrator.active_turn is None and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertIsNotNone(orchestrator.active_turn)
        orchestrator.steer_current("continue with the bounded synthetic check")
        orchestrator.interrupt_current()
        worker.join(timeout=5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(failure, ["turn_not_completed"])
        self.assertEqual(self.calls.read_text().splitlines(), ["turn", "steer", "interrupt"])

    @unittest.skipUnless(os.environ.get("CODEX_APP_SERVER_LIVE") == "1", "opt-in subscription-backed POC")
    def test_live_subscription_roundtrip_three_cycles_and_restart(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            workspace = root / "workspace"
            workspace.mkdir()
            orchestrator = CodexAppServerOrchestrator(
                workspace=workspace,
                state_path=root / "state.json",
                case_id="life1236-live-poc",
            )

            def live_event(event_id, token):
                return {
                    "event_id": event_id,
                    "case": "life1236-live-poc",
                    "workspace": str(workspace),
                    "accepted": True,
                    "text": f"Reply exactly with {token}. Do not use tools or access files.",
                }

            first = orchestrator.run(
                [live_event("cycle-1", "LIFE1236-CYCLE-1"), live_event("cycle-2", "LIFE1236-CYCLE-2")],
                live=True,
            )
            usage_before = orchestrator.last_usage["before"]
            resumed = CodexAppServerOrchestrator(
                workspace=workspace,
                state_path=root / "state.json",
                case_id="life1236-live-poc",
            )
            second = resumed.run(
                [live_event("cycle-2", "LIFE1236-CYCLE-2"), live_event("cycle-3", "LIFE1236-CYCLE-3")],
                live=True,
            )
            self.assertEqual([row["status"] for row in first], ["completed", "completed"])
            self.assertEqual([row["status"] for row in second], ["duplicate", "completed"])
            self.assertEqual([row["output"] for row in first], ["LIFE1236-CYCLE-1", "LIFE1236-CYCLE-2"])
            self.assertEqual(second[1]["output"], "LIFE1236-CYCLE-3")
            self.assertEqual(usage_before["limits"][0]["limit_id"], "codex")
            self.assertEqual(resumed.last_usage["auth_mode"], "chatgpt")
            self.assertEqual(resumed.last_usage["before"]["limits"][0]["limit_id"], "codex")
            self.assertEqual(resumed.last_usage["after"]["limits"][0]["limit_id"], "codex")
            print(
                json.dumps(
                    {
                        "live_thread_id": first[0]["thread_id"],
                        "cycle_statuses": [row["status"] for row in first + second],
                        "auth_mode": resumed.last_usage["auth_mode"],
                        "limits_before": usage_before,
                        "limits_after": resumed.last_usage["after"],
                    },
                    sort_keys=True,
                )
            )


if __name__ == "__main__":
    unittest.main()
