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


class StatusClaims(unittest.TestCase):
    """A row's claim is what Concord's own active list says that agent id holds; no list is no evidence, never an empty claim."""

    @staticmethod
    def rows(workspace):
        reply = go(request("agent_status"), inspect_work=lambda a: workspace)
        return {r["id"]: r for r in reply["data"]["agents"] if r["id"]}

    def test_an_id_row_carries_the_tasks_it_holds_and_an_empty_claim_only_when_the_list_says_it_holds_none(self):
        workspace = {
            "agents": [
                {"agentId": "claude-code:aaaa1111", "status": "live/idle"},
                {"agentId": "claude-code:bbbb2222", "status": "live/idle"},
                {"agentId": "codex", "status": "live/idle"},
            ],
            "active": [
                {"taskId": "LIFE-2", "agentId": "codex"},
                {"taskId": "LIFE-1", "agentId": "codex"},
                {"taskId": "LIFE-9", "agentId": "claude-code:bbbb2222"},
            ],
        }
        rows = self.rows(workspace)
        self.assertEqual(rows["codex"]["claim"], "LIFE-1, LIFE-2")  # the shared generic id is no longer shown as free
        self.assertEqual(rows["claude-code:bbbb2222"]["claim"], "LIFE-9")
        self.assertEqual(rows["claude-code:aaaa1111"]["claim"], "")  # a complete list that holds nothing for it

    def test_an_id_whose_presence_expired_is_still_registered_with_its_claim_from_the_complete_list(self):
        workspace = {
            "presence": [],
            "communications": [{"agentId": "codex:a09bd246"}, {"agentId": "codex:b1b1b1b1"}, {"nope": 1}],
            "active": [{"taskId": "LIFE-9", "agentId": "codex:b1b1b1b1"}],
        }
        reply = go(request("agent_status"), inspect_work=lambda a: workspace)
        self.assertEqual(
            reply["data"]["registered"],
            [{"id": "codex:a09bd246", "claim": ""}, {"id": "codex:b1b1b1b1", "claim": "LIFE-9"}],
        )
        broken = go(request("agent_status"), inspect_work=lambda a: {**workspace, "active": "none"})
        self.assertEqual(
            broken["data"]["registered"], [{"id": "codex:a09bd246"}, {"id": "codex:b1b1b1b1"}]
        )  # no list, no claim

    def test_without_an_active_list_an_id_row_has_no_claim_field_at_all(self):
        rows = self.rows({"agents": [{"agentId": "claude-code:aaaa1111", "status": "live/idle"}]})
        self.assertNotIn("claim", rows["claude-code:aaaa1111"])
        rows = self.rows({"agents": [{"agentId": "claude-code:aaaa1111", "status": "live/idle"}], "active": "none"})
        self.assertNotIn("claim", rows["claude-code:aaaa1111"])

    def test_a_damaged_active_list_gives_no_claim_to_any_row_never_an_empty_one(self):
        agents = [
            {"agentId": "orca-cc1", "status": "live/active"},
            {"agentId": "claude-code:aaaa1111", "status": "live/idle"},
        ]
        for label, active in (
            ("entry not a task", [{"taskId": "LIFE-1", "agentId": "orca-cc1"}, "oops"]),
            ("no task id", [{"agentId": "orca-cc1"}]),
            ("no agent id", [{"taskId": "LIFE-1"}]),
            ("empty ids", [{"taskId": "", "agentId": "orca-cc1"}]),
            ("agent id not text", [{"taskId": "LIFE-1", "agentId": 7}]),
        ):
            rows = self.rows({"agents": agents, "active": active})
            self.assertTrue(rows and all("claim" not in r for r in rows.values()), label)

    def test_a_named_row_takes_its_claim_from_the_same_list(self):
        workspace = {
            "agents": [{"agentId": "orca-cc1", "status": "live/active", "task": "old text"}],
            "active": [{"taskId": "LIFE-5", "agentId": "orca-cc1"}],
        }
        self.assertEqual(self.rows(workspace)["orca-cc1"]["claim"], "LIFE-5")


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
            request("agent_dispatch", agent="nobody", ticket="LIFE-1", text="x", idempotency_key="k"),
            request("agent_dispatch", agent="oc", ticket="LIFE-1", text="x", idempotency_key="k"),
            request("agent_dispatch", agent="mc01", ticket="LIFE-1", text="x", idempotency_key="k"),
            request("agent_dispatch", agent="mc02", ticket="LIFE-1", text="x", idempotency_key="k"),
            request("agent_dispatch", agent="codex", ticket="LIFE-1", text="x", idempotency_key="k"),
            request("agent_dispatch", agent="claude", ticket="LIFE-1", text="x", idempotency_key="k"),
            request("agent_dispatch", agent="orca-cc0", ticket="LIFE-1", text="x", idempotency_key="k"),
            request("agent_dispatch", agent="orca-cc01", ticket="LIFE-1", text="x", idempotency_key="k"),
            request("agent_dispatch", agent="orca-cc100", ticket="LIFE-1", text="x", idempotency_key="k"),
            request("agent_dispatch", agent="ORCA-CC1", ticket="LIFE-1", text="x", idempotency_key="k"),
            request("agent_dispatch", agent="desk-cc1", ticket="LIFE-1", text="x", idempotency_key="k"),
            request("agent_dispatch", agent="orca-cc1", ticket="LIFE-1", text="x", idempotency_key="k" * 129),
            request("agent_messages", limit=0),
            request("agent_messages", limit=51),
            request("agent_dispatch", agent="orca-cc1", ticket="LIFE-1", text="x", idempotency_key="k", mode="unsafe"),
            request("agent_messages", cursor="-1"),
            request("agent_release"),
            request("agent_release", ticket="LIFE-"),
            request("agent_release", ticket="LIFE-1; ls"),
            request("agent_release", ticket="LIFE-1", agent="orca-cc1"),
            b"x" * 30000 + b"\n",
        ):
            reply = G.answer(raw, popen=FakeConcord)
            self.assertEqual(reply["ok"], False, raw[:40])
            self.assertIn(reply["reason"], ("bad_frame", "bad_request"))
        self.assertIsNone(FakeConcord.last)

    def test_a_coding_agent_acts_as_its_own_orchestrator_name_and_any_other_client_is_refused(self):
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
        self.assertEqual(
            (rows["orca-cc1"]["online"], rows["orca-cc1"]["id"], "claim" in rows["orca-cc1"]),
            (
                True,
                "orca-cc1",
                False,
            ),  # this workspace gave no active list, so no row carries a claim (presence text is no claim evidence)
        )
        self.assertEqual((rows["app-cc1"]["online"], rows["app-cc2"]["online"]), (False, True))
        self.assertNotIn("orca-cx1", rows)
        others = [r["id"] for r in reply["data"]["agents"] if not r["agent"]]
        self.assertEqual(others, ["claude-code:cfd3385c"])  # the orchestrator's own ids are not listed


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

    def test_a_delivered_message_says_whether_the_target_holds_the_ticket_and_never_calls_a_message_a_claim(self):
        for owner, want in (("orca-cc1", "accepted"), (None, "unclaimed")):
            task = {"task": {"taskId": "LIFE-987", "agentId": owner}} if owner else {}
            reply = go(
                request("agent_dispatch", **self.ARGS),
                update_work=lambda a: {"messageId": "m-1", "deliveryStatus": "delivered"},
                inspect_work=lambda a, task=task: task if a.get("task_id") == "LIFE-987" else WORKSPACE,
            )
            self.assertEqual(
                (reply["data"]["delivered"], reply["data"]["claim"], reply["data"]["state"]),
                (True, want, "message_only"),
            )

    def resume(self, liveness, human="Jim", pending=None):
        """Dispatch of a ticket whose claim a retired session holds, to the replacement window orca-cc1."""
        calls, prompts = [], []

        def inspect(a):
            if a.get("task_id") == "LIFE-987":
                return {
                    "task": {"taskId": "LIFE-987", "agentId": "claude-code:d4c2e03c", "owner": human, "version": 4},
                    "owner_liveness": liveness,
                    "pending_handoff": pending,
                }
            if a.get("task_id"):
                if not started:
                    return {}  # no child task yet
                return {"task": {"taskId": a["task_id"], "agentId": "orchestrator-claude", "version": 1}}
            return WORKSPACE

        started = []
        reply = go(
            request("agent_dispatch", **self.ARGS),
            inspect_work=inspect,
            start_work=lambda a: started.append(a) or {"ok": True},
            transfer_work=lambda a: calls.append(a) or {"handoffId": "h1"},
            update_work=lambda a: prompts.append(a) or {"messageId": "m-1", "deliveryStatus": "delivered"},
        )
        return reply, calls, prompts

    def test_a_replacement_session_resumes_an_archived_jim_owned_claim_through_the_documented_recovery_and_must_accept(
        self,
    ):
        reply, calls, prompts = self.resume("archived")
        self.assertEqual(reply["data"]["state"], "message_only")
        self.assertEqual(
            reply["data"]["claim"], "pending_accept"
        )  # reassigned to it, not yet its claim until it accepts
        self.assertEqual(
            [(c["action"], c["to_agent_id"], c["expected_version"], c["force"]) for c in calls],
            [("reassign", "orca-cc1", 4, True)],
        )
        self.assertEqual(len(prompts), 1)

    def test_a_live_idle_away_ownerless_or_pending_claim_is_never_recovered_by_a_dispatch(self):
        for liveness, human, pending in (
            ("live", "Jim", None),
            ("idle", "Jim", None),
            ("away", "Jim", None),
            ("archived", None, None),
            ("archived", "Jim", {"id": "h1"}),
        ):
            reply, calls, prompts = self.resume(liveness, human, pending)
            self.assertNotIn("reassign", [c["action"] for c in calls], (liveness, human, pending))
            self.assertEqual(reply["data"]["state"], "handoff_offered")  # the existing offer path, owner untouched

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

    def test_an_owned_ticket_gets_a_dispatcher_owned_child_offer_without_moving_the_original_claim(self):
        workspace = {"agents": WORKSPACE["agents"]}
        child = "LIFE-987/app-cc2"
        calls = []
        child_started = False

        def inspect(args):
            calls.append(("inspect_work", args))
            if not args:
                return workspace
            if args.get("task_id") == "LIFE-987":
                return {"task": {"taskId": "LIFE-987", "agentId": "orca-cc1", "version": 7}}
            if not child_started:
                raise G.Refuse("concord_refused")
            return {"task": {"taskId": child, "agentId": "orchestrator-claude", "version": 3, "pending_handoff": None}}

        def start(args):
            nonlocal child_started
            child_started = True
            calls.append(("start_work", args))
            return {"taskId": child, "version": 2}

        def offer(args):
            calls.append(("transfer_work", args))
            return {"taskId": child, "handoffId": 41, "deliveryStatus": "pending"}

        reply = go(
            request("agent_dispatch", **{**self.ARGS, "agent": "app-cc2"}),
            inspect_work=inspect,
            start_work=start,
            transfer_work=offer,
        )
        self.assertEqual(
            (reply["ok"], reply["data"]["state"], reply["data"]["handoff_id"]), (True, "handoff_offered", "41")
        )
        made = next(args for name, args in calls if name == "start_work")
        self.assertEqual(
            (made["task_id"], made["parent_task_id"], made["agent_id"], made["expected_files"]),
            (child, "LIFE-987", "orchestrator-claude", []),
        )
        offered = next(args for name, args in calls if name == "transfer_work")
        self.assertEqual(
            (offered["action"], offered["task_id"], offered["to_agent_id"], offered["expected_version"]),
            ("offer", child, "app-cc2", 3),
        )
        self.assertIn("Please look at the gateway test.", offered["what_changed"])

    def test_child_creation_and_handoff_refusals_return_distinct_fixed_reasons(self):
        def inspect_missing_child(args):
            if not args:
                return WORKSPACE
            if args.get("task_id") == "LIFE-987":
                return {"task": {"taskId": "LIFE-987", "agentId": "orca-cc1", "version": 7}}
            raise G.Refuse("concord_refused")

        started = go(
            request("agent_dispatch", **{**self.ARGS, "agent": "app-cc2"}),
            inspect_work=inspect_missing_child,
            start_work=lambda args: "ERROR",
        )
        self.assertEqual(started["reason"], "child_start_failed")

        child = "LIFE-987/app-cc2"

        def inspect_child(args):
            if not args:
                return WORKSPACE
            if args.get("task_id") == "LIFE-987":
                return {"task": {"taskId": "LIFE-987", "agentId": "orca-cc1", "version": 7}}
            return {"task": {"taskId": child, "agentId": "orchestrator-claude", "version": 3}}

        offered = go(
            request("agent_dispatch", **{**self.ARGS, "agent": "app-cc2"}),
            inspect_work=inspect_child,
            transfer_work=lambda args: "ERROR",
        )
        self.assertEqual(offered["reason"], "handoff_offer_failed")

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


