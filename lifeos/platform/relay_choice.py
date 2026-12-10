"""BUZZ_RELAY=hosted|production: whether the governed MCP service also serves the private Buzz Production relay.

hosted (the default, also when empty) serves only the community relays; anything else is refused, so a typo never
falls back to a different relay.
"""

MODES = ("hosted", "production")


def mode(environ):
    """-> "hosted" or "production"; ValueError for any other value."""
    value = (environ.get("BUZZ_RELAY") or "").strip().lower() or "hosted"
    if value not in MODES:
        raise ValueError("BUZZ_RELAY")
    return value


def relay_url(environ):
    """-> the private relay's https address from RELAY_URL (its own wss:// form is accepted); ValueError when it is unset or neither."""
    url = (environ.get("RELAY_URL") or "").strip().rstrip("/")
    if url.startswith("wss://"):
        url = "https://" + url[len("wss://") :]
    if not url.startswith("https://"):
        raise ValueError("RELAY_URL")
    return url
