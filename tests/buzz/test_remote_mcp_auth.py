from tests.buzz.test_remote_mcp import *  # noqa: F403,F405


class CredentialCases(Credentials):
    def test_each_credential_lists_only_its_granted_tools_and_completes_one_read_with_its_own_receipt(self):
        self.start(access=self.access())
        for cid in (
            c
            for c in self.SECRETS
            if c
            not in (
                "openclaw",
                "hermes-librarian",
                "honcho-alerts",
                "muse",
                "jira-capture",
                "graph-refresh",
                "council-auditor",
            )
        ):
            status, out = self.rpc(self.tok(cid), "tools/list")
            names = {t["name"] for t in out["result"]["tools"]}
            self.assertEqual(
                (
                    status,
                    {"buzz_capabilities", "buzz_read"} <= names,
                    "buzz_publish" in names or "buzz_post_message" in names,
                ),
                (200, True, cid in ("mac-claude-code", "oracle-claude-code", "codex", "claude-code-web")),
                cid,
            )
            status, caps = self.tool(self.tok(cid), "buzz_capabilities")
            self.assertEqual((status, caps["ok"]), (200, True), cid)
            allow, done = self.receipts[-2:]
            self.assertEqual(
                (allow["outcome"], allow["tenant"], allow["tool"], allow["purpose"], done["outcome"]),
                ("allow", "personal", "buzz_capabilities", "buzz-read", "ok"),
            )
            self.assertEqual(
                allow["principal_fp"],
                __import__("lifeos.platform.gate.authorization_gate", fromlist=["x"]).fingerprint(cid),
            )
        self.assertNotIn("mac-claude-code", json.dumps(self.receipts))

    def test_a_signed_window_claim_is_checked_with_the_credential_stripped_and_never_changes_the_answer(self):
        from lifeos.platform import window_assertion as wa

        wa.forget_all()
        now = 1_800_000_000
        clock = wa.clock
        wa.clock = lambda: now
        self.addCleanup(setattr, wa, "clock", clock)
        self.start(access=self.access())
        token = self.tok()

        def call(nonce, ts=now, key=token, extra=None, sign_for="mac-claude-code"):
            body = {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "buzz_capabilities", "arguments": {}},
            }
            claim = wa.sign(key, sign_for, 4242, "Fri_Dec_4_20_58_10_2026", ts, nonce, body)
            sent = json.loads(json.dumps(body))
            sent["params"]["_meta"] = {wa.KEY: {**claim, **(extra or {})}}
            status, raw, _ = self.req("POST", "/mcp", sent, token)
            return status, json.loads(raw)["result"]

        plain = self.tool(token, "buzz_capabilities")
        status, good = call("a" * 32)
        self.assertEqual(status, 200)
        self.assertEqual(
            json.loads(good["content"][0]["text"])["ok"], plain[1]["ok"]
        )  # the same answer as without a claim
        self.assertEqual(wa.claims_for("mac-claude-code"), [(4242, "Fri_Dec_4_20_58_10_2026")])
        before = len(self.audit)
        for label, got in (
            ("replay", call("a" * 32)),
            ("stale", call("b" * 32, ts=now - 600)),
            ("another key", call("c" * 32, key=self.tok("codex"), sign_for="mac-claude-code")),
            ("bad shape", call("d" * 32, extra={"pid": "4242"})),
        ):
            self.assertEqual(got[0], 200, label)  # the request itself is never refused for a bad claim
        reasons = [a["reason"] for a in self.audit[before:] if a.get("outcome") == "window_assertion_refused"]
        self.assertEqual(sorted(reasons), ["bad_shape", "bad_signature", "replayed", "stale"])
        self.assertEqual(
            wa.claims_for("mac-claude-code"), [(4242, "Fri_Dec_4_20_58_10_2026")]
        )  # only the good one was kept
        wa.forget_all()

    def test_a_call_outside_the_clients_grants_is_refused_no_grant_before_the_relay(self):
        self.start(
            access=self.access(
                edit=lambda d: d.update(
                    grants=[
                        g for g in d["grants"] if not (g["principal"] == "mac-claude-code" and g["tool"] == "buzz_read")
                    ]
                )
            )
        )
        self.relays["claude-code"] = Relay(URLS, {"life-os": bytes([26]) * 32}, (), self.fake)
        status, out = self.tool(self.tok(), "buzz_read", operation="list_channels", community="life-os")
        self.assertEqual((status, out["error"], out["reason"]), (200, "access_denied", "no_grant"))
        self.assertEqual(self.receipts[-1]["outcome"], "deny")
        self.assertEqual(self.fake.posted if hasattr(self.fake, "posted") else [], [])

    def test_a_credential_cannot_publish_or_leave_its_community(self):
        self.start(access=self.access())
        status, out = self.tool(
            self.tok("hermes-librarian"),
            "buzz_publish",
            operation="message",
            community="life-os",
            arguments={"channel": CHAN, "text": "x", "idempotency_key": "k1"},
        )
        self.assertEqual(status, 403)  # read scope only
        status, out = self.tool(self.tok(), "buzz_read", operation="list_channels", community="bytalos")
        self.assertEqual((status, out["error"]), (200, "community_not_authorized"))

    def test_muse_bearer_reads_sends_to_jim_and_publishes_to_the_allowlisted_channel_only_and_everything_else_is_refused(
        self,
    ):
        """the muse credential row alone may hold the write scope"""
        from datetime import datetime, timezone
        from unittest import mock

        self.start(access=self.access())
        self.relays["muse"] = Relay(URLS, {"life-os": bytes([25]) * 32}, (("life-os", CHAN),), self.fake)
        tok = self.tok("muse")
        status, out = self.rpc(tok, "tools/list")
        self.assertEqual(
            (status, {"buzz_capabilities", "buzz_read", "buzz_publish"} <= {t["name"] for t in out["result"]["tools"]}),
            (200, True),
        )
        status, out = self.tool(tok, "buzz_read", operation="list_channels", community="life-os")
        self.assertEqual((status, out["ok"]), (200, True))
        status, out = self.tool(
            tok,
            "buzz_publish",
            operation="message",
            community="life-os",
            arguments={"channel": CHAN, "text": "synthetic muse post", "idempotency_key": "muse-k1"},
        )
        self.assertEqual(
            (status, out.get("ok"), self.receipts[-2]["action"], self.receipts[-2]["tool"]),
            (200, True, "write", "buzz_publish"),
        )
        status, out = self.tool(
            tok,
            "buzz_publish",
            operation="message",
            community="life-os",
            arguments={"channel": OTHER, "text": "x", "idempotency_key": "muse-k2"},
        )
        self.assertFalse(out.get("ok"), out)  # a channel outside the allowlist is refused
        sent = []
        with (
            mock.patch.dict(
                buzz_mcp.INBOX, {"client": object(), "now": lambda: datetime(2026, 11, 23, 12, 0, tzinfo=timezone.utc)}
            ),
            mock.patch(
                "lifeos.platform.inbox.inbox_send.deliver",
                lambda item, client, now=None: sent.append(item) or {"ok": True, "created": True, "id": "x"},
            ),
        ):
            status, out = self.tool(
                tok,
                "buzz_read",
                operation="send_to_jim",
                community="life-os",
                arguments={"subject": "Muse synthetic test", "urgency": "FYI", "from": "claude-chat"},
            )
            self.assertEqual((out.get("ok"), sent), (False, []))  # a caller-named sender is refused
            status, out = self.tool(
                tok,
                "buzz_read",
                operation="send_to_jim",
                community="life-os",
                arguments={"subject": "Muse synthetic test", "urgency": "FYI"},
            )
        self.assertEqual((status, [i["from"] for i in sent]), (200, ["muse"]))
        for op, args in (
            ("gmail_search", {"account": "personal", "query": "x"}),
            ("drive_search", {"account": "personal", "query": "x"}),
        ):
            status, out = self.tool(tok, "buzz_read", operation=op, community="life-os", arguments=args)
            self.assertEqual((out["error"], out["reason"]), ("access_denied", "no_grant"), op)
        status, out = self.tool(tok, "buzz_read", operation="list_channels", community="bytalos")
        self.assertEqual(out["error"], "community_not_authorized")

    def test_duet_is_the_oauth_label_of_its_own_user_with_claudes_grants_and_never_claude_or_a_spoofed_sender(self):
        """the Duet connector signs in as its own IdP user, labelled `duet`"""
        from datetime import datetime, timezone
        from unittest import mock

        USERS["user-duet"] = ("duet", ("life-os", "bytalos"))
        self.addCleanup(USERS.pop, "user-duet", None)
        self.start(access=self.access())
        self.relays["duet"] = Relay(
            URLS, {"life-os": bytes([26]) * 32, "bytalos": bytes([27]) * 32}, (("life-os", CHAN),), self.fake
        )
        tok, web = token(sub="user-duet"), token(sub="user-claude")
        self.assertEqual(
            self.tool(tok, "buzz_capabilities")[1]["data"]["identity"]["client"], "duet"
        )  # Duet's own identity
        self.assertEqual(
            self.tool(web, "buzz_capabilities")[1]["data"]["identity"]["client"], "claude"
        )  # Claude web is unchanged
        status, out = self.tool(tok, "buzz_read", operation="list_channels", community="bytalos")
        self.assertEqual(
            (status, out["ok"], self.receipts[-2]["tenant"], self.receipts[-2]["purpose"]),
            (200, True, "bytalos", "buzz-read"),
        )
        sent = []
        with (
            mock.patch.dict(
                buzz_mcp.INBOX, {"client": object(), "now": lambda: datetime(2026, 11, 23, 12, 0, tzinfo=timezone.utc)}
            ),
            mock.patch(
                "lifeos.platform.inbox.inbox_send.deliver",
                lambda item, client, now=None: sent.append(item) or {"ok": True},
            ),
        ):
            status, out = self.tool(
                tok,
                "buzz_read",
                operation="send_to_jim",
                community="life-os",
                arguments={"subject": "Duet spoof", "urgency": "FYI", "from": "claude-chat"},
            )
            self.assertEqual((out.get("ok"), sent), (False, []))
            self.tool(
                tok,
                "buzz_read",
                operation="send_to_jim",
                community="life-os",
                arguments={"subject": "Duet synthetic test", "urgency": "FYI"},
            )
        self.assertEqual([i["from"] for i in sent], ["duet"])  # the sender is the verified label
        before = len(self.fake.calls)
        for op, args in (
            ("gmail_search", {"account": "personal", "query": "x"}),
            ("gmail_search", {"account": "bytalos", "query": "x"}),  # Duet reads Drive (Jim, Dec 17 2026), never Gmail
        ):
            status, out = self.tool(tok, "buzz_read", operation=op, community="life-os", arguments=args)
            self.assertEqual((out["error"], out["reason"]), ("access_denied", "no_grant"), op)  # refused by the gate
        self.assertEqual(len(self.fake.calls), before)

    def test_a_second_public_host_names_its_own_resource_and_challenge_and_accepts_its_own_audience_and_nothing_else_changes(
        self,
    ):
        """the same service answers on a second public origin"""
        from lifeos.buzz.auth import Verifier as V

        second = "https://second.example.test"
        self.start()
        verifier = V(
            ISS,
            BASE + "/mcp",
            CLIENTS,
            ISS + "/jwks",
            USERS,
            fetch=lambda url: JWKS,
            clock=lambda: NOW,
            extra_audiences=(second + "/mcp",),
        )
        srv = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            buzz_mcp.handler(self.relays, verifier, BASE, (), self.audit.append, open_access(), self.receipts.append),
        )
        threading.Thread(target=srv.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.url = f"http://127.0.0.1:{srv.server_address[1]}"
        for host, origin in (
            ("edge.example.test", BASE),
            ("second.example.test", second),
            ("unknown.example.test", BASE),
        ):
            status, raw, _ = self.req("GET", "/.well-known/oauth-protected-resource", Host=host)
            self.assertEqual(
                (status, json.loads(raw)["resource"], json.loads(raw)["scopes_supported"][0]),
                (200, origin + "/mcp", BASE + "/mcpbuzz:read"),
                host,
            )  # scope names keep the primary prefix
            status, _, headers = self.req(
                "POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, Host=host
            )
            self.assertEqual(status, 401)
            self.assertIn(
                f'resource_metadata="{origin}/.well-known/oauth-protected-resource"', headers["WWW-Authenticate"], host
            )
            both = f'scope="{BASE}/mcpbuzz:read {BASE}/mcpbuzz:write"'
            self.assertEqual(both in headers["WWW-Authenticate"], origin != BASE, host)
        self.assertEqual(
            self.rpc(token(), "tools/list", Host="edge.example.test")[0], 200
        )  # the primary audience still works on every host
        self.assertEqual(
            self.rpc(token(aud=second + "/mcp"), "tools/list", Host="second.example.test")[0], 200
        )  # the second audience works
        self.assertEqual(
            self.rpc(
                token(aud=[second + "/mcp"], scope=BASE + "/mcpbuzz:read"), "tools/list", Host="second.example.test"
            )[0],
            200,
        )
        self.assertEqual(
            self.rpc(token(aud="https://other.example.test/mcp"), "tools/list")[0], 401
        )  # any other audience is refused
        self.assertEqual(self.rpc(token(aud=second + "/mcp", sub="user-nobody"), "tools/list")[0], 403)

    def test_duet_may_address_agents_when_it_is_a_mention_sender_and_claude_and_chatgpt_are_unchanged(self):
        """addressing is a per-identity flag (BUZZ_MENTION_SENDERS)"""
        base = {
            "BUZZ_URL_LIFE_OS": "https://life-os.communities.buzz.xyz",
            "BUZZ_KEY_CLAUDE_LIFE_OS": "01" * 32,
            "BUZZ_KEY_CHATGPT_LIFE_OS": "02" * 32,
            "BUZZ_KEY_DUET_LIFE_OS": "03" * 32,
            "BUZZ_OAUTH_ISSUER": ISS,
            "BUZZ_OAUTH_JWKS_URL": ISS + "/jwks",
            "BUZZ_OAUTH_CLIENTS": "cid-one",
            "BUZZ_MCP_PUBLIC_URL": BASE,
            "BUZZ_OAUTH_USERS": "user-claude:claude:life-os,user-chatgpt:chatgpt:life-os,user-duet:duet:life-os",
            "BUZZ_RECIPIENTS": "hermes:life-os:" + "ab" * 32,
        }
        flags = lambda env: {i: r.may_address for i, r in buzz_mcp.from_env(env)[0].items()}
        self.assertEqual(
            flags({**base, "BUZZ_MENTION_SENDERS": "claude,chatgpt"}),
            {"claude": True, "chatgpt": True, "duet": False, "openclaw": False, "claude-code": False, "codex": False},
        )
        self.assertEqual(
            flags({**base, "BUZZ_MENTION_SENDERS": "claude,chatgpt,duet"}),
            {"claude": True, "chatgpt": True, "duet": True, "openclaw": False, "claude-code": False, "codex": False},
        )

    def test_the_extra_public_hosts_setting_is_origin_only_and_never_the_primary(self):
        env = {"BUZZ_MCP_PUBLIC_URL": BASE, "BUZZ_MCP_PUBLIC_URLS_EXTRA": "https://second.example.test/"}
        self.assertEqual(self.extras(env), ("https://second.example.test/mcp",))
        for bad in ("https://second.example.test/path", BASE, "http://second.example.test"):
            with self.assertRaises(ValueError):
                self.extras({**env, "BUZZ_MCP_PUBLIC_URLS_EXTRA": bad})