class Release(unittest.TestCase):
    """Freeing a cancelled agent's claim: only what Concord allows, said plainly."""

    def task(self, owner="claude-code:d4c2e03c", version=1, human="Jim", liveness="archived"):
        return {
            "task": {"taskId": "LIFE-1127", "agentId": owner, "owner": human, "version": version},
            "owner_liveness": liveness,
        }

    def concord(self, task, calls=None):
        """A fake Concord that follows the real rules: each start_work replaces the agent record, a forced reassign needs the agent's owner to
        equal the task's owner (both set), accept needs an assignment to that agent, and release needs the holder."""
        record, body = {}, task.get("task")

        def start(args):
            record.clear()
            record["owner"] = args.get("owner")
            return {"ok": True}

        def transfer(args):
            if calls is not None:
                calls.append(args)
            action, me = args["action"], args["agent_id"] if "agent_id" in args else "orchestrator-claude"
            if args["expected_version"] != body["version"]:
                return "ERROR"
            if action == "reassign":
                if record.get("owner") is None or record.get("owner") != body.get("owner"):
                    return "ERROR"
                body.update(status="assigned", assignedAgentId=args["to_agent_id"])
            elif action == "accept":
                if (
                    body.get("assignedAgentId") != args.get("agent_id", me)
                    and body.get("assignedAgentId") != "orchestrator-claude"
                ):
                    return "ERROR"
                body.update(status="active", agentId="orchestrator-claude", assignedAgentId=None)
            elif action == "release":
                if body.get("agentId") != "orchestrator-claude":
                    return "ERROR"
                body.update(status="proposed", agentId=None)
            body["version"] += 1
            return {"ok": True}

        return {
            "start_work": start,
            "transfer_work": transfer,
            "inspect_work": lambda a: task if a.get("task_id") else WORKSPACE,
        }

    def test_a_stale_claim_is_released_with_the_task_version_and_a_reason(self):
        calls = []
        reply = go(
            request("agent_release", ticket="LIFE-1127", holder="claude-code:d4c2e03c", expected_version=1),
            **self.concord(self.task(), calls),
        )
        self.assertEqual(reply, {"ok": True, "data": {"state": "released", "ticket": "LIFE-1127"}})
        self.assertEqual(
            [(c["action"], c["task_id"], c["expected_version"]) for c in calls],
            [("reassign", "LIFE-1127", 1), ("accept", "LIFE-1127", 2), ("release", "LIFE-1127", 3)],
        )
        self.assertTrue(calls[0]["force"])
        self.assertIn("cancelled", calls[0]["reason"])

    def test_the_orchestrator_registers_as_jim_before_it_asks(self):
        order = []
        tools = self.concord(self.task())
        start, transfer = tools["start_work"], tools["transfer_work"]
        tools["start_work"] = lambda a: order.append(("start_work", a)) or start(a)
        tools["transfer_work"] = lambda a: order.append(("transfer_work", a)) or transfer(a)
        go(
            request(
                "agent_release", ticket="LIFE-1127", holder="claude-code:d4c2e03c", expected_version=1, client="chatgpt"
            ),
            **tools,
        )
        self.assertEqual([name for name, _ in order][:2], ["start_work", "transfer_work"])
        self.assertEqual(
            (order[0][1]["owner"], order[0][1]["kind"], order[0][1]["agent_id"]),
            ("Jim", "orchestrator", "orchestrator-chatgpt"),
        )

    def test_a_claim_with_another_or_no_owner_is_ownerless_and_never_forced_around(self):
        for human in ("Someone", None):
            calls = []
            reply = go(
                request("agent_release", ticket="LIFE-1127", holder="claude-code:d4c2e03c", expected_version=1),
                **self.concord(self.task(human=human), calls),
            )
            self.assertEqual(reply, {"ok": True, "data": {"state": "ownerless", "ticket": "LIFE-1127"}})
            self.assertEqual(calls, [])

    def ask_release(self, holder="claude-code:d4c2e03c", version=1, extra=None, **task):
        calls = []
        reply = go(
            request("agent_release", ticket="LIFE-1127", holder=holder, expected_version=version, **(extra or {})),
            **self.concord(self.task(**task), calls),
        )
        return reply["data"], calls

    def test_an_away_holder_is_released_like_an_archived_one_because_the_mac_already_confirmed_it_gone(self):
        data, calls = self.ask_release(liveness="away")
        self.assertEqual(data, {"state": "released", "ticket": "LIFE-1127"})
        self.assertEqual([c["action"] for c in calls], ["reassign", "accept", "release"])

    def test_confirmed_gone_releases_a_live_holder_but_keeps_every_other_check(self):
        data, calls = self.ask_release(liveness="live", extra={"confirmed_gone": True})
        self.assertEqual(data, {"state": "released", "ticket": "LIFE-1127"})
        self.assertEqual([c["action"] for c in calls], ["reassign", "accept", "release"])
        data, calls = self.ask_release(holder="claude-code:aaaaaaaa", liveness="live", extra={"confirmed_gone": True})
        self.assertEqual((data["state"], calls), ("holder_mismatch", []))
        data, calls = self.ask_release(version=9, liveness="live", extra={"confirmed_gone": True})
        self.assertEqual((data["state"], calls), ("version_changed", []))
        reply = go(
            request(
                "agent_release",
                ticket="LIFE-1127",
                holder="claude-code:d4c2e03c",
                expected_version=1,
                confirmed_gone="yes",
            ),
            **self.concord(self.task(liveness="live"), []),
        )
        self.assertEqual(reply["reason"], "bad_request")

    def test_session_gone_also_releases_an_idle_holder_but_never_a_live_one(self):
        for liveness, want in (("idle", "released"), ("away", "released"), ("live", "not_archived")):
            data, _ = self.ask_release(liveness=liveness, extra={"session_gone": True})
            self.assertEqual(data["state"], want, liveness)
        data, _ = self.ask_release(liveness="idle")
        self.assertEqual(data["state"], "not_archived")  # without the flag idle still waits

    def test_a_claim_the_gateway_itself_holds_is_an_orphan_freed_only_when_the_session_is_known_gone(self):
        for extra in ({"confirmed_gone": True}, {"session_gone": True}):
            data, calls = self.ask_release(holder="claude-code:d4c2e03c", extra=extra, owner="orchestrator-claude")
            self.assertEqual(data, {"state": "released", "ticket": "LIFE-1127"}, extra)
            self.assertEqual([c["action"] for c in calls], ["release"])
        data, calls = self.ask_release(owner="orchestrator-claude")  # no word that the session is gone: nothing changes
        self.assertEqual((data["state"], calls), ("no_claim", []))
        data, calls = self.ask_release(version=9, extra={"confirmed_gone": True}, owner="orchestrator-claude")
        self.assertEqual((data["state"], calls), ("version_changed", []))
        data, calls = self.ask_release(extra={"confirmed_gone": True}, owner="orchestrator-claude", human="")
        self.assertEqual((data["state"], calls), ("ownerless", []))

    def test_a_live_or_idle_holder_answers_how_long_until_concord_calls_it_away(self):
        for liveness, age, want in (("live", 90, 1710), ("idle", 1000, 800), ("idle", 1799, 1)):
            tools = self.concord(self.task(liveness=liveness))
            presence = {"presence": [{"agentId": "claude-code:d4c2e03c", "liveness": liveness, "ageSeconds": age}]}
            tools["inspect_work"] = lambda a, t=tools["inspect_work"], p=presence: t(a) if a.get("task_id") else p
            reply = go(
                request("agent_release", ticket="LIFE-1127", holder="claude-code:d4c2e03c", expected_version=1),
                **tools,
            )
            self.assertEqual(
                reply["data"], {"state": "not_archived", "ticket": "LIFE-1127", "frees_in_seconds": want}, liveness
            )

    def test_the_wait_is_left_out_when_concord_lists_no_age_for_the_holder(self):
        data, _ = self.ask_release(liveness="idle")  # the shared fake workspace has no presence row for it
        self.assertEqual(data, {"state": "not_archived", "ticket": "LIFE-1127"})

    def test_a_release_that_leaves_a_holder_is_not_reported_as_released(self):
        stuck = self.concord(self.task())
        real = stuck["inspect_work"]
        seen = {"after": 0}

        def inspect(args):
            result = real(args)
            if args.get("task_id") and result["task"].get("status") == "proposed":
                seen["after"] += 1
                return {**result, "task": {**result["task"], "agentId": "claude-code:d4c2e03c"}}
            return result

        stuck["inspect_work"] = inspect
        reply = go(
            request("agent_release", ticket="LIFE-1127", holder="claude-code:d4c2e03c", expected_version=1), **stuck
        )
        self.assertEqual(reply, {"ok": True, "data": {"state": "release_unconfirmed", "ticket": "LIFE-1127"}})
        self.assertEqual(seen["after"], 1)

    def test_the_same_ticket_reassigned_to_another_live_agent_is_never_released_for_the_cancelled_one(self):
        # the cancelled session was claude-code:d4c2e03c, but Concord now says another agent holds the ticket
        for holder, liveness in (("claude-code:b94ef9cd", "live"), ("claude-code:b94ef9cd", "archived")):
            data, calls = self.ask_release(owner=holder, liveness=liveness)
            self.assertEqual(data, {"state": "holder_mismatch", "ticket": "LIFE-1127"})
            self.assertEqual(calls, [])

    def test_a_cancel_naming_the_wrong_or_an_unknown_session_changes_nothing(self):
        for holder in ("claude-code:00000000", "codex:13d8ab3e", "orca-cc1"):
            data, calls = self.ask_release(holder=holder)
            self.assertEqual(data["state"], "holder_mismatch")
            self.assertEqual(calls, [])
        for holder in (
            "codex",
            "claude-code",
            "",
            None,
            7,
        ):  # a generic or missing session is refused before Concord is asked
            reply = go(
                request("agent_release", ticket="LIFE-1127", holder=holder, expected_version=1),
                **self.concord(self.task()),
            )
            self.assertEqual(reply, {"ok": False, "reason": "bad_request"})

    def test_a_holder_not_confirmed_ended_or_a_changed_claim_is_refused(self):
        for liveness in ("live", "idle", ""):
            data, calls = self.ask_release(liveness=liveness)
            self.assertEqual(data["state"], "not_archived")
            self.assertEqual(calls, [])
        data, calls = self.ask_release(version=1, owner="claude-code:d4c2e03c")
        self.assertEqual(data["state"], "released")
        data, calls = self.ask_release(version=4)  # the claim moved on since the cancel was read
        self.assertEqual(data, {"state": "version_changed", "ticket": "LIFE-1127", "version": 1})
        self.assertEqual(calls, [])

    def test_a_stale_attribution_cannot_release_another_agents_claim_on_the_ticket_it_names(self):
        # the cancelled window still lists this ticket, but Concord shows another live agent holding it now
        data, calls = self.ask_release(holder="codex:64582abc", owner="claude-code:b94ef9cd", liveness="live")
        self.assertEqual(data["state"], "holder_mismatch")
        self.assertEqual(calls, [])

    def test_the_owner_survives_a_dispatch_start_work_and_a_second_one(self):
        owners = []
        go(
            request("agent_dispatch", agent="orca-cc1", ticket="LIFE-9", text="t", idempotency_key="k"),
            inspect_work=lambda a: (
                {"task": {"taskId": a["task_id"], "agentId": "someone"}} if a.get("task_id") == "LIFE-9" else WORKSPACE
            ),
            start_work=lambda a: owners.append(a.get("owner")) or {"ok": True},
            transfer_work=lambda a: {"handoffId": "h1"},
        )
        go(
            request("agent_release", ticket="LIFE-1127", holder="claude-code:d4c2e03c", expected_version=1),
            **{**self.concord(self.task()), "start_work": lambda a: owners.append(a.get("owner")) or {}},
        )
        self.assertEqual(owners, ["Jim", "Jim"])

    def test_no_claim_the_orchestrators_own_claim_or_an_unknown_task_release_nothing(self):
        for task in ({}, self.task(owner="orchestrator-claude"), self.task(owner="")):
            calls = []
            reply = go(
                request("agent_release", ticket="LIFE-1127", holder="claude-code:d4c2e03c", expected_version=1),
                **self.concord(task, calls),
            )
            self.assertEqual(reply["data"]["state"], "no_claim")
            self.assertEqual(calls, [])


