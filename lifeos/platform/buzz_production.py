"""The private Buzz Production relay as one more community of the governed MCP service (BUZZ_RELAY=production|hosted).

hosted adds nothing; production gives each identity with its own key (BUZZ_KEY_<IDENTITY>_PRODUCTION) access to the
relay address and the channels in BUZZ_PRODUCTION_CHANNEL. A bad setting raises
ValueError(<setting name>), never a value. The old names (BUZZ_KEY_<IDENTITY>_PILOT, BUZZ_PILOT_CHANNEL) are still read
when the new one is unset, until they are retired.
"""

import re

from lifeos.platform import relay_choice

COMMUNITY = "buzz-production"
ALIASES = {"pilot": COMMUNITY}  # the old name, still accepted from clients, grants and settings until it is retired


def canon(name):
    """-> the one community name used inside the service: the old alias maps to its new name, anything else is unchanged."""
    return ALIASES.get(name, name) if isinstance(name, str) else name


UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def default_community(who, private_only):
    """A client that lives only on Buzz Production (`private_only`: Claude Code, OpenClaw) defaults to it; hosted life-os is never a default.
    The client decides, not the grant list: a credential may be granted life-os and still have no hosted key."""
    return COMMUNITY if who.get("client") in private_only else None


def default_for(who, community, needs_one, private_only):
    """The community a call uses: the one named, else the default when the operation needs one."""
    return community if community is not None or not needs_one else default_community(who, private_only)


def legacy_tools(who, tools, private_only):
    """The legacy tools reach only the two hosted communities, so a private-only client is not offered them."""
    return {} if who.get("client") in private_only else tools


def wire(env, relays, decode):
    if relay_choice.mode(env) != "production":
        return ()
    channels = [
        c.strip().lower()
        for c in ((env.get("BUZZ_PRODUCTION_CHANNEL") or env.get("BUZZ_PILOT_CHANNEL")) or "").split(",")
        if c.strip()
    ]
    if not channels or not all(UUID.match(c) for c in channels):
        raise ValueError("BUZZ_PRODUCTION_CHANNEL")
    keys, wired = (
        {
            "claude": (env.get("BUZZ_KEY_CLAUDE_PRODUCTION") or env.get("BUZZ_KEY_CLAUDE_PILOT")),
            "chatgpt": (env.get("BUZZ_KEY_CHATGPT_PRODUCTION") or env.get("BUZZ_KEY_CHATGPT_PILOT")),
            "duet": (env.get("BUZZ_KEY_DUET_PRODUCTION") or env.get("BUZZ_KEY_DUET_PILOT")),
            "openclaw": (env.get("BUZZ_KEY_OPENCLAW_PRODUCTION") or env.get("BUZZ_KEY_OPENCLAW_PILOT")),
            "claude-code": (env.get("BUZZ_KEY_CLAUDE_CODE_PRODUCTION") or env.get("BUZZ_KEY_CLAUDE_CODE_PILOT")),
        },
        [],
    )
    for identity, relay in relays.items():
        value = keys.get(identity)
        if value:
            relay.urls[COMMUNITY], relay.keys[COMMUNITY] = relay_choice.RELAY_URL, decode(value)
            relay.writes.update((COMMUNITY, c) for c in channels)
            wired.append(identity)
    return tuple(wired)
