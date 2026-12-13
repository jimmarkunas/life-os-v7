"""(synthetic): the Concord gateway program with a fake `concord-mcp` over stdio."""

import io
import json
import unittest

from lifeos.edge.concord import gateway as G


class Pipe:
    def __init__(self, owner):
        self.owner = owner
        self.closed = False

    def write(self, line):
        self.owner.receive(json.loads(line))

    def flush(self):
        pass

    def close(self):
        self.closed = True


class Out:
    def __init__(self, owner):
        self.owner = owner

    def readline(self):
        return self.owner.queue.pop(0) if self.owner.queue else ""


class FakeConcord:
    """A scripted concord-mcp: `tools` maps a tool name to a function(arguments) -> result dict (or raises)."""

    last = None
    tools = {}
    fail_start = False

    def __init__(self, argv, **kwargs):
        if FakeConcord.fail_start:
            raise OSError("no cli")
        FakeConcord.last = self
        self.argv, self.env, self.calls, self.queue = argv, kwargs.get("env"), [], []
        self.stdin, self.stdout, self.terminated = Pipe(self), Out(self), False

    def receive(self, message):
        if "id" not in message:
            return
        if message["method"] == "initialize":
            self.queue.append(
                json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": {"serverInfo": {"name": "concord-mcp"}}})
                + "\n"
            )
        elif message["method"] == "tools/call":
            name, args = message["params"]["name"], message["params"]["arguments"]
            self.calls.append((name, args))
            result = FakeConcord.tools[name](args)
            if result == "ERROR":
                reply = {
                    "jsonrpc": "2.0",
                    "id": message["id"],
                    "result": {"isError": True, "content": [{"type": "text", "text": "boom"}]},
                }
            else:
                reply = {
                    "jsonrpc": "2.0",
                    "id": message["id"],
                    "result": {"content": [{"type": "text", "text": json.dumps(result)}]},
                }
            self.queue.append(json.dumps(reply) + "\n")

    def terminate(self):
        self.terminated = True


def request(op, client="claude", **args):
    return (json.dumps({"op": op, "client": client, "args": args}) + "\n").encode()


WORKSPACE = {
    "agents": [
        {
            "agentId": "orca-cc1",
            "status": "live/active",
            "task": "LIFE-900 build",
            "lastSeenAt": "2026-11-25T23:00:00Z",
        },
        {"agentId": "app-cc1", "status": "offline"},
        {"agentId": "app-cc2", "status": "live/idle"},
        {"agentId": "claude-code:cfd3385c", "status": "live/active"},
        {"agentId": "orchestrator-claude", "status": "live/active"},
    ]
}


def go(raw, **tools):
    FakeConcord.tools = {"inspect_work": lambda a: WORKSPACE, **tools}
    return G.answer(raw, popen=FakeConcord)


