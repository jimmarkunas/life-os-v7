import ast
import unittest
from pathlib import Path
from unittest import mock

from lifeos.platform.notion import notion_adapter
from tests.fakes.notion import FakeNotion


class NotionAdapterTests(unittest.TestCase):
    def test_port_methods_delegate_to_the_one_http_client_adapter_wraps(self):
        fake = FakeNotion(source="source", calls=0, seen=[])

        def record(name, result):
            def handler(client, *args, **kwargs):
                client.seen.append((name, (*args, *kwargs.values())))
                client.calls += 1
                return result(*args) if callable(result) else result

            return handler

        fake.handle(
            "call", record("call", lambda method, path, body=None: {"id": "page-id"} if path == "/pages" else "call")
        )
        fake.handle("call_once", record("call_once", "call_once"))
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
                        node.module == "lifeos.platform.notion.notion_client"
                        or (
                            node.module == "lifeos.platform.notion"
                            and any(alias.name == "notion_client" for alias in node.names)
                        )
                    ):
                        imports.append(path.relative_to(root).as_posix())
        self.assertEqual(imports, ["lifeos/platform/notion/notion_adapter.py"])


if __name__ == "__main__":
    unittest.main()
