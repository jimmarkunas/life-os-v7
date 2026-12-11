from tests.buzz.test_remote_mcp import *  # noqa: F403,F405


class CredentialCases(Credentials):
    def test_no_other_credential_can_hold_the_write_scope_and_the_file_refuses_to_load_if_one_tries(self):
        """the muse, openclaw and Claude Code credential rows alone may hold the write scope"""
        from lifeos.platform.gate import mcp_access
        from tests.platform.mcp_access_fixture import CATALOG, DOC

        self.start(access=self.access())
        for cid in ("hermes-librarian", "honcho-alerts"):
            status, out = self.tool(
                self.tok(cid),
                "buzz_publish",
                operation="message",
                community="life-os",
                arguments={"channel": CHAN, "text": "x", "idempotency_key": "k1"},
            )
            self.assertEqual(status, 403, cid)  # read scope only, whatever the grants say
            doc = json.loads(json.dumps(DOC))
            next(r for r in doc["credentials"] if r["id"] == cid)["write"] = True
            with self.assertRaises(mcp_access.AccessError, msg=cid):
                mcp_access.load(json.dumps(doc), json.dumps(CATALOG))
        self.assertEqual(
            sorted(r["id"] for r in DOC["credentials"] if r.get("write")),
            ["claude-code-web", "codex", "mac-claude-code", "muse", "openclaw", "oracle-claude-code"]
            if any(r["id"] == "muse" for r in DOC["credentials"])
            else ["claude-code-web", "codex", "mac-claude-code", "openclaw", "oracle-claude-code"],
        )

    def test_bad_credentials_are_one_401_and_no_tool_runs(self):
        self.start(access=self.access(edit=lambda d: d["credentials"][1].update(revoked=True)))
        expired = self.access(edit=lambda d: d["credentials"][0].update(expires="2026-11-01"))
        bad = [
            self.tok(secret="C" * 43),
            self.tok("no-such-client", "A" * 43),
            self.tok("mac-claude-code", self.SECRETS["oracle-claude-code"]),
            self.tok("oracle-claude-code"),
            "lm1.mac-claude-code",
            "lm1.mac-claude-code.short",
            "lm1..x.y.z",
        ]  # revoked, malformed
        for tok in bad:
            status, out = self.rpc(tok, "tools/call", {"name": "buzz_capabilities", "arguments": {}})
            self.assertEqual((status, out), (401, {"error": "invalid_token"}), tok[:20])
        self.assertEqual(self.receipts, [])
        self.start(access=expired)
        self.assertEqual(self.rpc(self.tok(), "tools/list")[0], 401)

    def test_unregistered_credentials_feed_the_memory_alert_and_a_known_clients_bytalos_denial_never_does(self):
        from lifeos.platform import memory_monitor

        sent = []
        self.addCleanup(buzz_mcp.MEMORY.pop, "monitor", None)
        buzz_mcp.MEMORY["monitor"] = memory_monitor.Monitor(
            sent.append, dispatch=lambda send, item, report: send(item), report=lambda r: None
        )
        self.start(access=self.access())
        for _ in range(3):  # a known client asking for Bytalos memory: a policy denial, never an unknown caller
            status, out = self.tool(self.tok(), "memory_recall", workspace="Bytalos", query="x")
            self.assertEqual((status, out["error"]), (200, "access_denied"))
        self.assertEqual(sent, [])
        for _ in range(3):
            self.assertEqual(self.rpc(self.tok("no-such-client", "Z" * 43), "tools/list")[0], 401)
        self.assertEqual(len(sent), 1)
        self.assertIn(memory_monitor.fingerprint("cred:no-such-client"), sent[0]["subject"])
        self.assertNotIn("no-such-client", json.dumps(sent))

    def test_the_retired_memory_alias_refuses_every_shape_and_names_the_tool_to_call(self):
        """Memory moved to its own tools; any memory operation sent through buzz_read or buzz_publish, nested, flat, as a
        JSON string or with a community, gets one fixed refusal naming the tool, and never reaches the gate."""
        self.start(access=self.access())
        before = len(self.receipts)
        for name, args in (
            ("buzz_read", {"operation": "memory_recall", "arguments": {"workspace": "Personal", "query": "probe"}}),
            ("buzz_read", {"operation": "memory_recall", "arguments": json.dumps({"workspace": "Personal"})}),
            (
                "buzz_read",
                {"operation": "memory_recall", "community": "life-os", "workspace": "Personal", "query": "p"},
            ),
            (
                "buzz_read",
                {"operation": "memory_store", "community": "bytalos", "arguments": {"workspace": "Personal"}},
            ),
            ("buzz_publish", {"operation": "memory_store", "arguments": {"workspace": "Personal", "text": "t"}}),
        ):
            status, out = self.tool(self.tok(), name, **args)
            self.assertEqual(
                (status, out["ok"], out["error"], out["tool"]), (200, False, "use_memory_tool", args["operation"])
            )
            self.assertNotIn("probe", json.dumps(out))
        self.assertEqual(len(self.receipts), before)
        status, out = self.tool(self.tok(), "buzz_read", operation="list_channels", community="bytalos")
        self.assertEqual((status, out["error"]), (200, "community_not_authorized"))

    def test_one_credential_never_becomes_another_client_whatever_the_caller_sends(self):
        self.start(access=self.access())
        status, raw, _ = self.req(
            "POST",
            "/mcp",
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "buzz_capabilities", "arguments": {}},
            },
            self.tok("oracle-claude-code"),
            X_Client="mac-claude-code",
            X_Principal="mac-claude-code",
            X_Lifeos_Client_Id="mac-claude-code",
            X_Forwarded_User="jimmarkunas",
        )
        self.assertEqual(status, 200)
        fp = __import__("lifeos.platform.gate.authorization_gate", fromlist=["x"]).fingerprint
        self.assertEqual(self.receipts[-2]["principal_fp"], fp("oracle-claude-code"))
        self.tool(self.tok("mac-claude-code"), "buzz_capabilities")
        self.assertNotEqual(self.receipts[-2]["principal_fp"], fp("oracle-claude-code"))

    def test_a_credential_with_no_buzz_identity_sees_capabilities_but_makes_no_relay_call(self):
        self.start(access=self.access(no_identity=True))
        status, caps = self.tool(self.tok("oracle-claude-code"), "buzz_capabilities")
        self.assertEqual((status, caps["ok"], caps["data"]["identity"]["communities"]), (200, True, {}))
        status, out = self.tool(
            self.tok("oracle-claude-code"), "buzz_read", operation="list_channels", community="life-os"
        )
        self.assertEqual((status, out["error"]), (200, "client_identity_not_configured"))

    def test_an_unknown_operation_is_named_with_the_callers_own_valid_operations_not_an_identity_error(self):
        """a guessed operation (even the tool name buzz_capabilities) is unknown_operation with the caller's granted
        list, before any identity check
        """
        self.start(access=self.access(no_identity=True))
        tok = self.tok("oracle-claude-code")
        for wrong in ("nonsense", "buzz_capabilities", "memory_recll"):
            status, out = self.tool(tok, "buzz_read", operation=wrong)
            self.assertEqual((status, out["error"], out["operation"]), (200, "unknown_operation", wrong))
            self.assertIn("list_channels", out["valid"])
            self.assertNotIn("buzz_capabilities", out["valid"])
        status, out = self.tool(tok, "buzz_publish", operation="buzz_capabilities")
        self.assertEqual(out["error"], "insufficient_scope")
        out = self.tool(self.tok("honcho-alerts"), "buzz_read", operation="nonsense")[1]
        self.assertEqual((out["error"], "valid" in out), ("access_denied", False))
        self.assertEqual(
            self.tool(tok, "buzz_read", operation="list_channels", community="life-os")[1]["error"],
            "client_identity_not_configured",
        )  # a real operation that needs an identity: unchanged
        self.assertEqual(
            self.tool(tok, "buzz_read", operation="list_channels", community="bytalos")[1]["error"],
            "community_not_authorized",
        )

    def test_a_memory_client_is_told_its_memory_operations_when_it_guesses_wrong(self):
        self.start(access=self.access())
        status, out = self.tool(self.tok("openclaw"), "buzz_read", operation="buzz_capabilities")
        self.assertEqual((status, out["error"]), (200, "unknown_operation"))
        self.assertTrue({"memory_recall", "memory_store"} <= set(out["valid"]), out["valid"])
        self.assertNotIn("buzz_capabilities", out["valid"])

    def test_honcho_alerts_send_to_jim_needs_no_community_and_names_none(self):
        """the alert client sends without a community; the sender is still the verified client"""
        from datetime import datetime, timezone
        from unittest import mock

        sent = []
        self.start(access=self.access(no_identity=True))
        with (
            mock.patch.dict(
                buzz_mcp.INBOX, {"client": object(), "now": lambda: datetime(2026, 11, 23, 12, 0, tzinfo=timezone.utc)}
            ),
            mock.patch(
                "lifeos.platform.inbox.inbox_send.deliver",
                lambda item, client, now=None: sent.append(item) or {"ok": True, "created": 1},
            ),
        ):
            status, out = self.tool(
                self.tok("honcho-alerts"),
                "buzz_read",
                operation="send_to_jim",
                arguments={"subject": "Honcho budget stopped", "urgency": "Today"},
            )
            self.assertEqual((status, out.get("ok"), [i["from"] for i in sent]), (200, True, ["honcho-alerts"]))
            status, out = self.tool(
                self.tok("honcho-alerts"),
                "buzz_read",
                operation="send_to_jim",
                community="not-granted",
                arguments={"subject": "x", "urgency": "Today"},
            )
            self.assertFalse(out.get("ok"), out)  # a community the client does not hold is still refused
            self.assertEqual(len(sent), 1)

    def test_honcho_alerts_may_send_to_jim_only_and_is_named_as_the_sender(self):
        """the alert client holds one grant, send_to_jim"""
        from datetime import datetime, timezone
        from unittest import mock

        sent = []
        self.start(access=self.access(no_identity=True))
        with (
            mock.patch.dict(
                buzz_mcp.INBOX, {"client": object(), "now": lambda: datetime(2026, 11, 23, 12, 0, tzinfo=timezone.utc)}
            ),
            mock.patch(
                "lifeos.platform.inbox.inbox_send.deliver",
                lambda item, client, now=None: sent.append(item) or {"ok": True, "created": 1},
            ),
        ):
            status, out = self.tool(
                self.tok("honcho-alerts"),
                "buzz_read",
                operation="send_to_jim",
                community="life-os",
                arguments={"subject": "Honcho backup failed", "urgency": "Today"},
            )
            self.assertEqual(
                (status, out.get("ok"), (out.get("data") or out).get("sender", out), sent[0]["from"] if sent else None),
                (200, True, "honcho-alerts", "honcho-alerts"),
            )
            status, out = self.tool(
                self.tok("honcho-alerts"),
                "buzz_read",
                operation="source_read",
                community="life-os",
                arguments={"source": "github", "path": "AGENTS.md"},
            )
            self.assertFalse(out.get("ok"), out)
            self.assertEqual(len(sent), 1)

    def test_source_read_pages_a_long_notion_source_through_the_gate_and_the_pages_rejoin_exactly(self):
        """a 67,459-character page comes back whole, in order, pinned to one hash, under the response limit"""
        import hashlib
        from datetime import datetime, timedelta
        from unittest import mock
        from lifeos.platform import agent_directory

        now = datetime(2026, 11, 16, 12, 0, tzinfo=agent_directory.CENTRAL)
        source = "".join(f"{i:05d}\u00e9\n" for i in range(11_000))[:67_459]
        notion = lambda page: {"id": page, "title": "Big", "modified": now - timedelta(hours=1), "text": source}
        self.start(access=self.access(no_identity=True))
        with mock.patch.dict(buzz_mcp.LOOKUP, {"fetchers": {"notion": notion}, "now": lambda: now}):
            got, args, pages = [], {"source": "notion", "page_id": "0" * 31 + "9", "max_chars": 20_000}, 0
            while True:
                status, out = self.tool(
                    self.tok(), "buzz_read", operation="source_read", community="life-os", arguments=args
                )
                self.assertEqual((status, out["ok"]), (200, True), out)
                data = out["data"]
                got.append(data["content"])
                pages += 1
                if not data["truncated"]:
                    break
                args = {**args, "offset": data["next_offset"], "expect_sha256": data["content_sha256"]}
            self.assertEqual(("".join(got), pages, data["total_chars"]), (source, 4, 67_459))
            self.assertEqual(data["content_sha256"], hashlib.sha256(source.encode()).hexdigest())
            status, out = self.tool(
                self.tok(),
                "buzz_read",
                operation="source_read",
                community="life-os",
                arguments={**args, "expect_sha256": "0" * 64},
            )
            self.assertEqual(out["error"], "revision_changed")

    def test_source_read_and_agent_lookup_are_their_own_gate_tools_for_every_proved_client_and_not_for_the_chat_clients(
        self,
    ):
        """the two lookups are granted to the four proved clients only"""
        from datetime import datetime, timedelta
        from unittest import mock
        from lifeos.platform import agent_directory
        from tests.platform import agent_directory_fixture as F

        fp = __import__("lifeos.platform.gate.authorization_gate", fromlist=["x"]).fingerprint
        now = datetime(2026, 11, 16, 12, 0, tzinfo=agent_directory.CENTRAL)
        github = lambda path, ref: {
            "commit": "a" * 40,
            "last_change": "b" * 40,
            "blob": "c" * 40,
            "modified": now - timedelta(days=1),
            "text": "policy text",
        }
        USERS["user-duet"] = ("duet", ("life-os", "bytalos"))
        self.addCleanup(USERS.pop, "user-duet", None)
        self.start(access=self.access(no_identity=True))
        with mock.patch.dict(
            buzz_mcp.LOOKUP, {"fetchers": {"github": github}, "rows": lambda: F.rows(), "now": lambda: now}
        ):
            for cid in (
                c
                for c in self.SECRETS
                if c
                not in (
                    "honcho-alerts",
                    "muse",
                    "jira-capture",
                    "codex",
                    "graph-refresh",
                    "council-auditor",
                    "claude-code-web",
                )
            ):
                comm = "buzz-production" if cid == "openclaw" else "life-os"  # openclaw's only community
                status, out = self.tool(
                    self.tok(cid),
                    "buzz_read",
                    operation="source_read",
                    community=comm,
                    arguments={"source": "github", "path": "AGENTS.md"},
                )
                self.assertEqual(
                    (status, out["ok"], out["data"]["revision"]["commit_sha"], out["data"]["freshness"]),
                    (200, True, "a" * 40, "fresh"),
                    cid,
                )
                allow = self.receipts[-2]
                self.assertEqual(
                    (allow["tool"], allow["purpose"], allow["outcome"], allow["principal_fp"]),
                    ("source_read", "source-read", "allow", fp(cid)),
                )
                status, out = self.tool(
                    self.tok(cid),
                    "buzz_read",
                    operation="agent_lookup",
                    community=comm,
                    arguments={"agent_id": "bot_hermes_claude-hermes"},
                )
                self.assertEqual(
                    (status, out["ok"], out["data"]["status"], out["data"]["authorizes"]),
                    (200, True, "configured-untested", []),
                    cid,
                )
                self.assertEqual(
                    (self.receipts[-2]["tool"], self.receipts[-2]["purpose"]), ("agent_lookup", "agent-lookup")
                )
            status, out = self.tool(
                self.tok(),
                "buzz_read",
                operation="source_read",
                community="life-os",
                arguments={"source": "github", "path": "AGENTS.md", "max_age_seconds": 60},
            )
            self.assertEqual((status, out["error"]), (200, "stale_source"))
            status, out = self.tool(
                self.tok(), "buzz_read", operation="source_read", community="life-os", arguments={"source": "jira"}
            )
            self.assertEqual(out["error"], "unknown_source")
            before = len(self.receipts)
            self.relays["duet"] = Relay(
                URLS, {"life-os": bytes([26]) * 32, "bytalos": bytes([27]) * 32}, (("life-os", CHAN),), self.fake
            )
            status, out = self.tool(
                token(sub="user-duet"),
                "buzz_read",
                operation="source_read",
                community="life-os",
                arguments={"source": "github", "path": "AGENTS.md"},
            )
            self.assertEqual(
                (out["error"], out["reason"], self.receipts[-1]["outcome"]),
                ("access_denied", "catalog_unknown_capability", "deny"),
            )  # Duet and Muse still hold no lookup grant (claude-chat and chatgpt-chat got source_read from Jim, Nov 30 2026)
            self.assertEqual(len(self.receipts), before + 1)

    def test_an_unwired_lookup_says_so_with_a_fixed_reason(self):
        from unittest import mock

        self.start(access=self.access())
        with mock.patch.dict(buzz_mcp.LOOKUP, {"fetchers": {}, "rows": None}):
            self.assertEqual(
                self.tool(
                    self.tok(),
                    "buzz_read",
                    operation="source_read",
                    community="life-os",
                    arguments={"source": "notion", "page_id": "00000000-0000-0000-0000-000000000102"},
                )[1]["error"],
                "source_unavailable",
            )
            self.assertEqual(
                self.tool(
                    self.tok(),
                    "buzz_read",
                    operation="agent_lookup",
                    community="life-os",
                    arguments={"agent_id": "bot_hermes_claude-hermes"},
                )[1]["error"],
                "directory_unavailable",
            )
