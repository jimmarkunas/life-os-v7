import unittest

from lifeos.platform import native_first as nf
from lifeos.platform.notion.notion_adapter import NotionError

SRC = "a" * 32
TOP = "b" * 32
BLK = "c" * 32
ENV = {"LIFEOS_NOTION_RUNTIME_CONFIGURATION_SOURCE": SRC}


def page(i, **props):
    return {"id": i, "properties": props}


def prop_title(text):
    return {"type": "title", "title": [{"plain_text": text}]}


class FakeClient:
    def __init__(self, blocks=None, pages=None, rows=None):
        self.blocks, self.pages, self.rows, self.queries = blocks or {}, pages or {}, rows or [], []

    def call(self, method, path, body=None):
        key = path.rsplit("/", 1)[-1]
        if key not in self.blocks:
            raise NotionError("NOTION_HTTP_404")
        return self.blocks[key]

    def get_page(self, page_id):
        return self.pages[page_id]

    def query_data_source(self, source_id, body):
        self.queries.append((source_id, body))
        return {"results": self.rows, "has_more": True, "next_cursor": "next1"}


def block(parent_type, parent_id):
    return {"parent": {"type": parent_type, parent_type: parent_id}}


class TestRecordAndDecision(unittest.TestCase):
    def test_unconfirmed_reads_unknown_never_assumed(self):
        record = nf.normalize(None)
        self.assertTrue(all(v["state"] == "unknown" for v in record.values()))
        self.assertEqual(set(record), set(nf.CATEGORIES))
        self.assertEqual(nf.normalize({"notion": "bogus"})["notion"]["state"], "unknown")

    def test_native_is_declined_with_the_tool_name(self):
        record = nf.normalize({"notion": {"state": "native", "confirmed": "2026-12-01T22:00:00Z"}})
        got = nf.decide("notion_rows", {}, record)
        self.assertEqual(got["result"], "use_native")
        self.assertIn("Notion MCP", got["native_tool"])

    def test_denied_none_unknown_are_served(self):
        for state in ("native_denied", "none"):
            self.assertIsNone(nf.decide("notion_rows", {}, nf.normalize({"notion": state})))
        self.assertIsNone(nf.decide("notion_rows", {}, nf.normalize(None)))

    def test_extra_operations_are_always_served(self):
        record = nf.normalize({c: "native" for c in nf.CATEGORIES})
        for op in (
            "notion_block_parent",
            "memory_recall",
            "agent_dispatch",
            "ask_sources",
            "send_to_jim",
            "agent_native",
        ):
            self.assertEqual(nf.tag(op), "extra")
            self.assertIsNone(nf.decide(op, {}, record))

    def test_fallback_tag_and_hash_pinned_source_read_is_extra(self):
        self.assertEqual(nf.tag("notion_rows"), "fallback")
        record = nf.normalize({"notion": "native", "github": "native"})
        self.assertIsNotNone(nf.decide("source_read", {"source": "notion"}, record))
        self.assertEqual(nf.decide("source_read", {"source": "github"}, record)["category"], "github")
        self.assertIsNone(nf.decide("source_read", {"source": "notion", "view": "logical"}, record))
        self.assertIsNone(nf.decide("source_read", {"source": "notion", "as_of_revision": "x"}, record))
        self.assertIsNone(nf.decide("source_read", {"source": "notion", "expect_sha256": "0" * 64}, record))

    def test_each_client_identity(self):
        claude = nf.record_for(None, "claude-chat", [])
        gpt = nf.record_for(None, "chatgpt-chat", [])
        self.assertEqual(claude["jira"]["state"], "native")
        self.assertEqual(gpt["jira"]["state"], "none")
        self.assertEqual(nf.record_for(None, "mac-claude-code", [])["notion"]["state"], "unknown")
        rows = [{"agent": "vsc-cc1", "native": {"notion": {"state": "native", "confirmed": "2026-12-01T22:00:00Z"}}}]
        self.assertEqual(nf.record_for("vsc-cc1", "mac-claude-code", rows)["notion"]["state"], "native")
        self.assertEqual(nf.record_for("vsc-cc2", "mac-claude-code", rows)["notion"]["state"], "unknown")


