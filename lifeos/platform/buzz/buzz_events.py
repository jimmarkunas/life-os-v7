"""MCP Events for ChatGPT: an accepted Buzz completion or blocker wakes a subscribed Work chat.

Built on the draft MCP Events spec. It lives in lifeos/platform beside the other Buzz extensions, so lifeos/buzz stays at
its size cap and relay.py is unchanged (the hook wraps Relay._post).

OFF unless BUZZ_EVENTS=on and every other setting is valid; any fault leaves it off. One signed webhook per accepted
event, no message body. State is one small atomic file (0600); signing secrets are sealed in it with a key from the
credentials directory. No daemon, poller or scheduler: a delivery is a short-lived thread started by the accepted post.
A restart loses deliveries still in flight."""

import base64
import hashlib
import hmac
import http.client
import ipaddress
import json
import os
import re
import secrets
import socket
import ssl
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path


NAMES = {"buzz.completion": "completion", "buzz.blocker": "blocker"}
TTL_DEFAULT, TTL_MIN, TTL_MAX = 86400, 60, 604800  # seconds; a subscription always expires
WAKE_GAP, ROTATE_WINDOW, RETRY_WAITS = (
    600,
    600,
    (2, 10, 40),
)  # one wake per sender/case per 10 min; old key still signs 10 min; 3 retries
MAX_SUBS, MAX_PER_PRINCIPAL, MAX_SEEN, MAX_LAST, MAX_URL = 20, 4, 500, 200, 2048
KEY = re.compile(r"^whsec_([A-Za-z0-9+/]+={0,2})$")
PAYLOAD = {
    "type": "object",
    "properties": {k: {"type": "string"} for k in ("eventId", "sender", "community", "channel", "case")},
    "additionalProperties": False,
}


class EventsError(Exception):
    def __init__(self, code, message, **data):
        super().__init__(message)
        self.code, self.message, self.data = code, message, data

    def rpc(self):
        return {"code": self.code, "message": self.message, **({"data": self.data} if self.data else {})}


def bad(reason):
    return EventsError(-32602, "invalid params", reason=reason)


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def default_resolve(host):
    return [a[4][0] for a in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)]


class _Pinned(http.client.HTTPSConnection):
    """TLS to the host name, TCP to the address that was just checked: DNS cannot change between check and connect."""

    def __init__(self, host, ip, timeout):
        super().__init__(host, 443, timeout=timeout, context=ssl.create_default_context())
        self.ip = ip

    def connect(self):
        self.sock = self._context.wrap_socket(
            socket.create_connection((self.ip, 443), timeout=self.timeout), server_hostname=self.host
        )


def default_post(url, ip, headers, body, timeout=10):
    """POST with no redirect following; -> (status, first 4 KiB of the reply)."""
    c = _Pinned(url.hostname, ip, timeout)
    try:
        c.request("POST", (url.path or "/") + ("?" + url.query if url.query else ""), body, headers)
        r = c.getresponse()
        return r.status, r.read(4096)
    finally:
        c.close()


