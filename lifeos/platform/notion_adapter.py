"""Adapt the Notion HTTP client to the small operation port used across LIFE OS."""

from __future__ import annotations

from typing import Any

from lifeos.platform import limits, notion_client as _client
from lifeos.platform.notion_port import NotionPort

API = _client.API
VERSION = _client.VERSION
NotionError = _client.NotionError
rich_text = _client.rich_text
split_text = _client._pieces


class NotionAdapter(NotionPort):
    """Wrap the paced HTTP client and keep callers behind the port methods."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self._client = _client.Client(*args, **kwargs)

    @property
    def source(self) -> str:
        return self._client.source

    @property
    def calls(self) -> int:
        return self._client.calls

    @staticmethod
    def _page_id(page_id: Any) -> str:
        return _client.Client._page_id(page_id)

    def call(self, method: str, path: str, body: Any = None) -> Any:
        return self._client.call(method, path, body)

    def call_once(
        self, method: str, path: str, body: Any = None, version: str | None = None, rate_retries: int | None = None
    ) -> Any:
        if version is None and rate_retries is None:
            return self._client.call_once(method, path, body)
        return self._client.call_once(method, path, body, version, rate_retries)

    def query_data_source(self, source_id: str | None = None, body: dict[str, Any] | None = None) -> Any:
        source = (source_id or self.source).strip().replace("collection://", "")
        if not source or any(
            ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-" for ch in source
        ):
            raise NotionError("NOTION_SOURCE_INVALID")
        return self.call("POST", f"/data_sources/{source}/query", body or {"page_size": limits.NOTION_PAGE_SIZE})

    def get_page(self, page_id: Any) -> Any:
        return self.call("GET", f"/pages/{self._page_id(page_id)}")

    def update_page_properties(self, page_id: Any, properties: dict[str, Any]) -> Any:
        if not isinstance(properties, dict) or not properties:
            raise NotionError("NOTION_PROPERTIES_INVALID")
        return self.call_once("PATCH", f"/pages/{self._page_id(page_id)}", {"properties": properties})

    def update_block(self, block_id: Any, kind: str, rich: list[dict[str, Any]]) -> Any:
        if kind not in ("heading_1", "heading_2", "heading_3", "paragraph", "callout") or not isinstance(rich, list):
            raise NotionError("NOTION_PROPERTIES_INVALID")
        return self.call_once("PATCH", f"/blocks/{self._page_id(block_id)}", {kind: {"rich_text": rich}})

    def create(self, props: dict[str, Any], blocks: list[dict[str, Any]]) -> str:
        first = blocks[: limits.NOTION_MAX_CHILD_BLOCKS]
        rest = blocks[limits.NOTION_MAX_CHILD_BLOCKS :]
        page = self.call(
            "POST",
            "/pages",
            {
                "parent": {"type": "data_source_id", "data_source_id": self.source},
                "properties": props,
                "children": first,
            },
        )
        for start in range(0, len(rest), limits.NOTION_MAX_CHILD_BLOCKS):
            self.call(
                "PATCH",
                f"/blocks/{page['id']}/children",
                {"children": rest[start : start + limits.NOTION_MAX_CHILD_BLOCKS]},
            )
        return page["id"]


# Keep the established constructor spelling for existing callers.
Client = NotionAdapter

__all__ = ["API", "VERSION", "Client", "NotionAdapter", "NotionError", "NotionPort", "rich_text", "split_text"]
