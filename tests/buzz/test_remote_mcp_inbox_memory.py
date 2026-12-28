from tests.buzz.test_remote_mcp import *  # noqa: F403,F405


class CredentialCases(Credentials):
    def test_send_to_jim_is_governed_for_the_four_local_clients_and_the_oauth_chat_client_with_the_sender_always_the_verified_client(
        self,
    ):
        """the same governed operation for every granted client"""
        from unittest import mock
        from tests.inbox.test_agent_inbox import FakeClient

        fp = __import__("lifeos.platform.gate.authorization_gate", fromlist=["x"]).fingerprint
        inbox = FakeClient()
        self.start(access=self.access(no_identity=True))
        with mock.patch.dict(buzz_mcp.INBOX, {"client": inbox, "now": None}):
            for cid in ("mac-claude-code", "oracle-claude-code", "openclaw", "hermes-librarian"):
                status, out = self.tool(
                    self.tok(cid),
                    "buzz_read",
                    operation="send_to_jim",
                    arguments={"subject": f"Synthetic LIFE-876 item from {cid}"},
                )
                self.assertEqual(
                    (status, out["ok"], out["data"]["created"], out["data"]["sender"]), (200, True, 1, cid), cid
                )
                allow = self.receipts[-2]
                self.assertEqual(
                    (
                        allow["tool"],
                        allow["purpose"],
                        allow["tenant"],
                        allow["action"],
                        allow["outcome"],
                        allow["principal_fp"],
                    ),
                    ("send_to_jim", "agent-inbox", "personal", "write", "allow", fp(cid)),
                )
            status, out = self.tool(
                token(sub="user-claude"),
                "buzz_read",
                operation="send_to_jim",
                arguments={"subject": "Synthetic LIFE-876 item from the Claude chat client"},
            )
            self.assertEqual(
                (out["ok"], out["data"]["sender"]), (True, "claude")
            )  # the verified OAuth client is the sender
            self.assertEqual(len(inbox.rows), 5)
            status, again = self.tool(
                self.tok("mac-claude-code"),
                "buzz_read",
                operation="send_to_jim",
                arguments={"subject": "Synthetic LIFE-876 item from mac-claude-code"},
            )
            self.assertEqual(
                (again["ok"], "updated" in again["data"], len(inbox.rows)), (True, True, 5)
            )  # a repeat updates the same row
            status, other = self.tool(
                self.tok("oracle-claude-code"),
                "buzz_read",
                operation="send_to_jim",
                arguments={"subject": "x", "key": "k-own"},
            )
            status, taken = self.tool(
                self.tok("openclaw"), "buzz_read", operation="send_to_jim", arguments={"subject": "y", "key": "k-own"}
            )
            self.assertEqual(taken["error"], "key_other_sender")  # nobody takes another client's row
            for cid, args, error, reason in (
                ("mac-claude-code", {"subject": "x", "from": "claude-chat"}, "invalid_argument", None),
                # mac-claude-code-bytalos is a catalog principal since the Google grants but holds no send_to_jim row
                (
                    "mac-claude-code",
                    {"subject": "x", "workspace": "Bytalos"},
                    "access_denied",
                    "catalog_unknown_capability",
                ),
                # honcho-alerts has no Bytalos principal in the catalog at all
                (
                    "honcho-alerts",
                    {"subject": "x", "workspace": "Bytalos"},
                    "access_denied",
                    "catalog_unknown_principal",
                ),
                ("mac-claude-code", {"subject": "x", "workspace": "TGP"}, "access_denied", "unknown_tenant"),
            ):
                status, out = self.tool(self.tok(cid), "buzz_read", operation="send_to_jim", arguments=args)
                self.assertEqual((out["error"], out.get("reason")), (error, reason), (cid, args))
            rows = len(inbox.rows)
            for cid in ("mac-claude-code",):
                self.assertEqual(
                    self.tool(
                        self.tok(cid),
                        "buzz_read",
                        operation="send_to_jim",
                        arguments={"subject": "x", "from": "someone"},
                    )[1]["error"],
                    "invalid_argument",
                )
            self.assertEqual(len(inbox.rows), rows)

    def test_send_to_jim_without_a_notion_client_says_inbox_not_configured(self):
        from unittest import mock

        self.start(access=self.access(no_identity=True))
        with mock.patch.dict(buzz_mcp.INBOX, {"client": None, "now": None}):
            self.assertEqual(
                self.tool(
                    self.tok("mac-claude-code"), "buzz_read", operation="send_to_jim", arguments={"subject": "x"}
                )[1]["error"],
                "inbox_not_configured",
            )

    def test_hermes_librarian_ships_capabilities_only_like_openclaw_and_is_its_own_identity(self):
        self.start(access=self.access())
        tok = self.tok("hermes-librarian")
        names = {t["name"] for t in self.rpc(tok, "tools/list")[1]["result"]["tools"]}
        self.assertEqual(
            (
                len(names),
                {"buzz_capabilities", "buzz_read"} <= names,
                "buzz_publish" in names or "buzz_post_message" in names,
            ),
            (23, True, False),
        )  # existing tools plus its granted first-class memory, Google and Granola reads
        status, caps = self.tool(tok, "buzz_capabilities")
        self.assertEqual((status, caps["ok"], caps["data"]["identity"]["communities"]), (200, True, {}))
        self.assertEqual(
            self.receipts[-2]["principal_fp"],
            __import__("lifeos.platform.gate.authorization_gate", fromlist=["x"]).fingerprint("hermes-librarian"),
        )
        self.assertEqual(
            self.tool(tok, "buzz_read", operation="list_channels", community="life-os")[1]["error"],
            "client_identity_not_configured",
        )
        self.assertEqual(self.rpc(self.tok("hermes-librarian", self.SECRETS["openclaw"]), "tools/list")[0], 401)

    def test_openclaw_has_its_own_private_only_relay_identity_reads_and_posts_on_buzz_production_and_nothing_hosted(
        self,
    ):
        """OpenClaw's own relay identity on community `buzz-production` only: read plus write to its channels, no hosted
        life-os, no bytalos, and nobody else's key.
        """
        from lifeos.platform.buzz import buzz_production

        self.start(access=self.access())
        relay = buzz_mcp.from_env(
            {
                **self.PRODUCTION_BASE,
                "BUZZ_RELAY": "production",
                "RELAY_URL": "wss://relay.example.invalid:3100",
                "BUZZ_PRODUCTION_CHANNEL": CHAN,
                "BUZZ_KEY_OPENCLAW_PRODUCTION": "07" * 32,
            }
        )[0]["openclaw"]
        self.assertEqual(
            (dict(relay.urls), dict(relay.keys), set(relay.writes)), ({}, {}, set())
        )  # before wiring: no community at all
        self.assertEqual(
            buzz_production.wire(
                {
                    **self.PRODUCTION_BASE,
                    "BUZZ_RELAY": "production",
                    "RELAY_URL": "wss://relay.example.invalid:3100",
                    "BUZZ_PRODUCTION_CHANNEL": CHAN,
                    "BUZZ_KEY_OPENCLAW_PRODUCTION": "07" * 32,
                },
                {"openclaw": relay},
                nip98.secret_from,
            ),
            ("openclaw",),
        )
        relay.send = self.fake
        self.relays["openclaw"] = relay
        tok = self.tok("openclaw")
        names = {t["name"] for t in self.rpc(tok, "tools/list")[1]["result"]["tools"]}
        self.assertEqual(
            (len(names), {"buzz_capabilities", "buzz_read", "buzz_publish"} <= names), (20, True)
        )  # 3 Buzz tools plus its granted first-class memory, Google and Granola reads
        status, caps = self.tool(tok, "buzz_capabilities")
        self.assertEqual(
            (status, caps["ok"], sorted(caps["data"]["identity"]["communities"]), caps["data"]["writable_channels"]),
            (200, True, ["buzz-production"], {"buzz-production": [CHAN]}),
        )
        for comm in ("life-os", "bytalos"):
            self.assertEqual(
                self.tool(tok, "buzz_read", operation="list_channels", community=comm)[1]["error"],
                "community_not_authorized",
                comm,
            )
            out = self.tool(
                tok,
                "buzz_publish",
                operation="message",
                community=comm,
                arguments={"channel": CHAN, "text": "x", "idempotency_key": "oc-" + comm},
            )[1]
            self.assertFalse(out.get("ok"), comm)  # no hosted write, whatever the channel
        out = self.tool(
            tok,
            "buzz_publish",
            operation="message",
            community="buzz-production",
            arguments={
                "channel": CHAN,
                "text": "synthetic openclaw buzz-production post",
                "idempotency_key": "oc-production",
            },
        )[1]
        self.assertTrue(out.get("ok"), out)
        out = self.tool(
            tok,
            "buzz_publish",
            operation="message",
            community="buzz-production",
            arguments={"channel": OTHER, "text": "x", "idempotency_key": "oc-other"},
        )[1]
        self.assertFalse(out.get("ok"), out)  # a channel outside the production list
        self.assertEqual(self.rpc(self.tok("openclaw", self.SECRETS["mac-claude-code"]), "tools/list")[0], 401)

    def test_memory_store_recall_correct_revoke_ask_go_through_the_gate_and_a_revoked_text_is_suppressed(self):
        self.with_memory()
        status, stored = self.memory(
            "hermes-librarian",
            "memory_store",
            workspace="Personal",
            text="Synthetic fact: the demo bird is a kestrel.",
            source="uat",
        )
        self.assertEqual(
            (status, stored["ok"], stored["data"]["client"]), (200, True, "hermes-librarian")
        )  # the verified credential is the provenance
        fid = stored["data"]["id"]
        _, recalled = self.memory("openclaw", "memory_recall", workspace="Personal", query="demo bird")
        self.assertEqual([(i["id"], i["client"]) for i in recalled["data"]["items"]], [(fid, "hermes-librarian")])
        _, asked = self.memory("mac-claude-code", "memory_ask", workspace="Personal", question="What is the demo bird?")
        self.assertEqual(
            (
                asked["ok"],
                asked["data"]["label"],
                "kestrel" in asked["data"]["answer"],
                [c["id"] for c in asked["data"]["considered"]],
            ),
            (True, "memory-derived", True, [fid]),
        )
        _, corrected = self.memory(
            "hermes-librarian",
            "memory_correct",
            workspace="Personal",
            id=fid,
            text="Synthetic fact: the demo bird is a heron.",
            source="uat",
        )
        self.assertEqual(corrected["data"]["supersedes"], fid)
        _, seen = self.memory("openclaw", "memory_recall", workspace="Personal", query="demo bird")
        self.assertEqual([i["text"] for i in seen["data"]["items"]], ["Synthetic fact: the demo bird is a heron."])
        self.memory("hermes-librarian", "memory_revoke", workspace="Personal", id=corrected["data"]["id"])
        self.assertEqual(
            self.memory("openclaw", "memory_recall", workspace="Personal", query="demo bird")[1]["data"]["items"], []
        )
        after = self.memory(
            "oracle-claude-code", "memory_ask", workspace="Personal", question="What is the demo bird?"
        )[1]["data"]
        self.assertEqual(
            ("kestrel" in json.dumps(after), "heron" in json.dumps(after), after["generated"], after["items"]),
            (False, False, False, []),
        )  # the text left the memory peer, so the ask cannot repeat it
        self.assertNotIn(
            "kestrel", json.dumps(self.honcho.mine())
        )  # out of the memory peer: recall and ask cannot see it
        self.assertIn(
            "kestrel", json.dumps(self.honcho.mine(memory_honcho.QUARANTINE))
        )  # suppressed, not deleted (decision 4)
        receipts = [r for r in self.receipts if r.get("tool", "").startswith("memory_")]
        self.assertEqual(
            {r["tool"] for r in receipts},
            {"memory_store", "memory_recall", "memory_correct", "memory_revoke", "memory_ask"},
        )

    def test_a_sensitive_store_is_refused_over_the_wire_with_the_fixed_shape_and_never_reaches_honcho(self):
        self.with_memory()
        status, out = self.memory(
            "openclaw", "memory_store", workspace="Personal", text="Her SSN is 123-45-6789.", source="uat"
        )
        self.assertEqual(
            (out["ok"], out["error"], out["category"], out["stored"]), (False, "sensitive_refused", "identity", False)
        )
        self.assertIn("Nothing was stored", out["hint"])
        self.assertNotIn("123-45-6789", json.dumps(out))  # never echoed
        self.assertEqual((self.honcho.rows, self.honcho.peers), ([], 0))
        self.assertEqual([sorted(r) for r in self.refusals], [["category", "client", "ct", "event"]])
        self.assertEqual(self.refusals[0]["client"], "openclaw")
        self.assertNotIn("123-45-6789", json.dumps(self.refusals) + json.dumps(self.receipts))

    def test_memory_is_refused_for_a_client_without_a_grant_and_for_bytalos_and_tgp(self):
        self.with_memory()
        for op, args in (("memory_store", {"text": "t", "source": "s"}), ("memory_ask", {"question": "q"})):
            self.assertEqual(
                self.memory("honcho-alerts", op, workspace="Personal", **args)[1]["error"], "access_denied", op
            )  # a credential with no memory grant
        for workspace in ("Bytalos", "TGP", "personal"):
            for op, args in (("memory_store", {"text": "t", "source": "s"}), ("memory_ask", {"question": "q"})):
                out = self.memory("openclaw", op, workspace=workspace, **args)[1]
                self.assertEqual(out["error"], "access_denied", (workspace, op))  # Bytalos has no grant
        self.assertEqual((self.honcho.rows, self.honcho.chats), ([], []))

    def test_a_credential_cannot_name_the_client_and_an_expired_grant_refuses(self):
        self.with_memory()
        status, out = self.tool(
            self.tok("openclaw"), "memory_store", workspace="Personal", text="t", source="s", _client="someone-else"
        )
        self.assertEqual(out["error"], "invalid_argument")  # the schema has no client argument
        from datetime import datetime, timezone
        from lifeos.platform.gate import mcp_access

        self.start(access=self.access())
        late = datetime(2100, 1, 1, 6, 0, tzinfo=timezone.utc)
        import unittest.mock as um

        with um.patch.object(mcp_access, "datetime", wraps=datetime) as clock:
            clock.now.return_value = late
            self.assertIn(
                self.memory("openclaw", "memory_store", workspace="Personal", text="t", source="s")[1]["error"],
                ("access_denied", "governance_unavailable", "invalid_token"),
            )

    def test_memory_not_configured_and_honcho_down_are_fixed_codes(self):
        from unittest import mock

        self.start(access=self.access())
        with mock.patch.dict(buzz_mcp.MEMORY, {"client": None}):
            self.assertEqual(
                self.memory("openclaw", "memory_recall", workspace="Personal", query="x")[1]["error"],
                "memory_not_configured",
            )
        self.with_memory()
        self.honcho.down = True
        self.assertEqual(
            self.memory("openclaw", "memory_recall", workspace="Personal", query="x")[1]["error"], "memory_unavailable"
        )

    def test_the_memory_operations_are_listed_for_a_granted_credential_through_buzz_read(self):
        self.with_memory()
        names = {t["name"] for t in self.rpc(self.tok("hermes-librarian"), "tools/list")[1]["result"]["tools"]}
        self.assertIn("buzz_read", names)

    def test_an_oauth_token_never_matches_a_credential_row_and_unreadable_data_fails_closed(self):
        from unittest import mock

        self.start(access=self.access())
        self.assertEqual(self.tool(token(sub="user-claude"), "buzz_capabilities")[1]["ok"], True)  # unchanged path
        self.assertEqual(
            self.receipts[-2]["principal_fp"],
            __import__("lifeos.platform.gate.authorization_gate", fromlist=["x"]).fingerprint("claude-chat"),
        )
        self.start(access=False)
        with mock.patch("lifeos.platform.gate.mcp_access.load", side_effect=OSError("data file missing")):
            status, out = self.rpc(self.tok(), "tools/list")
        self.assertEqual((status, out), (503, {"error": "governance_unavailable"}))
