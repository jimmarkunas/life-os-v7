"""Adapt the paced Gmail client to the application port."""

from lifeos.platform import gmail as _client
from lifeos.platform.gmail_port import GmailPort

GmailError = _client.GmailError
error_code = _client.error_code
is_rate_limit = _client.is_rate_limit
_find_text = _client._find_text


def __getattr__(name: str):
    if name in {"API", "TOKEN_URL", "MAX_LIST_PAGES"}:
        return getattr(_client, name)
    raise AttributeError(name)


class GmailAdapter(_client.Gmail, GmailPort):
    """Concrete port backed by the existing Gmail REST client."""


Gmail = GmailAdapter

__all__ = [
    "API", "TOKEN_URL", "MAX_LIST_PAGES", "Gmail", "GmailAdapter", "GmailError", "GmailPort",
    "error_code", "is_rate_limit", "_find_text",
]