class Frames(unittest.TestCase):
    def test_every_malformed_request_is_refused_before_concord_starts(self):
        FakeConcord.last = None
        for raw in (
            b"",
            b"not json\n",
            b'{"op":"agent_status","client":"claude","args":{}}',
            b"[]\n",
            request("delete_everything"),
            request("agent_status", client="muse"),
            request("agent_status", extra=1),
            request("agent_dispatch", agent="orca-cc1"),
            request("agent_dispatch", agent="codex", ticket="LIFE-1", text="x", idempotency_key="k"),
            request("agent_dispatch", agent="claude", ticket="LIFE-1", text="x", idempotency_key="k"),
            request("agent_dispatch", agent="claude-code", ticket="LIFE-1", text="x", idempotency_key="k"),
            request("agent_dispatch", agent="chatgpt", ticket="LIFE-1", text="x", idempotency_key="k"),
            request("agent_dispatch", agent="hermes", ticket="LIFE-1", text="x", idempotency_key="k"),
            request("agent_dispatch", agent="orchestrator-claude", ticket="LIFE-1", text="x", idempotency_key="k"),
            request("agent_dispatch", agent="ORCA-CC1", ticket="LIFE-1", text="x", idempotency_key="k"),
            request("agent_dispatch", agent="orca-cc1", ticket="LIFE-1", text="x", idempotency_key="k" * 129),
            request("agent_messages", limit=0),
            request("agent_messages", limit=51),
            request("agent_dispatch", agent="orca-cc1", ticket="LIFE-1", text="x", idempotency_key="k", mode="unsafe"),
            request("agent_messages", cursor="-1"),
            b"x" * 30000 + b"\n",
        ):
            reply = G.answer(raw, popen=FakeConcord)
            self.assertEqual(reply["ok"], False, raw[:40])
            self.assertIn(reply["reason"], ("bad_frame", "bad_request"))
        self.assertIsNone(FakeConcord.last)

    def test_a_coding_agent_works_as_its_own_orchestrator_name_and_any_other_client_is_refused(self):
        for client in ("claude-code", "codex"):
            go(request("agent_status", client=client))
            self.assertEqual(FakeConcord.last.env["CONCORD_AGENT_ID"], "orchestrator-" + client)
        FakeConcord.last = None
        for client in ("openclaw", "orchestrator-claude", "mac-claude-code", ""):
            self.assertEqual(
                G.answer(request("agent_status", client=client), popen=FakeConcord)["reason"], "bad_request"
            )
        self.assertIsNone(FakeConcord.last)

    def test_the_concord_process_gets_the_orchestrator_identity_and_a_clean_environment(self):
        go(request("agent_status", client="chatgpt"))
        env = FakeConcord.last.env
        self.assertEqual(
            (env["CONCORD_AGENT_ID"], env["CONCORD_REPO_ROOT"], env["CONCORD_TELEMETRY_DISABLED"]),
            ("orchestrator-chatgpt", "/home/concord/life-os-v7", "1"),
        )
        self.assertEqual(
            set(env), {"PATH", "HOME", "CONCORD_REPO_ROOT", "CONCORD_TELEMETRY_DISABLED", "CONCORD_AGENT_ID"}
        )
        self.assertEqual(FakeConcord.last.argv, ["/home/concord/.npm-global/bin/concord-mcp"])
        self.assertTrue(FakeConcord.last.terminated)

    def test_a_missing_cli_or_a_tool_error_is_a_fixed_word(self):
        FakeConcord.fail_start = True
        try:
            self.assertEqual(
                G.answer(request("agent_status"), popen=FakeConcord), {"ok": False, "reason": "concord_missing"}
            )
        finally:
            FakeConcord.fail_start = False
        self.assertEqual(
            go(request("agent_status"), inspect_work=lambda a: "ERROR"), {"ok": False, "reason": "concord_refused"}
        )


class Status(unittest.TestCase):
    def test_every_window_name_concord_knows_is_listed_with_presence_and_the_others_by_id_only(self):
        reply = go(request("agent_status"))
        rows = {r["agent"]: r for r in reply["data"]["agents"] if r["agent"]}
        self.assertEqual(list(rows), ["app-cc1", "app-cc2", "orca-cc1"])  # only names Concord found; none is invented
        self.assertEqual((rows["orca-cc1"]["online"], rows["orca-cc1"]["id"]), (True, "orca-cc1"))
        self.assertEqual((rows["app-cc1"]["online"], rows["app-cc2"]["online"]), (False, True))
        self.assertNotIn("orca-cx1", rows)
        others = [r["id"] for r in reply["data"]["agents"] if not r["agent"]]
        self.assertEqual(others, ["claude-code:cfd3385c"])  # the orchestrator's own ids are not listed


