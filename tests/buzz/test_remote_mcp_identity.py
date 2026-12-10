from tests.buzz.test_remote_mcp import *  # noqa: F403,F405


class RateLimit(Server):
    """a verified caller is limited per minute before any tool or gate runs"""

    def test_a_caller_over_the_limit_gets_429_and_a_sanitized_log_line_and_others_are_unaffected(self):
        from unittest import mock

        self.start()
        with mock.patch.object(call_limit, "LIMIT", 3):
            tok = token(sub="user-claude")
            for _ in range(3):
                self.assertEqual(self.rpc(tok, "tools/list")[0], 200)
            status, raw, headers = self.req("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, tok)
            self.assertEqual((status, json.loads(raw), headers["Retry-After"]), (429, {"error": "rate_limited"}, "60"))
            line = self.audit[-1]
            self.assertEqual(
                (
                    line["outcome"],
                    line["sub"],
                    line["tool"],
                    set(line) - {"client", "identity", "sub", "tool", "community", "outcome", "reason"},
                ),
                ("rate_limited", "user-claude", None, set()),
            )
            self.assertNotIn(tok, json.dumps(self.audit))
            self.assertEqual(
                self.rpc(token(sub="user-chatgpt"), "tools/list")[0], 200
            )  # another verified user has their own count
            self.assertEqual(self.rpc("not-a-token", "tools/list")[0], 401)

    def test_the_window_slides_and_each_credential_has_its_own_count(self):
        self.assertEqual([call_limit.allow("k", now=t) for t in (0.0, 1.0, 2.0)], [True] * 3)
        with __import__("unittest.mock", fromlist=["x"]).patch.object(call_limit, "LIMIT", 3):
            call_limit.reset()
            self.assertEqual([call_limit.allow("a", now=t) for t in (0.0, 1.0, 2.0, 3.0)], [True, True, True, False])
            self.assertTrue(call_limit.allow("a", now=60.5))  # the first call left the window
            self.assertTrue(call_limit.allow("b", now=3.0))  # another key is untouched


class FourIdentities(Server):
    def test_each_client_and_community_pairing_signs_with_its_own_key_and_reads_back_independently(self):
        self.start(writes=BOTH)
        pairs = [(c, k) for c in ("claude", "chatgpt") for k in ("life-os", "bytalos")]
        receipts = {}
        for client, comm in pairs:
            tok = token(sub="user-" + client, **WR)
            status, receipts[client, comm] = self.tool(
                tok,
                "buzz_post_message",
                community=comm,
                channel=CHANS[comm],
                text=f"synthetic from {client} to {comm}",
                idempotency_key="id-" + client + comm[:2],
            )
            self.assertEqual((status, receipts[client, comm]["status"]), (200, "sent_not_read_back"))
        pubs = {pair: nip98.pubkey(KEYS[pair]) for pair in pairs}
        self.assertEqual(len(set(pubs.values())), 4)
        by_id = {e["id"]: e for e in self.fake.events}
        for pair in pairs:
            ev = by_id[receipts[pair]["event_id"]]
            self.assertEqual(
                (ev["pubkey"], dict(ev["tags"])["h"], dict(ev["tags"])["actor"]),
                (pubs[pair], CHANS[pair[1]], "key:" + pubs[pair][:16]),
            )
            other = (
                {"claude": "chatgpt", "chatgpt": "claude"}[pair[0]],
                pair[1],
            )  # the OTHER product's identity reads it back
            got = self.tool(
                token(sub="user-" + other[0]), "buzz_get_messages", community=pair[1], channel=CHANS[pair[1]]
            )[1]
            self.assertIn(
                (receipts[pair]["event_id"], f"synthetic from {pair[0]} to {pair[1]}", "key:" + pubs[pair][:16]),
                [(m["event_id"], m["untrusted_text"], m["actor"]) for m in got],
            )
        self.assertEqual(
            {a["identity"] for a in self.audit if a["tool"] == "buzz_post_message"}, {p[:16] for p in pubs.values()}
        )
        self.assertNotIn(KEY_A.hex(), json.dumps(self.audit))

    def test_a_missing_credential_denies_only_its_pairing_and_never_falls_back(self):
        keys = {k: v for k, v in KEYS.items() if k != ("chatgpt", "bytalos")}
        self.start(writes=BOTH, keys=keys)
        tg = token(sub="user-chatgpt", **WR)
        for call in (
            ("buzz_list_channels", dict(community="bytalos")),
            ("buzz_post_message", dict(POST, community="bytalos", channel=OTHER)),
        ):
            self.assertEqual(self.tool(tg, *call[:1], **call[1]), (200, {"error": "key_not_configured"}))
        self.assertEqual((self.fake.calls, self.fake.events), ([], []))  # claude's bytalos key was never borrowed
        self.assertEqual(self.tool(token(sub="user-claude", **WR), "buzz_list_channels", community="bytalos")[0], 200)
        self.assertEqual(self.tool(tg, "buzz_list_channels", community="life-os")[0], 200)
        self.assertEqual(
            self.tool(tg, "buzz_post_message", **POST)[1]["actor"],
            "key:" + nip98.pubkey(KEYS["chatgpt", "life-os"])[:16],
        )

    def test_a_client_with_no_identity_at_all_is_denied_before_any_relay_request(self):
        self.start(writes=BOTH, keys={k: v for k, v in KEYS.items() if k[0] == "claude"})
        for call in (("buzz_list_channels", dict(community="life-os")), ("buzz_post_message", POST)):
            self.assertEqual(
                self.tool(token(sub="user-chatgpt", **WR), call[0], **call[1]),
                (200, {"error": "client_identity_not_configured"}),
            )
        self.assertEqual((self.fake.calls, self.fake.events), ([], []))
        self.assertEqual(self.tool(token(sub="user-claude"), "buzz_list_channels", community="life-os")[0], 200)

    def test_the_caller_cannot_choose_the_identity(self):
        self.start(writes=BOTH)
        tok = token(sub="user-chatgpt", **WR)
        for forged in (
            dict(client="claude"),
            dict(actor="key:" + nip98.pubkey(KEYS["claude", "life-os"])[:16]),
            dict(identity="claude"),
        ):
            self.assertEqual(
                self.tool(tok, "buzz_post_message", **dict(POST, **forged)), (200, {"error": "invalid_argument"})
            )
        self.req(
            "POST",
            "/mcp",
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "buzz_post_message", "arguments": POST},
            },
            tok,
            X_Client="claude",
            X_Actor="claude",
            User_Agent="Claude-User",
        )
        self.assertEqual([e["pubkey"] for e in self.fake.events], [nip98.pubkey(KEYS["chatgpt", "life-os"])])


