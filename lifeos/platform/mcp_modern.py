"""MCP 2026-07-28 beside the legacy protocol, on the one /mcp endpoint.

Era is chosen per request: a request is modern when its MCP-Protocol-Version header or its params._meta names 2026-07-28;
every other request is legacy and is handled exactly as before (initialize, 2025-11-25, 2025-06-18, 2025-03-26, 2024-11-05).
This module only validates, answers server/discover and shapes the reply. It adds no tool, scope, credential or setting:
authentication, scopes, governance and the events store all stay where they are. Supported surface (tested, nothing more):
server/discover, tools/list, tools/call, ping, events/list, events/subscribe, events/unsubscribe, notifications.
"""

import base64

from lifeos.platform.buzz import buzz_watch
from lifeos.platform.graph import graph_view

MODERN = "2026-07-28"
META = "io.modelcontextprotocol/protocolVersion"
SERVER_INFO = "io.modelcontextprotocol/serverInfo"
HEADER_MISMATCH, UNSUPPORTED_VERSION, NOT_FOUND = -32020, -32022, -32601
CACHE = {
    "ttlMs": 60000,
    "cacheScope": "private",
}  # results differ by signed-in user, so a client may reuse one only within the same sign-in
SENTINEL = (
    "=?base64?",
    "?=",
)  # a header value that cannot travel as plain ASCII is sent as =?base64?<standard base64 of its UTF-8>?=
NAMED = ("tools/call",)  # methods whose Mcp-Name header must equal params.name


def _error(status, code, message, mid=None, data=None):
    return status, {
        "jsonrpc": "2.0",
        "id": mid,
        "error": {"code": code, "message": message, **({"data": data} if data else {})},
    }


def header_value(raw):
    """-> the text a header carries, decoding the base64 form; None when it holds characters a header may not (anything
    outside visible ASCII, space and tab) or the base64 form does not decode to UTF-8."""
    if raw is None:
        return None
    if raw.startswith(SENTINEL[0]) and raw.endswith(SENTINEL[1]) and len(raw) >= len("".join(SENTINEL)):
        try:
            return base64.b64decode(raw[len(SENTINEL[0]) : -len(SENTINEL[1])], validate=True).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return None
    return raw if all(c == "\t" or " " <= c <= "~" for c in raw) else None


def modern(headers, msg):
    """True when this request is in the 2026-07-28 era (header or _meta says so)."""
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
    meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
    return headers.get("MCP-Protocol-Version") == MODERN or meta.get(META) == MODERN


def intake(
    headers, msg, who, legacy, events, instructions=None
):  # instructions: a function returning the text, read only for discover
    """-> None to carry on, or (status, JSON-RPC body) to send now: a refusal, or the whole answer to server/discover."""
    accept = headers.get("Accept", "application/json")
    if not ("json" in accept or "*/*" in accept):
        return 400, {"error": "unsupported_protocol_or_accept"}
    mid, method = msg.get("id"), msg.get("method")
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
    meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
    header, claimed = headers.get("MCP-Protocol-Version"), meta.get(META)
    supported = [MODERN, "2025-11-25", *legacy]
    unknown = [v for v in (header, claimed) if v is not None and v not in supported]
    if unknown:
        return _error(
            400,
            UNSUPPORTED_VERSION,
            "Unsupported protocol version",
            mid,
            {"supported": supported, "requested": str(unknown[0])[:40]},
        )
    if not modern(headers, msg):
        return None
    if header != MODERN or claimed != MODERN:
        return _error(
            400, HEADER_MISMATCH, "Header mismatch: MCP-Protocol-Version and params._meta must both name " + MODERN, mid
        )
    if method == "initialize":
        return _error(404, NOT_FOUND, "Method not found", mid)  # the modern era has no handshake: discover replaces it
    if method is not None:
        if headers.get("Mcp-Method") != method:
            return _error(400, HEADER_MISMATCH, "Header mismatch: Mcp-Method does not match the request method", mid)
        if method in NAMED and header_value(headers.get("Mcp-Name")) != params.get("name"):
            return _error(400, HEADER_MISMATCH, "Header mismatch: Mcp-Name does not match params.name", mid)
    text = instructions() if method == "server/discover" and mid is not None and instructions else None
    if method == "server/discover" and mid is not None:
        caps = {
            "tools": {},
            **({"events": {}} if events and events.offers(who) else {}),
            **buzz_watch.capabilities(who),
            **graph_view.capabilities(who),
        }
        return 200, {
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "resultType": "complete",
                **CACHE,
                "supportedVersions": supported,
                "capabilities": caps,
                "_meta": {SERVER_INFO: {"name": "life-os-buzz-bridge", "version": "0.3.0"}},
                **({"instructions": text} if text else {}),
            },
        }
    return None


def finish(reply, headers, msg):
    """-> (status, body) for a reply to a request that got past intake: a modern result carries resultType, an unknown
    modern method is HTTP 404; a legacy reply is unchanged."""
    if not modern(headers, msg):
        return 200, reply
    if isinstance(reply.get("result"), dict):
        return 200, {
            **reply,
            "result": {
                "resultType": "complete",
                **(CACHE if msg.get("method") in ("tools/list", "resources/list", "resources/read") else {}),
                **reply["result"],
            },
        }
    if isinstance(reply.get("error"), dict) and reply["error"].get("code") == NOT_FOUND:
        return 404, reply
    return 200, reply