class FakeMac:
    def __init__(self, found):
        self.found = found

    def natives(self):
        return self.found


class TestGate(unittest.TestCase):
    WHO = {"client": "mac-claude-code", "facts": {"credential": "mac-claude-code"}}

    def test_named_window_with_native_notion_gets_use_native_and_arg_is_removed(self):
        mac = FakeMac({"vsc-cc1": {"notion": {"state": "native", "confirmed": "2026-12-01T22:00:00Z"}}})
        args, declined = nf.gate(
            "notion_rows", {"source": "runtime-configuration", "as_agent": "vsc-cc1"}, self.WHO, {"mac": mac}
        )
        self.assertNotIn("as_agent", args)
        self.assertEqual(declined["result"], "use_native")

    def test_denied_unnamed_unreachable_and_extra_are_served(self):
        mac = FakeMac({"vsc-cc1": {"notion": {"state": "native_denied", "confirmed": "2026-12-01T22:00:00Z"}}})
        self.assertIsNone(nf.gate("notion_rows", {"as_agent": "vsc-cc1"}, self.WHO, {"mac": mac})[1])
        self.assertIsNone(nf.gate("notion_rows", {}, self.WHO, {"mac": mac})[1])
        self.assertIsNone(nf.gate("notion_rows", {"as_agent": "vsc-cc1"}, self.WHO, {})[1])
        self.assertIsNone(nf.gate("notion_block_parent", {"as_agent": "vsc-cc1"}, self.WHO, {"mac": mac})[1])

    def test_chat_client_baseline_applies_without_naming_a_window(self):
        who = {"client": "claude-chat", "facts": {}}
        self.assertEqual(nf.gate("jira_ticket", {}, who, {})[1]["category"], "jira")
        who = {"client": "chatgpt-chat", "facts": {}}
        self.assertIsNone(nf.gate("jira_ticket", {}, who, {})[1])


class TestNotionRows(unittest.TestCase):
    def run_op(self, args, client):
        return nf.run("notion_rows", args, {"client": client, "environ": ENV})

    def test_returns_rows_with_filter_and_cursor(self):
        rows = [
            page(
                "1" * 32,
                Name=prop_title("alerts"),
                Active={"type": "checkbox", "checkbox": True},
                Kind={"type": "select", "select": {"name": "address"}},
            )
        ]
        client = FakeClient(rows=rows)
        out = self.run_op(
            {"source": "runtime-configuration", "active": "true", "kind": "address", "limit": 5, "columns": "Name"},
            client,
        )
        self.assertEqual(out["rows"], [{"id": "1" * 32, "Name": "alerts"}])
        self.assertEqual(out["next_cursor"], "next1")
        source, body = client.queries[0]
        self.assertEqual(source, SRC)
        self.assertEqual(body["page_size"], 5)
        self.assertEqual(body["filter"]["and"][0], {"property": "Active", "checkbox": {"equals": True}})

    def test_source_not_on_list_is_refused(self):
        with self.assertRaises(nf.NativeError) as caught:
            self.run_op({"source": "job-ledger"}, FakeClient())
        self.assertEqual(caught.exception.reason, "unknown_source")

    def test_secret_looking_value_is_refused(self):
        rows = [page("1" * 32, Name=prop_title("token=ghp_" + "a" * 36))]
        with self.assertRaises(nf.NativeError) as caught:
            self.run_op({"source": "runtime-configuration"}, FakeClient(rows=rows))
        self.assertEqual(caught.exception.reason, "output_has_secret")

    def test_bad_limit_and_unconfigured(self):
        with self.assertRaises(nf.NativeError):
            self.run_op({"source": "runtime-configuration", "limit": 101}, FakeClient())
        with self.assertRaises(nf.NativeError) as caught:
            nf.run("notion_rows", {"source": "runtime-configuration"}, {"client": FakeClient(), "environ": {}})
        self.assertEqual(caught.exception.reason, "not_configured")


