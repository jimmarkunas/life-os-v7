"""A local MCP server for the POC (stdlib only, loopback only): three tools and one UI resource for the watch view, plus `POST /events`, the synthetic
event door the fixture uses. Not deployed anywhere: a real ChatGPT host needs a public https address, which is a separate gated step (see the doc)."""

import hmac
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from lifeos.edge.chatgpt_ext.gate import TURN_CAP, Watch

VIEW_URI = "ui://buzz-watch/view.html"
VIEW_PATH = os.path.join(os.path.dirname(__file__), "view.html")
MIME = "text/html;profile=mcp-app"
MAX_REQUEST = 8192
MAX_WATCHES = 4
UI_META = {"ui": {"resourceUri": VIEW_URI}, "openai/ui": {"entrypoints": [{"type": "thread"}]}}
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26")
TTL_MAX = 4 * 3600  # the process never outlives a supervised test
TOOLS = [
    {
        "name": "buzz_watch_open",
        "title": "Buzz watch",
        "description": "Opt this conversation in to synthetic Buzz wake events for a short time. Call it only when the user asks.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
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

    def __init__(self, secret, clock=None, on_open=None):
        self.secret = secret  # synthetic signing material held by the server; it never travels through the chat
        self.watches = {}
        self.clock = clock
        self.on_open = on_open

    def now(self):
        return self.clock() if self.clock else None

    def event(self, headers, body):
        """-> the gate's word. An event is tried against every live watch; only the one whose secret signs it and whose token it names accepts."""
        try:
            pin = json.loads(body)["data"]["watch"]
        except (ValueError, KeyError, TypeError):
            pin = None
        word = "no_watch"
        for watch in sorted(
            self.watches.values(), key=lambda w: w.token != pin
        ):  # the watch the event names goes first
            word = watch.accept(headers, body, self.now())
            if word in ("accepted", "duplicate", "revoked", "turn_cap", "stopped", "expired", "wrong_watch"):
                break
        return word

    def revoke(self, event_id):
        for watch in self.watches.values():
            watch.revoke(event_id)

    def call(self, name, args):
        if name == "buzz_watch_open":
            if len(self.watches) >= MAX_WATCHES:
                return {"isError": True, "content": [{"type": "text", "text": "refused too_many_watches"}]}
            watch = Watch(self.secret, self.now())
            self.watches[watch.token] = watch
            if self.on_open:
                self.on_open(watch.token)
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
            asked = params.get("protocolVersion")
            result = {
                "protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0],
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


class Base(BaseHTTPRequestHandler):
    service = None

    def log_message(self, *_):
        pass

    def reply(self, code, payload, headers=()):
        raw = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        for key, value in headers:
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(raw)

    def body(self):
        size = int(self.headers.get("Content-Length") or 0)
        if size > MAX_REQUEST:
            return None
        return self.rfile.read(size).decode("utf-8", "replace")

    def do_GET(self):
        self.reply(405, {"error": "method_not_allowed"}, [("Allow", "POST")])


def mcp_handler(service, bearer=None):
    """The only handler the tunnel (or any public route) may point at: `/mcp` and nothing else. With a bearer set, every request must carry it."""

    class Handler(Base):
        def do_POST(self):
            if bearer is not None:
                got = self.headers.get("Authorization", "")
                if not hmac.compare_digest(got.encode(), f"Bearer {bearer}".encode()):
                    return self.reply(401, {"error": "unauthorized"})
            raw = self.body()
            if raw is None:
                return self.reply(413, {"error": "too_large"})
            if self.path != "/mcp":
                return self.reply(404, {"error": "not_found"})
            try:
                reply = service.handle(json.loads(raw))
            except (ValueError, AttributeError):
                return self.reply(400, {"error": "bad_request"})
            return self.reply(200, reply) if reply else self.reply(202, {})

    Handler.service = service
    return Handler


def admin_handler(service):
    """The fixture's doors, on a second loopback port that is never given to a tunnel: `/events` and `/revoke`."""

    class Handler(Base):
        def do_POST(self):
            raw = self.body()
            if raw is None:
                return self.reply(413, {"error": "too_large"})
            if self.path == "/events":
                return self.reply(200, {"result": service.event({k.lower(): v for k, v in self.headers.items()}, raw)})
            if self.path == "/revoke":
                service.revoke(raw.strip()[:80])
                return self.reply(200, {"result": "revoked"})
            self.reply(404, {"error": "not_found"})

    Handler.service = service
    return Handler


def serve(service, mcp_port=8765, admin_port=8766, bearer=None, ttl=3600):
    """-> (mcp server, admin server, stop time). Both bind 127.0.0.1 only; the process is asked to stop after `ttl` seconds (at most TTL_MAX)."""
    mcp = ThreadingHTTPServer(("127.0.0.1", mcp_port), mcp_handler(service, bearer))
    admin = ThreadingHTTPServer(("127.0.0.1", admin_port), admin_handler(service))
    return mcp, admin, time.time() + min(max(int(ttl), 1), TTL_MAX)


STATE = os.path.expanduser("~/.lifeos/chatgpt-poc")


def private_write(name, text):
    """Write one synthetic-test file, mode 0600, in a private folder outside the repository."""
    os.makedirs(STATE, mode=0o700, exist_ok=True)
    path = os.path.join(STATE, name)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    return path


def main(argv=None):
    import argparse
    import base64
    import secrets

    parser = argparse.ArgumentParser(
        description="Supervised synthetic UAT server (loopback only; stops itself after --ttl seconds)."
    )
    parser.add_argument("--ttl", type=int, default=3600)
    parser.add_argument("--mcp-port", type=int, default=8765)
    parser.add_argument("--admin-port", type=int, default=8766)
    parser.add_argument(
        "--bearer",
        action="store_true",
        help="require a random synthetic bearer on /mcp (printed to the 0600 state file, never to the terminal)",
    )
    args = parser.parse_args(argv)
    secret = "whsec_" + base64.b64encode(secrets.token_bytes(32)).decode()
    bearer = secrets.token_urlsafe(24) if args.bearer else None
    private_write("secret", secret)
    if bearer:
        private_write("bearer", bearer)
    opened = []

    def on_open(token):
        opened.append(token)
        private_write("watches.json", json.dumps(opened[-MAX_WATCHES:]))

    service = Service(secret, on_open=on_open)
    mcp, admin, stop_at = serve(service, args.mcp_port, args.admin_port, bearer, args.ttl)
    for server in (mcp, admin):
        threading.Thread(target=server.serve_forever, daemon=True).start()
    print(
        f"serving /mcp on 127.0.0.1:{args.mcp_port}, fixture door on 127.0.0.1:{args.admin_port}; stops at {int(stop_at)} (epoch)",
        flush=True,
    )
    try:
        while time.time() < stop_at:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    for server in (mcp, admin):
        server.shutdown()
    for name in ("secret", "bearer", "watches.json"):
        try:
            os.remove(os.path.join(STATE, name))
        except OSError:
            pass
    print("stopped; synthetic secret, bearer and watch list deleted", flush=True)


if __name__ == "__main__":
    main()