class Recover(unittest.TestCase):
    """The documented owner-matched supervisor recovery: one archived claim, one registered receiver, exact version, nothing else."""

    def tools(
        self, holder="codex", version=7, liveness="archived", human="Jim", pending=None, registered=True, calls=None
    ):
        def inspect(a):
            if a.get("task_id"):
                return {
                    "task": {"taskId": a["task_id"], "agentId": holder, "owner": human, "version": version},
                    "owner_liveness": liveness,
                    "pending_handoff": pending,
                }
            if a.get("agent_id") and not registered:
                return "ERROR"
            return WORKSPACE

        return {
            "inspect_work": inspect,
            "start_work": lambda a: {"ok": True},
            "transfer_work": lambda a: (calls.append(a) if calls is not None else None) or {"ok": True},
        }

    def ask(self, **kw):
        args = {"ticket": "LIFE-1184", "to_agent": "codex:13d8ab3e", "expected_version": 7}
        args.update({k: v for k, v in kw.items() if k in args})
        return go(request("agent_recover", **args), **self.tools(**{k: v for k, v in kw.items() if k not in args}))

    def test_an_archived_jim_owned_claim_at_the_exact_version_is_reassigned_once_to_the_registered_receiver(self):
        calls = []
        reply = self.ask(calls=calls)
        self.assertEqual(
            reply,
            {"ok": True, "data": {"state": "reassigned", "ticket": "LIFE-1184", "to": "codex:13d8ab3e", "version": 8}},
        )
        self.assertEqual(
            [(c["action"], c["to_agent_id"], c["expected_version"], c["force"]) for c in calls],
            [("reassign", "codex:13d8ab3e", 7, True)],
        )

    def test_a_cloud_window_name_is_a_valid_receiver_and_other_places_are_not(self):
        calls = []
        reply = self.ask(to_agent="web-cc1", calls=calls)
        self.assertEqual(reply["data"]["state"], "reassigned")
        self.assertEqual([c["to_agent_id"] for c in calls], ["web-cc1"])
        for bad in ("web-cc0", "web-cc100", "cloud-cc1", "web-ab1"):
            self.assertFalse(self.ask(to_agent=bad)["ok"], bad)

    def test_each_failed_guard_says_one_fixed_state_and_changes_nothing(self):
        for kw, state in (
            ({"version": 8}, "version_changed"),
            ({"liveness": "live"}, "not_archived"),
            ({"liveness": "away"}, "not_archived"),
            ({"liveness": "idle"}, "not_archived"),
            ({"human": None}, "ownerless"),
            ({"human": "Someone"}, "ownerless"),
            ({"pending": {"id": "h1"}}, "pending_handoff"),
            ({"holder": "codex:13d8ab3e"}, "already_held"),
            ({"holder": ""}, "no_claim"),
        ):
            calls = []
            reply = self.ask(calls=calls, **kw)
            self.assertEqual(reply["data"]["state"], state, kw)
            self.assertEqual(calls, [], kw)

    def test_a_repeat_for_a_claim_already_assigned_to_the_receiver_changes_nothing(self):
        calls = []

        def inspect(a):
            if a.get("task_id"):
                task = {"taskId": a["task_id"], "agentId": "codex", "owner": "Jim", "version": 8}
                task.update(status="assigned", assignedAgentId="codex:13d8ab3e")
                return {"task": task, "owner_liveness": "archived", "pending_handoff": None}
            return WORKSPACE

        FakeConcord.tools = {"inspect_work": inspect, "transfer_work": lambda a: calls.append(a) or {"ok": True}}
        args = {"ticket": "LIFE-1184", "to_agent": "codex:13d8ab3e", "expected_version": 8}
        reply = G.answer(request("agent_recover", **args), popen=FakeConcord)
        self.assertEqual(reply["data"]["state"], "already_assigned")
        self.assertEqual(calls, [])

    def test_a_receiver_that_is_not_registered_is_refused_before_anything_is_forced(self):
        calls = []
        reply = self.ask(registered=False, calls=calls)
        self.assertEqual(reply["data"]["state"], "receiver_not_registered")
        self.assertEqual(calls, [])

    def test_a_bad_request_is_refused_and_a_name_that_is_not_a_window_or_session_id_is_never_a_receiver(self):
        for bad in (
            {},
            {"ticket": "LIFE-1184", "to_agent": "codex", "expected_version": 7},
            {"ticket": "LIFE-1184", "to_agent": "codex:13d8ab3e", "expected_version": "7"},
            {"ticket": "LIFE-1184", "to_agent": "codex:13d8ab3e", "expected_version": True},
            {"ticket": "LIFE-1184; ls", "to_agent": "codex:13d8ab3e", "expected_version": 7},
            {"ticket": "LIFE-1184", "to_agent": "codex:13d8ab3e", "expected_version": 7, "force": True},
        ):
            self.assertEqual(go(request("agent_recover", **bad)), {"ok": False, "reason": "bad_request"}, bad)