class Vault:
    """Encrypt-then-MAC with HMAC-SHA256 as the stream cipher (the standard library has no AES): a stored secret is unreadable without the key."""

    def __init__(self, master):
        if not isinstance(master, str) or len(master) < 32:
            raise ValueError("BUZZ_EVENTS_KEY must be at least 32 characters")
        self.enc, self.mac = (
            hmac.new(master.encode(), b"buzz-events-" + t, "sha256").digest() for t in (b"enc", b"mac")
        )

    def _stream(self, nonce, n):
        return b"".join(
            hmac.new(self.enc, nonce + i.to_bytes(4, "big"), "sha256").digest() for i in range(n // 32 + 1)
        )[:n]

    def seal(self, plain):
        nonce = secrets.token_bytes(16)
        ct = bytes(a ^ b for a, b in zip(plain, self._stream(nonce, len(plain)), strict=True))
        return base64.b64encode(nonce + ct + hmac.new(self.mac, nonce + ct, "sha256").digest()).decode()

    def open(self, blob):
        raw = base64.b64decode(blob)
        nonce, ct, tag = raw[:16], raw[16:-32], raw[-32:]
        if not hmac.compare_digest(tag, hmac.new(self.mac, nonce + ct, "sha256").digest()):
            return None
        return bytes(a ^ b for a, b in zip(ct, self._stream(nonce, len(ct)), strict=True))


class Store:
    """{"v": 1, "subs": {id: {...}}, "seen": {event id: time}, "last": {wake key: time}}; every change is written whole, atomically, mode 0600."""

    def __init__(self, path):
        self.path, self.lock = Path(path), threading.RLock()
        try:
            self.data = json.loads(self.path.read_text())
            if self.data.get("v") != 1 or not all(isinstance(self.data.get(k), dict) for k in ("subs", "seen", "last")):
                raise ValueError("events state is not understood")
            self.data.setdefault("peer", {})
            if not isinstance(self.data["peer"], dict):
                raise ValueError("events peer state is not understood")
        except FileNotFoundError:
            self.data = {"v": 1, "subs": {}, "seen": {}, "last": {}, "peer": {}}
        self.save()

    def save(self):
        tmp = self.path.with_name(self.path.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(self.data, separators=(",", ":")))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)

    def peer_register(self, key, record):
        """Durably reserve one exact peer return before the task is sent."""
        with self.lock:
            old = self.data["peer"].get(key)
            if old is not None:
                if any(
                    old.get(k) != record.get(k)
                    for k in (
                        "case",
                        "channel",
                        "community",
                        "origin",
                        "origin_client",
                        "origin_pubkey",
                        "origin_window",
                        "target",
                        "target_client",
                        "target_pubkey",
                        "target_window",
                        "completion_tags",
                    )
                ):
                    raise ValueError("peer_dispatch_conflict")
                return False
            if len(self.data["peer"]) >= 500:
                removable = next(
                    (k for k, v in self.data["peer"].items() if v.get("state") in ("delivered", "refused")), None
                )
                if removable is None:
                    raise ValueError("peer_store_full")
                self.data["peer"].pop(removable)
            self.data["peer"][key] = dict(record)
            self.save()
            return True

    def peer_queue(self, event):
        """Accept only the exact authenticated peer completion addressed back to its requester."""
        with self.lock:
            for key, row in self.data["peer"].items():
                if self._peer_matches(row, event):
                    row.update(state="queued", result_event=event["id"], result_type=event["type"])
                    self.save()
                    return key, dict(row)
        return None

    @staticmethod
    def _peer_matches(row, event):
        return bool(
            row.get("state") == "waiting"
            and event.get("key") in row.get("completion_tags", ())
            and event.get("case") == row.get("case")
            and event.get("community") == row.get("community")
            and event.get("channel") == row.get("channel")
            and event.get("source_window") == row.get("target")
            and event.get("source_key") == row.get("target_pubkey")
            and event.get("sender") == row.get("target_client")
            and event.get("recipient_window") == row.get("origin")
            and event.get("recipient") == row.get("origin_pubkey")
            and event.get("type") in ("completion", "blocker")
            and isinstance(event.get("id"), str)
        )

    def peer_candidate(self, event):
        with self.lock:
            return next(
                ((key, dict(row)) for key, row in self.data["peer"].items() if self._peer_matches(row, event)), None
            )

    def peer_pending(self):
        with self.lock:
            return [(key, dict(row)) for key, row in self.data["peer"].items() if row.get("state") == "queued"]

    def peer_waiting(self):
        with self.lock:
            return [(key, dict(row)) for key, row in self.data["peer"].items() if row.get("state") == "waiting"]

    def peer_result(self, key, state):
        with self.lock:
            row = self.data["peer"].get(key)
            if row is not None and row.get("state") == "queued" and state in ("delivered", "refused"):
                row["state"] = state
                self.save()