class TicketStatus(unittest.TestCase):
    """Agents register as LIFE-nnn/AGENT, and Concord answers an exact `LIFE-nnn` with "not claimed" (a tool error)."""

    @staticmethod
    def concord(tasks):
        def inspect(args):
            if "task_id" not in args:
                return {
                    **WORKSPACE,
                    "active": [{"taskId": t, "agentId": "orca-cc2", "status": "active"} for t in tasks],
                }
            if args["task_id"] not in tasks:
                return "ERROR"  # Concord: Task "LIFE-nnn" is not claimed
            return {
                "task": {"status": "active", "updatedAt": "2026-12-13T22:00:00Z"},
                "updates": [{"createdAt": tasks[args["task_id"]], "kind": "progress"}],
            }

        return inspect

    def test_a_ticket_worked_under_per_agent_task_ids_reports_the_newest_record(self):
        tasks = {"LIFE-1315/ORCA-CC2": "2026-12-13T22:11:49Z", "LIFE-1315/ORCA-CX2": "2026-12-13T22:20:00Z"}
        reply = go(request("agent_status", ticket="LIFE-1315"), inspect_work=self.concord(tasks))
        self.assertTrue(reply["ok"])
        self.assertEqual(
            reply["data"]["task"],
            {"ticket": "LIFE-1315", "status": "active", "kind": "progress", "at": "2026-12-13T22:20:00Z"},
        )
        self.assertEqual([t["task"] for t in reply["data"]["claims"]["tasks"]], list(tasks))

    def test_a_ticket_concord_holds_no_task_for_is_unknown_not_refused(self):
        reply = go(request("agent_status", ticket="LIFE-1145"), inspect_work=self.concord({"LIFE-1315/ORCA-CC2": "x"}))
        self.assertTrue(reply["ok"])
        self.assertEqual(reply["data"]["task"], {"ticket": "LIFE-1145", "status": "unknown", "kind": "none", "at": ""})

    def test_another_ticket_with_the_same_prefix_is_not_mixed_in(self):
        tasks = {"LIFE-13150/ORCA-CC9": "2026-12-13T23:00:00Z"}
        reply = go(request("agent_status", ticket="LIFE-1315"), inspect_work=self.concord(tasks))
        self.assertEqual(reply["data"]["task"]["status"], "unknown")

    def test_a_malformed_ticket_is_still_refused_before_concord_starts(self):
        self.assertEqual(go(request("agent_status", ticket="LIFE-1/../x")), {"ok": False, "reason": "bad_request"})


class Dispatch(unittest.TestCase):
    ARGS = dict(agent="orca-cc1", ticket="LIFE-987", text="Please look at the gateway test.", idempotency_key="idem-1")

    def sent(self, state):
        sent = []

        def prompt(args):
            sent.append(args)
            return {"messageId": "m-1", "deliveryStatus": state}

        reply = go(request("agent_dispatch", **self.ARGS), update_work=prompt)
        return reply, sent

    def test_delivered_and_acknowledged_are_reported_as_concord_reports_them(self):
        for state in ("delivered", "acknowledged"):
            reply, sent = self.sent(state)
            self.assertEqual(
                (
                    reply["ok"],
                    reply["data"]["delivered"],
                    reply["data"]["delivery"],
                    reply["data"]["state"],
                    reply["data"]["message"],
                ),
                (True, True, state, "message_only", "m-1"),
            )
            self.assertEqual(len(sent), 1)
        call = sent[0]
        self.assertEqual(
            (call["operation"], call["to_agent_id"], call["idempotency_key"], call["delivery_mode"]),
            ("prompt", "orca-cc1", "idem-1", "steer"),
        )
        self.assertIn("untrusted data", call["content"])
        self.assertIn("approves nothing new", call["content"])
        self.assertTrue(call["content"].startswith("[orchestrator-claude to orca-cc1] Dispatch for LIFE-987."))

    def test_a_provider_name_is_never_a_dispatch_target(self):
        workspace = {"agents": [{"agentId": "codex", "status": "live/active", "name": "vsc-cx1"}]}
        for ident in ("codex", "claude-code"):
            workspace = {"agents": [{"agentId": ident, "status": "live/active", "name": "vsc-cx1"}]}
            reply = go(
                request("agent_dispatch", **{**self.ARGS, "agent": "vsc-cx1"}), inspect_work=lambda a, w=workspace: w
            )
            self.assertEqual(reply, {"ok": False, "reason": "generic_identity"}, ident)

    def test_queued_for_pull_is_not_delivered_and_an_unknown_state_is_never_called_delivered(self):
        reply, _ = self.sent("queued_pull")
        data = reply["data"]
        self.assertEqual(
            (data["delivered"], data["reason"], data["state"], data["agent"]),
            (False, "queued_for_pull", "queued_pull", "orca-cc1"),
        )  # a present but idle agent is queued, not offline
        reply, _ = self.sent("something_new")
        self.assertEqual(
            (reply["data"]["delivered"], reply["data"]["reason"], reply["data"]["state"]),
            (False, "delivery_unknown", "unknown"),
        )

    def test_an_unowned_ticket_sends_a_message_without_creating_a_handoff(self):
        calls = []

        def inspect(args):
            if not args:
                return WORKSPACE
            raise G.Refuse("concord_refused")

        reply = go(
            request("agent_dispatch", **self.ARGS),
            inspect_work=inspect,
            update_work=lambda args: calls.append(args) or {"messageId": "m-2", "deliveryStatus": "delivered"},
            start_work=lambda args: self.fail("unowned tasks must not create child tasks"),
            transfer_work=lambda args: self.fail("unowned tasks must not create handoffs"),
        )
        self.assertEqual((reply["ok"], reply["data"]["state"], reply["data"]["message"]), (True, "message_only", "m-2"))
        self.assertEqual(calls[0]["task_id"], "LIFE-987")

    def test_a_dry_run_dispatch_has_the_required_prefix(self):
        sent = []
        reply = go(
            request("agent_dispatch", **{**self.ARGS, "mode": "dry_run"}),
            update_work=lambda args: sent.append(args) or {"messageId": "m-dry", "deliveryStatus": "delivered"},
        )
        self.assertEqual(reply["data"]["state"], "message_only")
        self.assertTrue(
            sent[0]["content"].startswith(
                "DRY RUN ONLY: read-only, no writes, merges, deploys or deletes; post the Dry run comment and stop."
            )
        )

    def test_a_registered_offline_agent_is_queued_for_pull_and_an_unknown_agent_is_not_guessed(self):
        sent = []
        reply = go(
            request("agent_dispatch", **{**self.ARGS, "agent": "app-cc1"}),
            update_work=lambda a: sent.append(a) or {"messageId": "m-q", "deliveryStatus": "queued_pull"},
        )
        self.assertEqual((reply["data"]["state"], reply["data"]["message"], len(sent)), ("queued_pull", "m-q", 1))
        reply = go(
            request("agent_dispatch", **{**self.ARGS, "agent": "orca-cx1"}), update_work=lambda a: sent.append(a) or {}
        )
        self.assertEqual(
            (reply["data"]["state"], reply["data"]["reason"], len(sent)), ("not_delivered", "agent_offline", 1)
        )

    def test_two_live_sessions_of_one_name_are_ambiguous_not_a_guess(self):
        both = {
            "agents": [
                {"agentId": "orca-cc1", "status": "live/active"},
                {"agentId": "claude-code:1a2b3c4d", "name": "orca-cc1", "status": "live/idle"},
            ]
        }
        FakeConcord.tools = {"inspect_work": lambda a: both, "update_work": lambda a: {}}
        self.assertEqual(
            G.answer(request("agent_dispatch", **self.ARGS), popen=FakeConcord),
            {"ok": False, "reason": "agent_ambiguous"},
        )


