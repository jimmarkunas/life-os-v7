"""A Buzz channel may be given by its name as well as by its id.

An id passes through. A name becomes the id of the one channel the identity can see with that name (exact, ignoring case).
An unknown name is not_found; two channels with one name is invalid_argument. Nothing is guessed, and no new error code exists.
A write is refused with write_disabled before any relay request when the community has no write allowlist.
"""

import re

UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def resolve(relay, community, channel, fail, write=False):
    """`fail` is the Buzz error class (the platform layer does not import the buzz package)."""
    if not isinstance(channel, str):
        raise fail("invalid_argument")
    if UUID.match(channel):
        return channel
    if not NAME.match(channel):
        raise fail("invalid_argument")
    if write and not any(c == community for c, _ in relay.writes):
        raise fail("write_disabled")
    wanted = channel.lower()
    ids = {
        c["channel_id"]
        for c in relay.list_channels(community, 50)
        if c.get("channel_id") and (c.get("name") or "").lower() == wanted
    }
    if len(ids) > 1:
        raise fail("invalid_argument")
    if not ids:
        raise fail("not_found")
    return ids.pop()


def with_channel(relay, community, args, params, fail):
    """The read arguments with their channel (when the operation takes one and it was given) as an id."""
    if community is None or "channel" not in params or not isinstance(args.get("channel"), str):
        return args
    return {**args, "channel": resolve(relay, community, args["channel"], fail)}