class UserAuthorization(Server):
    def test_a_different_user_on_an_authorized_client_gets_nothing(self):
        self.start()
        for name, tok in (
            ("other_user", token(sub="user-2")),
            ("absent_sub", token(sub=None)),
            ("numeric_sub", token(sub=1)),
            ("list_sub", token(sub=["user-1"])),
            ("write_scope_other_user", token(sub="user-2", scope="buzz:read buzz:write")),
        ):
            for call in (("buzz_list_channels", dict(community="life-os")), ("buzz_post_message", POST)):
                status, raw, _ = self.req(
                    "POST",
                    "/mcp",
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {"name": call[0], "arguments": call[1]},
                    },
                    tok,
                )
                self.assertEqual((status, json.loads(raw)), (403, {"error": "user_not_authorized"}), name)
        self.assertEqual(self.req("POST", "/mcp", {"id": 1, "method": "ping"}, token(sub="user-2"))[0], 403)
        self.assertEqual((self.fake.calls, self.fake.events), ([], []))
        self.assertTrue(
            self.audit
            and all(
                a["outcome"] == "user_not_authorized" and a["tool"] is None and a["sub"] in ("user-2", None, "1")
                for a in self.audit
            )
        )

    def test_community_boundary_is_per_user_and_checked_before_any_relay_request(self):
        self.start()
        tok = token(sub="user-lifeos-only", scope="buzz:read buzz:write")
        self.assertEqual(
            self.tool(tok, "buzz_list_channels", community="bytalos"), (200, {"error": "community_not_authorized"})
        )
        self.assertEqual(
            self.tool(tok, "buzz_post_message", **dict(POST, community="bytalos"))[1],
            {"error": "community_not_authorized"},
        )
        self.assertEqual(
            self.tool(tok, "buzz_search_messages", query="x")[1], {"error": "community_not_authorized"}
        )  # no community: denied, not defaulted
        self.assertEqual((self.fake.calls, self.fake.events), ([], []))
        self.assertEqual(self.tool(tok, "buzz_list_channels", community="life-os")[0], 200)
        self.assertEqual(len(self.fake.calls), 1)
        self.assertEqual(
            self.tool(token(scope="buzz:read"), "buzz_list_channels", community="bytalos")[0], 200
        )  # a user granted both communities still reaches both
        self.assertEqual(self.audit[0]["outcome"], "community_not_authorized")
