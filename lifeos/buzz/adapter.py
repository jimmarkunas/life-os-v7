"""Adapt the Buzz relay to the application port."""

from lifeos.buzz import relay as _client
from lifeos.platform.buzz_port import BuzzPort

BuzzError = _client.BuzzError
_NoRedirect = _client._NoRedirect
urllib_transport = _client.urllib_transport


def __getattr__(name: str):
    if name in {"ALIAS", "COMMUNITIES", "COUNCIL_TYPES", "CURSOR_TTL", "ETYPES", "HEX", "MAX_TEXT", "RELAY_MAX", "URL", "UUID"}:
        return getattr(_client, name)
    raise AttributeError(name)


class BuzzAdapter(_client.Relay, BuzzPort):
    """Concrete port backed by the existing signed relay client."""


Relay = BuzzAdapter

__all__ = [
    "ALIAS", "COMMUNITIES", "COUNCIL_TYPES", "CURSOR_TTL", "ETYPES", "HEX", "MAX_TEXT", "RELAY_MAX",
    "URL", "UUID", "BuzzAdapter", "BuzzError", "BuzzPort", "Relay", "_NoRedirect", "urllib_transport",
]
