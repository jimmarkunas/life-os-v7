"""client identity is derived from trusted facts only, every refusal reason reaches a real handler, two clients on one
host cannot impersonate one.
"""

import ast
import io
import json
import pathlib
import re
import tempfile
from pathlib import Path
import unittest
from datetime import datetime, timezone
from unittest import mock

from lifeos.inbox import send_to_jim
from lifeos.platform.gate import authorization_gate as G
from lifeos.platform.gate import mcp_access as M
from tests.inbox.test_agent_inbox import FakeClient
from tests.inbox.test_agent_inbox import ok_item as inbox_item
from tests.platform.mcp_access_fixture import CATALOG, DOC, NOW, build, open_access

ROOT = pathlib.Path(__file__).resolve().parents[2]
MAC = {"os_user": "jimmarkunas"}


def ok_item(**over):
    """send_to_jim derives From from the authenticated client row, so a valid item names that client (the Mac client
    here) or omits From.
    """
    return inbox_item(**{"from": "claude-code-mac", **over})


def call(lines, access, facts=MAC, client=None, environ=None, now=NOW):
    out, receipts, client = io.StringIO(), [], client or FakeClient()
    with mock.patch("sys.stdout", out):
        send_to_jim.serve(
            lines, environ=environ, client=client, access=access, facts=facts, audit=receipts.append, now=now
        )
    return [json.loads(x) for x in out.getvalue().splitlines()], receipts, client


def tool_call(arguments, name="send_to_jim"):
    return [
        json.dumps(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
        )
    ]


def reason(replies):
    return json.loads(replies[0]["result"]["content"][0]["text"]).get("reason")


ORCH_READS = ("agent_status", "agent_messages", "agent_sessions", "agent_session_status", "agent_reply")


class _GraphRefreshScope(unittest.TestCase):
    ACCESS = M.load()

    def test_graph_refresh_holds_only_its_approved_personal_source_reads(self):
        grants = [g for g in self.ACCESS.grants if g.principal == "graph-refresh"]
        self.assertEqual(
            {g.tool for g in grants},
            {"calendar_events", "drive_search", "granola_search", "granola_read", "gmail_headers", "memory_recall"},
        )
        # Jim, Dec 27 2026, 11:20 PM CT: the loader may also read the sponsor workbook (Drive search, never a file read) and
        # the Bytalos work calendar, read-only. Nothing else in Bytalos.
        work = [g for g in self.ACCESS.grants if g.principal == "graph-refresh-bytalos"]
        self.assertEqual(
            [(g.tool, g.tenant, g.account, g.actions, g.credential_ref) for g in work],
            [("calendar_events", "bytalos", "bytalos", ("read",), "google-rw-bytalos")],
        )
        added = {g.tool: g for g in grants if g.tool in {"gmail_headers", "memory_recall"}}
        self.assertEqual(
            (
                added["gmail_headers"].id,
                added["gmail_headers"].tenant,
                added["gmail_headers"].account,
                added["gmail_headers"].actions,
            ),
            ("g-graph-refresh-personal-gmail_headers", "personal", "personal", ("read",)),
        )
        self.assertEqual(
            (
                added["memory_recall"].id,
                added["memory_recall"].tenant,
                added["memory_recall"].account,
                added["memory_recall"].actions,
            ),
            ("g-graph-refresh-personal-memory_recall", "personal", "honcho", ("read",)),
        )
        levels = self.ACCESS.policy["agents"]["9a4acf44b1a911bda415c59376d6bed1c07ab3580f6f9d21f60d3d168a48a6a5"]
        self.assertEqual((levels["buzz"], levels["honcho"]), ("read", "read"))


