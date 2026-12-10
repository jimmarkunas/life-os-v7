"""The Notion operations used by LIFE OS callers."""

from __future__ import annotations

from typing import Any, Protocol


class NotionPort(Protocol):
    """The exact client surface used by application code."""

    source: str
    calls: int

    @staticmethod
    def _page_id(page_id: Any) -> str: ...

    def call(self, method: str, path: str, body: Any = None) -> Any: ...

    def call_once(
        self, method: str, path: str, body: Any = None, version: str | None = None, rate_retries: int | None = None
    ) -> Any: ...

    def query_data_source(self, source_id: str | None = None, body: dict[str, Any] | None = None) -> Any: ...

    def get_page(self, page_id: Any) -> Any: ...

    def update_page_properties(self, page_id: Any, properties: dict[str, Any]) -> Any: ...

    def update_block(self, block_id: Any, kind: str, rich: list[dict[str, Any]]) -> Any: ...

    def create(self, props: dict[str, Any], blocks: list[dict[str, Any]]) -> str: ...