class Events:
    def __init__(
        self,
        store,
        vault,
        clients,
        senders,
        channels,
        users,
        pubkeys,
        audit,
        post=default_post,
        resolve=default_resolve,
        clock=time.time,
        sleep=time.sleep,
        spawn=None,
        on=True,
    ):
        self.store, self.vault, self.clients, self.senders, self.channels = (
            store,
            vault,
            frozenset(clients),
            frozenset(senders),
            frozenset(channels),
        )
        self.users, self.pubkeys, self.audit, self.post, self.resolve, self.clock, self.sleep, self.on = (
            users,
            pubkeys,
            audit,
            post,
            resolve,
            clock,
            sleep,
            on,
        )
        self.spawn = spawn or (lambda fn: threading.Thread(target=fn, daemon=True).start())

    # --- who may use it
    def offers(self, who):
        """Only the configured OAuth client label, still on the allowlist with that label, holding buzz:read: never a credential, never anyone else."""
        user = self.users.get(who.get("sub"))
        return bool(
            self.on
            and user
            and user[0] == who.get("client")
            and who.get("client") in self.clients
            and "buzz:read" in who.get("scopes", ())
            and not (who.get("facts") or {}).get("credential")
        )

    def handle(self, method, params, who):
        if not self.offers(who):
            raise EventsError(-32601, "method not found")
        p = params if isinstance(params, dict) else {}
        if method == "events/list":
            return {
                "events": [
                    {
                        "name": n,
                        "description": f"A signed {t} was accepted on an allowed channel. Carries ids only; read the event itself.",
                        "delivery": ["webhook"],
                        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
                        "payloadSchema": PAYLOAD,
                    }
                    for n, t in NAMES.items()
                ]
            }
        d = p.get("delivery")
        if (
            p.get("name") not in NAMES
            or p.get("arguments") not in (None, {})
            or not isinstance(d, dict)
            or d.get("mode") != "webhook"
            or not isinstance(d.get("url"), str)
            or len(d["url"]) > MAX_URL
        ):
            raise bad("invalid_event_or_delivery")
        sid = "sub_" + hashlib.sha256(json.dumps([who["sub"], d["url"], p["name"], {}]).encode()).hexdigest()[:32]
        if method == "events/unsubscribe":
            with self.store.lock:
                if self.store.data["subs"].pop(sid, None):
                    self.store.save()
            self.audit(self._rec(who["client"], who["sub"], "events/unsubscribe", None, "ok"))
            return {}
        return self._subscribe(sid, p, d, who)

    def _subscribe(self, sid, p, d, who):
        m = KEY.match(d.get("secret") or "")
        try:
            key = base64.b64decode(m.group(1), validate=True) if m else b""
        except ValueError:
            key = b""
        if not 24 <= len(key) <= 64:
            raise bad("secret_invalid")
        ttl = p.get("ttlMs", TTL_DEFAULT * 1000)
        if ttl is not None and (not isinstance(ttl, int) or isinstance(ttl, bool) or ttl < 1):
            raise bad("ttl_invalid")
        seconds = min(max((ttl if ttl is not None else TTL_MAX * 1000) / 1000, TTL_MIN), TTL_MAX)
        try:
            self._public(d["url"])
        except ValueError:
            raise bad("callback_not_public") from None
        with self.store.lock:
            self._purge(self.clock())
            cur = self.store.data["subs"].get(sid)
        changed = cur is None or self.vault.open(cur["secret"]) != key
        if changed:
            self._verify(sid, d["url"], key)
        now = self.clock()
        with self.store.lock:
            subs = self.store.data["subs"]
            if sid not in subs and (
                len(subs) >= MAX_SUBS or sum(s["principal"] == who["sub"] for s in subs.values()) >= MAX_PER_PRINCIPAL
            ):
                raise bad("too_many_subscriptions")
            rec = {
                "principal": who["sub"],
                "label": who["client"],
                "communities": sorted(who["communities"]),
                "name": p["name"],
                "url": d["url"],
                "secret": self.vault.seal(key),
                "expires": now + seconds,
                "created": (cur or {}).get("created", now),
            }
            prev = (
                {"secret": cur["secret"], "until": now + ROTATE_WINDOW} if cur and changed else (cur or {}).get("prev")
            )
            subs[sid] = {**rec, **({"prev": prev} if prev else {})}
            self.store.save()
        self.audit(self._rec(who["client"], who["sub"], "events/subscribe", None, "ok"))
        return {"id": sid, "refreshBefore": iso(now + seconds), "cursor": None, "truncated": False}

    # --- callback address and signed requests
    def _public(self, url):
        u = urllib.parse.urlparse(url)
        if (
            u.scheme != "https"
            or not u.hostname
            or u.username
            or u.password
            or u.fragment
            or u.port not in (None, 443)
            or "." not in u.hostname
        ):
            raise ValueError("callback_not_public")
        try:
            ips = self.resolve(u.hostname)
            if not ips or not all(
                ipaddress.ip_address(i).is_global and not getattr(ipaddress.ip_address(i), "ipv4_mapped", None)
                for i in ips
            ):
                raise ValueError("callback_not_public")
        except OSError:
            raise ValueError("callback_not_public") from None
        return u, ips[0]

    @staticmethod
    def _sign(keys, mid, ts, body):
        return " ".join(
            "v1," + base64.b64encode(hmac.new(k, f"{mid}.{ts}.".encode() + body, "sha256").digest()).decode()
            for k in keys
        )

    def _send(self, sid, url, keys, mid, body):
        u, ip = self._public(url)  # checked again on every send: a changed DNS answer is refused
        ts = str(int(self.clock()))
        return self.post(
            u,
            ip,
            {
                "Content-Type": "application/json",
                "webhook-id": mid,
                "webhook-timestamp": ts,
                "webhook-signature": self._sign(keys, mid, ts, body),
                "X-MCP-Subscription-Id": sid,
            },
            body,
        )

    def _verify(self, sid, url, key):
        challenge = secrets.token_urlsafe(24)
        try:
            status, raw = self._send(
                sid,
                url,
                [key],
                "msg_verification_" + secrets.token_hex(8),
                json.dumps({"type": "verification", "challenge": challenge}).encode(),
            )
            echoed = json.loads(raw).get("challenge") if 200 <= status < 300 else None
            ok = isinstance(echoed, str) and hmac.compare_digest(echoed.encode(), challenge.encode())
        except TimeoutError:
            raise EventsError(-32015, "CallbackEndpointError", reason="timeout") from None
        except ValueError as e:
            if str(e) == "callback_not_public":
                raise bad("callback_not_public") from None
            ok = False
        except Exception:  # noqa: BLE001  a fixed reason only
            ok = False
        if not ok:
            raise EventsError(-32015, "CallbackEndpointError", reason="challenge_failed")

    # --- the accepted event
    def emit(self, e):
        """Called by Relay._post after the relay accepted the signed event. Never raises into the post."""
        name = next((n for n, t in NAMES.items() if t == e.get("type")), None)
        if (
            not self.on
            or not name
            or (e["community"], e["channel"]) not in self.channels
            or e["sender"] not in self.senders
            or e["sender"] in self.clients
        ):
            return
        now, wake = self.clock(), f'{e["community"]}|{e["sender"]}|{e.get("case") or ""}'
        with self.store.lock:
            self._purge(now)
            d = self.store.data
            if e["id"] in d["seen"]:
                return
            d["seen"][e["id"]] = now
            while len(d["seen"]) > MAX_SEEN:
                d["seen"].pop(next(iter(d["seen"])))
            hit = [
                sid
                for sid, s in d["subs"].items()
                if s["name"] == name
                and e["community"] in s["communities"]
                and e.get("recipient")
                and e["recipient"] == self.pubkeys.get((s["label"], e["community"]))
            ]
            gated = bool(hit) and now - d["last"].get(wake, 0) < WAKE_GAP
            if hit and not gated:
                d["last"][wake] = now
                while len(d["last"]) > MAX_LAST:
                    d["last"].pop(next(iter(d["last"])))
            self.store.save()
        if gated:
            self.audit(self._rec(None, None, "events/deliver", e["community"], "rate_limited", e["id"]))
        for sid in [] if gated else hit:
            self.spawn(lambda sid=sid: self._wake(sid, name, e))

    def _purge(self, now):
        """Revocation, checked against the live allowlist: expired, off the allowlist, changed label or lost client are removed; a partly removed community set is cut back to what is still allowed, and a subscription left with none is removed. Call under the lock."""
        subs, changed = self.store.data["subs"], False
        for sid, s in list(subs.items()):
            user = self.users.get(s["principal"])
            if s["expires"] <= now or s["label"] not in self.clients or not user or user[0] != s["label"]:
                del subs[sid]
                changed = True
                continue
            kept = sorted(set(s["communities"]) & set(user[1]))
            if not kept:
                del subs[sid]
                changed = True
            elif kept != s["communities"]:
                s["communities"] = kept
                changed = True
        return changed and self.store.save()

    def _wake(self, sid, name, e):
        body = json.dumps(
            {
                "eventId": e["id"],
                "name": name,
                "timestamp": iso(self.clock()),
                "cursor": None,
                "data": {
                    "eventId": e["id"],
                    "sender": e["sender"],
                    "community": e["community"],
                    "channel": e["channel"],
                    "case": e.get("case") or "",
                },
            },
            separators=(",", ":"),
        ).encode()
        for attempt in range(len(RETRY_WAITS) + 1):
            with self.store.lock:
                self._purge(self.clock())
                s = self.store.data["subs"].get(sid)
                s = s if s and e["community"] in s["communities"] else None
                keys = (
                    [
                        k
                        for k in (
                            self.vault.open(s["secret"]),
                            *(
                                [self.vault.open(s["prev"]["secret"])]
                                if s.get("prev") and s["prev"]["until"] > self.clock()
                                else []
                            ),
                        )
                        if k
                    ]
                    if s
                    else []
                )
            if not keys:
                return self.audit(
                    self._rec(None, None, "events/deliver", e["community"], "dropped", e["id"], "subscription_gone")
                )
            try:
                status, _ = self._send(sid, s["url"], keys, e["id"], body)
            except ValueError:
                return self.audit(
                    self._rec(
                        s["label"],
                        s["principal"],
                        "events/deliver",
                        e["community"],
                        "dropped",
                        e["id"],
                        "callback_not_public",
                    )
                )
            except Exception:  # noqa: BLE001  retried below
                status = None
            if status is not None and 200 <= status < 300:
                return self.audit(
                    self._rec(s["label"], s["principal"], "events/deliver", e["community"], "ok", e["id"])
                )
            if status == 410:
                with self.store.lock:
                    self.store.data["subs"].pop(sid, None)
                    self.store.save()
            if status is not None and (status == 410 or status == 413 or (status < 500 and status not in (408, 429))):
                return self.audit(
                    self._rec(
                        s["label"],
                        s["principal"],
                        "events/deliver",
                        e["community"],
                        "dropped",
                        e["id"],
                        f"status_{status}",
                    )
                )
            if attempt < len(RETRY_WAITS):
                self.sleep(RETRY_WAITS[attempt])
        self.audit(
            self._rec(
                s["label"], s["principal"], "events/deliver", e["community"], "gave_up", e["id"], "retries_exhausted"
            )
        )

    @staticmethod
    def _rec(client, sub, tool, community, outcome, event=None, reason=None):
        return {
            "client": client,
            "identity": None,
            "sub": sub,
            "tool": tool,
            "community": community,
            "outcome": outcome,
            "reason": reason,
            **({"event": event} if event else {}),
        }


