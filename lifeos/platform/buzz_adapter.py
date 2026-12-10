"""Adapt the Buzz relay to the application port."""

from lifeos.buzz import relay as _client
from lifeos.platform.buzz_port import BuzzPort

ALIAS = _client.ALIAS
COMMUNITIES = _client.COMMUNITIES
COUNCIL_TYPES = _client.COUNCIL_TYPES
CURSOR_TTL = _client.CURSOR_TTL
ETYPES = _client.ETYPES
HEX = _client.HEX
MAX_TEXT = _client.MAX_TEXT
RELAY_MAX = _client.RELAY_MAX
URL = _client.URL
UUID = _client.UUID
BuzzError = _client.BuzzError
_NoRedirect = _client._NoRedirect
urllib_transport = _client.urllib_transport


class BuzzAdapter(_client.Relay, BuzzPort):
    """Concrete port backed by the existing signed relay client."""


Relay = BuzzAdapter

__all__ = [
    "ALIAS", "COMMUNITIES", "COUNCIL_TYPES", "CURSOR_TTL", "ETYPES", "HEX", "MAX_TEXT", "RELAY_MAX",
    "URL", "UUID", "BuzzAdapter", "BuzzError", "BuzzPort", "Relay", "_NoRedirect", "urllib_transport",
]
