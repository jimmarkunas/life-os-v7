"""/ BUZZ-16: the shared remote MCP (OAuth 2.1 resource server + Streamable HTTP) for Claude Chat and ChatGPT Chat,
proved over real loopback HTTP.
"""

import base64, hashlib, json, os, pathlib, random, shlex, shutil, socket, subprocess, sys, tempfile, threading, time, unittest, urllib.error, urllib.request
from http.server import ThreadingHTTPServer

from lifeos.buzz import mcp as buzz_mcp
from lifeos.platform import authorization_gate as G, call_limit, memory_honcho, memory_tools

from lifeos.buzz import nip98
from lifeos.buzz.auth import AuthError, Verifier
from lifeos.buzz.relay import Relay
from tests.buzz.test_bridge import CHAN, KEY_A, KEY_B, OTHER, ROOT, URLS, FakeRelay
from tests.platform.mcp_access_fixture import open_access

BASE, ISS = "https://edge.example.test", "https://idp.example.test"
CLIENTS = {"cid-one"}
USERS = {
    "user-claude": ("claude", ("life-os", "bytalos")),
    "user-chatgpt": ("chatgpt", ("life-os", "bytalos")),
    "user-lifeos-only": ("claude", ("life-os",)),
}
NOW = 1_800_000_000
POST = dict(community="life-os", channel=CHAN, text="synthetic hello", idempotency_key="k1")
KEYS = {
    ("claude", "life-os"): bytes([21]) * 32,
    ("claude", "bytalos"): bytes([22]) * 32,
    ("chatgpt", "life-os"): bytes([23]) * 32,
    ("chatgpt", "bytalos"): bytes([24]) * 32,
}  # synthetic, one per pairing
CHANS = {"life-os": CHAN, "bytalos": OTHER}
BOTH = (("life-os", CHAN), ("bytalos", OTHER))
WR = dict(scope="buzz:read buzz:write")


def _prime(rng, bits=1024):
    while True:
        c = rng.getrandbits(bits) | (1 << bits - 1) | 1
        if all(c % p for p in (3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37)) and all(
            pow(a, c - 1, c) == 1 for a in (2, 3, 5, 7, 11)
        ):
            return c


def _rsa():
    rng = random.Random(1616)  # deterministic synthetic key
    while True:
        p, q = _prime(rng), _prime(rng)
        if p != q and (p - 1) % 65537 and (q - 1) % 65537 and (p * q).bit_length() == 2048:
            return p * q, pow(65537, -1, (p - 1) * (q - 1))


N, D = _rsa()
b64 = lambda raw: base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
JWKS = {
    "keys": [
        {
            "kty": "RSA",
            "use": "sig",
            "kid": "k1",
            "n": b64(N.to_bytes(256, "big")),
            "e": b64((65537).to_bytes(3, "big")),
        }
    ]
}


def token(alg="RS256", kid="k1", sign=True, **over):
    claims = {
        "iss": ISS,
        "aud": BASE + "/mcp",
        "exp": NOW + 600,
        "client_id": "cid-one",
        "scope": "buzz:read",
        "sub": "user-claude",
        **over,
    }
    h, p = b64(json.dumps({"alg": alg, "kid": kid}).encode()), b64(json.dumps(claims).encode())
    info = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(f"{h}.{p}".encode()).digest()
    em = b"\0\1" + b"\xff" * (256 - len(info) - 3) + b"\0" + info
    sig = pow(int.from_bytes(em, "big"), D, N).to_bytes(256, "big") if sign else bytes(256)
    return f"{h}.{p}.{b64(sig)}"


