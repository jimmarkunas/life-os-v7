"""(synthetic) Governed Notion writes against an in-memory fake Notion."""

import json
import unittest

from lifeos.platform import notion_write as W
from lifeos.platform.notion_client import NotionError

PARENT = "a" * 32
ROW_SOURCE = "b" * 32
OUTSIDE = "c" * 32
ENV = {
    "LIFEOS_NOTION_WRITE_PARENTS": f"tests=page:{PARENT},rows=data_source:{ROW_SOURCE}",
    "NOTION_READONLY_TOKEN": "tok-xxxxxxxx",
}


class FakeNotion:
    """The Notion calls the module makes, held in memory. `lose_reply` applies the next POST /pages then fails it."""

    def __init__(self):
        self.pages, self.children, self.calls, self.n, self.lose_reply = {}, {}, [], 0, False
        self.pages[PARENT] = self._page(PARENT, {"type": "workspace", "workspace": True}, "Tests")
        self.pages[OUTSIDE] = self._page(OUTSIDE, {"type": "workspace", "workspace": True}, "Outside")
        self.children[PARENT] = []

    def _page(self, ident, parent, title, extra=None):
        return {
            "id": ident,
            "parent": parent,
            "archived": False,
            "properties": {"Name": {"type": "title", "title": [{"plain_text": title}]}, **(extra or {})},
        }

    def get_page(self, page_id):
        page = self.pages.get(page_id.replace("-", ""))
        if page is None:
            raise NotionError("NOTION_HTTP_404")
        return page

    def _store(self, body):
        self.n += 1
        ident = f"{self.n:032x}"
        parent = body["parent"]
        title = body["properties"][next(iter(body["properties"]))]["title"][0]["text"]["content"]
        self.pages[ident] = self._page(
            ident,
            parent,
            title,
            {
                "Status": {"type": "select", "select": None},
                "Count": {"type": "number", "number": None},
                "Rel": {"type": "relation", "relation": []},
            },
        )
        self.children[ident] = [self._shape(b) for b in body.get("children", [])]
        if parent["type"] == "page_id":
            self.children[parent["page_id"]].append(
                {"object": "block", "type": "child_page", "id": ident, "child_page": {"title": title}}
            )
        return {"id": ident}

    @staticmethod
    def _shape(block):
        kind = block["type"]
        rich = [
            {"plain_text": r["text"]["content"], "text": r["text"], "href": (r["text"].get("link") or {}).get("url")}
            for r in block[kind]["rich_text"]
        ]
        return {"object": "block", "type": kind, kind: {"rich_text": rich}}

    def call_once(self, method, path, body=None, **_):
        self.calls.append((method, path, body))
        if method == "POST" and path == "/pages":
            made = self._store(body)
            if self.lose_reply:
                self.lose_reply = False
                raise NotionError("NOTION_NETWORK")
            return made
        if method == "PATCH" and path.endswith("/children"):
            self.children[path.split("/")[2]] += [self._shape(b) for b in body["children"]]
            return {}
        raise AssertionError((method, path))

    def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        if method == "GET" and path.startswith("/blocks/"):
            return {"results": self.children[path.split("/")[2]], "has_more": False}
        if method == "GET" and path.startswith("/data_sources/"):
            return {"properties": {"Name": {"type": "title"}}}
        raise AssertionError((method, path))

    def query_data_source(self, source_id, body):
        self.calls.append(("QUERY", source_id, body))
        want = body["filter"]["title"]["equals"]
        return {
            "results": [
                p
                for p in self.pages.values()
                if p["parent"].get("data_source_id") == source_id
                and p["properties"]["Name"]["title"][0]["plain_text"] == want
            ]
        }

    def update_page_properties(self, page_id, properties):
        self.calls.append(("UPDATE", page_id, properties))
        for name, value in properties.items():
            kind = self.pages[page_id]["properties"][name]["type"]
            data = value[kind]
            self.pages[page_id]["properties"][name][kind] = (
                [{"plain_text": r["text"]["content"]} for r in data] if kind in W.TEXT_PROPS else data
            )


def state():
    fake = FakeNotion()
    return fake, {"client": fake, "parents": W.parents_from_env(ENV)}


def run(st, **args):
    return W.run("notion_write", args, st)