class _Identity(unittest.TestCase):
    ACCESS = build()

    def test_a_trusted_fact_names_one_client_and_nothing_else_does(self):
        self.assertEqual(M.identify(self.ACCESS, "http", {"oauth_client": "claude"})["id"], "claude-chat")
        self.assertEqual(M.identify(self.ACCESS, "http", {"oauth_client": "chatgpt"})["id"], "chatgpt-chat")
        self.assertEqual(M.identify(self.ACCESS, "stdio", MAC)["id"], "claude-code-mac")
        for transport, facts in (
            ("http", {"oauth_client": "other"}),
            ("http", {}),
            ("stdio", {"os_user": "someone"}),
            ("stdio", {"oauth_client": "claude"}),
            ("http", {"os_user": "jimmarkunas"}),
        ):
            with self.assertRaises(M.AccessError) as caught:
                M.identify(self.ACCESS, transport, facts)
            self.assertEqual(str(caught.exception), "identity_unknown")

    def test_two_clients_that_share_every_fact_are_ambiguous_and_refused(self):
        clients = [
            {"id": "oracle-claude-code", "transport": "stdio", "facts": {"os_user": "ubuntu"}, "policy_key": "a" * 64},
            {"id": "hermes-default", "transport": "stdio", "facts": {"os_user": "ubuntu"}, "policy_key": "b" * 64},
        ]
        access = build(clients=DOC["clients"] + clients)
        with self.assertRaises(M.AccessError) as caught:
            M.identify(access, "stdio", {"os_user": "ubuntu"})
        self.assertEqual(str(caught.exception), "identity_ambiguous")

    def test_the_principal_belongs_to_one_tenant_and_an_unknown_tenant_is_refused(self):
        client = M.identify(self.ACCESS, "http", {"oauth_client": "claude"})
        self.assertEqual(
            (M.principal_id(client, "personal"), M.principal_id(client, "bytalos")),
            ("claude-chat", "claude-chat-bytalos"),
        )
        with self.assertRaises(M.AccessError):
            M.principal_id(client, "elsewhere")

    def test_an_unreadable_or_secret_bearing_file_is_never_a_partial_answer(self):
        for text in (
            "not json",
            "{}",
            json.dumps({**DOC, "version": 2}),
            json.dumps({**DOC, "clients": [{"id": "x", "transport": "stdio", "facts": {}, "policy_key": "c" * 64}]}),
            json.dumps({**DOC, "grants": [{**DOC["grants"][0], "credential_ref": "token=" + "A" * 24}]}),
        ):
            with self.assertRaises(M.AccessError) as caught:
                M.load(text, json.dumps(CATALOG))
            self.assertEqual(str(caught.exception), "governance_unavailable")
        with self.assertRaises(M.AccessError):
            M.load(json.dumps(DOC), "not json")


