"""The read-only Jira lookup and the graph answers' fallback to it. Fabricated Jira replies and the real access file; no network."""

from datetime import datetime, timezone
import json
import unittest
import urllib.error

from lifeos.platform.gate import mcp_access
from lifeos.platform.graph import graph_index as gi, graph_tools as gt
from lifeos.platform.jira import jira_ticket as jt
from tests.platform.test_graph_tools import NINE, NOW, gate, loaded, state


class Reply:
    def __init__(self, body):
        self.body = json.dumps(body).encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, limit=None):
        return self.body


def issue(key, status="Done", blocked_by=(), blocks=(), parent=None, summary="private words"):
    links = [
        {"type": {"name": "Blocks"}, "inwardIssue": {"key": k, "fields": {"summary": summary}}} for k in blocked_by
    ]
    links += [{"type": {"name": "Blocks"}, "outwardIssue": {"key": k}} for k in blocks]
    links += [{"type": {"name": "Relates"}, "outwardIssue": {"key": "LIFE-99"}}]
    return {
        "key": key,
        "fields": {
            "summary": summary,
            "status": {"name": status},
            "issuelinks": links,
            **({"parent": {"key": parent}} if parent else {}),
        },
    }


class Lookup(unittest.TestCase):
    def fetch(self, body=None, error=None, sent=None):
        def opener(request, timeout=None):
            if sent is not None:
                sent.append((request.full_url, request.get_method()))
            if error:
                raise error
            return Reply(body)

        return jt.reader("https://example.test", "a@example.com", "t", opener)

    def test_it_returns_ids_a_status_word_and_the_title_only_from_one_fixed_get(self):
        sent = []
        record = self.fetch(issue("LIFE-5", "In Progress", ["LIFE-3", "MEJ-4"], ["LIFE-6"], "LIFE-1"), sent=sent)(
            "LIFE-5"
        )
        self.assertEqual(
            record,
            {
                "key": "LIFE-5",
                "status": "In Progress",
                "summary": "private words",
                "blocks": ["LIFE-6"],
                "blocked_by": ["LIFE-3", "MEJ-4"],
                "parent": "LIFE-1",
            },
        )
        self.assertEqual(
            sent, [("https://example.test/rest/api/3/issue/LIFE-5?fields=summary,status,issuelinks,parent", "GET")]
        )

    def test_a_missing_ticket_a_down_site_and_a_wrong_reply_are_fixed_refusals(self):
        for body, error, reason in (
            (None, urllib.error.HTTPError("u", 404, "x", {}, None), "not_found"),
            (None, urllib.error.HTTPError("u", 500, "x", {}, None), "source_unavailable"),
            (None, OSError("down"), "source_unavailable"),
            ({"key": "LIFE-6", "fields": {"status": {"name": "Done"}}}, None, "source_unavailable"),
            ({"key": "LIFE-5", "fields": {}}, None, "source_unavailable"),
        ):
            with self.assertRaises(jt.TicketError) as caught:
                self.fetch(body, error)("LIFE-5")
            self.assertEqual(caught.exception.reason, reason)

    def test_the_operation_refuses_bad_input_and_an_unwired_reader_and_adds_provenance(self):
        read = self.fetch(issue("LIFE-5"))
        good = jt.run(
            "jira_ticket",
            {"ticket": "LIFE-5"},
            {"read": read, "now": lambda: datetime(2026, 11, 28, 18, 0, tzinfo=timezone.utc)},
        )
        self.assertEqual(
            good["provenance"], {"source": "jira", "key": "LIFE-5", "fetched_at": "Nov 28 2026, 12:00 PM CT"}
        )
        self.assertEqual(
            jt.run("jira_ticket", {"ticket": "LOS8-5"}, {"read": self.fetch(issue("LOS8-5"))})["key"], "LOS8-5"
        )
        for bad in ("", "life-5", "LIFE-5; DROP", "MEJ-1", 5, None):
            with self.assertRaisesRegex(jt.TicketError, "invalid_argument"):
                jt.run("jira_ticket", {"ticket": bad}, {"read": read})
        with self.assertRaisesRegex(jt.TicketError, "invalid_argument"):
            jt.run("jira_ticket", {"ticket": "LIFE-5", "workspace": "Bytalos"}, {"read": read})
        with self.assertRaisesRegex(jt.TicketError, "source_unavailable"):
            jt.run("jira_ticket", {"ticket": "LIFE-5"}, {})
        self.assertEqual(jt.route("jira_ticket", {"workspace": "Bytalos"}, "personal")[0], "unknown")

    def test_it_is_wired_only_from_an_https_site_and_both_names(self):
        full = {"JIRA_BASE_URL": "https://example.test", "JIRA_EMAIL": "a@example.com", "JIRA_API_TOKEN": "t"}
        wired = {}
        jt.wire(full, wired)
        self.assertTrue(callable(wired["read"]))
        for broken in (
            {**full, "JIRA_BASE_URL": "http://example.test"},
            {**full, "JIRA_EMAIL": ""},
            {**full, "JIRA_API_TOKEN": ""},
        ):
            state_ = {}
            jt.wire(broken, state_)
            self.assertNotIn("read", state_)


