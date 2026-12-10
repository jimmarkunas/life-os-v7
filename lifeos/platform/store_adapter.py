"""Adapt the snapshot store to the application port."""

from lifeos.platform import snapshot_store as _client
from lifeos.platform.store_port import StorePort


class StoreAdapter(_client.Store, StorePort):
    """Concrete port backed by the existing snapshot-store implementation."""


Store = StoreAdapter

__all__ = ["Store", "StoreAdapter", "StorePort"]