class _SendToJim(unittest.TestCase):
    """The stdio server, through its real serve loop: the client is the OS user, never an argument, the sender field or
    the environment.
    """

    def test_a_granted_call_runs_and_the_receipt_names_tenant_and_purpose(self):
        replies, receipts, client = call(tool_call(ok_item()), build())
        self.assertFalse(replies[0]["result"]["isError"])
        self.assertEqual(len(client.rows), 1)
        allow = receipts[0]
        self.assertEqual(
            (
                allow["outcome"],
                allow["tenant"],
                allow["tool"],
                allow["purpose"],
                allow["action"],
                allow["principal_fp"],
            ),
            ("allow", "personal", "send_to_jim", "agent-inbox", "write", G.fingerprint("claude-code-mac")),
        )

    def test_every_refusal_reason_stops_before_the_inbox_row(self):
        def edit(**patch):
            return build(grants=lambda seeded: [{**g, **patch} if g["tool"] == "send_to_jim" else g for g in seeded])

        cases = (
            ("grant_revoked", edit(revoked=True), ok_item()),
            ("grant_expired", edit(expires="2026-11-01"), ok_item()),
            ("purpose_mismatch", edit(purpose="other"), ok_item()),
            ("no_grant", build(grants=lambda seeded: [g for g in seeded if g["tool"] != "send_to_jim"]), ok_item()),
            ("catalog_unknown_principal", build(), ok_item(workspace="Bytalos")),
            ("unknown_tenant", build(), ok_item(workspace="Elsewhere")),
        )
        for why, access, item in cases:
            replies, receipts, client = call(tool_call(item), access)
            self.assertTrue(replies[0]["result"]["isError"], why)
            self.assertEqual(reason(replies), why if why == "unknown_tenant" else "denied_" + why)
            self.assertEqual(client.rows, [], why)
            if why != "unknown_tenant":
                self.assertEqual((receipts[-1]["outcome"], receipts[-1]["reason"]), ("deny", why))

    def test_a_grant_expiry_may_carry_a_time_and_is_refused_the_second_it_passes(self):
        from datetime import timedelta

        def run(delta):
            access = build(
                grants=lambda seeded: [
                    {**g, "expires": (NOW + delta).astimezone(timezone.utc).isoformat()}
                    if g["tool"] == "send_to_jim"
                    else g
                    for g in seeded
                ]
            )
            replies, receipts, client = call(tool_call(ok_item()), access)
            return replies, receipts, client

        replies, receipts, client = run(timedelta(minutes=2))
        self.assertFalse(replies[0]["result"].get("isError"), replies)
        self.assertEqual(len(client.rows), 1)
        replies, receipts, client = run(timedelta(seconds=-1))
        self.assertTrue(replies[0]["result"]["isError"])
        self.assertEqual(
            (reason(replies), client.rows, receipts[-1]["reason"]), ("denied_grant_expired", [], "grant_expired")
        )

    def test_an_unregistered_os_user_and_unreadable_data_refuse_every_call(self):
        replies, receipts, client = call(tool_call(ok_item()), build(), facts={"os_user": "stranger"})
        self.assertEqual((reason(replies), client.rows, receipts), ("identity_unknown", [], []))
        with mock.patch("lifeos.platform.gate.mcp_access.load", side_effect=M.AccessError("governance_unavailable")):
            replies, _, client = call(tool_call(ok_item()), None)
        self.assertEqual((reason(replies), client.rows), ("governance_unavailable", []))

    def test_a_changed_grant_file_counts_at_the_next_call_and_an_unreadable_one_refuses(self):
        doc, kept = json.loads(M.FILE.read_text()), M.load()
        kept.grants = ()  # what one caller does to its copy is its own
        self.assertTrue(M.load().grants)
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(M, "FILE", Path(folder) / "access.json"):
            for grants in (doc["grants"], doc["grants"][:1]):
                M.FILE.write_text(json.dumps({**doc, "grants": grants}))
                self.assertEqual(len(M.load().grants), len(grants))
            for broken in (lambda: M.FILE.write_text("{"), M.FILE.unlink):
                broken()
                self.assertRaises(M.AccessError, M.load)

    def test_an_unwritable_receipt_means_no_row(self):
        client = FakeClient()

        def broken(record):
            raise OSError("disk")

        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            send_to_jim.serve(tool_call(ok_item()), client=client, access=build(), facts=MAC, audit=broken, now=NOW)
        self.assertEqual((client.rows, reason([json.loads(out.getvalue())])), ([], "governance_unavailable"))

    def test_a_spoofed_sender_or_environment_never_changes_who_the_client_is(self):
        other = [
            {"id": "other-agent", "transport": "stdio", "facts": {"os_user": "someoneelse"}, "policy_key": "d" * 64}
        ]
        access = build(clients=DOC["clients"] + other)
        item = ok_item(**{"from": "other-agent"})
        replies, receipts, client = call(
            tool_call(item), access, environ={"LIFEOS_CLIENT_ID": "other-agent", "LIFEOS_PRINCIPAL": "other-agent"}
        )
        self.assertEqual(
            (reason(replies), client.rows, receipts),
            (
                "from_spoofed",
                [],
                [
                    {
                        "tool": "send_to_jim",
                        "principal_fp": G.fingerprint("claude-code-mac"),
                        "outcome": "deny",
                        "reason": "from_spoofed",
                    }
                ],
            ),
        )  # the refusal is audited under the real client
        replies, receipts, client = call(
            tool_call(ok_item()), access, environ={"LIFEOS_CLIENT_ID": "other-agent", "LIFEOS_PRINCIPAL": "other-agent"}
        )
        self.assertEqual(
            receipts[0]["principal_fp"], G.fingerprint("claude-code-mac")
        )  # the environment names another client
        replies, receipts, client = call(
            tool_call(ok_item(**{"from": "other-agent"})),
            access,
            facts={"os_user": "someoneelse"},
            environ={"LIFEOS_CLIENT_ID": "claude-code-mac"},
        )
        self.assertEqual((reason(replies), client.rows), ("denied_catalog_unknown_principal", []))

    def test_two_clients_on_one_host_cannot_impersonate_one_another(self):
        """Each client has its own OS user"""
        hermes = {"id": "hermes-default", "transport": "stdio", "facts": {"os_user": "hermes"}, "policy_key": "e" * 64}
        access = build(clients=DOC["clients"] + [hermes])
        replies, receipts, client = call(
            tool_call(ok_item()), access, facts={"os_user": "hermes"}, environ={"LIFEOS_CLIENT_ID": "claude-code-mac"}
        )
        self.assertEqual(
            (reason(replies), client.rows, receipts[-1]["reason"], receipts[-1]["principal_fp"]),
            ("from_spoofed", [], "from_spoofed", G.fingerprint("hermes-default")),
        )
        replies, receipts, client = call(
            tool_call(ok_item(**{"from": "hermes-default"})),
            access,
            facts={"os_user": "hermes"},
            environ={"LIFEOS_CLIENT_ID": "claude-code-mac"},
        )
        self.assertTrue(replies[0]["result"]["isError"])
        self.assertEqual(
            (client.rows, receipts[-1]["principal_fp"], receipts[-1]["outcome"]),
            ([], G.fingerprint("hermes-default"), "deny"),
        )
        shared = DOC["clients"] + [{**hermes, "facts": {"os_user": "jimmarkunas"}}]
        replies, receipts, client = call(tool_call(ok_item()), build(clients=shared))
        self.assertEqual((reason(replies), client.rows, receipts), ("identity_ambiguous", [], []))


