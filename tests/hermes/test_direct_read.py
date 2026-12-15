"""hermes/mcp/direct_read.py: the read-only Notion and Jira MCP server for Hermes main. Runs the real module over its real stdio; the live proof is on Oracle."""

import json
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(ROOT, "hermes", "mcp", "direct_read.py")
sys.path.insert(0, os.path.join(ROOT, "hermes", "mcp"))
import direct_read as D  # noqa: E402


def talk(mode, *messages, env=None):
    clean = {
        k: v
        for k, v in os.environ.items()
        if k not in ("NOTION_TOKEN", "JIRA_API_TOKEN", "JIRA_EMAIL", "JIRA_BASE_URL")
    }
    done = subprocess.run(
        [sys.executable, SCRIPT, mode],
        input="\n".join(json.dumps(m) for m in messages) + "\n",
        capture_output=True,
        text=True,
        env={**clean, **(env or {})},
        timeout=30,
    )
    return [json.loads(line) for line in done.stdout.splitlines()]


class Server(unittest.TestCase):
    def test_each_mode_lists_only_read_only_tools(self):
        for mode, names in (("notion", {"notion_search", "notion_read_page"}), ("jira", {"jira_issue", "jira_search"})):
            out = talk(
                mode,
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            )
            self.assertEqual(len(out), 2)  # the notification gets no reply
            tools = out[1]["result"]["tools"]
            self.assertEqual({t["name"] for t in tools}, names)
            self.assertTrue(all(t["annotations"]["readOnlyHint"] for t in tools))

    def test_without_its_secret_a_call_is_a_fixed_refusal_and_never_reaches_the_network(self):
        for mode, name, args in (
            ("notion", "notion_search", {"query": "x"}),
            ("jira", "jira_issue", {"key": "LIFE-1"}),
        ):
            out = talk(
                mode, {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}
            )
            self.assertEqual(
                json.loads(out[0]["result"]["content"][0]["text"]), {"ok": False, "error": "not_configured"}
            )

    def test_bad_arguments_and_unknown_tools_are_refused(self):
        env = {
            "JIRA_BASE_URL": "https://example.invalid",
            "JIRA_EMAIL": "agent@example.com",
            "JIRA_API_TOKEN": "t",
            "NOTION_TOKEN": "t",
        }
        for mode, name, args, code in (
            ("jira", "jira_issue", {"key": "../../rest/api/3/myself"}, "invalid_argument"),
            ("notion", "notion_read_page", {"page_id": "not-a-page"}, "invalid_argument"),
            ("jira", "jira_delete", {}, "unknown_tool"),
        ):
            out = talk(
                mode,
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}},
                env=env,
            )
            self.assertEqual(json.loads(out[0]["result"]["content"][0]["text"])["error"], code)


class Reads(unittest.TestCase):
    def test_only_get_and_the_notion_search_post_can_leave_the_process(self):
        for method, url in (
            ("POST", "https://x.atlassian.net/rest/api/3/issue"),
            ("PUT", "https://x/y"),
            ("DELETE", "https://x/y"),
            ("PATCH", "https://x/y"),
        ):
            with self.assertRaises(D.Refused):
                D.call(method, url, {})

    def test_atlassian_document_text(self):
        doc = {
            "type": "doc",
            "content": [
                {"type": "paragraph", "content": [{"type": "text", "text": "Jim decided"}]},
                {"type": "paragraph", "content": [{"type": "text", "text": "Notion holds it"}]},
            ],
        }
        self.assertEqual(D.adf_text(doc).strip(), "Jim decided\nNotion holds it")
        self.assertEqual(D.adf_text(None), "")

    def test_long_text_is_cut_and_says_so(self):
        self.assertIn("[cut at 12000 characters]", D.clip("x" * 12001))
        self.assertEqual(D.clip("short"), "short")


if __name__ == "__main__":
    unittest.main()