class Config(unittest.TestCase):
    def test_parents_come_from_names_and_bad_entries_are_dropped(self):
        env = {
            "LIFEOS_NOTION_WRITE_PARENTS": f"ok=page:{PARENT}, Bad Name=page:{PARENT},x=file:{PARENT},y=page:zz,rows=data_source:{ROW_SOURCE}"
        }
        self.assertEqual(W.parents_from_env(env), {"ok": ("page", PARENT), "rows": ("data_source", ROW_SOURCE)})
        self.assertEqual(W.parents_from_env({}), {})

    def test_unconfigured_refuses(self):
        for st in ({"client": None, "parents": {}}, {"client": FakeNotion(), "parents": {}}):
            with self.assertRaises(W.NotionWriteError) as caught:
                run(st, action="create_page", parent="tests", title="t")
            self.assertEqual(caught.exception.reason, "not_configured")

    def test_wire_needs_token_and_parents(self):
        for env, ok in (
            (ENV, True),
            ({"NOTION_READONLY_TOKEN": "t-xxxxxxxx"}, False),
            ({k: v for k, v in ENV.items() if k != "NOTION_READONLY_TOKEN"}, False),
        ):
            st = {}
            W.wire(env, st)
            self.assertEqual(st["client"] is not None, ok)

    def test_route_and_operation_are_one_notion_write(self):
        self.assertEqual(W.route("notion_write", {}, "x"), ("personal", "write", "notion-write", "notion"))
        self.assertEqual(list(W.OPS), ["notion_write"])


class Refusals(unittest.TestCase):
    def test_only_three_actions_exist(self):
        _, st = state()
        for action in ("delete", "archive", "move", "share", "set_permissions", "trash", "", None):
            with self.assertRaises(W.NotionWriteError) as caught:
                run(st, action=action)
            self.assertEqual(caught.exception.reason, "action_not_allowed", action)

    def test_a_parent_outside_the_list_is_refused(self):
        fake, st = state()
        for name in ("elsewhere", OUTSIDE, None):
            with self.assertRaises(W.NotionWriteError) as caught:
                run(st, action="create_page", parent=name, title="t")
            self.assertEqual(caught.exception.reason, "parent_not_allowed")
        self.assertFalse([c for c in fake.calls if c[0] == "POST"])

    def test_a_page_outside_the_list_cannot_be_appended_or_updated(self):
        fake, st = state()
        for args in (
            {"action": "append_blocks", "text": "x"},
            {"action": "update_properties", "properties": '{"Name": "x"}'},
        ):
            with self.assertRaises(W.NotionWriteError) as caught:
                run(st, page_id=OUTSIDE, **args)
            self.assertEqual(caught.exception.reason, "parent_not_allowed")
        self.assertEqual(fake.children.get(OUTSIDE), None)

    def test_secrets_and_bad_arguments_are_refused(self):
        _, st = state()
        for args, reason in (
            ({"title": "t", "text": "key sk-ant-api03-" + "a" * 40}, "content_has_secret"),
            ({"title": "two\nlines"}, "bad_argument"),
            ({"title": ""}, "bad_argument"),
            ({"title": "t" * 201}, "bad_argument"),
            ({"title": "t", "text": "x" * 20001}, "bad_argument"),
            ({"title": "t", "request_id": "has space"}, "bad_argument"),
            ({"title": "t", "text": "\n".join("line %d" % i for i in range(91))}, "too_many_blocks"),
        ):
            with self.assertRaises(W.NotionWriteError) as caught:
                run(st, action="create_page", parent="tests", **args)
            self.assertEqual(caught.exception.reason, reason, args)


