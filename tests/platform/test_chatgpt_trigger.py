import json
import unittest

from lifeos.platform import chatgpt_trigger as ct

TOKEN, AGENT = "tok_ABCDEFGHIJKLMNOP0123456789", "agtch_Test_0123"


def state(status=202, data=None, **more):
    calls = []

    def post(url, headers, body):
        calls.append((url, headers, json.loads(body)))
        return status, data if data is not None else {
            "conversation_url": "https://chatgpt.com/c/abc123",
            "agent_trigger_run_id": "apirun_01",
        }

    s = {"post": post, "clock": lambda: 1000.0, **more}
    ct.wire({"CHATGPT_AGENT_TOKEN": TOKEN, "CHATGPT_AGENT_TRIGGER_ID": AGENT}, s)
    return s, calls


ARGS = {"case": "LIFE-1176", "text": "Build is done.", "idempotency_key": "key-abcdef-1", "_client": "mac-claude-code"}


class Trigger(unittest.TestCase):
    def test_sends_one_trigger_keyed_by_case(self):
        s, calls = state()
        out = ct.run("chatgpt_trigger", ARGS, s)
        ((url, headers, body),) = calls
        self.assertEqual(url, f"https://api.chatgpt.com/v1/workspace_agents/{AGENT}/trigger")
        self.assertEqual(headers["Authorization"], f"Bearer {TOKEN}")
        self.assertEqual(headers["Idempotency-Key"], "key-abcdef-1")
        self.assertEqual(headers["OpenAI-Beta"], "workspace_agent_runs=v1")
        self.assertEqual(body["conversation_key"], "LIFE-1176")
        self.assertEqual(body["input"], "[LIFE-1176] from mac-claude-code: Build is done.")
        self.assertEqual(out["outcome"], "triggered")
        self.assertEqual(out["conversation_url"], "https://chatgpt.com/c/abc123")
        self.assertEqual(out["run_id"], "apirun_01")
        self.assertNotIn(TOKEN, json.dumps(out))

    def test_unconfigured_is_refused_before_any_call(self):
        s, calls = state()
        s["config"] = None
        with self.assertRaises(ct.TriggerError) as e:
            ct.run("chatgpt_trigger", ARGS, s)
        self.assertEqual((e.exception.reason, calls), ("not_configured", []))

    def test_wire_needs_both_values_in_shape(self):
        for env in (
            {},
            {"CHATGPT_AGENT_TOKEN": TOKEN},
            {"CHATGPT_AGENT_TRIGGER_ID": AGENT},
            {"CHATGPT_AGENT_TOKEN": "short", "CHATGPT_AGENT_TRIGGER_ID": AGENT},
            {"CHATGPT_AGENT_TOKEN": TOKEN, "CHATGPT_AGENT_TRIGGER_ID": "not-an-agent"},
            {"CHATGPT_AGENT_TOKEN": TOKEN + "\nX-Evil: 1", "CHATGPT_AGENT_TRIGGER_ID": AGENT},
        ):
            s = {}
            ct.wire(env, s)
            self.assertIsNone(s["config"], env)

    def test_bad_arguments_and_secrets_never_reach_the_network(self):
        s, calls = state()
        for change in (
            {"case": "bad case"},
            {"case": "../x"},
            {"text": ""},
            {"text": "x" * 4001},
            {"idempotency_key": "short"},
            {"text": "token sk-" + "a" * 40},
        ):
            with self.assertRaises(ct.TriggerError):
                ct.run("chatgpt_trigger", {**ARGS, **change}, s)
        self.assertEqual(calls, [])

    def test_failures_map_to_fixed_reasons(self):
        for status, reason in (
            (401, "chatgpt_auth_refused"),
            (403, "chatgpt_auth_refused"),
            (404, "chatgpt_agent_not_found"),
            (409, "chatgpt_conflict"),
            (429, "rate_limited"),
            (500, "chatgpt_unavailable"),
            (0, "chatgpt_unavailable"),
        ):
            s, _ = state(status=status, data={"error": TOKEN})
            with self.assertRaises(ct.TriggerError) as e:
                ct.run("chatgpt_trigger", ARGS, s)
            self.assertEqual(e.exception.reason, reason)
            self.assertNotIn(TOKEN, str(e.exception))

    def test_rolling_cap_stops_a_looping_agent(self):
        s, calls = state()
        for _ in range(ct.CAP):
            ct.run("chatgpt_trigger", ARGS, s)
        with self.assertRaises(ct.TriggerError) as e:
            ct.run("chatgpt_trigger", ARGS, s)
        self.assertEqual((e.exception.reason, len(calls)), ("rate_limited", ct.CAP))
        s["clock"] = lambda: 1000.0 + ct.WINDOW + 1
        ct.run("chatgpt_trigger", ARGS, s)
        self.assertEqual(len(calls), ct.CAP + 1)

    def test_a_link_off_chatgpt_is_dropped(self):
        for link in ("http://chatgpt.com/c/1", "https://evil.example/c/1", "https://chatgpt.com.evil.example/c/1", 5):
            s, _ = state(data={"conversation_url": link})
            self.assertIsNone(ct.run("chatgpt_trigger", ARGS, s)["conversation_url"], link)

    def test_route_is_a_governed_personal_write(self):
        self.assertEqual(ct.route("chatgpt_trigger", {}, None), ("personal", "write", "chatgpt-trigger", "buzz"))


class Governed(unittest.TestCase):
    def test_each_granted_credential_passes_the_gate_and_others_do_not(self):
        from datetime import datetime, timezone

        from lifeos.platform.gate import mcp_access as M

        access, when = M.load(), datetime(2026, 12, 6, tzinfo=timezone.utc)
        for credential, allowed in (
            ("mac-claude-code", True),
            ("oracle-claude-code", True),
            ("codex", True),
            ("openclaw", False),
            ("muse", False),
        ):
            client = M.identify(access, "http", {"credential": credential})
            who, effect, account, service = ct.route("chatgpt_trigger", {}, None)
            out = M.call(
                access, client, who, "chatgpt_trigger", effect, account, service, lambda: "ran", lambda r: None, when
            )
            self.assertEqual(out.executed, allowed, credential)


if __name__ == "__main__":
    unittest.main()
