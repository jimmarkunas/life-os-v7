"""See the graph (step 61) over made-up records: a goal followed step by step to its evidence, and the walls."""

import dataclasses
import json
import types
import unittest
from datetime import datetime, timezone
from unittest import mock

from lifeos.buzz import mcp
from lifeos.platform import memory_tools
from lifeos.platform.gate import mcp_access
from lifeos.platform.graph import (
    graph_index as gi,
    graph_view as gv,
    graph_workspace as gw,
    graph_workspace_read as gwr,
)
from tools.graph_workspace import made_up_access


class Area:
    """The two fixed reads of the view over the made-up fixture; `sent` records every statement."""

    def __init__(self):
        nodes, links = gw.fixture()
        self.nodes = {gw.record_id(n): n for n in nodes}
        self.links = [{**e, "id": gw.link_id(e)} for e in links]
        self.sent = []

    def __call__(self, text, mode, **q):
        self.sent.append(text)
        seen = {i: n for i, n in self.nodes.items() if n["ws"] in q["ws"]}
        if text == gwr.SEARCH:
            return [{"p": n} for n in seen.values() if n["kind"] == q["kind"]]
        assert text == gwr.LINKS
        rows = []
        for e in self.links:
            for a, b in ((e["src"], e["dst"]), (e["dst"], e["src"])):
                if a in q["ids"] and {a, b} <= set(seen) and e["type"] != "MAY_RELATE_TO" and e["ws"] in q["ws"]:
                    rows.append(
                        {
                            **e,
                            "out": a == e["src"],
                            "link": e["id"],
                            "to": b,
                            "kind": seen[b]["kind"],
                            "name": seen[b].get("name"),
                        }
                    )
        return rows


