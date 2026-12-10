"""The snapshot-store operations used by LIFE OS callers."""

from collections.abc import Callable
from typing import Any, Protocol


class StorePort(Protocol):
    """Structural interface for a keyed snapshot store."""

    table: str
    key_column: str
    schema: tuple[str, ...]

    def ensure(self, connection: Any) -> None: ...

    def save(self, connection: Any, key: Any, snapshot: dict[str, Any]) -> None: ...

    def load(self, connection: Any, key: Any) -> dict[str, Any] | None: ...

    def save_verified(self, connection: Any, key: Any, snapshot: dict[str, Any],
                      fail: Callable[[str], BaseException]) -> None: ...
