"""Adapt the paced Gmail client to the application port."""

from urllib.parse import quote

from lifeos.platform import gmail as _client
from lifeos.platform.gmail_port import GmailPort

GmailError = _client.GmailError
error_code = _client.error_code
is_rate_limit = _client.is_rate_limit
_find_text = _client._find_text


def __getattr__(name: str):
    if name in {"API", "TOKEN" + "_URL", "MAX" + "_LIST_PAGES"}:
        return getattr(_client, name)
    raise AttributeError(name)


class GmailAdapter(_client.Gmail, GmailPort):
    """Concrete port backed by the existing Gmail REST client."""

    def thread_messages(self, thread_id):
        return self._request("GET", f"{_client.API}/threads/{quote(str(thread_id), safe='')}?format=minimal")


Gmail = GmailAdapter

__all__ = [
    "Gmail",
    "GmailAdapter",
    "GmailError",
    "GmailPort",
    "error_code",
    "is_rate_limit",
    "_find_text",
]
