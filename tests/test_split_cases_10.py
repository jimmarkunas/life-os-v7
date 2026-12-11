from tests.platform.test_mcp_access import *  # noqa: F403,F405
from tests.recruiters.test_recruiters import *  # noqa: F403,F405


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
                    "agent_rename",
                    "agent_reply",
                    "agent_session_status",
                    "agent_sessions",
                    "agent_status",
                    "buzz_capabilities",
                    "buzz_publish",
                    "buzz_read",
                    *GOOGLE_TOOLS,
                    "granola_read",
                    "granola_search",
                    *GRAPH_TOOLS,
                    "jira_open_work",
                    "jira_ticket",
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
                for p in GOOGLE_PRINCIPALS + ("hermes-librarian", "hermes-librarian-bytalos")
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
            len(writes), 24 + 8 * 3 + 8 * 6 + 3 + 10 * 6 + len(NOTION_WRITE_CLIENTS) + 3 * 3 + 3 + 1 + 4
        )  # four more for Codex (three memory writes and send_to_jim, Jim Dec 8 2026); one more for the web Claude Code slot (its publish); three orchestrator writes for each of the three coding-agent credentials (Jim, Dec 2 2026: "Read and dispatch"); one Notion write for each of three clients; three memory writes for each of eight clients; six Todoist writes for each of eight; two Claude Code publish grants and one for Codex; six Google writes for each of ten principals (the four clients and the Hermes librarian, each tenant)
        google = [g for g in access.grants if g.tool in GOOGLE_TOOLS]
        self.assertEqual(
            {
                (g.principal, g.tool, g.purpose, tuple(g.actions), g.credential_ref)
                for g in google
                if g.principal.startswith("hermes-")
            },
            {
                (p, tool, "governed-google-read", ("read",), google_credential(p, tool))
                for p in ("hermes-librarian", "hermes-librarian-bytalos")
                for tool in GOOGLE_READS
                if not tool.startswith("calendar_")
            }
            | {
                (
                    p,
                    tool,
                    "governed-google-read",
                    ("read",),
                    "google-rw-" + ("bytalos" if p.endswith("-bytalos") else "personal"),
                )
                for p in ("hermes-librarian", "hermes-librarian-bytalos")
                for tool in ("calendar_list", "calendar_events")
            }
            | {
                (p, tool, "governed-google-write", ("write",), google_credential(p, tool))
                for p in ("hermes-librarian", "hermes-librarian-bytalos")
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
                if not g.principal.startswith("hermes-") and g.principal != "graph-refresh"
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
                if g.principal == "graph-refresh"
            ],
            [
                (
                    "personal",
                    "personal",
                    "calendar_events",
                    "governed-google-read",
                    ("read",),
                    "google-rw-personal",
                    "2027-11-28",
                )
            ],
        )  # the graph refresh job (Jim, Nov 30 2026: "Yes, create it"): one read of the personal calendar's events, nothing else
        catalog = {
            (c["principal"], c["tool"], c["action"])
            for c in CATALOG["capabilities"]
            if c["tool"] in GOOGLE_TOOLS
            and not c["principal"].startswith("hermes-")
            and c["principal"] != "graph-refresh"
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
            | {("codex", "personal", op, ("read",)) for op in (*GRAPH_TOOLS, "jira_open_work", "jira_ticket")}
            | {
                ("codex", "personal", op, ("read",) if op in ORCH_READS else ("write",))
                for op in ORCH_READS + ("agent_dispatch", "agent_cancel", "agent_rename")
            }  # Jim, Dec 2 2026: "Read and dispatch" for the coding agents
            | {
                ("codex", "personal", "chatgpt_trigger", ("write",))
            }  # Jim, Dec 6 2026: agents start a ChatGPT agent conversation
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

    def test_the_five_memory_tools_are_granted_to_eight_clients_in_personal_only_with_the_personal_memory_purpose(self):
        """all governed agents share real non-sensitive Personal memory"""
        access = M.load()
        mine = [
            g
            for g in access.grants
            if g.purpose == "personal-memory" and g.principal not in ("jira-capture", "codex", "council-auditor")
        ]  # the capture client, Codex (recall only, 90 days) and the Council Auditor are pinned by their own tests
        self.assertEqual({(g.principal, g.tool) for g in mine}, {(p, t) for p in MEMORY_CLIENTS for t in MEMORY_TOOLS})
        self.assertEqual(len(mine), 40)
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
        self.assertEqual(rows, {(p, t) for p in MEMORY_CLIENTS for t in MEMORY_TOOLS})
        synthetic = {
            (c["principal"], c["tool"])
            for c in CATALOG["capabilities"]
            if c["tool"].startswith("memory_")
            and c["status"] == "synthetic"
            and c["principal"] not in ("jira-capture", "codex", "council-auditor")
        }
        self.assertEqual(
            synthetic,
            {(p, "memory_ask") for p in MEMORY_CLIENTS if p != "mac-claude-code"}
            | {(p, t) for p in ("duet-chat", "muse-chat") for t in MEMORY_TOOLS},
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

    def test_muse_holds_the_four_personal_grants_jim_approved_plus_the_five_memory_tools_and_nothing_on_gmail_drive_or_bytalos(
        self,
    ):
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
                    "jira_open_work",
                    "jira_ticket",
                ]
            ),
        )  # the five memory tools for every client, the five graph questions and the Jira lookup
        self.assertEqual(
            {(g.tenant, g.expires.date().isoformat(), g.revoked) for g in mine if not g.tool.startswith("memory_")},
            {("personal", "2027-02-22", False)},
        )
        self.assertEqual(
            [c["facts"] for c in json.loads(M.FILE.read_text())["clients"] if c["id"] == "muse-chat"],
            [{"credential": "muse"}],
        )  # identified by its own bearer credential row only
        self.assertEqual(M.identify(access, "http", {"credential": "muse"})["id"], "muse-chat")
        with self.assertRaises(M.AccessError):  # an unknown client is refused
            M.identify(access, "http", {"credential": "muse2"})

    def test_duet_holds_exactly_the_grants_claude_holds_under_its_own_client_and_nothing_wider(self):
        """the claude client's Buzz read and publish in Personal and Bytalos plus send_to_jim in Personal, expiring Feb
        22 2027
        """
        access = M.load()
        shape = (
            lambda principal: sorted(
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
                + GOOGLE_TOOLS
                + (
                    "source_read",
                    "notion_rows",
                    "notion_block_parent",
                    "notion_write",
                    "notion_search",
                    "granola_search",
                    "granola_read",
                )
            )
        )  # notion_write: not Duet; source_read: Jim granted it to claude-chat and chatgpt-chat only (Nov 30 2026), not Duet
        self.assertEqual(shape("duet-chat"), shape("claude-chat"))  # the same rows, the same scope, no widening
        self.assertEqual(
            [g.id for g in access.grants if g.principal.startswith("duet-chat") and g.tool in GOOGLE_TOOLS], []
        )
        self.assertEqual(
            {g.principal for g in access.grants if g.tool in GOOGLE_TOOLS},
            {*GOOGLE_PRINCIPALS, "hermes-librarian", "hermes-librarian-bytalos", "graph-refresh"},
        )  # Google belongs to claude-chat (not Duet), the three local clients, and the graph refresh job (calendar_events only)
        self.assertEqual(
            sorted({g.tool for g in access.grants if g.principal.startswith("duet-chat")}),
            sorted(
                [
                    "buzz_capabilities",
                    "buzz_publish",
                    "buzz_read",
                    *MEMORY_TOOLS,
                    *GRAPH_TOOLS,
                    "jira_open_work",
                    "jira_ticket",
                    "send_to_jim",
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

    def test_the_graph_refresh_job_holds_one_personal_granola_search_read_and_no_granola_read_write_or_other_tenant(
        self,
    ):
        """(Jim, Dec 5 2026: "I approve") the existing graph-refresh principal reads the personal calendar and now also searches Granola (meeting id, start, title, count) so a calendar Meeting can point at its Granola record; it cannot read a meeting's text, write, dispatch or touch another tenant"""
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
                (
                    "calendar_events",
                    ("read",),
                    "personal",
                    "personal",
                    "governed-google-read",
                    "google-rw-personal",
                    "2027-11-28",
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
            ],
        )
        self.assertEqual(
            sorted(c["tool"] for c in CATALOG["capabilities"] if c["principal"] == "graph-refresh"),
            ["calendar_events", "granola_search"],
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


class StageTests(unittest.TestCase):
    def test_dry_run_writes_nothing_and_counts_only(self):
        notion = FakeRecruiters()
        counts = run([signed()], notion)
        self.assertEqual((counts["would_create"], counts["created"], notion.writes), (1, 0, []))
        self.assertEqual((counts["direct_human"], counts["needs_review"]), (1, 0))
        self.assertNotIn("Pat", json.dumps(counts))

    def test_live_creates_one_row_with_read_back_and_replay_does_not_duplicate(self):
        notion = FakeRecruiters()
        counts = run([signed()], notion, live=True)
        self.assertEqual((counts["created"], counts["failed"], len(notion.pages)), (1, 0, 1))
        row = store.read(notion.pages[0])
        self.assertEqual(
            (
                row["person"],
                row["company"],
                row["week_ending"],
                row["done"],
                row["active"],
                row["needs_review"],
                row["what"],
                row["medium"],
            ),
            ("Pat Example", "Acme Staffing", "2026-10-11", False, True, True, row["what"], "Email"),
        )
        self.assertTrue(row["what"].startswith("Reply to their message"))  # never blank
        self.assertEqual(
            row["first_contact"], row["last_contact"]
        )  # set once, from the message the row is created from
        again = run([signed()], notion, live=True)
        self.assertEqual((again["created"], again["existing"], len(notion.pages)), (0, 1, 1))

    def test_a_later_message_updates_last_contact_not_a_duplicate(self):
        notion = FakeRecruiters(
            [
                page(
                    "Pat Example",
                    "Acme Staffing",
                    role="Data Engineer",
                    last="2026-10-06T15:00:00+00:00",
                    what="wants a call",
                    review=False,
                )
            ]
        )
        counts = run([signed(received="2026-10-08T09:00:00+00:00")], notion, live=True)
        self.assertEqual((counts["updated"], counts["created"], len(notion.pages)), (1, 0, 1))
        row = store.read(notion.pages[0])
        self.assertEqual(
            (row["last_contact"], row["what"], row["done"]), ("2026-10-08T09:00:00+00:00", "wants a call", False)
        )
        self.assertEqual(row["first_contact"], "")
        self.assertTrue(all("First Contact" not in props for _, props in notion.writes))

    def test_an_older_message_changes_nothing(self):
        notion = FakeRecruiters(
            [page("Pat Example", "Acme Staffing", role="Data Engineer", last="2026-10-09T15:00:00+00:00")]
        )
        counts = run([signed(received="2026-10-07T09:00:00+00:00")], notion, live=True)
        self.assertEqual((counts["existing"], notion.writes), (1, []))

    def test_a_later_week_creates_a_new_row(self):
        notion = FakeRecruiters(
            [
                page(
                    "Pat Example",
                    "Acme Staffing",
                    role="Data Engineer",
                    week="2026-10-04",
                    last="2026-09-30T15:00:00+00:00",
                )
            ]
        )
        counts = run([signed()], notion, live=True)
        self.assertEqual((counts["created"], len(notion.pages)), (1, 2))

    def test_done_is_preserved_and_never_reopened(self):
        notion = FakeRecruiters(
            [
                page(
                    "Pat Example",
                    "Acme Staffing",
                    role="Data Engineer",
                    done=True,
                    active=False,
                    what="Jim called back",
                )
            ]
        )
        counts = run([signed(received="2026-10-08T09:00:00+00:00")], notion, live=True)
        self.assertEqual((counts["done_kept"], counts["updated"], counts["created"], notion.writes), (1, 0, 0, []))
        row = store.read(notion.pages[0])
        self.assertEqual((row["done"], row["active"], row["what"]), (True, False, "Jim called back"))

    def test_a_blank_what_they_want_is_filled_from_a_clear_request_and_a_human_value_stays(self):
        body = (
            SIGNED.replace("for a client.", "on behalf of Initech, who is hiring.")
            + "\nWould you be open to a quick call this week?\n"
        )
        notion = FakeRecruiters(
            [page("Pat Example", "Acme Staffing", role="Data Engineer", client="Human Client", what="x")]
        )
        counts = run([mail(body=body, received="2026-10-08T09:00:00+00:00")], notion, live=True)
        row = store.read(notion.pages[0])
        self.assertEqual((counts["updated"], row["client"], row["what"]), (1, "Human Client", "x"))
        self.assertTrue(all("What they want" not in props for _, props in notion.writes))
        blank = FakeRecruiters([page("Pat Example", "Acme Staffing", role="Data Engineer", what="")])
        run([mail(body=body, received="2026-10-08T09:00:00+00:00")], blank, live=True)
        self.assertEqual(store.read(blank.pages[0])["what"], "Schedule a call about Data Engineer opportunity.")

    def test_duplicate_notion_rows_fail_closed(self):
        notion = FakeRecruiters(
            [
                page("Pat Example", "Acme Staffing", role="Data Engineer", pid="a"),
                page("pat example", "acme staffing", role="data engineer", pid="b"),
            ]
        )
        counts = run([signed()], notion, live=True)
        self.assertEqual((counts["ambiguous"], counts["created"], counts["updated"], notion.writes), (1, 0, 0, []))

    def test_a_create_without_authoritative_read_back_is_a_failure(self):
        notion = FakeRecruiters(drop_writes=True)
        counts = failed_run(lambda: run([signed()], notion, live=True))
        self.assertEqual((counts["created"], counts["failed"]), (0, 1))

    def test_a_notion_query_failure_creates_nothing(self):
        notion = FakeRecruiters(fail_query=True)
        with self.assertRaises(store.RecruitersError):
            run([signed()], notion, live=True)
        self.assertEqual(notion.writes, [])

    def test_unknown_schema_means_no_mutation(self):
        notion = FakeRecruiters()
        notion.call = lambda method, path, body=None: {"properties": {"Recruiter": {"type": "title"}}}
        with self.assertRaises(store.RecruitersError):
            run([signed()], notion, live=True)
        self.assertEqual(notion.writes, [])

    def test_missing_secrets_still_reports_a_dry_run_and_refuses_live(self):
        counts = stage.run(
            0, False, environ={}, gmail=ReadOnlyGmail([signed()]), outlook_accounts=[], now=NOW, chores=False
        )
        self.assertEqual((counts["notion"], counts["direct_human"], counts["would_create"]), ("unavailable", 1, 0))
        with self.assertRaises(store.RecruitersError):
            stage.run(0, True, environ={}, gmail=ReadOnlyGmail([signed()]), outlook_accounts=[], now=NOW, chores=False)

    def test_an_incomplete_source_is_degraded_and_nothing_is_written(self):
        notion = FakeRecruiters()
        broken = ReadOnlyGmail([signed()])
        broken.list_ids_complete = lambda *a, **k: (_ for _ in ()).throw(
            platform_mail.GmailError("GMAIL_LISTING_INCOMPLETE")
        )
        with (
            self.assertRaises(store.RecruitersError),
            contextlib.redirect_stdout(io.StringIO()),
        ):  # the degraded run prints its counts line
            stage.run(0, True, environ={}, gmail=broken, outlook_accounts=[], notion=notion, now=NOW, chores=False)
        self.assertEqual(notion.writes, [])

    def test_gmail_and_outlook_are_both_read_without_mutation_and_spam_is_included(self):
        outlook = ReadOnlyOutlook(
            inbox=[
                {
                    "id": "o1",
                    "receivedDateTime": "2026-10-07T15:00:00Z",
                    "from": {"emailAddress": {"name": "Lee Outlook", "address": "lee@example.com"}},
                    "subject": "Opportunity",
                    "body": {"content": SIGNED.replace("Pat Example", "Lee Outlook")},
                    "webLink": "https://mail.example.com/o/1",
                    "internetMessageHeaders": [],
                }
            ],
            junk=[],
        )
        gmail = ReadOnlyGmail([signed(folder="JUNK")])
        notion = FakeRecruiters()
        counts = stage.run(
            0, True, environ={}, gmail=gmail, outlook_accounts=[("work", outlook)], notion=notion, now=NOW, chores=False
        )
        self.assertEqual((counts["messages"], counts["created"], counts["outlook_accounts"]), (2, 2, 1))
        self.assertTrue(gmail.calls[0][1])  # spam listed
        self.assertEqual(outlook.calls, ["inbox", "junkemail"])

    def test_needs_review_rows_are_flagged_on_the_existing_property(self):
        notion = FakeRecruiters()
        run([mail(body="Hi,\n\nI'm a recruiter. Interested?\n\nPat\n")], notion, live=True)
        self.assertEqual(
            [(store.read(p)["person"], store.read(p)["company"], store.read(p)["needs_review"]) for p in notion.pages],
            [("Pat Example", "", True)],
        )  # no company in the source: review, never a guess


class EnrichmentTests(unittest.TestCase):
    """an existing row made from THIS message that only lacks company / role / request is enriched under the same page"""

    SRC = "https://mail.google.com/mail/u/0/#all/t1"
    OTHER = "https://mail.google.com/mail/u/0/#all/t-earlier"

    def test_a_blank_row_from_the_same_message_is_enriched_in_place_and_a_replay_changes_nothing(self):
        notion = FakeRecruiters(
            [page("Riley Sample", pid="page-riley", last="2026-10-07T15:00:00+00:00", review=True, url=self.SRC)]
        )
        counts = run([opportunity(received="2026-10-07T15:00:00+00:00")], notion, live=True)
        self.assertEqual((counts["updated"], counts["created"], counts["failed"], len(notion.pages)), (1, 0, 0, 1))
        row = store.read(notion.pages[0])
        self.assertEqual(
            (
                row["page_id"],
                row["company"],
                row["role"],
                row["what"],
                row["done"],
                row["active"],
                row["needs_review"],
                row["source_url"],
            ),
            ("page-riley", "NW", "Technical Project Manager", WANT, False, True, True, self.SRC),
        )  # Needs review is the human's to clear
        self.assertEqual(sorted(notion.writes[0][1]), ["Company", "Role", "What they want"])
        again = run([opportunity(received="2026-10-07T15:00:00+00:00")], notion, live=True)
        self.assertEqual(
            (again["updated"], again["created"], again["existing"], len(notion.writes), len(notion.pages)),
            (0, 0, 1, 1, 1),
        )

    def test_another_message_from_the_same_recruiter_and_week_is_never_merged_into_the_row(self):
        earlier = page("Riley Sample", pid="earlier", url=self.OTHER, last="2026-10-06T10:00:00+00:00", review=True)
        notion = FakeRecruiters([earlier])
        counts = run([opportunity(received="2026-10-07T15:00:00+00:00")], notion, live=True)
        self.assertEqual((counts["created"], counts["updated"], counts["existing"], len(notion.pages)), (1, 0, 0, 2))
        original = store.read(notion.pages[0])
        self.assertEqual(
            (
                original["page_id"],
                original["company"],
                original["role"],
                original["what"],
                original["source_url"],
                original["last_contact"],
            ),
            ("earlier", "", "", "", self.OTHER, "2026-10-06T10:00:00+00:00"),
        )  # untouched, original link kept
        self.assertEqual([kind for kind, _ in notion.writes], ["create"])
        created = store.read(notion.pages[1])
        self.assertEqual(
            (created["company"], created["role"], created["source_url"]), ("NW", "Technical Project Manager", self.SRC)
        )

    def test_a_missing_source_link_on_either_side_never_enriches(self):
        candidate = {
            "week_ending": "2026-10-11",
            "person": "Riley Sample",
            "company": "NW",
            "role": "Technical Project Manager",
            "client": "",
            "medium": "Email",
            "what": WANT,
            "last_contact": "2026-10-07T15:00:00+00:00",
            "source_url": self.SRC,
            "needs_review": False,
        }
        for row_url, cand_url in ((None, self.SRC), (self.SRC, ""), (None, "")):
            rows = [store.read(page("Riley Sample", pid="p", url=row_url))]
            self.assertEqual(store.plan(rows, {**candidate, "source_url": cand_url})[0], "create", (row_url, cand_url))
        notion = FakeRecruiters([page("Riley Sample", pid="p", url=None)])
        counts = run([opportunity()], notion, live=True)
        self.assertEqual(
            (counts["created"], counts["updated"], len(notion.pages), store.read(notion.pages[0])["company"]),
            (1, 0, 2, ""),
        )

    def test_a_stored_role_and_a_blank_candidate_role_from_the_same_message_never_create(self):
        candidate = {
            "week_ending": "2026-10-11",
            "person": "Riley Sample",
            "company": "NW",
            "role": "",
            "client": "",
            "medium": "Email",
            "what": "",
            "last_contact": "2026-10-07T15:00:00+00:00",
            "source_url": self.SRC,
            "needs_review": False,
        }
        stored = page("Riley Sample", company="NW", role="Senior Product Manager", what="Reply", url=self.SRC, pid="p")
        self.assertEqual(store.plan([store.read(stored)], candidate)[0], "existing")
        no_link = {**candidate, "source_url": ""}  # no Source URL: the key stays the fallback, as before
        self.assertEqual(store.plan([store.read(stored)], no_link)[0], "create")
        other_link = {**candidate, "source_url": self.OTHER, "role": "Senior Product Manager"}
        self.assertEqual(store.plan([store.read(stored)], other_link)[0], "existing")  # same key, other link
        notion = FakeRecruiters([stored])
        for day in range(3):  # three daily scans of the same email
            counts = run([opportunity(received="2026-10-07T15:00:00+00:00")], notion, live=True)
            self.assertEqual((counts["created"], counts["failed"], len(notion.pages)), (0, 0, 1), day)

    def test_the_source_url_match_finds_the_row_in_any_week_and_never_reopens_done(self):
        week_earlier = page(
            "Riley Sample", role="Senior Product Manager", week="2026-10-04", what="Reply", url=self.SRC
        )
        notion = FakeRecruiters([week_earlier])
        counts = run([opportunity(received="2026-10-07T15:00:00+00:00")], notion, live=True)
        self.assertEqual((counts["created"], counts["failed"], len(notion.pages)), (0, 0, 1))
        done = FakeRecruiters(
            [
                page(
                    "Riley Sample",
                    role="Senior Product Manager",
                    week="2026-10-04",
                    done=True,
                    active=False,
                    url=self.SRC,
                )
            ]
        )
        counts = run([opportunity(received="2026-10-07T15:00:00+00:00")], done, live=True)
        self.assertEqual((counts["done_kept"], counts["created"], done.writes), (1, 0, []))

    def test_a_nonblank_what_they_want_company_or_role_is_never_replaced(self):
        notion = FakeRecruiters(
            [page("Riley Sample", company="NW", role="", what="Jim: call back Friday", pid="p", url=self.SRC)]
        )
        run([opportunity()], notion, live=True)
        row = store.read(notion.pages[0])
        self.assertEqual(
            (row["company"], row["role"], row["what"]), ("NW", "Technical Project Manager", "Jim: call back Friday")
        )
        self.assertEqual(sorted(notion.writes[0][1]), ["Role"])
        different = FakeRecruiters([page("Riley Sample", company="Other Corp", role="", pid="q", url=self.SRC)])
        counts = run([opportunity()], different, live=True)
        self.assertEqual(
            (counts["created"], counts["updated"], len(different.pages)), (0, 1, 1)
        )  # the same message is the same row: a stored company is never replaced, and nothing is created
        self.assertEqual(store.read(different.pages[0])["company"], "Other Corp")

    def test_an_existing_row_under_the_corrected_key_wins_over_a_blank_row(self):
        notion = FakeRecruiters(
            [
                page("Riley Sample", pid="blank", url=self.SRC),
                page(
                    "Riley Sample",
                    "NW",
                    "Technical Project Manager",
                    what=WANT,
                    pid="full",
                    last="2026-10-12T15:00:00+00:00",
                    url=self.SRC,
                ),
            ]
        )
        counts = run([opportunity(received="2026-10-07T15:00:00+00:00")], notion, live=True)
        self.assertEqual((counts["existing"], counts["updated"], counts["created"], notion.writes), (1, 0, 0, []))

    def test_two_competing_matches_for_the_same_message_are_ambiguous_and_unchanged(self):
        notion = FakeRecruiters(
            [
                page("Riley Sample", pid="a", url=self.SRC),
                page("Riley Sample", role="Other", pid="b", url=self.SRC),
                page("riley sample", pid="c", url=self.SRC),
            ]
        )
        before = [store.read(p) for p in notion.pages]
        counts = run([opportunity()], notion, live=True)
        self.assertEqual((counts["ambiguous"], counts["created"], counts["updated"], notion.writes), (1, 0, 0, []))
        self.assertEqual([store.read(p) for p in notion.pages], before)
        mixed = FakeRecruiters(
            [page("Riley Sample", pid="a", url=self.SRC), page("Riley Sample", pid="b", url=self.OTHER)]
        )
        counts = run([opportunity()], mixed, live=True)
        self.assertEqual(
            (
                counts["updated"],
                counts["ambiguous"],
                store.read(mixed.pages[0])["company"],
                store.read(mixed.pages[1])["company"],
            ),
            (1, 0, "NW", ""),
        )

    def test_a_done_row_from_the_same_message_is_kept_and_a_done_row_from_another_is_not_touched(self):
        notion = FakeRecruiters([page("Riley Sample", done=True, active=False, pid="done", url=self.SRC)])
        counts = run([opportunity()], notion, live=True)
        self.assertEqual(
            (counts["done_kept"], counts["created"], counts["updated"], notion.writes, len(notion.pages)),
            (1, 0, 0, [], 1),
        )
        other = FakeRecruiters(
            [page("Riley Sample", done=True, active=False, what="Jim called", pid="done2", url=self.OTHER)]
        )
        counts = run([opportunity()], other, live=True)
        row = store.read(other.pages[0])
        self.assertEqual(
            (
                counts["done_kept"],
                counts["created"],
                len(other.pages),
                row["done"],
                row["what"],
                row["company"],
                row["source_url"],
            ),
            (0, 1, 2, True, "Jim called", "", self.OTHER),
        )

    def test_a_new_row_carries_the_request_and_is_read_back(self):
        notion = FakeRecruiters()
        counts = run([opportunity()], notion, live=True)
        row = store.read(notion.pages[0])
        self.assertEqual(
            (counts["created"], counts["failed"], row["company"], row["role"], row["what"], row["needs_review"]),
            (1, 0, "NW", "Technical Project Manager", WANT, False),
        )
        self.assertEqual(run([opportunity()], notion, live=True)["existing"], 1)

    def test_a_write_that_does_not_read_back_is_a_failure_and_changes_no_state(self):
        notion = FakeRecruiters([page("Riley Sample", pid="p", url=self.SRC)], drop_writes=True)
        counts = failed_run(lambda: run([opportunity()], notion, live=True))
        self.assertEqual((counts["updated"], counts["failed"]), (0, 1))


class ActionStateTests(unittest.TestCase):
    """Needs Action on a new contact or a new reply, a follow-up two business days after Waiting, and Needs Action again
    when it comes due.
    """

    ROW = dict(person="Pat Example", company="Acme Staffing", role="Data Engineer", last="2026-10-06T15:00:00+00:00")

    def test_a_new_contact_starts_needs_action_and_is_read_back(self):
        notion = FakeRecruiters()
        run([signed()], notion, live=True)
        self.assertEqual(store.read(notion.pages[0])["action"], "Needs Action")

    def test_a_new_reply_reopens_waiting_and_blank_but_never_completed_dismissed_or_done(self):
        for before in ("Waiting", None, "Needs Action"):
            with self.subTest(before=before):
                notion = FakeRecruiters(
                    [page(**self.ROW, action=before, follow_up="2026-10-20" if before == "Waiting" else None)]
                )
                counts = run([signed(received="2026-10-08T09:00:00+00:00")], notion, live=True)
                row = store.read(notion.pages[0])
                self.assertEqual((counts["updated"], counts["failed"], row["action"]), (1, 0, "Needs Action"))
                if before == "Waiting":
                    self.assertEqual(row["follow_up"], "2026-10-20")  # the human's date is kept
        for before in ("Completed", "Dismissed"):  # history: zero writes and the full row unchanged
            with self.subTest(before=before):
                notion = FakeRecruiters([page(**self.ROW, action=before)])  # newer message
                prior = store.read(notion.pages[0])
                counts = run([signed(received="2026-10-08T09:00:00+00:00")], notion, live=True)
                self.assertEqual((counts["updated"], counts["created"], counts["failed"], notion.writes), (0, 0, 0, []))
                self.assertEqual(store.read(notion.pages[0]), prior)
        notion = FakeRecruiters([page(**self.ROW, done=True, active=False, action="Waiting", follow_up="2026-10-01")])
        counts = run([signed(received="2026-10-08T09:00:00+00:00")], notion, live=True)
        self.assertEqual((counts["done_kept"], notion.writes), (1, []))

    def test_an_older_message_does_not_reopen(self):
        notion = FakeRecruiters(
            [page(**dict(self.ROW, last="2026-10-09T15:00:00+00:00"), action="Waiting", follow_up="2026-10-20")]
        )
        run([signed(received="2026-10-07T09:00:00+00:00")], notion, live=True)
        self.assertEqual((store.read(notion.pages[0])["action"], notion.writes), ("Waiting", []))

    def test_waiting_without_a_date_gets_two_business_days_and_replay_is_stable(self):
        notion = FakeRecruiters([page(**self.ROW, action="Waiting")])
        counts = run([], notion, live=True)
        row = store.read(notion.pages[0])
        self.assertEqual(
            (counts["waiting"], counts["scheduled"], counts["failed"], row["action"], row["follow_up"]),
            (1, 1, 0, "Waiting", "2026-10-12"),
        )
        again = run([], notion, live=True)
        self.assertEqual((again["scheduled"], again["reopened_due"], len(notion.writes)), (0, 0, 1))

    def test_a_due_follow_up_returns_to_needs_action_and_a_future_one_waits(self):
        notion = FakeRecruiters(
            [
                page(**self.ROW, action="Waiting", follow_up="2026-10-08", pid="due"),
                page(**dict(self.ROW, person="Sam Sample"), action="Waiting", follow_up="2026-10-09", pid="later"),
            ]
        )
        counts = run([], notion, live=True)
        rows = {p["id"]: store.read(p) for p in notion.pages}
        self.assertEqual(
            (counts["reopened_due"], rows["due"]["action"], rows["due"]["follow_up"], rows["later"]["action"]),
            (1, "Needs Action", "2026-10-08", "Waiting"),
        )

    def test_an_inactive_waiting_row_is_never_scheduled_or_reopened(self):
        notion = FakeRecruiters(
            [
                page(**self.ROW, active=False, action="Waiting", pid="blank"),
                page(
                    **dict(self.ROW, person="Sam Sample"),
                    active=False,
                    action="Waiting",
                    follow_up="2026-10-01",
                    pid="due",
                ),
            ]
        )
        prior = [store.read(p) for p in notion.pages]
        counts = run([], notion, live=True)
        self.assertEqual(
            (counts["waiting"], counts["would_schedule"], counts["would_reopen_due"], notion.writes), (2, 0, 0, [])
        )
        self.assertEqual([store.read(p) for p in notion.pages], prior)

    def test_dry_run_counts_follow_ups_and_writes_nothing(self):
        notion = FakeRecruiters(
            [
                page(**self.ROW, action="Waiting"),
                page(**dict(self.ROW, person="Sam Sample"), action="Waiting", follow_up="2026-10-01"),
            ]
        )
        counts = run([], notion)
        self.assertEqual((counts["would_schedule"], counts["would_reopen_due"], notion.writes), (1, 1, []))

    def test_a_lost_follow_up_write_is_a_failure(self):
        notion = FakeRecruiters([page(**self.ROW, action="Waiting")], drop_writes=True)
        counts = failed_run(lambda: run([], notion, live=True))
        self.assertEqual((counts["scheduled"], counts["failed"]), (0, 1))

    def test_business_days_skip_the_weekend(self):
        from datetime import date

        self.assertEqual(store.add_business_days(date(2026, 10, 8), 2), date(2026, 10, 12))  # Thu -> Mon
        self.assertEqual(store.add_business_days(date(2026, 10, 10), 2), date(2026, 10, 13))  # Sat -> Tue