TITLES = [
    (
        "LIFE-1310",
        "Test 1: prove shared intelligence live on ChatGPT, Claude, Muse and Duet before Hermes and OpenClaw resume",
    ),
    ("LIFE-1148", "Deliver GBrain-inspired shared intelligence and contextual retrieval"),
    ("LIFE-1141", "Finish Unified Intelligence delivery: reconcile, build and prove all approved assistant outcomes"),
    ("LIFE-1058", "Todoist build 4 of 5: daily triage, evidence storage and weekly metrics"),
    ("LIFE-1057", "Todoist build 3 of 5: governed Jira handoff, routing and duplicates, promotion"),
    ("LIFE-1056", "Todoist build 2 of 5: read-only credential, write grant, governed agent capabilities"),
]
ROWS = [{"key": k, "summary": t} for k, t in TITLES]


class TitleSearch(unittest.TestCase):
    def test_one_clear_title_is_the_match_close_ones_are_up_to_three_and_none_is_empty(self):
        words = jt.title_words("What is the status of the shared intelligence build?")
        self.assertEqual(words, ["shared", "intelligence", "build"])
        self.assertEqual([r["key"] for r in jt.pick(words, ROWS)], ["LIFE-1148"])
        self.assertEqual(len(jt.pick(jt.title_words("the Todoist build"), ROWS)), 3)
        self.assertEqual(jt.pick(jt.title_words("the quarterly bonus plan"), ROWS), [])
        self.assertEqual(jt.pick(jt.title_words("Todoist"), ROWS[:1]), [])

    def test_the_search_is_one_fixed_read_only_get_on_the_two_projects_with_only_plain_words(self):
        sent = []

        def opener(request, timeout):
            sent.append((request.full_url, request.get_method()))
            return Reply(
                {"issues": [{"key": "LIFE-7", "fields": {"summary": "x" * 300}}, {"key": "bad", "fields": {}}]}
            )

        find = jt.finder("https://example.test", "a@example.com", "tok", opener)
        rows = find(["shared", 'x" OR project = JFM OR "'])
        self.assertEqual([(r["key"], len(r["summary"])) for r in rows], [("LIFE-7", jt.SUMMARY_MAX)])
        self.assertEqual([m for _, m in sent], ["GET"])
        self.assertIn("project+in+%28LIFE%2C+LOS8%29+AND+%28summary+~+%22shared%22%29", sent[0][0])
        self.assertEqual(find(["; drop"]), [])
        with self.assertRaises(jt.TicketError):
            jt.finder("https://example.test", "a@example.com", "tok", lambda *a, **k: (_ for _ in ()).throw(OSError()))(
                ["a"]
            )


class OpenWork(unittest.TestCase):
    def search(self, body=None, error=None, sent=None):
        def opener(request, timeout=None):
            if sent is not None:
                sent.append((request.full_url, request.get_method()))
            if error:
                raise error
            return Reply(body)

        return jt.searcher("https://example.test", "a@example.com", "t", opener)

    def test_it_sends_one_fixed_get_and_returns_trimmed_rows_only(self):
        sent = []
        body = {
            "issues": [
                {
                    "key": "JFM-186",
                    "fields": {
                        "summary": "x" * 300,
                        "status": {"name": "In Progress"},
                        "priority": {"name": "Highest"},
                        "duedate": "2026-11-18",
                        "updated": "2026-11-29T10:00:00.000-0600",
                        "description": "never returned",
                    },
                },
                {"key": "not a key", "fields": {}},
            ]
        }
        rows = self.search(body, sent=sent)(15)
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][1], "GET")
        self.assertIn("/rest/api/3/search/jql?", sent[0][0])
        self.assertIn("maxResults=15", sent[0][0])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["key"], "JFM-186")
        self.assertEqual(len(rows[0]["summary"]), jt.SUMMARY_MAX)
        self.assertEqual(set(rows[0]), {"key", "summary", "status", "priority", "due", "updated"})

    def test_a_down_site_is_a_fixed_refusal_and_bad_input_is_refused_before_any_call(self):
        with self.assertRaises(jt.TicketError) as raised:
            self.search(error=urllib.error.URLError("down"))(15)
        self.assertEqual(raised.exception.reason, "source_unavailable")
        state_ = {"search": lambda limit: [], "now": lambda: datetime(2026, 11, 30, tzinfo=timezone.utc)}
        for bad in ({"limit": 0}, {"limit": 26}, {"limit": True}, {"limit": "5"}, {"workspace": "Work"}):
            with self.assertRaises(jt.TicketError) as raised:
                jt.run("jira_open_work", bad, state_)
            self.assertEqual(raised.exception.reason, "invalid_argument", bad)
        with self.assertRaises(jt.TicketError) as raised:
            jt.run("jira_open_work", {}, {"now": state_["now"]})
        self.assertEqual(raised.exception.reason, "source_unavailable")
        out = jt.run("jira_open_work", {}, state_)
        self.assertEqual((out["issues"], out["untrusted_text"]), ([], True))
        self.assertEqual(out["provenance"]["source"], "jira")