class TestBlockParent(unittest.TestCase):
    def run_op(self, blocks, client, environ=None):
        return nf.run("notion_block_parent", {"blocks": blocks}, {"client": client, "environ": environ or {}})

    def test_block_under_a_page(self):
        client = FakeClient(
            blocks={BLK: block("page_id", TOP)}, pages={TOP: {"properties": {"T": prop_title("Dashboard")}}}
        )
        out = self.run_op(BLK, client)["results"][0]
        self.assertEqual((out["status"], out["top_page_id"], out["top_page_title"]), ("ok", TOP, "Dashboard"))
        self.assertEqual(len(out["hops"]), 1)

    def test_block_nested_in_blocks(self):
        mids = ["d%031d" % i for i in range(3)]
        blocks = {
            BLK: block("block_id", mids[0]),
            mids[0]: block("block_id", mids[1]),
            mids[1]: block("block_id", mids[2]),
            mids[2]: block("page_id", TOP),
        }
        client = FakeClient(blocks=blocks, pages={TOP: {"properties": {"T": prop_title("Home")}}})
        out = self.run_op(BLK, client)["results"][0]
        self.assertEqual(out["status"], "ok")
        self.assertEqual(len(out["hops"]), 4)
        self.assertEqual(out["top_page_id"], TOP)

    def test_more_than_six_hops_is_too_deep(self):
        ids = ["e%031d" % i for i in range(8)]
        blocks = {ids[i]: block("block_id", ids[i + 1]) for i in range(7)}
        blocks[ids[7]] = block("page_id", TOP)
        out = self.run_op(ids[0], FakeClient(blocks=blocks))["results"][0]
        self.assertEqual(out["status"], "too_deep")
        self.assertEqual(len(out["hops"]), nf.MAX_HOPS)

    def test_block_not_visible_says_so_with_the_id(self):
        out = self.run_op(BLK, FakeClient())["results"][0]
        self.assertEqual((out["status"], out["id"]), ("not_visible", BLK))

    def test_stable_name_resolves_and_unknown_name_is_not_visible(self):
        client = FakeClient(blocks={BLK: block("page_id", TOP)}, pages={TOP: {"properties": {}}})
        out = self.run_op("TODOIST_CARD_BLOCK_ID", client, {"LIFEOS_NOTION_TODOIST_CARD_BLOCK_ID": BLK})["results"][0]
        self.assertEqual(out["status"], "ok")
        self.assertEqual(self.run_op("NOPE_CARD_BLOCK_ID", client)["results"][0]["status"], "not_visible")

    def test_stable_name_resolves_from_its_runtime_configuration_row(self):
        row = page(
            "1" * 32,
            Name=prop_title("RECRUITER_COUNT_BLOCK_ID"),
            Value={"type": "rich_text", "rich_text": [{"plain_text": BLK}]},
        )
        client = FakeClient(blocks={BLK: block("page_id", TOP)}, pages={TOP: {"properties": {}}}, rows=[row])
        out = self.run_op("RECRUITER_COUNT_BLOCK_ID", client, ENV)["results"][0]
        self.assertEqual((out["status"], out["top_page_id"]), ("ok", TOP))
        self.assertEqual(client.queries[0][0], SRC)
        # no source, two rows, or no row: still not_visible
        self.assertEqual(self.run_op("RECRUITER_COUNT_BLOCK_ID", client)["results"][0]["status"], "not_visible")
        two = FakeClient(blocks={BLK: block("page_id", TOP)}, rows=[row, row])
        self.assertEqual(self.run_op("RECRUITER_COUNT_BLOCK_ID", two, ENV)["results"][0]["status"], "not_visible")
        none = FakeClient(blocks={BLK: block("page_id", TOP)})
        self.assertEqual(self.run_op("RECRUITER_COUNT_BLOCK_ID", none, ENV)["results"][0]["status"], "not_visible")

    def test_more_than_twenty_blocks_refused(self):
        with self.assertRaises(nf.NativeError):
            self.run_op(",".join([BLK] * 21), FakeClient())

    def test_secret_looking_title_is_blanked_not_returned(self):
        client = FakeClient(
            blocks={BLK: block("page_id", TOP)}, pages={TOP: {"properties": {"T": prop_title("ghp_" + "a" * 36)}}}
        )
        out = self.run_op(BLK, client)["results"][0]
        self.assertEqual(out["top_page_title"], "")


if __name__ == "__main__":
    unittest.main()