class _EveryHandlerIsGated(unittest.TestCase):
    """A contract test: a tool handler that skips authorization_gate fails here."""

    @staticmethod
    def calls_inside_gate(source, function, target, gate):
        """True when every call to `target` inside `function` is within a lambda that is an argument of a call to `gate`."""
        tree = ast.parse(source)
        fn = next(n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef,)) and n.name == function)
        parents = {child: node for node in ast.walk(fn) for child in ast.iter_child_nodes(node)}
        name = lambda c: c.func.attr if isinstance(c.func, ast.Attribute) else getattr(c.func, "id", "")
        hits = [n for n in ast.walk(fn) if isinstance(n, ast.Call) and name(n) == target]

        def gated(node):
            while node in parents:
                node = parents[node]
                if isinstance(node, ast.Call) and name(node) == gate:
                    return True
            return False

        return bool(hits) and all(gated(h) for h in hits)

    def test_the_stdio_handler_delivers_only_inside_the_gate(self):
        source = (ROOT / "lifeos/inbox/send_to_jim.py").read_text()
        self.assertTrue(self.calls_inside_gate(source, "governed", "deliver", "call"))
        self.assertIn(
            "governed(",
            ast.get_source_segment(
                source,
                next(n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.FunctionDef) and n.name == "serve"),
            ),
        )

    def test_the_buzz_handler_runs_a_tool_only_inside_the_gate(self):
        source = (ROOT / "lifeos/buzz/mcp.py").read_text()
        tree = ast.parse(source)
        handler = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "handler")
        rpcs = [n for n in ast.walk(handler) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "rpc"]
        self.assertEqual(len(rpcs), 2)
        parents = {child: node for node in ast.walk(handler) for child in ast.iter_child_nodes(node)}
        inside = [
            r
            for r in rpcs
            if any(isinstance(p, ast.Call) and getattr(p.func, "id", "") == "governed" for p in self._up(r, parents))
        ]
        self.assertEqual(len(inside), 1)
        gov = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "governed")
        self.assertTrue(any(isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "call" for n in ast.walk(gov)))

    @staticmethod
    def _up(node, parents):
        while node in parents:
            node = parents[node]
            yield node


MEMORY_TOOLS = ("memory_ask", "memory_correct", "memory_recall", "memory_revoke", "memory_store")
MEMORY_CLIENTS = (
    "claude-chat",
    "chatgpt-chat",
    "muse-chat",
    "mac-claude-code",
    "oracle-claude-code",
    "hermes-librarian",
    "hermes-main",
    "hermes-writer",
    "hermes-claude-hermes",
    "openclaw",
    "duet-chat",
    "claude-code-web",
)
HERMES_ROLES = (
    "hermes-main",
    "hermes-writer",
    "hermes-claude-hermes",
)  # the librarian's grants under their own logins (Jim, Dec 14 2026)
MEMORY_CREDENTIALS = (
    "openclaw",
    "hermes-librarian",
    *HERMES_ROLES,
    "mac-claude-code",
    "oracle-claude-code",
    "claude-code-web",
)