class Grants(unittest.TestCase):
    def test_the_nine_hold_a_personal_read_grant_for_the_lookup_and_nobody_else_does(self):
        access = mcp_access.load()
        grants = [g for g in access.grants if g.tool == "jira_ticket" and g.principal != "council-auditor"]
        self.assertEqual(sorted(g.principal for g in grants), sorted(NINE))
        self.assertEqual(
            {(g.tenant, g.actions, g.purpose, g.revoked) for g in grants}, {("personal", ("read",), "jira-read", False)}
        )
        self.assertTrue(all(NOW < g.expires <= datetime(2027, 2, 26, 23, 59, 59, tzinfo=timezone.utc) for g in grants))
        clients = {c["id"]: c for c in access.clients}
        for name, client in clients.items():
            out, _ = gate(access, client, "personal", "jira_ticket")
            self.assertEqual(
                out.executed, name in NINE or name == "council-auditor", name
            )  # the Council Auditor has its own read
        for name in NINE:
            self.assertFalse(gate(access, clients[name], "bytalos", "jira_ticket")[0].executed)
            self.assertFalse(gate(access, clients[name], "personal", "jira_ticket", "write")[0].executed)
            self.assertFalse(
                gate(access, clients[name], "personal", "jira_ticket", now=datetime(2027, 2, 27, tzinfo=timezone.utc))[
                    0
                ].executed
            )


def jira_from(edges):
    """A fake Jira read built from the fixture's blocking edges: key -> {"blocked_by": [...]}."""
    blocked = {}
    for e in edges:
        if e["type"] == "BLOCKS":
            blocked.setdefault(e["dst"].split(":", 1)[1], []).append(e["src"].split(":", 1)[1])
    return lambda key: {"key": key, "blocked_by": sorted(blocked.get(key, []))}


