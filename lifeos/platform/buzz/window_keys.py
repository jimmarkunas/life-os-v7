"""A window's own Buzz key: its post is signed with it when the Mac confirms which window asked; otherwise the program's shared key signs, as before.

Inputs: BUZZ_KEY_WINDOW_<NAME>_PRODUCTION credentials and the verified window claim of a request. Outputs: the key that signs a post."""

import time

COMMUNITY = "buzz-production"
WINDOWS = (
    "vsc-cc1",
    "vsc-cc2",
    "vsc-cx1",
    "app-cc1",
    "app-cc2",
    "orca-cc1",
    "orca-cx1",
    "orca-cx2",
    "orca-cx3",
    "orca-cx4",
)
PROGRAM = {"claude-code": "-cc", "codex": "-cx"}  # a client signs only with a window key of its own program
KEEP = 60  # seconds an answer from the Mac is reused, found or not
KEYS, NAMES, STATE = {}, {}, {}


def wire(env, relays, decode, pubkey, state, signing):
    """Never raises and never stops the service: a missing, unreadable or duplicate window key is simply not used."""
    KEYS.clear(), NAMES.clear()
    STATE["mac"], STATE["signing"] = state, signing  # signing: the Buzz client's per-request key override
    used = {pubkey(k) for relay in relays.values() for k in relay.keys.values()}
    for window in WINDOWS:
        try:
            key = decode(env[f"BUZZ_KEY_WINDOW_{window.upper().replace('-', '_')}_PRODUCTION"])
            public = pubkey(key)
        except (KeyError, ValueError):
            continue
        if public in used:
            continue
        used.add(public)
        KEYS[window] = key
        for relay in relays.values():
            relay.recipients.setdefault((COMMUNITY, window), public)  # read-back names the sender from the signing key
    return tuple(KEYS)


def window_for(who, clock=time.time):
    """-> the confirmed window of this request that has its own key, else ""."""
    claim, program = who.get("window") or {}, PROGRAM.get(who.get("client"))
    if not (KEYS and claim and program):
        return ""
    ask = (claim["credential"], claim["pid"], claim["start"], claim["thread"])
    until, name = NAMES.get(ask, (0, ""))
    if clock() >= until:
        try:
            name = STATE["mac"]["mac"].window_of(*ask)
        except Exception:  # noqa: BLE001  an unreachable Mac or an older Mac script means the shared key
            name = ""
        if len(NAMES) > 200:
            NAMES.clear()
        NAMES[ask] = (clock() + KEEP, name)
    return name if name in KEYS and program in name else ""


def post(relay, who, community, send, error):
    """`send(relay)` signed with the window's key when it has one. Anything the relay will not do for that key (not a member yet, revoked) is done with the shared one."""
    window = window_for(who) if community == COMMUNITY and community in relay.keys else ""
    if window:
        token = STATE["signing"].set(KEYS[window])
        try:
            return send(relay)
        except error as refused:
            if refused.code == "delivery_unknown":  # it may have arrived: never resent under another key
                raise
        finally:
            STATE["signing"].reset(token)
    return send(relay)
