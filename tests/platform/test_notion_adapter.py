import ast
import unittest
from pathlib import Path
from unittest import mock

from lifeos.platform import notion_adapter


class StubNotionClient:
    """Minimal in-test stand-in until the shared Notion fake lands."""

    def __init__(self):
        self.source = "source"
        self.calls = 0
        self.seen = []

    def _record(self, name, *args):
        self.seen.append((name, args))
        self.calls += 1
        return name

    def call(self, method, path, body=None):
        self._record("call", method, path, body)
        return {"id": "page-id"} if method == "POST" and path == "/pages" else "call"

    def call_once(self, method, path, body=None, version=None, rate_retries=None):
        self._record("call_once", method, path, body, version, rate_retries)
        return "call_once"


class NotionAdapterTests(unittest.TestCase):
    def test_port_methods_delegate_to_the_one_http_client_adapter_wraps(self):
        fake = StubNotionClient()
        with mock.patch.object(notion_adapter._client, "Client", return_value=fake):
            client = notion_adapter.NotionAdapter({"NOTION_API_TOKEN": "synthetic-token"})

        page_id = "11111111-1111-4111-8111-111111111111"
        self.assertEqual((client.source, client.calls), ("source", 0))
        self.assertEqual(client.call("GET", "/pages/p"), "call")
        self.assertEqual(client.call_once("PATCH", "/pages/p", {}), "call_once")
        self.assertEqual(client.query_data_source("s", {}), "call")
        self.assertEqual(client.get_page(page_id), "call")
        self.assertEqual(client.update_page_properties(page_id, {"Name": {}}), "call_once")
        self.assertEqual(client.update_block(page_id, "paragraph", []), "call_once")
        self.assertEqual(client.create({}, []), "page-id")
        self.assertEqual(
            [name for name, _ in fake.seen],
            ["call", "call_once", "call", "call", "call_once", "call_once", "call"],
        )
        self.assertEqual(client.calls, 7)

    def test_the_adapter_is_the_only_direct_importer_of_the_http_client(self):
        root = Path(__file__).parents[2]
        imports = []
        for folder in ("lifeos", "tests", "tools"):
            for path in (root / folder).rglob("*.py"):
                tree = ast.parse(path.read_text())
                for node in ast.walk(tree):
                    if isinstance(node, ast.ImportFrom) and (
                        node.module == "lifeos.platform.notion_client"
                        or (
                            node.module == "lifeos.platform"
                            and any(alias.name == "notion_client" for alias in node.names)
                        )
                    ):
                        imports.append(path.relative_to(root).as_posix())
        self.assertEqual(imports, ["lifeos/platform/notion_adapter.py"])


if __name__ == "__main__":
    unittest.main()
