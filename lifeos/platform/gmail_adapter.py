"""Adapt the paced Gmail client to the application port."""

from lifeos.platform import gmail as _client
from lifeos.platform.gmail_port import GmailPort

API = _client.API
TOKEN_URL = _client.TOKEN_URL
MAX_LIST_PAGES = _client.MAX_LIST_PAGES
GmailError = _client.GmailError
error_code = _client.error_code
is_rate_limit = _client.is_rate_limit
_find_text = _client._find_text


class GmailAdapter(_client.Gmail, GmailPort):
    """Concrete port backed by the existing Gmail REST client."""


Gmail = GmailAdapter

__all__ = [
    "API", "TOKEN_URL", "MAX_LIST_PAGES", "Gmail", "GmailAdapter", "GmailError", "GmailPort",
    "error_code", "is_rate_limit", "_find_text",
]