class Create(unittest.TestCase):
    def test_creates_one_page_and_reads_it_back(self):
        fake, st = state()
        out = run(
            st, action="create_page", parent="tests", title="Proof", text="# Head\nplain\n- item", request_id="r1"
        )
        self.assertEqual((out["outcome"], out["read_back"], out["service"]), ("created", "verified", "notion"))
        kinds = [b["type"] for b in fake.children[out["page_id"]]]
        self.assertEqual(kinds, ["paragraph", "heading_1", "paragraph", "bulleted_list_item"])  # marker first
        self.assertEqual(fake.pages[out["page_id"]]["parent"], {"type": "page_id", "page_id": PARENT})

    def test_a_retry_with_the_same_inputs_cannot_create_a_second_page(self):
        fake, st = state()
        first = run(st, action="create_page", parent="tests", title="Once", text="body", request_id="r1")
        again = run(st, action="create_page", parent="tests", title="Once", text="body", request_id="r1")
        self.assertEqual((again["outcome"], again["page_id"]), ("already_created", first["page_id"]))
        self.assertEqual(len([p for p in fake.pages.values() if p["parent"].get("page_id") == PARENT]), 1)
        other = run(st, action="create_page", parent="tests", title="Once", text="body", request_id="r2")
        self.assertEqual(other["outcome"], "created")

    def test_a_lost_reply_is_found_by_the_retry_not_recreated(self):
        fake, st = state()
        fake.lose_reply = True
        with self.assertRaises(W.NotionWriteError) as caught:
            run(st, action="create_page", parent="tests", title="Lost", text="b", request_id="r1")
        self.assertEqual(caught.exception.reason, "outcome_unknown")
        again = run(st, action="create_page", parent="tests", title="Lost", text="b", request_id="r1")
        self.assertEqual(again["outcome"], "already_created")
        self.assertEqual(len([p for p in fake.pages.values() if p["parent"].get("page_id") == PARENT]), 1)

    def test_creates_a_row_under_a_data_source(self):
        fake, st = state()
        out = run(st, action="create_page", parent="rows", title="Row", request_id="r1")
        self.assertEqual(fake.pages[out["page_id"]]["parent"], {"type": "data_source_id", "data_source_id": ROW_SOURCE})
        again = run(st, action="create_page", parent="rows", title="Row", request_id="r1")
        self.assertEqual((again["outcome"], again["page_id"]), ("already_created", out["page_id"]))


class AppendAndUpdate(unittest.TestCase):
    def setUp(self):
        self.fake, self.st = state()
        self.page = run(self.st, action="create_page", parent="tests", title="P")["page_id"]

    def test_append_adds_blocks_once_per_request(self):
        out = run(self.st, action="append_blocks", page_id=self.page, text="one\ntwo", request_id="a1")
        self.assertEqual((out["outcome"], out["read_back"]), ("appended", "verified"))
        again = run(self.st, action="append_blocks", page_id=self.page, text="one\ntwo", request_id="a1")
        self.assertEqual(again["outcome"], "already_appended")
        self.assertEqual(len(self.fake.children[self.page]), 1 + 3)  # create marker, then marker + two blocks

    def test_append_to_a_configured_parent_itself_is_allowed(self):
        self.assertEqual(run(self.st, action="append_blocks", page_id=PARENT, text="x")["outcome"], "appended")

    def test_update_sets_plain_properties_and_reads_back(self):
        out = run(
            self.st,
            action="update_properties",
            page_id=self.page,
            properties=json.dumps({"Name": "New", "Status": "Done", "Count": 3}),
        )
        self.assertEqual(
            (out["outcome"], out["read_back"], out["properties"]), ("updated", "verified", ["Count", "Name", "Status"])
        )

    def test_update_refuses_unknown_and_relation_properties_and_bad_json(self):
        for props, reason in (
            ('{"Nope": "x"}', "property_unknown"),
            ('{"Rel": "x"}', "property_not_allowed"),
            ('{"Count": "three"}', "property_not_allowed"),
            ("not json", "bad_argument"),
            ("[]", "bad_argument"),
            ("{}", "bad_argument"),
        ):
            with self.assertRaises(W.NotionWriteError) as caught:
                run(self.st, action="update_properties", page_id=self.page, properties=props)
            self.assertEqual(caught.exception.reason, reason, props)
        self.assertFalse([c for c in self.fake.calls if c[0] == "UPDATE"])

    def test_bad_and_missing_ids(self):
        for page_id, reason in (("nope", "bad_id"), (None, "bad_id"), ("d" * 32, "not_found")):
            with self.assertRaises(W.NotionWriteError) as caught:
                run(self.st, action="append_blocks", page_id=page_id, text="x")
            self.assertEqual(caught.exception.reason, reason)


if __name__ == "__main__":
    unittest.main()