METHODS = ("events/list", "events/subscribe", "events/unsubscribe")


EXTENSION = "io.modelcontextprotocol/events"
NEWER = "2025-11-25"  # the protocol version OpenAI's client asks for; also its MCP-Protocol-Version header


def capabilities(events, who):
    """Declared at the top level as OpenAI documents, and also where a client that sends `experimental` and `extensions`
    capabilities may look; unknown keys are ignored by every other client, and only the configured client sees any of it."""
    if not (events and events.offers(who)):
        return {}
    return {"events": {}, "experimental": {"events": {}}, "extensions": {EXTENSION: {}}}


def version(events, who, want, versions, default):
    """The protocol version to answer: the usual rule, plus 2025-11-25 for the configured events client only (OpenAI's client asks for it)."""
    if events and events.offers(who) and want == NEWER:
        return want
    return want if want in versions else default


def answer(events, msg, who):
    """The JSON-RPC reply to an events/* call, or None (not ours, off, or not offered to this caller: the server answers method not found)."""
    if not events or msg.get("method") not in METHODS or not events.offers(who):
        return None
    try:
        return {"jsonrpc": "2.0", "id": msg["id"], "result": events.handle(msg["method"], msg.get("params"), who)}
    except EventsError as e:
        events.audit(events._rec(who["client"], who["sub"], msg["method"], None, "error", reason=e.data.get("reason")))
        return {"jsonrpc": "2.0", "id": msg["id"], "error": e.rpc()}