class Server(unittest.TestCase):
    def start(self, fake=None, writes=((("life-os", CHAN)),), fetch=None, origins=(), keys=None, access=None):
        call_limit.reset()  # each test starts with a fresh call count
        self.fake, keys = fake or FakeRelay(), KEYS if keys is None else keys
        self.relays = {
            i: Relay(URLS, {c: k for (ii, c), k in keys.items() if ii == i}, writes, self.fake)
            for i in ("claude", "chatgpt")
            if any(ii == i for ii, _ in keys)
        }
        self.audit = []
        verifier = Verifier(
            ISS, BASE + "/mcp", CLIENTS, ISS + "/jwks", USERS, fetch=fetch or (lambda url: JWKS), clock=lambda: NOW
        )
        self.receipts = []
        srv = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            buzz_mcp.handler(
                self.relays,
                verifier,
                BASE,
                origins,
                self.audit.append,
                open_access() if access is None else (None if access is False else access),
                self.receipts.append,
            ),
        )
        threading.Thread(target=srv.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.url = f"http://127.0.0.1:{srv.server_address[1]}"

    def req(self, method, path, body=None, tok=None, **hdr):
        data = body if isinstance(body, bytes) else json.dumps(body).encode() if body is not None else None
        headers = {
            "Accept": "application/json, text/event-stream",
            **({"Authorization": "Bearer " + tok} if tok else {}),
            **{k.replace("_", "-"): v for k, v in hdr.items()},
        }
        try:
            with urllib.request.urlopen(urllib.request.Request(self.url + path, data, headers, method=method)) as r:
                return r.status, r.read(), r.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers

    def rpc(self, tok, method, params=None, id=1, **hdr):
        status, raw, _ = self.req(
            "POST", "/mcp", {"jsonrpc": "2.0", "id": id, "method": method, "params": params or {}}, tok, **hdr
        )
        return status, json.loads(raw) if raw else None

    def tool(self, tok, name, **args):
        status, out = self.rpc(tok, "tools/call", {"name": name, "arguments": args})
        return (status, json.loads(out["result"]["content"][0]["text"])) if status == 200 else (status, out)


class Credentials(Server):
    """scoped `lm1.` credentials for the local clients, through the real HTTP handler."""

    SECRETS = {
        "mac-claude-code": "A" * 43,
        "oracle-claude-code": "B" * 43,
        "openclaw": "D" * 43,
        "hermes-librarian": "E" * 43,
        "honcho-alerts": "F" * 43,
        "muse": "G" * 43,
        "jira-capture": "H" * 43,
        "codex": "I" * 43,
        "graph-refresh": "J" * 43,
        "council-auditor": "K" * 43,
        "claude-code-web": "L" * 43,
    }

    def access(self, edit=None, no_identity=False, cat_edit=None):
        import copy
        from lifeos.platform import mcp_access
        from tests.platform.mcp_access_fixture import CATALOG, DOC

        doc, cat = copy.deepcopy(DOC), copy.deepcopy(CATALOG)
        cat_edit and cat_edit(cat)
        if not any(r["id"] == "muse" for r in doc["credentials"]):  # the shipped muse row carries a real hash
            doc["credentials"].append(
                {
                    "id": "muse",
                    "sha256": "0" * 64,
                    "expires": "2027-02-22",
                    "revoked": False,
                    "buzz_identity": "muse",
                    "communities": ["life-os"],
                    "write": True,
                }
            )
        for row in doc["credentials"]:
            row["sha256"] = hashlib.sha256(self.SECRETS[row["id"]].encode()).hexdigest()
            if no_identity and row["id"] == "oracle-claude-code":
                row["buzz_identity"] = None
                row.pop("write", None)
        if edit:
            edit(doc)
        return mcp_access.load(json.dumps(doc), json.dumps(cat))

    def tok(self, cid="mac-claude-code", secret=None):
        return f"lm1.{cid}." + (secret or self.SECRETS[cid])

    @staticmethod
    def extras(env):
        full = {
            "BUZZ_URL_LIFE_OS": "https://life-os.communities.buzz.xyz",
            "BUZZ_KEY_CLAUDE_LIFE_OS": "01" * 32,
            "BUZZ_OAUTH_ISSUER": ISS,
            "BUZZ_OAUTH_JWKS_URL": ISS + "/jwks",
            "BUZZ_OAUTH_CLIENTS": "cid-one",
            "BUZZ_OAUTH_USERS": "user-claude:claude:life-os",
            **env,
        }
        return buzz_mcp.from_env(full)[1].extra_audiences

    def names_of(self, tok):
        return [t["name"] for t in self.rpc(tok, "tools/list")[1]["result"]["tools"]]

    PRODUCTION_BASE = {
        "BUZZ_URL_LIFE_OS": "https://life-os.communities.buzz.xyz",
        "BUZZ_KEY_CLAUDE_LIFE_OS": "01" * 32,
        "BUZZ_OAUTH_ISSUER": ISS,
        "BUZZ_OAUTH_JWKS_URL": ISS + "/jwks",
        "BUZZ_OAUTH_CLIENTS": "cid-one",
        "BUZZ_MCP_PUBLIC_URL": BASE,
        "BUZZ_OAUTH_USERS": "user-claude:claude:life-os",
    }

    def memory(self, cid, op, **arguments):
        """A first-class memory call, its reply put back in the {ok, data} shape these tests read."""
        status, out = self.tool(self.tok(cid), op, **arguments)
        if out.get("ok") is True:
            return status, {"ok": True, "data": {k: v for k, v in out.items() if k != "ok"}}
        return status, out

    def with_memory(self):
        """the shipped grants and a fake Honcho behind the real handler."""
        from unittest import mock
        from tests.platform.test_memory_honcho import FakeHoncho

        self.honcho = FakeHoncho()
        self.refusals = []
        patch = mock.patch.dict(
            buzz_mcp.MEMORY,
            {"client": self.honcho, "look": lambda text: None, "receipt": self.refusals.append, "asks": {}},
        )  # no model second look in tests
        patch.start()
        self.addCleanup(patch.stop)
        self.start(access=self.access())


class _Discovery(Server):
    def test_protected_resource_metadata_and_challenge(self):
        self.start()
        for path in ("/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"):
            status, raw, _ = self.req("GET", path)
            self.assertEqual(
                (status, json.loads(raw)),
                (
                    200,
                    {
                        "resource": BASE + "/mcp",
                        "authorization_servers": [ISS],
                        "scopes_supported": [BASE + "/mcpbuzz:read", BASE + "/mcpbuzz:write"],
                        "bearer_methods_supported": ["header"],
                    },
                ),
            )
        for status, _, hdr in (self.req("POST", "/mcp", {"id": 1, "method": "ping"}), self.req("GET", "/mcp")):
            self.assertEqual(status, 401)
            self.assertIn(f'resource_metadata="{BASE}/.well-known/oauth-protected-resource"', hdr["WWW-Authenticate"])
        self.assertEqual(self.fake.calls, [])
