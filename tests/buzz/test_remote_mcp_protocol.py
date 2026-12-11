from tests.buzz.test_remote_mcp import *  # noqa: F403,F405


class Discovery(Server):
    def test_protected_resource_metadata_and_challenge(self):
        self.start()
        for path in ("/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"):
            status, raw, _ = self.req("GET", path)
            self.assertEqual(
                (status, json.loads(raw)),
                (
                    200,
                    {
                        "resource": BASE + "/mcp",
                        "authorization_servers": [ISS],
                        "scopes_supported": [BASE + "/mcpbuzz:read", BASE + "/mcpbuzz:write"],
                        "bearer_methods_supported": ["header"],
                    },
                ),
            )
        for status, _, hdr in (self.req("POST", "/mcp", {"id": 1, "method": "ping"}), self.req("GET", "/mcp")):
            self.assertEqual(status, 401)
            self.assertIn(f'resource_metadata="{BASE}/.well-known/oauth-protected-resource"', hdr["WWW-Authenticate"])
        self.assertEqual(self.fake.calls, [])


class TokenChecks(Server):
    def test_bad_tokens_are_refused_before_any_tool_runs(self):
        self.start()
        forged_hs = token(alg="HS256")
        cases = {
            "expired": token(exp=NOW - 1),
            "wrong_audience": token(aud="https://other.example/mcp"),
            "wrong_issuer": token(iss="https://evil.example"),
            "alg_none": token(alg="none"),
            "hs256_confusion": forged_hs,
            "bad_signature": token(sign=False),
            "unknown_kid": token(kid="zz"),
            "no_exp": token(exp=None),
            "bool_exp": token(exp=True),
            "not_yet_valid": token(nbf=NOW + 60),
            "garbage": "a.b.c",
            "two_parts": "a.b",
        }
        for name, tok in cases.items():
            status, _, hdr = self.req("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "ping"}, tok)
            self.assertEqual(status, 401, name)
            self.assertIn('error="invalid_token"', hdr["WWW-Authenticate"], name)
        self.assertEqual(
            self.req("POST", "/mcp", {"id": 1, "method": "ping"}, token(client_id="cid-unknown"))[0], 403
        )  # valid token, client not allowlisted
        self.assertEqual(
            self.req("POST", "/mcp", {"id": 1, "method": "ping"}, token(client_id=["x"], azp=None))[0], 403
        )
        self.assertEqual(self.fake.calls, [])

    def test_unavailable_identity_provider_fails_closed_without_detail(self):
        def broken(url):
            raise RuntimeError("secret-looking-detail")

        self.start(fetch=broken)
        status, raw, _ = self.req("POST", "/mcp", {"id": 1, "method": "ping"}, token())
        self.assertEqual((status, json.loads(raw)), (503, {"error": "auth_unavailable"}))

    def test_key_rotation_refreshes_but_unknown_kid_cannot_hammer_the_idp(self):
        fetches, keys = [], {"keys": []}
        v = Verifier(
            ISS,
            BASE + "/mcp",
            CLIENTS,
            ISS + "/jwks",
            USERS,
            fetch=lambda u: (fetches.append(u), keys)[1],
            clock=lambda: NOW,
        )
        for _ in range(5):
            with self.assertRaises(AuthError):
                v.verify("Bearer " + token())
        self.assertEqual(len(fetches), 1)
        keys.update(JWKS)
        v.clock = lambda: NOW + 31
        self.assertEqual(v.verify("Bearer " + token(exp=NOW + 9999))["client"], "claude")


class Telemetry(Server):
    def test_expired_tokens_are_logged_with_the_verified_subject_and_no_token_material(self):
        self.start()
        expired = token(exp=NOW - 5)
        self.assertEqual(self.req("POST", "/mcp", {"id": 1, "method": "ping"}, expired)[0], 401)
        self.assertEqual(self.req("POST", "/mcp", {"id": 1, "method": "ping"}, "a.b.c")[0], 401)
        self.assertEqual(self.req("POST", "/mcp", {"id": 1, "method": "ping"})[0], 401)  # no token at all is not logged
        self.assertEqual(
            [(a["outcome"], a["reason"], a["sub"]) for a in self.audit],
            [("invalid_token", "expired", "user-claude"), ("invalid_token", None, None)],
        )
        blob = json.dumps(self.audit)
        for secret in (expired, expired.split(".")[2], expired.split(".")[1]):
            self.assertNotIn(secret, blob)

    def test_an_expired_token_is_attributed_only_after_issuer_audience_client_and_user_all_check_out(self):
        self.start()
        ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        for label, bad in (
            ("wrong audience", dict(aud="https://other.example/mcp")),
            ("wrong issuer", dict(iss="https://evil.example")),
            ("unauthorized client", dict(client_id="cid-unknown")),
            ("unauthorized subject", dict(sub="user-2")),
            ("unlisted subject with a real-looking name", dict(sub="user-claude-2")),
            ("no audience", dict(aud=None)),
        ):
            status, raw, _ = self.req("POST", "/mcp", ping, token(exp=NOW - 5, **bad))
            self.assertEqual((status, label), (401, label))  # still the same fail-closed 401, never 403 or 200
            self.assertEqual(json.loads(raw), {"error": "invalid_token"}, label)
        self.assertEqual(
            [(a["outcome"], a["reason"], a["sub"]) for a in self.audit], [("invalid_token", None, None)] * 6
        )  # no subject for any of them
        self.assertEqual(self.req("POST", "/mcp", ping, token(exp=NOW - 5))[0], 401)
        self.assertEqual(self.audit[-1]["reason"], "expired")
        self.assertEqual(self.audit[-1]["sub"], "user-claude")
        for tok in (token(exp=NOW - 5, sub="user-2"), token(exp=NOW - 5, aud="https://other.example/mcp")):
            self.assertNotIn(tok.split(".")[2], json.dumps(self.audit))
            self.assertNotIn(tok.split(".")[1], json.dumps(self.audit))
        self.assertEqual(self.req("POST", "/mcp", ping, token(sub="user-2"))[0], 403)
        self.assertEqual((self.audit[-1]["outcome"], self.audit[-1]["sub"]), ("user_not_authorized", "user-2"))
        self.assertEqual(self.req("POST", "/mcp", ping, token(client_id="cid-unknown"))[0], 403)

    def test_successful_calls_record_issue_expiry_and_a_token_id_that_changes_with_each_token(self):
        self.start()
        t1, t2 = token(iat=NOW - 60, exp=NOW + 600), token(iat=NOW - 30, exp=NOW + 3600)
        for tok in (t1, t1, t2):
            self.assertEqual(self.tool(tok, "buzz_list_channels", community="life-os")[0], 200)
        rows = self.audit
        self.assertEqual(
            [(r["iat"], r["exp"]) for r in rows], [(NOW - 60, NOW + 600), (NOW - 60, NOW + 600), (NOW - 30, NOW + 3600)]
        )
        self.assertEqual(
            (rows[0]["tid"] == rows[1]["tid"], rows[0]["tid"] != rows[2]["tid"], len(rows[0]["tid"])), (True, True, 8)
        )  # a renewal shows up as a new tid
        self.assertNotIn(t1.split(".")[2], json.dumps(rows))


class DualClient(Server):
    def test_both_chat_clients_use_one_endpoint_and_see_the_same_tools_and_room(self):
        self.start()
        self.fake.events = [
            {
                "id": "c" * 64,
                "pubkey": "d" * 64,
                "created_at": 2,
                "kind": 9,
                "tags": [["h", CHAN]],
                "content": "synthetic room message",
            }
        ]
        seen = {}
        for client in ("claude", "chatgpt"):
            tok = token(sub="user-" + client)
            status, init = self.rpc(
                tok,
                "initialize",
                {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": client, "version": "0"}},
            )
            self.assertEqual((status, init["result"]["protocolVersion"]), (200, "2025-03-26"))
            listed = self.rpc(tok, "tools/list")[1]["result"]
            # the direct read tools (calendar, Todoist) follow each client's own grants, so parity is judged without them
            listed = {
                **listed,
                "tools": [t for t in listed["tools"] if t["name"] not in (*memory_tools.DIRECT, "day_snapshot")],
            }
            seen[client] = (listed, self.tool(tok, "buzz_get_messages", community="life-os", channel=CHAN))
        self.assertEqual(seen["claude"], seen["chatgpt"])
        self.assertEqual(
            [t["name"] for t in seen["claude"][0]["tools"]],
            [
                "buzz_capabilities",
                "buzz_read",
                "buzz_publish",
                "buzz_list_channels",
                "buzz_get_messages",
                "buzz_search_messages",
                "buzz_get_addressed",
                "buzz_post_message",
                "memory_store",
                "memory_recall",
                "memory_correct",
                "memory_revoke",
                "memory_ask",
            ],
        )
        self.assertEqual(seen["claude"][1][1][0]["untrusted_text"], "synthetic room message")
        self.assertEqual({a["client"] for a in self.audit}, {"claude", "chatgpt"})

    def test_audit_identity_comes_from_the_signed_token_not_from_the_caller(self):
        self.start()
        tok = token(sub="user-chatgpt")
        self.req(
            "POST",
            "/mcp",
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "buzz_list_channels", "arguments": {"community": "life-os"}, "client": "claude"},
            },
            tok,
            X_Client="claude",
            X_Actor="claude",
        )
        self.assertEqual(
            self.tool(tok, "buzz_get_messages", community="life-os", channel=CHAN, actor="claude")[1],
            {"error": "invalid_argument"},
        )
        self.assertEqual([a["client"] for a in self.audit], ["chatgpt", "chatgpt"])
        self.assertEqual(self.audit[1]["outcome"], "invalid_argument")

    def test_scopes_split_read_from_write(self):
        self.start()
        read = token(sub="user-chatgpt")
        status, raw, hdr = self.req(
            "POST",
            "/mcp",
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "buzz_post_message", "arguments": POST},
            },
            read,
        )
        self.assertEqual(status, 403)
        self.assertIn('error="insufficient_scope"', hdr["WWW-Authenticate"])
        self.assertIn(f'scope="{BASE}/mcpbuzz:write"', hdr["WWW-Authenticate"])
        self.assertEqual((self.fake.calls, self.fake.events), ([], []))
        self.assertEqual(self.tool(read, "buzz_list_channels", community="life-os")[0], 200)
        self.assertEqual(
            self.tool(token(scope="buzz:write"), "buzz_list_channels", community="life-os")[0], 403
        )  # write scope does not imply read

    def test_writes_stay_disabled_without_an_allowlisted_channel_even_with_the_scope(self):
        self.start(writes=())
        self.assertEqual(
            self.tool(token(scope="buzz:read buzz:write"), "buzz_post_message", **POST),
            (200, {"error": "write_disabled"}),
        )
        self.assertEqual(self.fake.events, [])

    def test_wrong_community_and_wrong_channel_are_denied(self):
        self.start()
        tok = token(scope="buzz:read buzz:write")
        self.assertEqual(
            self.tool(tok, "buzz_list_channels", community="other")[1], {"error": "community_not_authorized"}
        )
        self.assertEqual(
            self.tool(tok, "buzz_post_message", **dict(POST, community="bytalos"))[1], {"error": "write_disabled"}
        )
        self.assertEqual(
            self.tool(tok, "buzz_post_message", **dict(POST, channel=OTHER))[1], {"error": "write_disabled"}
        )
        self.assertEqual(self.fake.events, [])

    def test_idempotency_is_scoped_to_the_signing_identity_and_survives_restart(self):
        self.start()
        tc, tg = token(sub="user-claude", **WR), token(sub="user-chatgpt", **WR)
        first, other = self.tool(tc, "buzz_post_message", **POST)[1], self.tool(tg, "buzz_post_message", **POST)[1]
        self.assertEqual(
            (first["status"], other["status"], len(self.fake.events)), ("sent_not_read_back", "sent_not_read_back", 2)
        )
        self.assertNotEqual((first["actor"], first["event_id"]), (other["actor"], other["event_id"]))
        self.assertEqual(self.tool(tc, "buzz_post_message", **POST)[1]["status"], "already_delivered")
        self.assertEqual(
            self.tool(tg, "buzz_post_message", **dict(POST, text="different"))[1], {"error": "idempotency_conflict"}
        )
        self.start(fake=self.fake)
        self.assertEqual(
            self.tool(tc, "buzz_post_message", **dict(POST, text="different"))[1], {"error": "idempotency_conflict"}
        )
        self.assertEqual(
            (
                self.tool(tg, "buzz_post_message", **POST)[1]["status"],
                self.tool(tc, "buzz_post_message", **POST)[1]["status"],
            ),
            ("already_delivered",) * 2,
        )
        self.assertEqual(len(self.fake.events), 2)

    def test_concurrent_posts_from_both_clients_create_one_event_per_identity(self):
        self.start()
        gate, out = threading.Barrier(8), []

        def go(i):
            gate.wait()
            out.append(
                self.tool(
                    token(sub=("user-claude", "user-chatgpt")[i % 2], scope="buzz:write"), "buzz_post_message", **POST
                )[1]["status"]
            )

        threads = [threading.Thread(target=go, args=(i,)) for i in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(
            (sorted(out), len(self.fake.events)), (["already_delivered"] * 6 + ["sent_not_read_back"] * 2, 2)
        )


class GrantLimitedCapabilities(Server):
    """Refusal-only tests: no Gmail or Drive adapter is invoked."""

    def test_chatgpt_sees_google_unavailable_and_gets_no_grant_without_a_read(self):
        """ChatGPT holds no Google grant (Jim approved Claude chat and three local clients, Nov 29 2026)"""
        self.start(access=False)
        tok = token(sub="user-chatgpt")
        status, caps = self.tool(tok, "buzz_capabilities")
        self.assertEqual(status, 200)
        for op in ("gmail_search", "gmail_read", "drive_search", "drive_read"):
            self.assertEqual(
                (caps["data"]["read"][op]["available"], caps["data"]["read"][op]["reason"]), (False, "no_grant")
            )
        status, refused = self.tool(
            tok,
            "buzz_read",
            operation="gmail_search",
            arguments={"account": "personal", "query": "synthetic-refusal-only"},
        )
        self.assertEqual((status, refused), (200, {"error": "access_denied", "reason": "no_grant"}))
        self.assertEqual(self.fake.calls, [])
        self.assertEqual(self.receipts[-1]["reason"], "no_grant")


class Governed(Server):
    """every Buzz tool call goes through authorization_gate.execute, through the real HTTP handler"""

    def calls(self):
        return [c for c in self.fake.calls] if hasattr(self.fake, "calls") else None

    def test_a_granted_read_runs_and_the_receipt_names_client_tenant_and_purpose(self):
        self.start()
        tok = token(sub="user-claude")
        status, out = self.tool(tok, "buzz_read", operation="list_channels", community="life-os")
        self.assertEqual(status, 200)
        self.assertTrue(out["ok"])
        allow, done = self.receipts[-2:]
        self.assertEqual(
            (allow["outcome"], allow["tenant"], allow["tool"], allow["purpose"], allow["action"]),
            ("allow", "personal", "buzz_read", "buzz-read", "read"),
        )
        self.assertEqual(done["outcome"], "ok")
        self.assertEqual(len(allow["principal_fp"]), 8)
        self.assertNotIn("claude-chat", json.dumps(self.receipts))  # fingerprints only

    def refused(self, tok, name, reason, **args):
        before = len(self.fake.posted) if hasattr(self.fake, "posted") else 0
        status, out = self.tool(tok, name, **args)
        self.assertEqual((status, out["error"], out["reason"]), (200, "access_denied", reason))
        self.assertEqual(self.receipts[-1]["outcome"], "deny")
        self.assertEqual(self.receipts[-1]["reason"], reason)

    def test_an_ungranted_tool_is_refused_before_the_relay(self):
        from tests.platform.mcp_access_fixture import build

        self.start(access=build(grants=lambda seeded: [g for g in seeded if g["tool"] != "buzz_publish"]))
        self.refused(
            token(sub="user-claude", **WR),
            "buzz_publish",
            "no_grant",
            operation="message",
            community="life-os",
            arguments={"channel": CHAN, "text": "hi", "idempotency_key": "k9"},
        )

    def test_the_shipped_publish_grant_passes_the_gate_with_a_write_receipt_and_the_relay_allowlist_still_applies(self):
        """the shipped seed grants buzz_publish to the two chat clients in the communities they can write to"""
        from tests.platform.mcp_access_fixture import build

        self.start(access=build())
        status, out = self.tool(
            token(sub="user-claude", **WR),
            "buzz_publish",
            operation="message",
            community="life-os",
            arguments={"channel": CHAN, "text": "hi", "idempotency_key": "k9"},
        )
        self.assertEqual(status, 200)
        allow = self.receipts[-2]
        self.assertEqual(
            (allow["outcome"], allow["tool"], allow["action"], allow["purpose"], allow["tenant"]),
            ("allow", "buzz_publish", "write", "buzz-publish", "personal"),
        )

    def test_revoked_expired_wrong_tenant_and_wrong_purpose_grants_are_refused_with_their_reason(self):
        from tests.platform.mcp_access_fixture import build

        def edit(**patch):
            return build(
                grants=lambda seeded: [
                    {**g, **patch} if g["principal"] == "claude-chat" and g["tool"] == "buzz_read" else g
                    for g in seeded
                ]
            )

        tok = token(sub="user-claude")
        self.start(access=edit(revoked=True))
        self.refused(tok, "buzz_read", "grant_revoked", operation="list_channels", community="life-os")
        self.start(access=edit(expires="2026-11-01"))
        self.refused(tok, "buzz_read", "grant_expired", operation="list_channels", community="life-os")
        self.start(access=edit(purpose="something-else"))
        self.refused(tok, "buzz_read", "purpose_mismatch", operation="list_channels", community="life-os")
        self.start(access=build(grants=lambda seeded: [g for g in seeded if g["tenant"] != "bytalos"]))
        self.refused(
            tok, "buzz_read", "no_grant", operation="list_channels", community="bytalos"
        )  # a Bytalos call with only Personal grants

    def test_a_spoofed_identity_is_ignored_and_an_unregistered_client_is_refused(self):
        from tests.platform.mcp_access_fixture import build

        self.start()
        tok = token(sub="user-chatgpt")
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "buzz_read",
                "arguments": {
                    "operation": "list_channels",
                    "community": "life-os",
                    "principal": "claude-chat",
                    "client": "claude",
                },
                "principal": "claude-chat",
            },
        }
        status, raw, _ = self.req(
            "POST", "/mcp", body, tok, X_Client="claude", X_Principal="claude-chat", X_Lifeos_Client_Id="claude-chat"
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            json.loads(json.loads(raw)["result"]["content"][0]["text"])["error"], "invalid_argument"
        )  # an unknown argument never reaches identity at all
        self.tool(tok, "buzz_read", operation="list_channels", community="life-os")
        self.assertEqual(
            self.receipts[-2]["principal_fp"],
            __import__("lifeos.platform.gate.authorization_gate", fromlist=["x"]).fingerprint("chatgpt-chat"),
        )
        self.start(
            access=build(
                clients=[
                    c
                    for c in __import__("tests.platform.mcp_access_fixture", fromlist=["x"]).DOC["clients"]
                    if c["id"] != "chatgpt-chat"
                ]
            )
        )
        status, out = self.tool(tok, "buzz_read", operation="list_channels", community="life-os")
        self.assertEqual((status, out["error"], out["reason"]), (200, "access_denied", "identity_unknown"))

    def test_without_readable_access_data_every_tool_call_is_refused(self):
        self.start(access=False)
        from unittest import mock

        with mock.patch("lifeos.platform.gate.mcp_access.load", side_effect=OSError("data file missing")):
            status, out = self.tool(
                token(sub="user-claude"), "buzz_read", operation="list_channels", community="life-os"
            )
        self.assertEqual((status, out["error"]), (200, "governance_unavailable"))