def hook(relay, label, emit):
    """Wrap relay._post: only a post the relay accepted (status sent_not_read_back; a retry reads already_delivered) is announced, and a fault never reaches the post."""
    inner = relay._post

    def post(community, channel, text, actor, idempotency_key, extra=(), bind=""):
        out = inner(community, channel, text, actor, idempotency_key, extra, bind)
        if out.get("status") == "sent_not_read_back":
            tag = {t[0]: t[1] for t in extra if len(t) > 1}
            try:
                emit(
                    {
                        "id": out["event_id"],
                        "sender": label,
                        "community": community,
                        "channel": channel,
                        "type": tag.get("t"),
                        "case": tag.get("c"),
                        "recipient": tag.get("p"),
                        # Preserve the original event field for the Buzz watch
                        # consumer; the peer return path uses the clearer alias.
                        "window": tag.get("w"),
                        "recipient_window": tag.get("w"),
                        "key": hashlib.sha256(f"{community}|{actor}|{idempotency_key}".encode()).hexdigest()[:32],
                        # A window identity comes from the event's verified Nostr
                        # pubkey, never from its text or the recipient tag.
                        "source_window": next(
                            (
                                alias
                                for (comm, alias), pk in getattr(relay, "recipients", {}).items()
                                if comm == community and pk == out.get("pubkey")
                            ),
                            None,
                        ),
                        "source_key": out.get("pubkey"),
                        "text": text,
                        "reply_to": next((t[1] for t in extra if len(t) > 3 and t[0] == "e" and t[3] == "reply"), None),
                    }
                )
            except Exception:  # noqa: BLE001
                pass
        return out

    relay._post = post


