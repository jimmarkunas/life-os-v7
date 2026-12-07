"""BUZZ_RELAY=hosted|production: whether the governed MCP service also serves the private Buzz Production relay.

hosted (the default, also when empty) serves only the community relays; anything else is refused, so a typo never
falls back to a different relay. The old word `pilot` is still read as `production` until it is retired.
"""

# tailnet only; the relay does not accept loopback
RELAY_URL = "https://lifeos-edge-01.tail96b07f.ts.net:3100"
MODES = ("hosted", "production")
OLD_MODES = {"pilot": "production"}


def mode(environ):
    """-> "hosted" or "production"; ValueError for any other value."""
    value = (environ.get("BUZZ_RELAY") or "").strip().lower() or "hosted"
    value = OLD_MODES.get(value, value)
    if value not in MODES:
        raise ValueError("BUZZ_RELAY")
    return value


def relay_url_ok(url):
    return url.rstrip("/") == RELAY_URL
