"""First-class memory tools: the rewrite into the `buzz_read` alias, the reply unwrap and the tool entries."""

import json
import unittest

from lifeos.platform import memory_honcho, memory_tools as T

OPS = tuple(memory_honcho.OPS)


def call(name, arguments):
    return {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": name, "arguments": arguments}}


def reply(payload):
    return {"jsonrpc": "2.0", "id": 7, "result": {"content": [{"type": "text", "text": json.dumps(payload)}]}}


class Rules(unittest.TestCase):
    """The shared assistant rules every client receives at connect: what a coding agent may store straight away."""

    def test_a_coding_agent_stores_marked_lines_and_a_session_wrap_up_straight_to_memory_with_limits(self):
        rules = T.rules_text()
        self.assertLess(len(rules), 6000)  # the whole text is sent: nothing is cut off
        lines = {line.split(" ", 1)[0]: line for line in rules.splitlines()}
        self.assertIn("[memory-ok]", lines["4a."])
        self.assertIn("no Jira ticket", lines["4a."])
        self.assertIn("at most 5", lines["4b."])
        self.assertIn("forget that", lines["4b."])
        self.assertIn("Nothing he did not say himself", lines["4b."])
        self.assertIn("At most 10 a day", lines["4."])  # the daily limit and the never-store list still bind both


class Rewrite(unittest.TestCase):
    def test_a_memory_tool_call_becomes_the_alias_with_nested_arguments_and_no_community(self):
        msg = T.as_buzz_read(call("memory_recall", {"workspace": "Personal", "query": "q", "community": "x"}), OPS)
        self.assertEqual(msg["params"]["name"], "buzz_read")
        self.assertEqual(
            msg["params"]["arguments"],
            {"operation": "memory_recall", "arguments": {"workspace": "Personal", "query": "q"}},
        )
        self.assertEqual(msg["_memory_tool"], "memory_recall")

    def test_any_other_message_is_unchanged(self):
        for msg in (call("buzz_read", {"operation": "list_channels"}), {"method": "tools/list"}, call("memory_x", {})):
            self.assertIs(T.as_buzz_read(msg, OPS), msg)

    def test_non_object_arguments_become_empty_so_the_workspace_check_refuses_them(self):
        msg = T.as_buzz_read(call("memory_recall", "not an object"), OPS)
        self.assertEqual(msg["params"]["arguments"]["arguments"], {})


class Unwrap(unittest.TestCase):
    marked = {"_memory_tool": "memory_recall"}

    def text(self, out):
        return json.loads(out["result"]["content"][0]["text"])

    def test_an_ok_reply_becomes_the_operation_data(self):
        out = T.unwrap(
            reply({"contract": "c", "operation": "memory_recall", "ok": True, "data": {"count": 1}}), self.marked
        )
        self.assertEqual(self.text(out), {"ok": True, "count": 1})

    def test_a_refusal_keeps_only_its_fixed_fields(self):
        out = T.unwrap(
            reply({"contract": "c", "ok": False, "error": "access_denied", "reason": "no_grant"}), self.marked
        )
        self.assertEqual(self.text(out), {"ok": False, "error": "access_denied", "reason": "no_grant"})

    def test_an_alias_call_or_an_unreadable_reply_is_unchanged(self):
        r = reply({"ok": True, "data": {}})
        self.assertIs(T.unwrap(r, {}), r)
        bad = {"result": {"content": [{"type": "text", "text": "not json"}]}}
        self.assertIs(T.unwrap(bad, self.marked), bad)


class Entries(unittest.TestCase):
    def test_every_operation_has_an_entry_with_personal_only_and_honest_hints(self):
        entries = T.tool_entries()
        self.assertEqual(tuple(entries), OPS)
        for name, entry in entries.items():
            self.assertEqual(entry["inputSchema"]["properties"]["workspace"]["enum"], ["Personal"], name)
            self.assertFalse(entry["inputSchema"]["additionalProperties"], name)
            self.assertEqual(entry["annotations"]["readOnlyHint"], name in ("memory_recall", "memory_ask"), name)
            self.assertEqual(entry["annotations"]["destructiveHint"], name == "memory_revoke", name)

    def test_a_caller_whose_grants_cannot_be_read_is_offered_no_memory_tool(self):
        listing = {"result": {"tools": [{"name": "buzz_read"}]}}
        out = T.add_tools(listing, {"method": "tools/list"}, {"facts": {"credential": "nobody"}}, object())
        self.assertEqual(out["result"]["tools"], [{"name": "buzz_read"}])


class Direct(unittest.TestCase):
    def test_a_direct_tool_call_becomes_the_alias_with_nested_arguments_and_is_marked(self):
        msg = T.as_buzz_read(
            call("calendar_events", {"account": "personal", "time_min": "a", "time_max": "b", "community": "x"}), OPS
        )
        self.assertEqual(msg["params"]["name"], "buzz_read")
        self.assertEqual(
            msg["params"]["arguments"],
            {"operation": "calendar_events", "arguments": {"account": "personal", "time_min": "a", "time_max": "b"}},
        )
        self.assertEqual(msg["_memory_tool"], "calendar_events")

    def test_the_direct_tools_are_read_only_with_the_two_accounts_and_closed_schemas(self):
        entries = T.direct_entries()
        self.assertEqual(
            tuple(entries),
            (
                "calendar_events",
                "calendar_list",
                "gmail_search",
                "gmail_read",
                "drive_search",
                "drive_read",
                "granola_search",
                "granola_read",
                "todoist_tasks",
                "todoist_projects",
                "jim_context",
                "graph_see",
            ),
        )
        for name, entry in entries.items():
            self.assertTrue(entry["annotations"]["readOnlyHint"], name)
            self.assertFalse(entry["inputSchema"]["additionalProperties"], name)
        props = entries["calendar_events"]["inputSchema"]
        self.assertEqual(props["properties"]["account"]["enum"], ["personal", "bytalos"])
        self.assertEqual(props["required"], ["account", "time_min", "time_max"])

    def test_the_memory_tool_list_is_unchanged_by_the_direct_tools(self):
        self.assertEqual(tuple(T.tool_entries()), OPS)

    def test_an_ungranted_alias_call_still_passes_untouched_through_retired(self):
        self.assertIsNone(T.retired(call("buzz_read", {"operation": "calendar_events", "arguments": {}}), OPS))


class Retired(unittest.TestCase):
    def test_a_memory_operation_through_the_alias_becomes_the_first_class_call(self):
        for name in ("buzz_read", "buzz_publish"):
            out = T.resolve_alias(
                call(
                    name,
                    {
                        "operation": "memory_store",
                        "community": "x",
                        "arguments": json.dumps({"text": "t"}),
                        "workspace": "Personal",
                    },
                ),
                OPS,
            )
            self.assertEqual(
                (out["params"]["name"], out["params"]["arguments"], out["_alias_resolved"]),
                ("memory_store", {"text": "t", "workspace": "Personal"}, True),
            )
            self.assertIsNone(T.retired(call(name, {"operation": "memory_store"}), OPS))
        self.assertEqual(
            T.as_buzz_read(
                T.resolve_alias(call("buzz_read", {"operation": "memory_recall", "arguments": {"query": "q"}}), OPS),
                OPS,
            )["params"]["arguments"],
            {"operation": "memory_recall", "arguments": {"query": "q"}},
        )

    def test_a_first_class_call_and_any_other_operation_pass(self):
        self.assertIsNone(T.retired(T.as_buzz_read(call("memory_recall", {"workspace": "Personal"}), OPS), OPS))
        self.assertIsNone(T.retired(call("buzz_read", {"operation": "list_channels"}), OPS))
        self.assertIsNone(T.retired({"method": "tools/list"}, OPS))