class Fallback(unittest.TestCase):
    def broken_graph(self, **extra):
        client, store = loaded()
        store.rows.clear()  # no checkpoint: the graph cannot be served
        return {**state(client, store), "access": mcp_access.load(), "jira_read": jira_from(gi.fixture()[1]), **extra}

    def test_an_unserved_graph_falls_back_to_jira_for_a_caller_who_holds_the_lookup_grant(self):
        graph = gt.run("graph_dependency_chain", {"ticket": "LIFE-9002"}, state(*loaded()))
        for client in ("claude", "duet", "mac-claude-code", "codex"):  # an OAuth label and credential ids
            out = gt.run("graph_dependency_chain", {"ticket": "LIFE-9002", "_client": client}, self.broken_graph())
            self.assertTrue(out["fallback"], client)
            self.assertEqual(out["reason"], "graph_unavailable")
            self.assertEqual(out["provenance"]["source"], "jira")
            self.assertEqual(
                sorted(out["chain"], key=lambda r: (r["depth"], r["key"])),
                sorted(graph["chain"], key=lambda r: (r["depth"], r["key"])),
            )
        blockers = gt.run("graph_blockers_of", {"ticket": "LIFE-9002", "_client": "claude"}, self.broken_graph())
        self.assertEqual((blockers["blockers"], blockers["fallback"]), ([{"key": "LIFE-9004"}], True))

    def test_a_caller_without_the_lookup_grant_or_identity_gets_a_denial_never_a_fallback(self):
        for args in (
            {"ticket": "LIFE-9002"},
            {"ticket": "LIFE-9002", "_client": "honcho-alerts"},
            {"ticket": "LIFE-9002", "_client": "nobody"},
        ):
            with self.assertRaises(gt.GraphError) as caught:
                gt.run("graph_blockers_of", args, self.broken_graph())
            self.assertEqual(caught.exception.reason, "source_unavailable", args)

    def test_a_revoked_or_expired_lookup_grant_is_a_denial_and_the_other_operations_have_no_fallback(self):
        access = mcp_access.load()
        later = {**self.broken_graph(), "access": access}
        with self.assertRaises(gt.GraphError):
            gt.run(
                "graph_delivered_by", {"ticket": "LIFE-9001", "_client": "claude"}, later
            )  # no Jira equivalent: refused
        with self.assertRaises(gt.GraphError):
            gt.run("graph_tickets_for_requirement", {"requirement": "REQ-9001", "_client": "claude"}, later)

    def test_jira_unavailable_or_too_long_a_chain_is_degraded_not_invented(self):
        def down(key):
            raise jt.TicketError("source_unavailable")

        with self.assertRaises(gt.GraphError):
            gt.run(
                "graph_blockers_of",
                {"ticket": "LIFE-9002", "_client": "claude"},
                {**self.broken_graph(), "jira_read": down},
            )
        original = gt.CANONICAL_READS
        gt.CANONICAL_READS = 1
        try:
            with self.assertRaises(gt.GraphError):
                gt.run("graph_dependency_chain", {"ticket": "LIFE-9002", "_client": "claude"}, self.broken_graph())
        finally:
            gt.CANONICAL_READS = original

    def test_a_served_graph_never_calls_jira(self):
        calls = []

        def spy(key):
            calls.append(key)
            return {"key": key, "blocked_by": []}

        client, store = loaded()
        out = gt.run(
            "graph_blockers_of",
            {"ticket": "LIFE-9002", "_client": "claude"},
            {**state(client, store), "access": mcp_access.load(), "jira_read": spy},
        )
        self.assertNotIn("fallback", out)
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()


DECISION_POOL = [  # real LIFE titles the title search returned for the Hermes role-text question (Dec 14 2026), newest first
    ("LIFE-1330", "Centralized personalities: every assistant loads its role from Notion"),
    (
        "LIFE-1320",
        "Universal MEMORY.md: one Notion page, read on demand by ChatGPT, Claude, Muse, Duet, Hermes and OpenClaw",
    ),
    ("LIFE-1144", "Train and deliver Hermes Chief of Staff and specialist coordination behaviors"),
    (
        "LIFE-1135",
        "W1-5 One principal, grant and destination matrix for every assistant (Hermes roles, Muse, Duet, OpenClaw, Calendar, Todoist, Librarian)",
    ),
    (
        "LIFE-1197",
        "Notion backlog 1 — Credential-shaped text on 30 pages: move values to Bitwarden, then remove from pages",
    ),
    (
        "LIFE-930",
        "UAT for LIFE-868: Jim asks Hermes for the synthetic memory fact and sees where it came from (not before 8:00 AM CT Nov 24, and only after Hermes's MCP client works)",
    ),
    (
        "LIFE-855",
        "Per-stage timing receipt on every hourly run: elapsed and waiting seconds for each stage, written where the next ticket can read seven days of it",
    ),
]
DECISION_ROWS = [{"key": k, "summary": t} for k, t in DECISION_POOL]
DECISION_QUESTION = "What was decided about where the Hermes role text is written and kept, and who decided it?"


class DecisionQuestionRanking(unittest.TestCase):
    """Before: the words `where` and `written` (how the question is phrased, not what it is about) made an unrelated
    timing ticket and an old UAT ticket tie the one Hermes-roles ticket, and the answer was three unrelated candidates."""

    def test_words_that_only_phrase_the_question_do_not_name_a_ticket(self):
        words = jt.title_words(DECISION_QUESTION)
        self.assertEqual(words, ["hermes", "role", "text"])

    def test_the_hermes_roles_ticket_is_the_match_and_the_unrelated_ones_are_not_offered(self):
        picked = [r["key"] for r in jt.pick(jt.title_words(DECISION_QUESTION), DECISION_ROWS)]
        self.assertEqual(picked, ["LIFE-1135"])
        for unrelated in ("LIFE-855", "LIFE-930", "LIFE-1197"):
            self.assertNotIn(unrelated, picked)

    def test_the_title_search_asks_for_the_newest_tickets_first_so_its_row_cap_keeps_current_work(self):
        sent = []

        def opener(request, timeout):
            sent.append(request.full_url)
            return Reply({"issues": []})

        jt.finder("https://example.test", "a@example.com", "tok", opener)(["hermes", "role"])
        self.assertIn("ORDER+BY+updated+DESC", sent[0])
