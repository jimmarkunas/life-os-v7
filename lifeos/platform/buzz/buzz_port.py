"""The Buzz operations used by LIFE OS callers."""

from typing import Any, Protocol


class BuzzPort(Protocol):
    """Structural interface for the Buzz relay."""

    def list_channels(self, community: str, limit: int | None = None) -> Any: ...

    def get_messages(self, community: str, channel: str, limit: int | None = None) -> Any: ...

    def get_addressed(
        self, community: str, channel: str | None = None, limit: int | None = None, before: Any = None
    ) -> Any: ...

    def messages_page(
        self, community: str, channel: str, limit: int | None = None, cursor: str | None = None
    ) -> Any: ...

    def addressed_page(
        self, community: str, channel: str | None = None, limit: int | None = None, cursor: str | None = None
    ) -> Any: ...

    def thread_page(self, community: str, root: str, limit: int | None = None, cursor: str | None = None) -> Any: ...

    def evidence_page(
        self,
        community: str,
        etype: str | None = None,
        case: str | None = None,
        channel: str | None = None,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> Any: ...

    def get_event(self, community: str, event_id: str) -> Any: ...

    def channel_info(self, community: str, channel: str) -> Any: ...

    def search_messages(
        self, community: str, query: str, channel: str | None = None, limit: int | None = None
    ) -> Any: ...

    def post_message(
        self,
        community: str,
        channel: str,
        text: str,
        idempotency_key: str,
        recipient: str | None = None,
        etype: str | None = None,
        case: str | None = None,
        reply_to: str | None = None,
        flat: bool = False,
    ) -> Any: ...