class Sweep(unittest.TestCase):
    """Freeing the claims of sessions that are gone: only archived claims on tasks Jim owns, a few per call, never an ownerless one."""

    TASKS = {
        "LIFE-1": ("archived", "Jim"),  # gone, supervisor-releasable
        "LIFE-2": ("archived", None),  # gone, nobody but its holder can free it
        "LIFE-3": ("live", "Jim"),  # still running
        "LIFE-4": ("idle", "Jim"),  # idle is not gone
        "LIFE-5": ("archived", "Jim"),
    }

    def concord(self, calls):
        tasks = {
            t: {"taskId": t, "agentId": "claude-code:deadbeef", "owner": o, "version": 1}
            for t, (_, o) in self.TASKS.items()
        }

        def inspect(a):
            if not a.get("task_id"):
                return {"stale_claims": [{"taskId": t, "agentId": "x", "reason": "agent-away"} for t in self.TASKS]}
            t = a["task_id"]
            return {"task": tasks[t], "owner_liveness": self.TASKS[t][0]}

        def transfer(a):
            calls.append((a["task_id"], a["action"]))
            task = tasks[a["task_id"]]
            if a["action"] == "reassign":
                task.update(agentId="claude-code:deadbeef", assignedAgentId="orchestrator-claude")
            elif a["action"] == "accept":
                task.update(agentId="orchestrator-claude", assignedAgentId=None)
            else:
                task.update(agentId=None)
            task["version"] += 1
            return {"ok": True}

        return {"inspect_work": inspect, "transfer_work": transfer, "start_work": lambda a: {"ok": True}}

    def test_a_dry_run_lists_what_it_would_free_and_changes_nothing(self):
        calls = []
        reply = go(request("agent_sweep"), **self.concord(calls))
        data = reply["data"]
        self.assertEqual(
            (data["applied"], data["would_release"], data["ownerless"], data["kept"]),
            (False, ["LIFE-1", "LIFE-5"], 1, 2),
        )
        self.assertEqual(calls, [])

    def test_applying_frees_only_archived_claims_on_jims_tasks_and_counts_the_rest(self):
        calls = []
        data = go(request("agent_sweep", apply=True), **self.concord(calls))["data"]
        self.assertEqual((data["released"], data["ownerless"], data["kept"]), (["LIFE-1", "LIFE-5"], 1, 2))
        self.assertEqual(
            {t for t, _ in calls}, {"LIFE-1", "LIFE-5"}
        )  # the live, idle and ownerless ones were never touched
        self.assertEqual([a for t, a in calls if t == "LIFE-1"], ["reassign", "accept", "release"])

    def test_a_claim_whose_holder_the_mac_lists_live_is_kept_even_when_concord_calls_it_archived(self):
        calls = []
        data = go(request("agent_sweep", apply=True, keep=["claude-code:deadbeef"]), **self.concord(calls))["data"]
        self.assertEqual((data["released"], data["kept"]), ([], 5))  # every fixture task is held by that id
        self.assertEqual(calls, [])
        for bad in (["x"], "claude-code:deadbeef", ["claude-code:deadbeef"] * 21):
            self.assertEqual(go(request("agent_sweep", apply=True, keep=bad), **self.concord([]))["ok"], False)

    def test_a_bad_argument_is_refused(self):
        for raw in (request("agent_sweep", apply="yes"), request("agent_sweep", all=True)):
            self.assertEqual(go(raw, **self.concord([]))["ok"], False)