def from_env(env, relays, auth, audit, pubkey):
    """-> Events, or None (off) unless BUZZ_EVENTS=on and the key, state path, clients, senders and channels are all valid. Never raises."""
    if env.get("BUZZ_EVENTS") != "on":
        return None
    try:
        clients = [x.strip() for x in env.get("BUZZ_EVENTS_CLIENTS", "chatgpt").split(",") if x.strip()]
        senders = [x.strip() for x in env.get("BUZZ_EVENTS_SENDERS", "").split(",") if x.strip()]
        channels = [tuple(x.strip().split(":", 1)) for x in env.get("BUZZ_EVENTS_CHANNELS", "").split(",") if x.strip()]
        if (
            not (clients and senders and channels)
            or not set(clients + senders) <= set(relays)
            or any(len(c) != 2 for c in channels)
        ):
            raise ValueError(
                "BUZZ_EVENTS_CLIENTS, _SENDERS and _CHANNELS must name configured clients and <community>:<channel> pairs"
            )

        pubkeys = {(i, c): pubkey(k) for i, r in relays.items() for c, k in r.keys.items()}
        events = Events(
            Store(env.get("BUZZ_EVENTS_STATE", "/var/lib/lifeos-buzz-mcp/events.json")),
            Vault(env.get("BUZZ_EVENTS_KEY")),
            clients,
            senders,
            channels,
            auth.users,
            pubkeys,
            audit,
        )
    except (ValueError, OSError) as error:
        audit(
            {
                "client": None,
                "identity": None,
                "sub": None,
                "tool": "events/config",
                "community": None,
                "outcome": "disabled",
                "reason": str(error)[:120],
            }
        )
        return None
    for label, relay in relays.items():
        hook(relay, label, events.emit)
    return events
