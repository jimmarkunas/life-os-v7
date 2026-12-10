"""Shared in-memory Notion client surface for tests."""

from datetime import datetime, timedelta, timezone

from lifeos.platform import source_lookup as S


class FakeNotion:
    """Dispatch client operations to handlers, with an in-memory block API."""

    def __init__(self, handlers=None, **state):
        self.handlers = dict(handlers or {})
        self.blocks = {}
        self.kids = {}
        self.trash = {}
        self.pages = {}
        self.writes = []
        self.clock = 0
        self.fail_on = None
        self.counter = 0
        self.owner = {}
        self.filler = False
        self.restore_to = "place"
        self.__dict__.update(state)

    def handle(self, name, handler):
        self.handlers[name] = handler
        return self

    def _call(self, name, *args, **kwargs):
        handler = self.handlers.get(name)
        if handler is not None:
            return handler(self, *args, **kwargs)
        default = getattr(self, f"_default_{name}", None)
        if default is not None:
            return default(*args, **kwargs)
        raise AssertionError(f"Unexpected Notion operation: {name}")

    def get(self, path, params=None):
        return self._call("get", path, params)

    def post(self, path, body=None, **kwargs):
        return self._call("post", path, body, **kwargs)

    def patch(self, path, body=None, **kwargs):
        return self._call("patch", path, body, **kwargs)

    def put(self, path, body=None, **kwargs):
        return self._call("put", path, body, **kwargs)

    def delete(self, path, **kwargs):
        return self._call("delete", path, **kwargs)

    def request(self, method, path, params=None, body=None, **kwargs):
        return self._call("request", method, path, params=params, body=body, **kwargs)

    def call(self, method, path, body=None, **kwargs):
        return self._call("call", method, path, body, **kwargs)

    def call_once(self, method, path, body=None, **kwargs):
        return self._call("call_once", method, path, body, **kwargs)

    def query_data_source(self, source_id, body):
        return self._call("query_data_source", source_id, body)

    def update_page_properties(self, page_id, properties):
        return self._call("update_page_properties", page_id, properties)

    def get_page(self, page_id):
        return self._call("get_page", page_id)

    def new_id(self):
        return self._call("new_id")

    def page(self, page_id, title="Row", props=None):
        return self._call("page", page_id, title, props)

    def _fill(self, parts):
        return self._call("_fill", parts)

    def add(self, parent, block, kids=()):
        return self._call("add", parent, block, kids)

    def touch(self, parent):
        return self._call("touch", parent)

    def _pid(self, page_id):
        return self._call("_pid", page_id)

    def _full(self, block):
        return self._call("_full", block)

    def _view(self, block_id):
        return self._call("_view", block_id)

    def make_page(self, client, parent, title):
        return self._call("make_page", client, parent, title)

    def _default_new_id(self):
        self.counter += 1
        return f"22222222-0000-0000-0000-{self.counter:012d}"

    def _default_page(self, page_id, title="Row", props=None):
        self.pages[page_id] = {
            "title": title,
            "props": props or {"Requirement ID": "REQ-84", "Status": "Researching"},
            "edited": 0,
        }
        self.kids.setdefault(page_id.replace("-", ""), [])
        return page_id

    @staticmethod
    def _default__fill(parts):
        for part in parts or []:
            if "plain_text" not in part:
                part["plain_text"] = (part.get("text") or {}).get("content", "")
                part["href"] = ((part.get("text") or {}).get("link") or {}).get("url")

    def _default_add(self, parent, block, kids=()):
        body = block.get(block["type"]) or {}
        self._fill(body.get("rich_text"))
        for cell in body.get("cells") or []:
            self._fill(cell)
        block = dict(block, id=self.new_id(), has_children=bool(kids))
        self.blocks[block["id"]] = block
        key = parent.replace("-", "")
        self.owner[block["id"].replace("-", "")] = self.owner.get(key, key)
        self.kids.setdefault(key, []).append(block["id"])
        for kid in kids:
            self.add(block["id"], kid)
        return block["id"]

    def _default_touch(self, parent):
        key = str(parent or "").replace("-", "")
        root = self.owner.get(key, key)
        for name, page in self.pages.items():
            if name.replace("-", "") == root:
                page["edited"] += 1

    def _default_get_page(self, page_id):
        page = self.pages[self._pid(page_id)]
        stamp = datetime(2026, 12, 1, tzinfo=timezone.utc) + timedelta(minutes=page["edited"])
        return {
            "last_edited_time": stamp.isoformat().replace("+00:00", ".000Z"),
            "properties": {"Name": {"type": "title", "title": [{"plain_text": page["title"]}]}},
        }

    def _default__pid(self, page_id):
        for key in self.pages:
            if key.replace("-", "") == str(page_id).replace("-", ""):
                return key
        raise S.NotionError("NOTION_HTTP_404")

    def _default_call_once(self, method, path, body=None):
        return self.call(method, path, body)

    def _default_call(self, method, path, body=None):
        if method == "GET" and "/children" in path and getattr(self, "omit_cursor", False):
            return {"results": [], "has_more": True, "next_cursor": None}
        if method != "GET":
            self.writes.append((method, path))
            if self.fail_on and self.fail_on(method, path, len(self.writes)):
                raise S.NotionError("NOTION_NETWORK")
        if method == "GET" and "/children" in path:
            parent = path.split("/")[2]
            ids = [i for i in self.kids.get(parent.replace("-", ""), []) if i not in self.trash]
            start = int(path.split("start_cursor=")[1]) if "start_cursor=" in path else 0
            chunk = ids[start : start + 100]
            return {
                "results": [self._view(i) for i in chunk],
                "has_more": start + 100 < len(ids),
                "next_cursor": str(start + 100) if start + 100 < len(ids) else None,
            }
        if method == "PATCH" and path.endswith("/children"):
            parent = path.split("/")[2]
            made = []
            for block in body["children"]:
                kids = block.get(block["type"], {}).pop("children", [])
                made.append({"id": self.add(parent, {k: v for k, v in block.items()}, kids)})
            self.touch(parent)
            return {"results": made}
        if method == "DELETE":
            block = path.split("/")[2]
            self.trash[self._full(block)] = True
            self.touch(block)
            return {}
        if method == "PATCH" and path.startswith("/blocks/") and body.get("in_trash") is False:
            full = self._full(path.split("/")[2])
            self.trash.pop(full, None)
            for ids in self.kids.values():
                if full in ids and self.restore_to in ("end", "front"):
                    ids.remove(full)
                    ids.insert(len(ids) if self.restore_to == "end" else 0, full)
            self.touch(path.split("/")[2])
            return {}
        if method == "PATCH" and path.startswith("/pages/"):
            self.trash[self._pid(path.split("/")[2])] = True
            return {}
        raise AssertionError((method, path))

    def _default__full(self, block):
        for key in self.blocks:
            if key.replace("-", "") == block.replace("-", ""):
                return key
        raise AssertionError(block)

    def _default__view(self, block_id):
        block = dict(self.blocks[block_id])
        block["has_children"] = bool(self.kids.get(block_id.replace("-", "")))
        return block

    def _default_make_page(self, client, parent, title):
        page = self.new_id()
        self.pages[page] = {"title": title, "props": {}, "edited": 0}
        self.kids[page.replace("-", "")] = []
        self.owner[page.replace("-", "")] = page.replace("-", "")
        if self.filler:
            self.add(page, {"type": "paragraph", "paragraph": {"rich_text": [], "color": "default"}})
        block = {"type": "child_page", "child_page": {"title": title}}
        self.blocks[page] = dict(block, id=page, has_children=True)
        self.kids.setdefault(parent.replace("-", ""), []).append(page)
        self.touch(parent)
        return page

    def __getattr__(self, name):
        if name not in self.handlers:
            raise AttributeError(name)

        def call(*args, **kwargs):
            return self._call(name, *args, **kwargs)

        return call