if __name__ == "__main__":
    unittest.main()


class StandingRegistration(unittest.TestCase):
    """Every orchestrator client registers as Jim on its OWN standing task, so none is refused because another client holds it."""

    def fake(self):
        held, owners, calls = {}, {}, []

        def start(a):
            calls.append(a)
            task, agent = a["task_id"], a["agent_id"]
            if held.get(task, agent) != agent:
                return "ERROR"  # Concord refuses a second agent on a held task
            held[task] = agent
            owners[agent] = a.get("owner")
            return {"ok": True}

        return start, owners, calls

    def test_each_client_registers_as_jim_even_when_the_claude_client_came_first(self):
        start, owners, calls = self.fake()

        def inspect(a):
            if a.get("task_id"):
                return {
                    "task": {"taskId": a["task_id"], "agentId": "claude-code:1dae601f", "owner": "Jim", "version": 3},
                    "owner_liveness": "archived",
                    "pending_handoff": None,
                }
            return WORKSPACE

        for client in ("claude", "claude-code", "codex", "chatgpt"):
            reply = go(
                request("agent_recover", client=client, ticket="LIFE-1", to_agent="codex:13d8ab3e", expected_version=3),
                inspect_work=inspect,
                start_work=start,
                transfer_work=lambda a: {"ok": True},
            )
            self.assertEqual(reply["data"]["state"], "reassigned", client)
        self.assertEqual(
            {c["agent_id"]: c["owner"] for c in calls},
            {f"orchestrator-{c}": "Jim" for c in ("claude", "claude-code", "codex", "chatgpt")},
        )
        self.assertEqual(len({c["task_id"] for c in calls}), 4)
        self.assertTrue(all(c["task_id"].startswith("orchestrator/standing/") for c in calls))
