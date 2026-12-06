"""A local MCP server for the POC (stdlib only, loopback only): three tools and one UI resource for the watch view, plus `POST /events`, the synthetic
event door the fixture uses. Not deployed anywhere: a real ChatGPT host needs a public https address, which is a separate gated step (see the doc)."""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from lifeos.edge.chatgpt_ext.gate import TURN_CAP, Watch

VIEW_URI = "ui://buzz-watch/view.html"
VIEW_PATH = os.path.join(os.path.dirname(__file__), "view.html")
MIME = "text/html;profile=mcp-app"
MAX_REQUEST = 8192
UI_META = {"ui": {"resourceUri": VIEW_URI}}
TOOLS = [
    {
        "name": "buzz_watch_open",
        "description": "Opt this conversation in to Buzz wake events for a short time. Call it only when the user asks.",
        "inputSchema": {
            "type": "object",
            "properties": {"secret": {"type": "string"}, "lifetime_seconds": {"type": "integer"}},
            "required": ["secret"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False},
        "_meta": UI_META,
    },
    {
        "name": "buzz_watch_poll",
        "description": "Used by the watch view only: the next wake message, if any.",
        "inputSchema": {
            "type": "object",
            "properties": {"watch": {"type": "string"}},
            "required": ["watch"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True},
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "buzz_watch_stop",
        "description": "Stop the watch now. Used by the Stop button and by the model on the user's word.",
        "inputSchema": {
            "type": "object",
            "properties": {"watch": {"type": "string"}},
            "required": ["watch"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False},
    },
]


class Service:
    """The watches of one process; `handle` is one JSON-RPC request, `event` one signed event."""

    def __init__(self, clock=None):
        self.watches = {}
        self.clock = clock

    def now(self):
        return self.clock() if self.clock else None

    def event(self, headers, body):
        """-> the gate's word. An event is tried against every live watch; only the one whose secret signs it and whose token it names accepts."""
        word = "no_watch"
        for watch in self.watches.values():
            word = watch.accept(headers, body, self.now())
            if word in ("accepted", "duplicate", "revoked", "turn_cap", "stopped", "expired", "wrong_watch"):
                break
        return word

    def call(self, name, args):
        if name == "buzz_watch_open":
            secret = args.get("secret")
            if not (isinstance(secret, str) and secret.startswith("whsec_") and 32 <= len(secret) <= 120):
                return {"isError": True, "content": [{"type": "text", "text": "refused bad_secret"}]}
            watch = Watch(secret, self.now(), args.get("lifetime_seconds") or 3600)
            self.watches[watch.token] = watch
            data = {"watch": watch.token, "expiresAt": int(watch.expires), "turnCap": TURN_CAP}
            return {"content": [{"type": "text", "text": "Watch open. Say stop to end it."}], "structuredContent": data}
        watch = self.watches.get(args.get("watch"))
        if watch is None:
            return {"isError": True, "content": [{"type": "text", "text": "refused no_watch"}]}
        if name == "buzz_watch_stop":
            watch.stop()
            return {"content": [{"type": "text", "text": "Watch stopped."}], "structuredContent": {"stopped": True}}
        wake = watch.next_wake(self.now())
        return {
            "content": [{"type": "text", "text": "ok"}],
            "structuredContent": {"wake": wake, "stopped": watch.stopped, "turns": watch.turns},
        }

    def handle(self, request):
        """-> a JSON-RPC reply dict, or None for a notification."""
        method, rid, params = request.get("method"), request.get("id"), request.get("params") or {}
        if rid is None:
            return None
        if method == "initialize":
            result = {
                "protocolVersion": "2025-11-25",
                "capabilities": {"tools": {}, "resources": {}},
                "serverInfo": {"name": "lifeos-buzz-watch-poc", "version": "0.1.0"},
            }
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            if params.get("name") not in {t["name"] for t in TOOLS}:
                return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "unknown tool"}}
            result = self.call(params["name"], params.get("arguments") or {})
        elif method == "resources/list":
            result = {"resources": [{"uri": VIEW_URI, "name": "Buzz watch", "mimeType": MIME}]}
        elif method == "resources/read" and params.get("uri") == VIEW_URI:
            with open(VIEW_PATH) as f:
                result = {
                    "contents": [
                        {
                            "uri": VIEW_URI,
                            "mimeType": MIME,
                            "text": f.read(),
                            "_meta": {"ui": {"csp": {"connectDomains": []}}},
                        }
                    ]
                }
        else:
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "method not found"}}
        return {"jsonrpc": "2.0", "id": rid, "result": result}


def make_handler(service):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, code, payload):
            raw = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            size = int(self.headers.get("Content-Length") or 0)
            if size > MAX_REQUEST:
                return self.reply(413, {"error": "too_large"})
            body = self.rfile.read(size).decode("utf-8", "replace")
            if self.path == "/events":
                return self.reply(200, {"result": service.event({k.lower(): v for k, v in self.headers.items()}, body)})
            if self.path == "/mcp":
                try:
                    reply = service.handle(json.loads(body))
                except (ValueError, AttributeError):
                    return self.reply(400, {"error": "bad_request"})
                return self.reply(200, reply) if reply else self.reply(202, {})
            self.reply(404, {"error": "not_found"})

    return Handler


def serve(port=8765, service=None):
    """Loopback only: the server never binds a public address."""
    return ThreadingHTTPServer(("127.0.0.1", port), make_handler(service or Service()))


if __name__ == "__main__":
    serve().serve_forever()