ORCHESTRATOR_TOOLS = (
    "agent_status",
    "agent_dispatch",
    "agent_messages",
    "agent_sessions",
    "agent_session_status",
    "agent_reply",
    "agent_cancel",
    "agent_rename",
)
TODOIST_TOOLS = (
    "todoist_comment_add",
    "todoist_comments",
    "todoist_projects",
    "todoist_task_complete",
    "todoist_task_create",
    "todoist_task_move",
    "todoist_task_reopen",
    "todoist_task_update",
    "todoist_tasks",
)
TODOIST_READS = ("todoist_tasks", "todoist_projects", "todoist_comments")
TODOIST_CLIENTS = (  # the named clients only, the three Hermes roles with the librarian's grants (Jim, Dec 14 2026) (Codex added by Jim, Nov 28 2026): not Duet, Muse or the alert and capture clients
    "claude-chat",
    "chatgpt-chat",
    "claude-code-mac",
    "mac-claude-code",
    "oracle-claude-code",
    "openclaw",
    "hermes-librarian",
    "hermes-main",
    "hermes-writer",
    "hermes-claude-hermes",
    "codex",
)


BRAIN_TOOLS = ("brain_map", "brain_find", "brain_search", "brain_read")
READ_PACK = ("jim_context", "jira_open_work", "jira_ticket")
FIGMA_TOOLS = ("figma_revision",)
GRAPH_TOOLS = (
    "graph_blockers_of",
    "graph_delivered_by",
    "graph_dependency_chain",
    "graph_related",
    "ask_sources",
    "system_status",
    "graph_requirements_for_ticket",
    "graph_tickets_for_requirement",
    "auradb_related",
)


GOOGLE_READS = ("calendar_events", "calendar_list", "drive_read", "drive_search", "gmail_read", "gmail_search")
GOOGLE_WRITES = (
    "calendar_event_create",
    "calendar_event_update",
    "drive_file_create",
    "drive_file_update",
    "gmail_draft_create",
    "gmail_label_modify",
)
GOOGLE_TOOLS = GOOGLE_READS + GOOGLE_WRITES
GOOGLE_CLIENTS = (
    "claude-chat",
    "mac-claude-code",
    "oracle-claude-code",
    "openclaw",
)  # Jim approved, Nov 29 2026
GOOGLE_PRINCIPALS = GOOGLE_CLIENTS + tuple(c + "-bytalos" for c in GOOGLE_CLIENTS)
NOTION_WRITE_CLIENTS = (
    "hermes-librarian",
    *HERMES_ROLES,
    "claude-chat",
    "mac-claude-code",
)  # Jim approved Nov 30 2026 3:47 PM CT


def google_credential(principal, tool):
    """the credential a grant row names: the combined read-write token for Calendar and every write; the read-only
    per-service token for Gmail and Drive reads"""
    account = "bytalos" if principal.endswith("-bytalos") else "personal"
    if tool in GOOGLE_WRITES or tool.startswith("calendar_"):
        return "google-rw-" + account
    return "google-read-%s-%s" % (account, tool.split("_")[0])