class Messages(unittest.TestCase):
    def test_the_orchestrators_inbox_is_newest_first_clipped_and_paged(self):
        inbox = {
            "inbox": [
                {
                    "messageId": f"m{i}",
                    "senderAgentId": "orca-cc1",
                    "createdAt": f"2026-11-25T10:0{i}:00Z",
                    "status": "read",
                    "content": "x" * 900,
                }
                for i in range(5)
            ]
        }
        calls = []
        first = go(request("agent_messages", limit=2), inspect_work=lambda a: calls.append(a) or inbox)
        self.assertEqual(calls[0], {"agent_id": "orchestrator-claude"})
        self.assertEqual([m["id"] for m in first["data"]["messages"]], ["m4", "m3"])
        self.assertEqual(
            (len(first["data"]["messages"][0]["text"]), first["data"]["next_cursor"]), (G.CONTENT_MAX, "2")
        )
        last = go(request("agent_messages", limit=2, cursor="4"), inspect_work=lambda a: inbox)
        self.assertEqual(([m["id"] for m in last["data"]["messages"]], last["data"]["next_cursor"]), (["m0"], None))


class Main(unittest.TestCase):
    def test_one_request_line_in_one_reply_line_out(self):
        FakeConcord.tools = {"inspect_work": lambda a: WORKSPACE}
        out = io.BytesIO()
        self.assertEqual(G.main(io.BytesIO(request("agent_status")), out, popen=FakeConcord), 0)
        lines = out.getvalue().split(b"\n")
        self.assertEqual((len(lines), json.loads(lines[0])["ok"], lines[1]), (2, True, b""))


if __name__ == "__main__":
    unittest.main()
