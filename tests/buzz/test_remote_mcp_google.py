from tests.buzz.test_remote_mcp import *  # noqa: F403,F405


class CredentialCases(Credentials):
    def test_google_reads_are_granted_to_hermes_librarian_only_per_account_and_the_named_account_is_the_boundary(self):
        """read-only Gmail and Drive grants for the Hermes librarian credential, personal and bytalos"""
        from unittest import mock
        from tests.platform.test_google_read import FakeGoogle

        fake = FakeGoogle()
        fp = __import__("lifeos.platform.gate.authorization_gate", fromlist=["x"]).fingerprint
        self.start(access=self.access(no_identity=True))
        creds = lambda account, service: {
            "client_id": "cid",
            "client_secret": "csecret-xxxxxxxx",
            "refresh_token": account,
        }
        from lifeos.platform import google_read
        from tests.platform.test_google_read import SYNTHETIC_OWNER_SHA256

        with (
            mock.patch.dict(google_read.OWNER_SHA256, SYNTHETIC_OWNER_SHA256),
            mock.patch.dict(buzz_mcp.GOOGLE, {"creds": creds, "opener": fake}),
        ):
            lib = self.tok("hermes-librarian")
            for account in ("personal", "bytalos"):
                for op, args, key in (
                    ("gmail_search", {"query": "q"}, "results"),
                    ("gmail_read", {"message_id": "msg111111"}, "id"),
                    ("drive_search", {"query": "q"}, "results"),
                    ("drive_read", {"file_id": "file111111"}, "id"),
                ):
                    status, out = self.tool(lib, "buzz_read", operation=op, arguments={"account": account, **args})
                    self.assertEqual((status, out["ok"], out["data"]["account"]), (200, True, account), (account, op))
                    allow = self.receipts[-2]
                    self.assertEqual(
                        (allow["tool"], allow["purpose"], allow["tenant"], allow["outcome"], allow["principal_fp"]),
                        (
                            op,
                            "governed-google-read",
                            account,
                            "allow",
                            fp("hermes-librarian" if account == "personal" else "hermes-librarian-bytalos"),
                        ),
                    )
            for cid in ("mac-claude-code", "oracle-claude-code", "openclaw"):  # granted by Jim, Nov 29 2026
                status, out = self.tool(
                    self.tok(cid),
                    "buzz_read",
                    operation="gmail_search",
                    arguments={"account": "personal", "query": "q"},
                )
                self.assertEqual((status, out["ok"], out["data"]["account"]), (200, True, "personal"), cid)
            reached = len(fake.requests)
            for cid in ("codex", "honcho-alerts"):  # granted to no other local client
                status, out = self.tool(
                    self.tok(cid),
                    "buzz_read",
                    operation="gmail_search",
                    arguments={"account": "personal", "query": "q"},
                )
                self.assertEqual((out["error"], out["reason"]), ("access_denied", "no_grant"), cid)
            status, out = self.tool(
                token(sub="user-chatgpt"),
                "buzz_read",
                operation="drive_read",
                arguments={"account": "personal", "file_id": "file111111"},
            )
            self.assertEqual(out["error"], "access_denied")  # nor to the ChatGPT chat client
            for args, reason in (
                ({"query": "q"}, "account_required"),
                ({"account": "work", "query": "q"}, "unknown_account"),
            ):
                status, out = self.tool(lib, "buzz_read", operation="gmail_search", arguments=args)
                self.assertEqual((out["error"], out["reason"]), ("access_denied", reason))
            self.assertEqual(len(fake.requests), reached)  # none of the refusals reached Google
            names = {t["name"] for t in self.rpc(lib, "tools/list")[1]["result"]["tools"]}
            self.assertFalse({n for n in names if "send" in n or "delete" in n or "modify" in n})

    def test_calendar_reads_follow_the_grant_per_account_and_a_tenant_without_a_grant_never_reaches_google(self):
        """calendar_list and calendar_events use the same gate; the shipped grants (Jim, Nov 29 2026) are the ones exercised"""
        from unittest import mock
        from lifeos.platform import google_read
        from tests.platform.test_google_read import FakeGoogle, SYNTHETIC_OWNER_SHA256, T0, T1

        fake = FakeGoogle()
        self.start(access=self.access(no_identity=True))
        creds = lambda account, service: {"client_id": "c", "client_secret": "s" * 10, "refresh_token": account}
        with (
            mock.patch.dict(google_read.OWNER_SHA256, SYNTHETIC_OWNER_SHA256),
            mock.patch.dict(buzz_mcp.GOOGLE, {"creds": creds, "opener": fake}),
        ):
            claude = token(sub="user-claude")
            for account in ("personal", "bytalos"):
                status, out = self.tool(claude, "buzz_read", operation="calendar_list", arguments={"account": account})
                self.assertEqual((status, out["ok"], out["data"]["account"]), (200, True, account))
                status, out = self.tool(
                    claude,
                    "buzz_read",
                    operation="calendar_events",
                    arguments={"account": account, "time_min": T0, "time_max": T1},
                )
                self.assertEqual((out["data"]["account"], len(out["data"]["results"])), (account, 2), account)
                allow = self.receipts[-2]
                self.assertEqual(
                    (allow["tool"], allow["purpose"], allow["tenant"]),
                    ("calendar_events", "governed-google-read", account),
                )
            self.assertEqual({m for m, u, h in fake.requests if u != google_read.TOKEN_URL}, {"GET"})
            for cid in (
                "mac-claude-code",
                "oracle-claude-code",
                "openclaw",
                "hermes-librarian",
            ):  # the three local clients and the Hermes librarian hold it too
                status, out = self.tool(
                    self.tok(cid), "buzz_read", operation="calendar_list", arguments={"account": "personal"}
                )
                self.assertEqual((status, out["ok"], out["data"]["account"]), (200, True, "personal"), cid)
            reached = len(fake.requests)
            for cid in ("codex", "honcho-alerts"):  # no calendar grant
                status, out = self.tool(
                    self.tok(cid), "buzz_read", operation="calendar_list", arguments={"account": "personal"}
                )
                self.assertEqual((out["error"], out["reason"]), ("access_denied", "no_grant"), cid)
            status, out = self.tool(
                token(sub="user-chatgpt"),
                "buzz_read",
                operation="calendar_events",
                arguments={"account": "personal", "time_min": T0, "time_max": T1},
            )
            self.assertEqual((out["error"], out["reason"]), ("access_denied", "no_grant"))  # nor ChatGPT
            for args, reason in (({}, "account_required"), ({"account": "work"}, "unknown_account")):
                status, out = self.tool(claude, "buzz_read", operation="calendar_list", arguments=args)
                self.assertEqual((out["error"], out["reason"]), ("access_denied", reason))
            self.assertEqual(len(fake.requests), reached)

    def test_calendar_and_todoist_direct_tools_run_the_same_gate_as_the_alias(self):
        """calendar_events as its own MCP tool reaches Google for a granted caller and is refused, before
        Google, for one without the grant; the same reads through buzz_read keep working."""
        from unittest import mock
        from lifeos.platform import google_read
        from tests.platform.test_google_read import FakeGoogle, SYNTHETIC_OWNER_SHA256, T0, T1

        fake = FakeGoogle()
        self.start(access=self.access(no_identity=True))
        creds = lambda account, service: {"client_id": "c", "client_secret": "s" * 10, "refresh_token": account}
        with (
            mock.patch.dict(google_read.OWNER_SHA256, SYNTHETIC_OWNER_SHA256),
            mock.patch.dict(buzz_mcp.GOOGLE, {"creds": creds, "opener": fake}),
        ):
            hermes = self.tok("hermes-librarian")
            self.assertLessEqual({"calendar_events", "todoist_tasks"}, set(self.names_of(hermes)))
            status, out = self.tool(hermes, "calendar_events", account="bytalos", time_min=T0, time_max=T1)
            self.assertEqual((status, out["ok"], out["account"], len(out["results"])), (200, True, "bytalos", 2))
            reached = len(fake.requests)
            codex = self.tok("codex")  # no Calendar grant (ChatGPT holds Bytalos Calendar reads since Dec 15 2026)
            self.assertNotIn("calendar_events", self.names_of(codex))
            status, out = self.tool(codex, "calendar_events", account="personal", time_min=T0, time_max=T1)
            self.assertEqual((out["ok"], out["error"], out["reason"]), (False, "access_denied", "no_grant"))
            self.assertEqual(len(fake.requests), reached)
            status, out = self.tool(hermes, "buzz_read", operation="calendar_list", arguments={"account": "personal"})
            self.assertEqual((out["ok"], out["data"]["account"]), (True, "personal"))

    def test_the_graph_loader_finds_the_one_approved_workbook_through_the_gateway_and_no_other_file(self):
        """The gateway itself must say who asks: without that the loader's Drive search is not reduced (Dec 27 2026)."""
        from unittest import mock
        from lifeos.platform import google_read
        from tests.platform.test_google_read import FakeGoogle, SYNTHETIC_OWNER_SHA256

        self.start(access=self.access(no_identity=True))
        creds = lambda account, service: {"client_id": "c", "client_secret": "s" * 10, "refresh_token": account}
        ask = lambda who: self.tool(
            self.tok(who), "buzz_read", operation="drive_search", arguments={"account": "personal", "query": "q"}
        )[1]
        with (
            mock.patch.dict(google_read.OWNER_SHA256, SYNTHETIC_OWNER_SHA256),
            mock.patch.dict(buzz_mcp.GOOGLE, {"creds": creds, "opener": FakeGoogle()}),
        ):
            found = ask("hermes-librarian")["data"]["results"]
            self.assertTrue(found)
            self.assertEqual(ask("graph-refresh")["data"]["results"], [])
            with mock.patch.object(google_read, "SPONSOR_WORKBOOK", google_read.file_mark(found[0]["id"])):
                self.assertEqual([f["id"] for f in ask("graph-refresh")["data"]["results"]], [found[0]["id"]])

    def test_hermes_main_sees_its_granted_google_and_granola_reads_as_first_class_tools(self):
        """The dedicated Hermes identity gets only the specifically granted read tools, routed through existing gates."""
        from unittest import mock
        from lifeos.platform import google_read
        from tests.platform.test_google_read import FakeGoogle, SYNTHETIC_OWNER_SHA256

        fake = FakeGoogle()
        self.start(access=self.access(no_identity=True))
        creds = lambda account, service: {"client_id": "c", "client_secret": "s" * 10, "refresh_token": account}
        with (
            mock.patch.dict(google_read.OWNER_SHA256, SYNTHETIC_OWNER_SHA256),
            mock.patch.dict(buzz_mcp.GOOGLE, {"creds": creds, "opener": fake}),
        ):
            hermes = self.tok("hermes-main")
            names = set(self.names_of(hermes))
            self.assertTrue(
                {
                    "gmail_search",
                    "gmail_read",
                    "drive_search",
                    "drive_read",
                    "calendar_list",
                    "calendar_events",
                    "granola_search",
                    "granola_read",
                }
                <= names
            )
            self.assertNotIn("gmail_headers", names)
            self.assertFalse({n for n in names if any(word in n for word in ("send", "draft", "create", "update"))})
            status, out = self.tool(hermes, "gmail_search", account="personal", query="Bob Balch")
            self.assertEqual((status, out.get("ok"), out), (200, True, out))
            self.assertEqual(self.receipts[-2]["tool"], "gmail_search")

    def test_day_snapshot_gathers_the_sources_through_the_normal_gates(self):
        """One call returns both calendars and Todoist, each through its own grant check; a caller without the grants
        is not offered the tool and is refused on a direct call."""
        from unittest import mock
        from lifeos.platform import google_read
        from tests.platform.test_google_read import FakeGoogle, SYNTHETIC_OWNER_SHA256

        fake = FakeGoogle()
        self.start(access=self.access(no_identity=True))
        creds = lambda account, service: {"client_id": "c", "client_secret": "s" * 10, "refresh_token": account}
        with (
            mock.patch.dict(google_read.OWNER_SHA256, SYNTHETIC_OWNER_SHA256),
            mock.patch.dict(buzz_mcp.GOOGLE, {"creds": creds, "opener": fake}),
        ):
            hermes = self.tok("hermes-librarian")
            self.assertIn("day_snapshot", self.names_of(hermes))
            self.assertNotIn("day_snapshot", self.names_of(self.tok("codex")))  # no Calendar grant
            status, out = self.tool(hermes, "day_snapshot")
            self.assertEqual((status, out["ok"], out["timezone"]), (200, True, "America/Chicago"))
            for key in ("calendar_personal", "calendar_bytalos"):
                self.assertTrue(out[key]["ok"], key)
            self.assertIn("ok", out["todoist"])
            reached = len(fake.requests)
            status, out = self.tool(self.tok("codex"), "day_snapshot")
            self.assertEqual(
                [out[k].get("error") for k in ("calendar_personal", "calendar_bytalos")], ["access_denied"] * 2
            )
            self.assertFalse(out["todoist"]["ok"])  # its own source answers on its own (not wired in this server)
            self.assertEqual(len(fake.requests), reached)

    def test_google_writes_follow_a_write_grant_per_account_and_never_reach_google_without_one(self):
        """the six write operations use the same gate (service buzz, action write); the shipped grants (Jim, Nov 29 2026) are the ones exercised"""
        from unittest import mock
        from lifeos.platform import google_read, google_write
        from tests.platform.test_google_write import FakeGoogle, SYNTH, START, END

        tools = ("gmail_draft_create", "drive_file_create", "calendar_event_create")

        fake = FakeGoogle()
        self.start(access=self.access(no_identity=True))
        creds = lambda account, service: {"client_id": "c", "client_secret": "s" * 10, "refresh_token": account}
        calls = {
            "gmail_draft_create": {"to": "a@example.com", "subject": "s", "body": "b"},
            "drive_file_create": {"name": "n.txt", "mime_type": "text/plain", "content": "x"},
            "calendar_event_create": {"summary": "s", "start": START, "end": END, "timezone": "America/Chicago"},
        }
        with (
            mock.patch.dict(google_read.OWNER_SHA256, SYNTH),
            mock.patch.dict(buzz_mcp.GOOGLE, {"creds": creds, "opener": fake}),
        ):
            claude = token(sub="user-claude")
            for account in ("personal", "bytalos"):
                for op, args in calls.items():
                    status, out = self.tool(claude, "buzz_read", operation=op, arguments={"account": account, **args})
                    self.assertEqual(
                        (status, out["ok"], out["data"]["account"], out["data"]["read_back"]),
                        (200, True, account, "verified"),
                        op,
                    )
                    allow = self.receipts[-2]
                    self.assertEqual(
                        (allow["tool"], allow["purpose"], allow["tenant"], allow["action"]),
                        (op, "governed-google-write", account, "write"),
                    )
            for cid in (
                "mac-claude-code",
                "oracle-claude-code",
                "openclaw",
                "hermes-librarian",
            ):  # the three local clients and the Hermes librarian hold it too
                status, out = self.tool(
                    self.tok(cid),
                    "buzz_read",
                    operation="drive_file_create",
                    arguments={"account": "personal", **calls["drive_file_create"]},
                )
                self.assertEqual((status, out["ok"], out["data"]["account"]), (200, True, "personal"), cid)
            reached = len(fake.requests)
            for cid in ("codex", "honcho-alerts"):  # no write grant
                status, out = self.tool(
                    self.tok(cid),
                    "buzz_read",
                    operation="drive_file_create",
                    arguments={"account": "personal", **calls["drive_file_create"]},
                )
                self.assertEqual((out["error"], out["reason"]), ("access_denied", "no_grant"), cid)
            for op in calls:  # nor ChatGPT, for any of the three
                status, out = self.tool(
                    token(sub="user-chatgpt"), "buzz_read", operation=op, arguments={"account": "personal", **calls[op]}
                )
                self.assertEqual((out["error"], out["reason"]), ("access_denied", "no_grant"), op)
            for args, reason in (({}, "account_required"), ({"account": "work"}, "unknown_account")):
                status, out = self.tool(
                    claude, "buzz_read", operation="drive_file_create", arguments={**calls["drive_file_create"], **args}
                )
                self.assertEqual((out["error"], out["reason"]), ("access_denied", reason))
            status, out = self.tool(
                self.tok("codex"),
                "buzz_read",
                operation="calendar_event_update",
                arguments={"account": "personal", "event_id": "event0001", "summary": "x"},
            )
            self.assertEqual(
                (out["error"], out["reason"]), ("access_denied", "no_grant")
            )  # an ungranted client, an update
            status, out = self.tool(
                claude,
                "buzz_read",
                operation="calendar_event_create",
                arguments={"account": "personal", **calls["calendar_event_create"], "attendees": "a@example.com"},
            )
            self.assertNotEqual(out.get("ok"), True)  # attendees refused by the operation itself
            self.assertEqual(len(fake.requests), reached)  # no refusal reached Google
            self.assertEqual({m for m, u, h, d in fake.requests if u != google_read.TOKEN_URL} - {"GET"}, {"POST"})

    def test_the_shipped_grants_give_exactly_four_clients_per_tenant_the_google_write_and_calendar_tools(self):
        """Jim approved (chat, Nov 29 2026): claude-chat, mac-claude-code, oracle-claude-code and openclaw, each on
        personal and as <client>-bytalos on bytalos; nobody else holds a write or calendar tool"""
        doc = json.loads((ROOT / "lifeos/platform/mcp_access.json").read_text())
        writes = (
            "gmail_draft_create",
            "gmail_label_modify",
            "drive_file_create",
            "drive_file_update",
            "calendar_event_create",
            "calendar_event_update",
        )
        clients = ("claude-chat", "mac-claude-code", "oracle-claude-code", "openclaw", "hermes-librarian")
        principals = (
            clients + tuple(c + "-bytalos" for c in clients) + ("hermes-main", "hermes-writer", "hermes-claude-hermes")
        )  # the librarian's grants under three own logins, Personal only (Jim, Dec 14 2026)
        for tool in writes:
            self.assertEqual(doc["tool_purpose"][tool], "governed-google-write")
            rows = [g for g in doc["grants"] if g["tool"] == tool]
            self.assertEqual(sorted(g["principal"] for g in rows), sorted(principals), tool)
            for g in rows:
                tenant = "bytalos" if g["principal"].endswith("-bytalos") else "personal"
                self.assertEqual(
                    (
                        g["tenant"],
                        g["account"],
                        g["purpose"],
                        g["actions"],
                        g["credential_ref"],
                        g["expires"],
                        g["revoked"],
                    ),
                    (tenant, tenant, "governed-google-write", ["write"], "google-rw-" + tenant, "2027-11-28", False),
                    g["id"],
                )
        bytalos_reads = (
            "hermes-main-bytalos",
            "hermes-writer-bytalos",
            "hermes-claude-hermes-bytalos",
            "chatgpt-chat-bytalos",
        )  # Bytalos Calendar reads only, no write (Jim, Dec 15 2026 10:13 PM CT)
        self.assertEqual(doc["tool_purpose"]["calendar_events"], "governed-google-read")
        self.assertEqual(doc["tool_purpose"]["calendar_list"], "governed-google-read")
        for tool in ("calendar_list", "calendar_events"):
            rows = [g for g in doc["grants"] if g["tool"] == tool]
            extra = (
                ["graph-refresh"] if tool == "calendar_events" else []
            )  # the graph refresh job reads Calendar events (personal) only
            extra += (
                ["graph-refresh-bytalos"] if tool == "calendar_events" else []
            )  # and the work calendar (Dec 27 2026)
            self.assertEqual(
                sorted(g["principal"] for g in rows), sorted([*principals, *extra, *bytalos_reads]), tool
            )  # not the Librarian
            for g in rows:
                tenant = "bytalos" if g["principal"].endswith("-bytalos") else "personal"
                expires = "2027-02-22" if g["principal"] in bytalos_reads else "2027-11-28"
                self.assertEqual(
                    (
                        g["tenant"],
                        g["account"],
                        g["purpose"],
                        g["actions"],
                        g["credential_ref"],
                        g["expires"],
                        g["revoked"],
                    ),
                    (tenant, tenant, "governed-google-read", ["read"], "google-rw-" + tenant, expires, False),
                    g["id"],
                )
        self.assertEqual(  # no write-capable grant to anyone else, whatever the tool
            {g["principal"] for g in doc["grants"] if g["tool"] in writes or g["tool"].startswith("calendar_")},
            {
                *principals,
                *bytalos_reads,
                "graph-refresh",
                "graph-refresh-bytalos",
            },  # plus the graph refresh job's two reads
        )

    def test_a_revoked_google_consent_and_an_unwired_service_have_fixed_reasons(self):
        from unittest import mock
        from tests.platform.test_google_read import FakeGoogle

        self.start(access=self.access(no_identity=True))
        lib = self.tok("hermes-librarian")
        from lifeos.platform import google_read
        from tests.platform.test_google_read import SYNTHETIC_OWNER_SHA256

        with (
            mock.patch.dict(google_read.OWNER_SHA256, SYNTHETIC_OWNER_SHA256),
            mock.patch.dict(
                buzz_mcp.GOOGLE,
                {
                    "creds": lambda a, s: {"client_id": "c", "client_secret": "s" * 10, "refresh_token": a},
                    "opener": FakeGoogle(revoked=True),
                },
            ),
        ):
            self.assertEqual(
                self.tool(lib, "buzz_read", operation="drive_search", arguments={"account": "bytalos", "query": "q"})[
                    1
                ]["error"],
                "consent_revoked",
            )
        with mock.patch.dict(buzz_mcp.GOOGLE, {"creds": None, "opener": None}):
            self.assertEqual(
                self.tool(lib, "buzz_read", operation="gmail_search", arguments={"account": "personal", "query": "q"})[
                    1
                ]["error"],
                "not_configured",
            )