class SeeTheGraph(unittest.TestCase):
    def setUp(self):
        self.area, self.access = Area(), made_up_access(owner=("personal", "bytalos", "tgp"), partner=("bytalos",))

    def reader(self, name):
        return gwr.Reader(self.area, gw.NS_TEST, "http", {"credential": name}, access=lambda: self.access)

    def test_a_goal_is_followed_step_by_step_to_its_evidence_with_source_and_date(self):
        jim = self.reader("owner")
        (goal,) = gv.goals(jim)
        step = gv.see(jim, goal["id"])
        project = step["links"][0]
        self.assertEqual(
            (step["more"], project["link"], project["kind"], project["direction"]), (0, "SUPPORTS", "Project", "in")
        )
        step = gv.see(jim, project["to"])
        self.assertEqual((len(step["links"]), step["more"]), (3, 1))  # at most a few, and it says there are more
        work = next(i for i in gv.see(jim, project["to"], few=10)["links"] if i["kind"] == "Experience")
        step = gv.see(jim, work["to"])
        self.assertEqual(step["links"][0]["kind"], "Evidence")  # the evidence comes first
        for item in step["links"]:
            self.assertTrue(item["source"].startswith("fixture:") and item["seen_on"] == "2026-12-25")
            self.assertEqual((item["ws"], item["basis"]), ("Personal", "confirmed"))
        self.assertNotIn("MAY_RELATE_TO", {i["link"] for s in (step,) for i in s["links"]})

    def test_a_reader_sees_only_its_workspaces_and_an_unknown_one_reads_nothing(self):
        goal = gv.goals(self.reader("owner"))[0]["id"]
        self.assertEqual(gv.goals(self.reader("partner")), [])  # the goal is Personal
        self.assertEqual(gv.see(self.reader("partner"), goal)["links"], [])
        jim = self.reader("owner")
        self.assertEqual(gv.see(jim, goal, only=["Bytalos"])["links"], [])  # Personal not wanted: nothing of it
        with self.assertRaises(gi.Refused):
            gv.see(jim, goal, only=["Build"])  # no allowed workspace left: refused
        project = gv.see(jim, goal)["links"][0]["to"]
        seen = {i["ws"] for i in gv.see(jim, project, only=["Personal"])["links"]}
        self.assertEqual(seen, {"Personal"})
        self.area.sent.clear()
        with self.assertRaises(gi.Refused):
            gv.see(self.reader("nobody"), goal)
        self.assertEqual(self.area.sent, [])

    def test_the_tool_answers_jims_two_chats_under_their_own_grant_and_offers_the_panel(self):
        """The whole way through the gateway: the list, the panel, goals, one step and what follows it, and no grant."""
        base, far = mcp_access.load(), datetime(2100, 1, 1, tzinfo=timezone.utc)
        held = [dataclasses.replace(g, expires=far) for g in base.grants]
        client, logs = "claude-chat", []

        def ask(grants, method="tools/call", **params):
            access = types.SimpleNamespace(**{**vars(base), "grants": tuple(grants), "from_file": False})
            msg = memory_tools.as_buzz_read({"id": 1, "method": method, "params": params}, ())
            facts = next(c["facts"] for c in base.clients if c["id"] == client)
            label = facts.get("oauth_client") or facts["credential"]
            who = {"client": label, "facts": facts, "communities": (), "scopes": {"buzz:read"}}
            state = {"run": self.area, "access": lambda: access}
            with mock.patch.dict(gv.STATE, state):
                if method != "tools/call":
                    return memory_tools.listed(mcp.rpc({}, msg, who), msg, who, access, mcp.GATE_TOOL, ())
                name, args = msg["params"]["name"], msg["params"]["arguments"]
                relay = mcp.Relay({}, {})
                reply = mcp.governed(who, name, args, msg, lambda: mcp.rpc(relay, msg, who), logs.append, access)
            result = memory_tools.unwrap(reply, msg)["result"]
            return result.get("structuredContent"), result["content"][0]["text"]

        def see(grants=held, **arguments):
            return ask(grants, name=gv.NAME, arguments=arguments)

        (tool,) = [t for t in ask(held, "tools/list")["result"]["tools"] if t["name"] == gv.NAME]
        uri = tool["_meta"]["ui"]["resourceUri"]
        self.assertEqual([r["uri"] for r in ask(held, "resources/list")["result"]["resources"]], [uri])
        (page,) = ask(held, "resources/read", uri=uri)["result"]["contents"]
        self.assertEqual((page["mimeType"], page["_meta"]["ui"]["csp"]["connectDomains"]), (gv.MIME, []))
        self.assertNotRegex(page["text"], r"https?://|fetch\(|XMLHttp|WebSocket|innerHTML")
        data, words = see()
        (goal,) = data["goals"]
        self.assertIn(f"{goal['name']} | Personal | record {goal['id']}", words)
        project = see(record=goal["id"])[0]["links"][0]["to"]
        first, words = see(record=project)
        rest = see(record=project, skip=3)[0]
        self.assertEqual((len(first["links"]), first["more"], len(rest["links"]), rest["more"]), (3, 1, 1, 0))
        self.assertNotIn(rest["links"][0]["to"], [k["to"] for k in first["links"]])
        self.assertIn("source fixture:personal-links | seen 2026-12-25 | confirmed, high confidence", words)
        self.assertIn(f"1 more: call graph_see with record {project} and skip 3.", words)
        self.assertNotIn("Made-up", json.dumps(logs))
        self.area.sent.clear()
        self.assertIn("invalid_argument", see(record=goal["id"].replace("Personal", "TGP"))[1])

        def closed(grants):
            """Not listed, no panel, not named in the capabilities, and a call is refused."""
            names = [t["name"] for t in ask(grants, "tools/list")["result"]["tools"]]
            panel = ask(grants, "resources/read", uri=uri)
            told = json.loads(ask(grants, name="buzz_capabilities", arguments={})[1])["data"]["read"]
            self.assertIn("access_denied", see(grants)[1])
            return gv.NAME not in names and "error" in panel and gv.NAME not in told

        without = [g for g in held if g.tool != "ask_sources"]
        for client in ("claude-chat", "chatgpt-chat"):
            self.assertTrue(closed(without), client)
        holders = {g.principal for g in held if g.tool == "ask_sources"} - {"claude-chat", "chatgpt-chat"}
        self.assertLessEqual({"codex", "hermes-main", "openclaw", "muse-chat", "duet-chat", "mac-claude-code"}, holders)
        for client in sorted(holders):
            self.assertTrue(closed(held), client)
        self.addCleanup(mcp_access.OFF.clear)
        gv.wire({"GRAPH_SEE": "off"}, {})
        for client in ("claude-chat", "chatgpt-chat"):
            self.assertTrue(closed(held), client)
        self.assertEqual(self.area.sent, [])
        gv.wire({}, {})  # on by default
        for client in ("claude-chat", "chatgpt-chat"):
            self.assertEqual(see()[0]["goals"], [goal])


if __name__ == "__main__":
    unittest.main()