class _ProposedPublishGrants(unittest.TestCase):
    """The four Buzz publish grants of docs/platform/mcp-grants-proposed.md are active, valid, and exactly as wide as the
    read configuration: two clients by.
    """

    DOC = (ROOT / "docs/platform/mcp-grants-proposed.md").read_text()
    BLOCKS = re.findall(r"```json\n(.*?)\n```", DOC, re.S)

    def test_they_are_active_and_nothing_wider_than_two_clients_by_two_tenants_of_buzz_publish(self):
        grants, rows = json.loads(self.BLOCKS[0]), json.loads(self.BLOCKS[1])
        self.assertEqual(len(grants), 4)
        active = {g["id"] for g in DOC["grants"]}
        self.assertEqual(active & {g["id"] for g in grants}, {g["id"] for g in grants})
        self.assertEqual(
            [
                c
                for c in CATALOG["capabilities"]
                if c["tool"] == "buzz_publish"
                and c["principal"]
                not in (
                    "muse-chat",
                    "duet-chat",
                    "duet-chat-bytalos",
                    "openclaw",
                    "mac-claude-code",
                    "oracle-claude-code",
                    "codex",
                    "claude-code-web",
                )
            ],
            rows,
        )  # Muse's own publish grant is pinned by its own test
        self.assertEqual(
            [
                g
                for g in DOC["grants"]
                if g["tool"] == "buzz_publish"
                and g["principal"]
                not in (
                    "muse-chat",
                    "duet-chat",
                    "duet-chat-bytalos",
                    "openclaw",
                    "mac-claude-code",
                    "oracle-claude-code",
                    "codex",
                    "claude-code-web",
                )
            ],
            grants,
        )  # exactly these, no other publish grant
        self.assertEqual(
            {(g["principal"], g["tenant"], g["tool"], tuple(g["actions"]), g["purpose"], g["expires"]) for g in grants},
            {
                (p, t, "buzz_publish", ("write",), "buzz-publish", "2027-02-22")
                for p, t in (
                    ("claude-chat", "personal"),
                    ("claude-chat-bytalos", "bytalos"),
                    ("chatgpt-chat", "personal"),
                    ("chatgpt-chat-bytalos", "bytalos"),
                )
            },
        )
        self.assertEqual(
            {(r["principal"], r["status"]) for r in rows},
            {
                ("claude-chat", "working"),
                ("claude-chat-bytalos", "synthetic"),
                ("chatgpt-chat", "working"),
                ("chatgpt-chat-bytalos", "synthetic"),
            },
        )  # the two Personal rows have live receipts
        self.assertEqual({r["tool"] for r in rows}, {"buzz_publish"})

    def test_activated_they_allow_exactly_those_four_and_nothing_else(self):
        access = build()
        for client, tenant in (
            ("claude-chat", "personal"),
            ("claude-chat", "bytalos"),
            ("chatgpt-chat", "personal"),
            ("chatgpt-chat", "bytalos"),
        ):
            row = M.identify(access, "http", {"oauth_client": client.split("-")[0]})
            out = M.call(
                access, row, tenant, "buzz_publish", "write", "buzz", "buzz", lambda: {"ok": True}, [].append, NOW
            )
            self.assertEqual((out.decision, out.reason), ("allow", "ok"), (client, tenant))
        row = M.identify(access, "http", {"oauth_client": "claude"})
        self.assertEqual(
            M.call(access, row, "tgp", "buzz_publish", "write", "buzz", "buzz", lambda: {}, [].append, NOW).decision,
            "deny",
        )  # no other tenant
        self.assertEqual(
            M.call(
                access, row, "personal", "buzz_publish", "send", "buzz", "buzz", lambda: {}, [].append, NOW
            ).decision,
            "deny",
        )  # no other action


if __name__ == "__main__":
    unittest.main()


class _OutputTimeRecheck(unittest.TestCase):
    """A read runs the complete gate again just before output: a grant revoked while the source answered gives none."""

    def setUp(self):
        self.access = build()
        self.row = M.identify(self.access, "http", {"oauth_client": "claude"})

    def read(self, effect, receipts):
        return M.call(
            self.access, self.row, "personal", "memory_recall", "read", "honcho", "honcho", effect, receipts.append, NOW
        )

    def test_a_grant_still_live_at_output_returns_the_answer(self):
        receipts = []
        out = self.read(lambda: {"items": []}, receipts)
        self.assertEqual((out.decision, out.executed), ("allow", True))
        self.assertEqual([r["outcome"] for r in receipts], ["allow", "ok"])

    def test_a_grant_revoked_while_the_source_answered_gives_a_deny_and_a_deny_receipt(self):
        receipts = []

        def revoke_meanwhile():
            self.access.grants = tuple(g for g in self.access.grants if getattr(g, "tool", None) != "memory_recall")
            return {"items": ["would leak"]}

        out = self.read(revoke_meanwhile, receipts)
        self.assertEqual(out.decision, "deny")
        self.assertFalse(getattr(out, "executed", False))
        self.assertEqual([r["outcome"] for r in receipts], ["allow", "ok", "deny"])

    def test_a_write_is_not_checked_twice(self):
        calls = []
        out = M.call(
            self.access,
            self.row,
            "personal",
            "memory_store",
            "write",
            "honcho",
            "honcho",
            lambda: calls.append(1) or {"ok": True},
            [].append,
            NOW,
        )
        self.assertEqual((out.decision, calls), ("allow", [1]))
