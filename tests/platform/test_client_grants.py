from tests.platform.test_mcp_access import *

OWN_GOOGLE = ("graph-refresh", "graph-refresh-bytalos", "duet-chat", "duet-chat-bytalos") + (
    "chatgpt-chat-bytalos",
    "muse-chat-bytalos",
)

BRAIN_TOOLS = ("brain_map", "brain_find", "brain_search", "brain_read")


class SeededGrants(unittest.TestCase):
    def test_every_seed_is_complete_expiring_named_and_in_the_catalog(self):
        access = M.load()
        self.assertTrue(access.grants)
        rows = {(c["principal"], c["tool"], c["action"]) for c in CATALOG["capabilities"]}
        for g in access.grants:
            self.assertTrue(
                g.expires.tzinfo
                and g.expires > datetime(2026, 11, 22, tzinfo=timezone.utc)
                and (
                    g.expires.year == 2027
                    or (g.tool.startswith("memory_") and g.expires.date().isoformat() == "2099-12-31")
                ),
                g.id,
            )  # no expiry in practice (2099), still revocable
            self.assertFalse(g.revoked, g.id)
            self.assertRegex(g.credential_ref, r"^[a-z][a-z0-9-]+$")
            self.assertEqual(len(g.actions), 1, g.id)
            self.assertTrue(all((g.principal, g.tool, a) in rows for a in g.actions), g.id)
        self.assertEqual(
            sorted({g.tool for g in access.grants}),
            sorted(
                [
                    "agent_cancel",
                    "chatgpt_trigger",
                    "agent_dispatch",
                    "agent_lookup",
                    "agent_messages",
                    "agent_native",
                    "agent_native_report",
                    "agent_rename",
                    "agent_reply",
                    "agent_session_status",
                    "agent_sessions",
                    "agent_status",
                    *BRAIN_TOOLS,
                    "buzz_capabilities",
                    "buzz_publish",
                    "buzz_read",
                    *GOOGLE_TOOLS,
                    *FIGMA_TOOLS,
                    "fidelity_read",
                    "gmail_headers",
                    "followup_threads",
                    "granola_read",
                    "granola_search",
                    *GRAPH_TOOLS,
                    *READ_PACK,
                    "memory_ask",
                    "memory_correct",
                    "memory_recall",
                    "memory_revoke",
                    "memory_store",
                    "notion_block_parent",
                    "notion_rows",
                    "notion_search",
                    "notion_write",
                    "send_to_jim",
                    "source_read",
                    *TODOIST_TOOLS,
                ]
            ),
        )
        writes = [g for g in access.grants if "write" in g.actions]
        self.assertEqual(
            {(g.principal, g.tool, g.purpose, g.credential_ref) for g in writes},
            {
                (p, tool, "governed-google-write", google_credential(p, tool))
                for p in GOOGLE_PRINCIPALS + ("hermes-librarian", "hermes-librarian-bytalos", *HERMES_ROLES)
                for tool in GOOGLE_WRITES
            }  # the four approved clients and the Hermes librarian (Jim, Nov 29 2026), each tenant, the six write tools, nobody else
            | {
                (p, "buzz_publish", "buzz-publish", "buzz-scoped-member-key")
                for p in (
                    "claude-chat",
                    "claude-chat-bytalos",
                    "chatgpt-chat",
                    "chatgpt-chat-bytalos",
                    "muse-chat",
                    "duet-chat",
                    "duet-chat-bytalos",
                )
            }
            | {
                (p, op, "personal-memory", "mcp-credential-" + p if p in MEMORY_CREDENTIALS else "honcho-memory-token")
                for p in MEMORY_CLIENTS
                for op in ("memory_store", "memory_correct", "memory_revoke")
            }
            | {("jira-capture", t, "personal-memory", "honcho-memory-token") for t in ("memory_revoke",)}
            | {
                ("codex", op, "personal-memory", "mcp-credential-codex")
                for op in ("memory_store", "memory_correct", "memory_revoke")
            }  # Jim, Dec 8 2026 7:32 PM CT: Codex has everything the ChatGPT connector gave it
            | {
                ("openclaw", "buzz_publish", "buzz-publish", "mcp-credential-openclaw")
            }  # OpenClaw's own pilot-only relay identity
            | {
                ("hermes-main", "agent_native_report", "agent-report", "mcp-credential-hermes-main"),
                ("openclaw", "agent_native_report", "agent-report", "mcp-credential-openclaw"),
                ("muse-chat", "agent_native_report", "agent-report", "buzz-scoped-member-key"),
            }  # Jim, Dec 15 2026: the three clients with no window record their own native tools, nothing else
            | {
                (p, "buzz_publish", "buzz-publish", "mcp-credential-" + p)
                for p in ("mac-claude-code", "oracle-claude-code", "codex", "claude-code-web")
            }  # the Claude Code, Codex and web Claude Code credentials' own relay identities
            | {
                (p, "send_to_jim", "agent-inbox", "notion-readonly-token")
                for p in (
                    "mac-claude-code",
                    "oracle-claude-code",
                    "openclaw",
                    "hermes-librarian",
                    *HERMES_ROLES,
                    "claude-chat",
                    "chatgpt-chat",
                    "honcho-alerts",
                    "muse-chat",
                    "duet-chat",
                    "codex",
                )
            }  # the Agent Inbox, Personal only
            | {
                (p, "notion_write", "notion-write", "notion-readonly-token") for p in NOTION_WRITE_CLIENTS
            }  # governed Notion writes, Personal only, on the gateway's one existing Notion token
            | {
                (p, tool, "orchestrator-dispatch", "concord-gateway-socket")
                for p in ("claude-chat", "chatgpt-chat", "mac-claude-code", "oracle-claude-code", "codex")
                for tool in ("agent_dispatch", "agent_cancel", "agent_rename")
            }
            | {("duet-chat", "agent_dispatch", "orchestrator-dispatch", "concord-gateway-socket")}
            | {
                (p, "chatgpt_trigger", "chatgpt-trigger", "chatgpt-agent-token")
                for p in ("mac-claude-code", "oracle-claude-code", "codex")
            }  # Jim, Dec 6 2026: the three coding-agent credentials may trigger the ChatGPT Workspace Agent
            | {
                (p, op, "todoist-write", "todoist-access-token")
                for p in TODOIST_CLIENTS
                for op in TODOIST_TOOLS
                if op not in ("todoist_tasks", "todoist_projects", "todoist_comments")
            },
        )
        self.assertEqual({g.tenant for g in writes if g.tool == "send_to_jim"}, {"personal"})
        self.assertEqual(
            len(writes),
            24
            + 8 * 3
            + 8 * 6
            + 3
            + 10 * 6
            + len(NOTION_WRITE_CLIENTS)
            + 3 * 3
            + 3
            + 1
            + 4
            + len(HERMES_ROLES) * 16
            + 3
            + 4,
        )  # includes the web Claude Code memory writes and the three agent_native_report grants; the rest are unchanged
        google = [g for g in access.grants if g.tool in GOOGLE_TOOLS]
        self.assertEqual(
            {
                (g.principal, g.tool, g.purpose, tuple(g.actions), g.credential_ref)
                for g in google
                if g.principal.startswith("hermes-")
            },
            {
                (p, tool, "governed-google-read", ("read",), google_credential(p, tool))
                for p in ("hermes-librarian", "hermes-librarian-bytalos", *HERMES_ROLES)
                for tool in GOOGLE_READS
                if not tool.startswith("calendar_")
            }
            | {
                (p + "-bytalos", tool, "governed-google-read", ("read",), google_credential(p + "-bytalos", tool))
                for p in HERMES_ROLES
                for tool in (
                    "gmail_search",
                    "gmail_read",
                    "drive_search",
                    "drive_read",
                    "calendar_list",
                    "calendar_events",
                )
            }  # Bytalos Gmail, Drive (Jim, Dec 15 2026) and Calendar reads (10:13 PM CT) for the three Hermes roles
            | {
                (
                    p,
                    tool,
                    "governed-google-read",
                    ("read",),
                    "google-rw-" + ("bytalos" if p.endswith("-bytalos") else "personal"),
                )
                for p in ("hermes-librarian", "hermes-librarian-bytalos", *HERMES_ROLES)
                for tool in ("calendar_list", "calendar_events")
            }
            | {
                (p, tool, "governed-google-write", ("write",), google_credential(p, tool))
                for p in ("hermes-librarian", "hermes-librarian-bytalos", *HERMES_ROLES)
                for tool in GOOGLE_WRITES
            },
        )  # the Librarian: its Gmail and Drive reads, plus Calendar reads and the six writes (Jim, Nov 29 2026), nothing else
        self.assertEqual(
            sorted(
                (
                    g.principal,
                    g.tenant,
                    g.account,
                    g.tool,
                    g.purpose,
                    tuple(g.actions),
                    g.credential_ref,
                    g.expires.date().isoformat(),
                    g.revoked,
                )
                for g in google
                if not g.principal.startswith("hermes-") and g.principal not in OWN_GOOGLE
            ),
            sorted(
                (
                    p,
                    "bytalos" if p.endswith("-bytalos") else "personal",
                    "bytalos" if p.endswith("-bytalos") else "personal",
                    tool,
                    "governed-google-read" if tool in GOOGLE_READS else "governed-google-write",
                    ("read",) if tool in GOOGLE_READS else ("write",),
                    google_credential(p, tool),
                    "2027-11-28",
                    False,
                )
                for p in GOOGLE_PRINCIPALS
                for tool in GOOGLE_TOOLS
            ),
        )  # exactly these eight principals hold exactly these twelve tools, one tenant each, and nobody else holds any
        self.assertEqual(
            [
                (
                    g.tenant,
                    g.account,
                    g.tool,
                    g.purpose,
                    tuple(g.actions),
                    g.credential_ref,
                    g.expires.date().isoformat(),
                )
                for g in google
                if g.principal.startswith("graph-refresh")
            ],
            [
                (who, who, tool, "governed-google-read", ("read",), ref, "2027-11-28")
                for who, tool, ref in (
                    ("personal", "calendar_events", "google-rw-personal"),
                    ("personal", "drive_search", "google-read-personal-drive"),
                    ("bytalos", "calendar_events", "google-rw-bytalos"),
                )
            ],
        )  # the graph refresh job (Jim, Nov 30 2026: "Yes, create it"; Dec 27 2026, 11:20 PM CT: the sponsor workbook and
        # the Bytalos work calendar, read-only): these three reads, nothing else
        catalog = {
            (c["principal"], c["tool"], c["action"])
            for c in CATALOG["capabilities"]
            if c["tool"] in GOOGLE_TOOLS
            and not c["principal"].startswith("hermes-")
            and c["principal"] not in OWN_GOOGLE
        }
        self.assertEqual(
            catalog,
            {(p, t, "read" if t in GOOGLE_READS else "write") for p in GOOGLE_PRINCIPALS for t in GOOGLE_TOOLS},
        )
        self.assertEqual(
            sorted(c["principal"] for c in CATALOG["capabilities"] if c["tool"] == "send_to_jim"),
            sorted(
                [
                    "mac-claude-code",
                    "oracle-claude-code",
                    "openclaw",
                    "hermes-librarian",
                    *HERMES_ROLES,
                    "claude-chat",
                    "chatgpt-chat",
                    "honcho-alerts",
                    "muse-chat",
                    "duet-chat",
                    "codex",
                ]
            ),
        )

    def test_the_shipped_seed_lets_no_one_call_send_to_jim(self):
        """no client has the send_to_jim MCP server configured, so the Mac client resolves but is refused before any
        inbox row.
        """
        replies, receipts, client = call(tool_call(ok_item()), M.load())
        self.assertEqual(
            (reason(replies), client.rows, receipts[-1]["reason"]),
            ("denied_catalog_unknown_capability", [], "catalog_unknown_capability"),
        )

    def test_every_client_with_a_todoist_grant_has_the_todoist_policy_level(self):
        """A grant alone is not enough: the access policy must also give the client the todoist service (found live, Nov 28 2026, for Codex)."""
        raw = json.loads(M.FILE.read_text())
        keys = {c["id"]: c["policy_key"] for c in raw["clients"]}
        granted = {g["principal"] for g in raw["grants"] if g["tool"] in TODOIST_TOOLS}
        self.assertEqual(granted, set(TODOIST_CLIENTS))
        for principal in granted:
            self.assertEqual(raw["policy"]["agents"][keys[principal]].get("todoist"), "write", principal)

    def test_the_council_auditor_holds_eight_personal_read_grants_and_no_write_dispatch_or_capture(self):
        """(Jim, Dec 5 2026): the Buzz Auditor has its own principal, read only, Personal only, expiring Feb 25 2027; no write, no dispatch, no memory capture, no Notion search or source read."""
        access = M.load()
        mine = [g for g in access.grants if g.principal == "council-auditor"]
        self.assertEqual(
            {(g.tenant, g.tool, g.actions) for g in mine},
            {
                ("personal", tool, ("read",))
                for tool in (
                    "buzz_capabilities",
                    "memory_recall",
                    "ask_sources",
                    "graph_dependency_chain",
                    "graph_related",
                    "graph_requirements_for_ticket",
                    "jira_ticket",
                    "jira_open_work",
                )
            },
        )
        self.assertEqual({(g.expires.date().isoformat(), g.revoked) for g in mine}, {("2027-02-25", False)})
        client = next(c for c in access.clients if c["id"] == "council-auditor")
        self.assertEqual(M.identify(access, "http", {"credential": "council-auditor"})["id"], "council-auditor")
        for tool, action in (
            ("agent_dispatch", "write"),
            ("agent_cancel", "write"),
            ("memory_store", "write"),
            ("todoist_task_create", "write"),
            ("source_read", "read"),
            ("graph_dependency_chain", "write"),
        ):
            out = M.call(
                access,
                client,
                "personal",
                tool,
                action,
                "buzz",
                "buzz",
                lambda: "ran",
                lambda r: None,
                datetime(2026, 12, 6, tzinfo=timezone.utc),
            )
            self.assertFalse(out.executed, (tool, action))
        out = M.call(
            access,
            client,
            "bytalos",
            "memory_recall",
            "read",
            "buzz",
            "buzz",
            lambda: "ran",
            lambda r: None,
            datetime(2026, 12, 6, tzinfo=timezone.utc),
        )
        self.assertFalse(out.executed)

    def test_codex_holds_personal_recall_discovery_todoist_and_the_agent_tools_only_expiring_within_ninety_days(self):
        """Jim, Nov 27 2026: verified Codex, Personal recall only, up to 90 days; no store, ask, publish or Bytalos. Nov 28 2026: the nine Todoist operations added. Dec 2 2026: the seven agent tools."""
        access = M.load()
        mine = [g for g in access.grants if g.principal.startswith("codex")]
        self.assertEqual(
            {(g.principal, g.tenant, g.tool, g.actions) for g in mine},
            {
                ("codex", "personal", "buzz_capabilities", ("read",)),
                (
                    "codex",
                    "personal",
                    "buzz_read",
                    ("read",),
                ),  # the same read operations every other agent has, on its own identity
                ("codex", "personal", "memory_recall", ("read",)),
                ("codex", "personal", "buzz_publish", ("write",)),  # Codex's own Buzz identity
            }
            | {("codex", "personal", op, ("read",) if op in TODOIST_READS else ("write",)) for op in TODOIST_TOOLS}
            | {("codex", "personal", op, ("read",)) for op in (*GRAPH_TOOLS, *READ_PACK, *FIGMA_TOOLS)}
            | {
                ("codex", "personal", op, ("read",) if op in ORCH_READS else ("write",))
                for op in ORCH_READS + ("agent_dispatch", "agent_cancel", "agent_rename")
            }  # Jim, Dec 2 2026: "Read and dispatch" for the coding agents
            | {("codex", "personal", "chatgpt_trigger", ("write",))}  # Jim, Dec 6 2026: agents start ChatGPT
            | {("codex", "personal", "followup_threads", ("read",))}  # Jim, Dec 16 2026: Followup reads
            | {
                (
                    "codex",
                    "personal",
                    op,
                    ("read",)
                    if op in ("memory_ask", "notion_rows", "notion_block_parent", "source_read")
                    else ("write",),
                )
                for op in (
                    "memory_ask",
                    "memory_store",
                    "memory_correct",
                    "memory_revoke",
                    "notion_rows",
                    "notion_block_parent",
                    "source_read",
                    "send_to_jim",
                )
            },  # Jim, Dec 8 2026 7:32 PM CT: full parity with the ChatGPT connector, so Codex can drop it
        )
        self.assertEqual({g.expires.date().isoformat() for g in mine}, {"2027-02-25"})
        row = [c for c in access.credentials if c["id"] == "codex"][0]
        self.assertEqual((row["buzz_identity"], row.get("write", False), row["expires"]), ("codex", True, "2027-02-25"))

    def test_the_five_memory_tools_are_granted_to_the_registered_memory_clients_in_personal_only(self):
        """all governed agents share real non-sensitive Personal memory"""
        access = M.load()
        mine = [
            g
            for g in access.grants
            if g.purpose == "personal-memory"
            and g.principal not in ("jira-capture", "codex", "council-auditor", "graph-refresh")
        ]  # the capture client, Codex, Council Auditor and graph-refresh are pinned by their own tests
        self.assertEqual({(g.principal, g.tool) for g in mine}, {(p, t) for p in MEMORY_CLIENTS for t in MEMORY_TOOLS})
        self.assertEqual(len(mine), 60)
        self.assertEqual(
            {(g.tenant, g.account, g.expires.date().isoformat(), g.revoked) for g in mine},
            {("personal", "honcho", "2099-12-31", False)},
        )
        self.assertEqual(
            {(g.tool, g.actions) for g in mine},
            {
                ("memory_ask", ("read",)),
                ("memory_recall", ("read",)),
                ("memory_store", ("write",)),
                ("memory_correct", ("write",)),
                ("memory_revoke", ("write",)),
            },
        )
        self.assertEqual(
            {
                g.tool: g.purpose
                for g in access.grants
                if g.tool.startswith("memory_") and g.purpose == "personal-memory"
            },
            {t: "personal-memory" for t in MEMORY_TOOLS},
        )
        self.assertEqual(
            set(json.loads(M.FILE.read_text())["tool_purpose"][t] for t in MEMORY_TOOLS), {"personal-memory"}
        )
        self.assertEqual(
            [
                g
                for g in access.grants
                if g.tool.startswith("memory_") and (g.tenant != "personal" or g.principal.endswith("bytalos"))
            ],
            [],
        )  # no Bytalos or TGP memory grant of any kind
        rows = {
            (c["principal"], c["tool"])
            for c in CATALOG["capabilities"]
            if c["tool"].startswith("memory_") and c["principal"] not in ("jira-capture", "codex", "council-auditor")
        }
        rows = {row for row in rows if row[0] != "graph-refresh"}
        self.assertEqual(rows, {(p, t) for p in MEMORY_CLIENTS for t in MEMORY_TOOLS})
        synthetic = {
            (c["principal"], c["tool"])
            for c in CATALOG["capabilities"]
            if c["tool"].startswith("memory_")
            and c["status"] == "synthetic"
            and c["principal"] not in ("jira-capture", "codex", "council-auditor")
        }
        synthetic = {row for row in synthetic if row[0] != "graph-refresh"}
        self.assertEqual(
            synthetic,
            {(p, "memory_ask") for p in MEMORY_CLIENTS if p != "mac-claude-code"}
            | {(p, t) for p in ("duet-chat", "muse-chat", "claude-code-web", *HERMES_ROLES) for t in MEMORY_TOOLS},
        )

    def test_jira_capture_holds_exactly_revoke_in_personal_and_nothing_else(self):
        """no store, no correct (Jim, Nov 30 2026: memory never points to a Jira ticket), no recall, no ask, no Gmail, Drive, Buzz, source lookup or inbox"""
        access = M.load()
        mine = [g for g in access.grants if g.principal == "jira-capture"]
        self.assertEqual(
            {
                (g.tool, g.actions, g.tenant, g.account, g.purpose, g.expires.date().isoformat(), g.revoked)
                for g in mine
            },
            {(t, ("write",), "personal", "honcho", "personal-memory", "2027-02-22", False) for t in ("memory_revoke",)},
        )
        self.assertEqual(
            sorted(c["tool"] for c in CATALOG["capabilities"] if c["principal"] == "jira-capture"),
            ["memory_revoke"],
        )
        self.assertEqual(
            {c["status"] for c in CATALOG["capabilities"] if c["principal"] == "jira-capture"}, {"synthetic"}
        )  # until its first live call
        cred = next(c for c in access.credentials if c["id"] == "jira-capture")
        self.assertEqual((cred["buzz_identity"], cred.get("write", False), cred["revoked"]), (None, False, False))

    def test_muse_holds_its_personal_grants_plus_the_two_bytalos_drive_reads_and_no_gmail(self):
        """Buzz read and publish in life-os plus send_to_jim, Personal only, expiring Feb 22 2027."""
        access = M.load()
        mine = [g for g in access.grants if g.principal == "muse-chat"]
        self.assertEqual(
            sorted(g.tool for g in mine),
            sorted(
                [
                    "buzz_capabilities",
                    "buzz_publish",
                    "buzz_read",
                    "send_to_jim",
                    *MEMORY_TOOLS,
                    *GRAPH_TOOLS,
                    *READ_PACK,
                    "source_read",
                    "agent_native_report",
                    *("granola_search", "granola_read", "followup_threads"),
                    *BRAIN_TOOLS,
                ]
            ),
        )  # Granola and Followup reads (Jim, Dec 16 2026); the five memory tools for every client, the five graph questions and the Jira lookup and read-only source_read;
        # agent_native_report records Muse's own tools only (Jim, Dec 15 2026)
        self.assertEqual(
            {(g.tenant, g.expires.date().isoformat(), g.revoked) for g in mine if not g.tool.startswith("memory_")},
            {("personal", "2027-02-22", False)},
        )
        self.assertEqual(
            [c["facts"] for c in json.loads(M.FILE.read_text())["clients"] if c["id"] == "muse-chat"],
            [{"credential": "muse"}],
        )  # identified by its own bearer credential row only
        self.assertEqual(
            sorted((g.tenant, g.tool, g.credential_ref) for g in access.grants if g.principal == "muse-chat-bytalos"),
            [("bytalos", "brain_find", "buzz-scoped-member-key")]
            + [("bytalos", t, "google-read-bytalos-drive") for t in ("drive_read", "drive_search")],
        )  # Bytalos Drive reads (Jim, Dec 16 2026) and the V8 brain (Jim, Dec 29 2026)
        self.assertEqual(M.identify(access, "http", {"credential": "muse"})["id"], "muse-chat")
        with self.assertRaises(M.AccessError):  # an unknown client is refused
            M.identify(access, "http", {"credential": "muse2"})

    def test_the_brain_is_for_jims_three_chats_only_and_each_workspace_is_its_own_grant(self):
        """Jim, Dec 29 2026: Personal, Bytalos and TGP. The right to a workspace is `brain_find` there."""
        held = {(g.principal, g.tenant, g.tool) for g in M.load().grants if g.tool in BRAIN_TOOLS or g.tenant == "tgp"}
        chats = ("claude-chat", "chatgpt-chat", "muse-chat")
        self.assertEqual(
            held,
            {(c, "personal", t) for c in chats for t in BRAIN_TOOLS}
            | {(f"{c}-{t}", t, "brain_find") for c in chats for t in ("bytalos", "tgp")},
        )

    def test_chatgpt_holds_the_six_bytalos_reads_and_no_other_google(self):
        access = M.load()
        mine = [g for g in access.grants if g.principal.startswith("chatgpt-chat") and g.tool in GOOGLE_TOOLS]
        self.assertEqual(
            sorted((g.principal, g.tenant, g.tool, g.credential_ref, g.actions) for g in mine),
            sorted(
                ("chatgpt-chat-bytalos", "bytalos", t, google_credential("chatgpt-chat-bytalos", t), ("read",))
                for t in (
                    "gmail_search",
                    "gmail_read",
                    "drive_search",
                    "drive_read",
                    "calendar_list",
                    "calendar_events",
                )
            ),
        )  # Jim, Dec 15 2026 7:13 PM CT (Gmail, Drive) and 10:13 PM CT (Calendar): no Personal Google, no write

    def test_duet_holds_exactly_the_grants_claude_holds_under_its_own_client_and_nothing_wider(self):
        """the claude client's Buzz read and publish in Personal and Bytalos plus send_to_jim in Personal, expiring Feb
        22 2027
        """
        access = M.load()
        shape = lambda principal: sorted(
            (
                g.tenant,
                g.tool,
                g.purpose,
                tuple(g.actions),
                g.credential_ref,
                g.expires.date().isoformat(),
                g.revoked,
            )
            for g in access.grants
            if g.principal.startswith(principal)
            and g.tool
            not in ORCHESTRATOR_TOOLS
            + TODOIST_TOOLS
            + BRAIN_TOOLS
            + (GOOGLE_TOOLS + FIGMA_TOOLS + ("fidelity_read",))
            + (
                "source_read",
                "notion_rows",
                "agent_native",
                "notion_block_parent",
                "notion_write",
                "notion_search",
                "granola_search",
                "granola_read",
                "followup_threads",
            )
        )  # notion_write: not Duet; source_read: Jim granted it to Duet too (Dec 14 2026, 12:32 PM CT)
        self.assertEqual(shape("duet-chat"), shape("claude-chat"))  # the same rows, the same scope, no widening
        self.assertEqual(
            {g.principal for g in access.grants if g.tool == "followup_threads"},
            {*HERMES_ROLES, "hermes-librarian", "openclaw", "chatgpt-chat", "claude-chat", "muse-chat", "duet-chat"}
            | {"mac-claude-code", "oracle-claude-code", "claude-code-web", "codex"},
        )  # every assistant identity reads Followup threads (Jim, Dec 16 2026 1:28 PM CT)
        self.assertEqual(
            [g.id for g in access.grants if g.principal.startswith("duet-chat") and g.tool in GOOGLE_TOOLS],
            [f"g-duet-chat{b}-drive_{t}" for b in ("", "-bytalos") for t in ("search", "read")],
        )
        self.assertEqual(
            {g.principal for g in access.grants if g.tool in GOOGLE_TOOLS},
            {
                *GOOGLE_PRINCIPALS,
                "hermes-librarian",
                "hermes-librarian-bytalos",
                *HERMES_ROLES,
                *(r + "-bytalos" for r in HERMES_ROLES),  # Bytalos Gmail and Drive reads for Hermes (Jim, Dec 15 2026)
                "chatgpt-chat-bytalos",  # and for ChatGPT (Jim, Dec 15 2026 7:13 PM CT)
                "muse-chat-bytalos",  # Bytalos Drive reads for Muse (Jim, Dec 16 2026)
                *("duet-chat", "duet-chat-bytalos"),  # Drive reads for Duet (Jim, Dec 17 2026)
                "graph-refresh",
                "graph-refresh-bytalos",
            },
        )  # Google belongs to claude-chat, Duet (Drive reads only), the three local clients, and the graph refresh job (calendar_events only)
        self.assertEqual(
            sorted({g.tool for g in access.grants if g.principal.startswith("duet-chat")}),
            sorted(
                [
                    *("buzz_capabilities", "buzz_publish", "buzz_read"),
                    *("agent_dispatch", "agent_reply"),  # hands work to a coding agent (Jim, Dec 24 2026)
                    *MEMORY_TOOLS,
                    *GRAPH_TOOLS,
                    *READ_PACK,
                    "send_to_jim",
                    "source_read",
                    *("granola_search", "granola_read", "followup_threads", "drive_search", "drive_read"),
                ]
            ),
        )
        self.assertEqual(
            [c["facts"] for c in json.loads(M.FILE.read_text())["clients"] if c["id"] == "duet-chat"],
            [{"oauth_client": "duet"}],
        )
        self.assertEqual(M.identify(access, "http", {"oauth_client": "duet"})["id"], "duet-chat")
        self.assertEqual(
            M.identify(access, "http", {"oauth_client": "claude"})["id"], "claude-chat"
        )  # the existing clients are unchanged
        self.assertEqual(M.identify(access, "http", {"oauth_client": "chatgpt"})["id"], "chatgpt-chat")
        with self.assertRaises(M.AccessError):
            M.identify(access, "http", {"oauth_client": "duet2"})

    LIVE_877 = {
        **{
            p: {
                "buzz_capabilities",
                "buzz_read",
                "memory_store",
                "memory_recall",
                "memory_correct",
                "memory_revoke",
                "send_to_jim",
                "source_read",
            }
            for p in ("mac-claude-code", "oracle-claude-code", "openclaw", "claude-chat", "chatgpt-chat")
        },
        "hermes-librarian": {
            "buzz_capabilities",
            "buzz_read",
            "memory_store",
            "memory_recall",
            "memory_correct",
            "memory_revoke",
            "send_to_jim",
            "source_read",
            "gmail_search",
            "gmail_read",
            "drive_search",
            "drive_read",
        },
        "hermes-librarian-bytalos": {"gmail_search", "gmail_read", "drive_search", "drive_read"},
        "claude-chat-bytalos": {"buzz_read"},
    }
    LIVE_877["mac-claude-code"] |= {"memory_ask", "agent_lookup"}
    LIVE_877["oracle-claude-code"] |= {"agent_lookup"}
    LIVE_877["claude-chat"] |= {"buzz_publish"}
    LIVE_877["chatgpt-chat"] |= {"buzz_publish"}
    LIVE_877["claude-chat"].discard("source_read")  # granted Nov 30 2026, synthetic until a live call proves it
    LIVE_877["chatgpt-chat"].discard("source_read")

    def test_the_graph_refresh_job_holds_approved_personal_granola_reads_and_no_write_or_other_tenant(
        self,
    ):
        """The approved Personal Granola read is limited to graph-refresh and cannot write, dispatch or touch another tenant."""
        access = M.load()
        mine = [g for g in access.grants if g.principal == "graph-refresh"]
        self.assertEqual(
            sorted(
                (
                    g.tool,
                    g.actions,
                    g.tenant,
                    g.account,
                    g.purpose,
                    g.credential_ref,
                    g.expires.date().isoformat(),
                    g.revoked,
                )
                for g in mine
            ),
            [
                *(
                    (tool, ("read",), "personal", "personal", "governed-google-read", ref, "2027-11-28", False)
                    for tool, ref in (
                        ("calendar_events", "google-rw-personal"),
                        ("drive_search", "google-read-personal-drive"),
                    )
                ),
                (
                    "gmail_headers",
                    ("read",),
                    "personal",
                    "personal",
                    "governed-google-header-read",
                    "google-read-personal-gmail",
                    "2027-03-13",
                    False,
                ),
                (
                    "granola_read",
                    ("read",),
                    "personal",
                    "granola-read",
                    "granola-read",
                    "gran-helper-socket",
                    "2027-03-13",
                    False,
                ),
                (
                    "granola_search",
                    ("read",),
                    "personal",
                    "granola-read",
                    "granola-read",
                    "gran-helper-socket",
                    "2027-02-25",
                    False,
                ),
                (
                    "memory_recall",
                    ("read",),
                    "personal",
                    "honcho",
                    "personal-memory",
                    "honcho-memory-token",
                    "2027-03-13",
                    False,
                ),
            ],
        )
        self.assertEqual(
            sorted(c["tool"] for c in CATALOG["capabilities"] if c["principal"] == "graph-refresh"),
            ["calendar_events", "drive_search", "gmail_headers", "granola_read", "granola_search", "memory_recall"],
        )
        self.assertEqual(
            {
                c["tool"]: c["status"]
                for c in CATALOG["capabilities"]
                if c["principal"] == "graph-refresh" and c["tool"] in ("gmail_headers", "memory_recall")
            },
            {"gmail_headers": "synthetic", "memory_recall": "synthetic"},
        )
        self.assertEqual(
            {
                c["status"]
                for c in CATALOG["capabilities"]
                if c["principal"] == "graph-refresh" and c["tool"] == "granola_search"
            },
            {"synthetic"},
        )  # until its first live call
        cred = next(c for c in access.credentials if c["id"] == "graph-refresh")
        self.assertEqual((cred["buzz_identity"], cred.get("write", False), cred["revoked"]), (None, False, False))

    def test_only_the_catalog_rows_a_live_call_exercised_are_working_and_every_other_seeded_row_stays_synthetic(self):
        """every other governed row stays synthetic."""
        governed = [
            c
            for c in CATALOG["capabilities"]
            if c["as_of"] >= "2026-11-22" and c["provider"] in ("buzz", "google", "honcho", "notion")
        ]
        self.assertTrue(governed)
        live = {(c["principal"], c["tool"]) for c in governed if c["status"] == "working"}
        self.assertEqual(
            live,
            {
                (p, t)
                for p, tools in self.LIVE_877.items()
                for t in tools
                if any(c["principal"] == p and c["tool"] == t for c in governed)
            },
        )
        self.assertEqual({c["status"] for c in governed if (c["principal"], c["tool"]) not in live}, {"synthetic"})
        out = G.Outcome("allow", "ok", True)
        self.assertFalse(out.live_proven)
