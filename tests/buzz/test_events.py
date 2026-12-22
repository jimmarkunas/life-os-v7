"""MCP Events for the ChatGPT connector, with synthetic secrets, a fake network and a fake resolver only: off by default, frozen
tools untouched, subscription lifecycle, signed wake on an accepted completion or blocker, and every negative."""

import base64
import hmac
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from lifeos.buzz import mcp as buzz_mcp
from lifeos.buzz import nip98
from lifeos.buzz import relay as buzz_relay
from lifeos.buzz.relay import BuzzError, Relay
from lifeos.buzz.nip98 import pubkey as PUB
from lifeos.platform.buzz import buzz_events as ev
from lifeos.platform import memory_tools
from tests.buzz.test_remote_mcp import USERS as HTTP_USERS
from tests.buzz.test_remote_mcp import Server, token
from tests.buzz.test_bridge import CHAN, KEY_A, URLS, FakeRelay

SECRET = "whsec_" + base64.b64encode(bytes(range(32))).decode()
SECRET2 = "whsec_" + base64.b64encode(bytes(range(1, 33))).decode()
MASTER = "synthetic-master-key-for-tests-only-0123456789"
URL = "https://receiver.example.test/mcp-events/cb1"
PK = "ab" * 32
WHO = {
    "client": "chatgpt",
    "sub": "user-chatgpt",
    "scopes": {"buzz:read", "buzz:write"},
    "communities": ("buzz-production",),
    "facts": {},
    "iat": 0,
    "exp": 9,
    "tid": "t",
}
USERS = {"user-chatgpt": ("chatgpt", frozenset({"buzz-production"}))}
SUB = {"name": "buzz.completion", "arguments": {}, "delivery": {"mode": "webhook", "url": URL, "secret": SECRET}}
EVENT = {
    "id": "e1",
    "sender": "claude-code",
    "community": "buzz-production",
    "channel": CHAN,
    "type": "completion",
    "case": "LIFE-1",
    "recipient": PK,
}


class Net:
    """A fake receiver: records every request, answers verification by echoing the challenge, then a scripted status."""

    def __init__(self):
        self.calls, self.script, self.echo = [], [], True

    def __call__(self, url, ip, headers, body, timeout=10):
        self.calls.append((url.geturl(), ip, headers, body))
        doc = json.loads(body)
        if doc.get("type") == "verification":
            return (200, json.dumps({"challenge": doc["challenge"] if self.echo else "wrong"}).encode())
        return (self.script.pop(0) if self.script else 200), b""


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "events.json"
        self.now, self.net, self.log, self.slept = [1_800_000_000.0], Net(), [], []
        self.addresses = {"receiver.example.test": ["93.184.216.34"]}
        self.build()

    def build(self, users=USERS, **kw):
        self.ev = ev.Events(
            ev.Store(self.path),
            ev.Vault(MASTER),
            ["chatgpt"],
            ["claude-code"],
            [("buzz-production", CHAN)],
            users,
            {("chatgpt", "buzz-production"): PK},
            self.log.append,
            post=self.net,
            resolve=lambda h: self.addresses.get(h) or (_ for _ in ()).throw(OSError("nxdomain")),
            clock=lambda: self.now[0],
            sleep=self.slept.append,
            spawn=lambda fn: fn(),
            **kw,
        )

    def sub(self, params=None, who=WHO, method="events/subscribe"):
        return self.ev.handle(method, params or SUB, who)

    def code(self, params, method="events/subscribe"):
        with self.assertRaises(ev.EventsError) as e:
            self.sub(params, method=method)
        return e.exception.code, e.exception.data.get("reason")

    def wakes(self):
        return [c for c in self.net.calls if json.loads(c[3]).get("type") != "verification"]


class Offer(Base):
    def test_it_is_off_by_default_and_the_capability_and_methods_do_not_exist(self):
        self.addCleanup(buzz_mcp.EVENTS.clear)
        relay = Relay({}, {})
        init = buzz_mcp.rpc(relay, {"id": 1, "method": "initialize", "params": {}}, WHO)
        self.assertEqual(init["result"]["capabilities"], {"tools": {}})
        for m in ("events/list", "events/subscribe", "events/unsubscribe"):
            self.assertEqual(buzz_mcp.rpc(relay, {"id": 2, "method": m, "params": {}}, WHO)["error"]["code"], -32601)
        self.assertIsNone(ev.from_env({}, {}, None, self.log.append, PUB))
        self.assertIsNone(ev.from_env({"BUZZ_EVENTS": "off"}, {}, None, self.log.append, PUB))

    def test_the_handshake_record_names_what_was_asked_and_answered_and_never_a_value(self):
        buzz_mcp.EVENTS["on"] = self.ev
        self.addCleanup(buzz_mcp.EVENTS.clear)
        msg = {
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {"elicitation": {}, "sampling": {"secret": "x"}}, "clientInfo": {"name": "client-x", "version": "9"}},
        }  # fmt: skip
        for who, offered in ((WHO, True), ({**WHO, "client": "claude"}, False)):
            reply = buzz_mcp.rpc(Relay({}, {}), msg, who)
            rec = memory_tools.audit_record(msg, reply, who)
            self.assertEqual(
                (rec["tool"], rec["client"], rec["asked_version"], rec["client_name"], rec["client_capabilities"]),
                ("initialize", who["client"], "2025-06-18", "client-x", ["elicitation", "sampling"]),
            )
            self.assertEqual((rec["events_offered"], "events" in rec["server_capabilities"]), (offered, offered))
            self.assertNotIn("secret", json.dumps(rec))
        bare = memory_tools.audit_record({"id": 2, "method": "initialize"}, {"result": {}}, WHO)
        self.assertEqual((bare["client_capabilities"], bare["events_offered"]), ([], False))

    def test_only_the_events_client_is_answered_the_newer_protocol_version(self):
        buzz_mcp.EVENTS["on"] = self.ev
        self.addCleanup(buzz_mcp.EVENTS.clear)

        def answered(who, asked):
            msg = {"id": 1, "method": "initialize", "params": {"protocolVersion": asked}}
            return buzz_mcp.rpc(Relay({}, {}), msg, who)["result"]["protocolVersion"]

        self.assertEqual(answered(WHO, "2025-11-25"), "2025-11-25")
        self.assertEqual(answered(WHO, "2025-06-18"), "2025-06-18")
        self.assertEqual(answered(WHO, "2099-01-01"), "2025-06-18")
        self.assertEqual(answered({**WHO, "client": "claude"}, "2025-11-25"), "2025-06-18")
        self.assertEqual(answered({**WHO, "sub": "stranger"}, "2025-11-25"), "2025-06-18")

    def test_only_the_configured_signed_in_client_sees_it_when_the_switch_is_on(self):
        buzz_mcp.EVENTS["on"] = self.ev
        self.addCleanup(buzz_mcp.EVENTS.clear)
        relay = Relay({}, {})

        def caps(who):
            return buzz_mcp.rpc(relay, {"id": 1, "method": "initialize", "params": {}}, who)["result"]["capabilities"]

        self.assertEqual(caps(WHO), {"tools": {}, **ev.capabilities(self.ev, WHO)})
        self.assertEqual(set(caps(WHO)), {"tools", "events", "experimental", "extensions"})
        for other in (
            {**WHO, "client": "claude"},
            {**WHO, "sub": "stranger"},
            {**WHO, "scopes": {"buzz:write"}},
            {**WHO, "facts": {"credential": "lm1"}},
        ):
            self.assertEqual(caps(other), {"tools": {}})
        self.ev.on = False
        self.assertEqual(caps(WHO), {"tools": {}})

    def test_the_server_answers_subscribe_and_audits_a_refusal(self):
        buzz_mcp.EVENTS["on"] = self.ev
        self.addCleanup(buzz_mcp.EVENTS.clear)
        relay = Relay({}, {})
        ok = buzz_mcp.rpc(relay, {"id": 7, "method": "events/subscribe", "params": SUB}, WHO)
        self.assertEqual((ok["id"], ok["result"]["id"][:4]), (7, "sub_"))
        no = buzz_mcp.rpc(relay, {"id": 8, "method": "events/subscribe", "params": {**SUB, "name": "x"}}, WHO)
        self.assertEqual((no["error"]["code"], self.log[-1]["outcome"]), (-32602, "error"))

    def test_the_frozen_tool_contract_is_the_same_with_events_on(self):
        before = buzz_mcp.fingerprint()
        buzz_mcp.EVENTS["on"] = self.ev
        self.addCleanup(buzz_mcp.EVENTS.clear)
        self.assertEqual(buzz_mcp.fingerprint(), before)

    def test_it_lists_the_two_events_with_no_body_in_the_payload(self):
        out = self.ev.handle("events/list", {}, WHO)["events"]
        self.assertEqual([e["name"] for e in out], ["buzz.completion", "buzz.blocker"])
        self.assertTrue(all("text" not in e["payloadSchema"]["properties"] for e in out))


class Subscribe(Base):
    def test_a_good_subscription_is_verified_signed_stored_sealed_and_expires(self):
        out = self.sub()
        self.assertEqual(out["id"], self.sub()["id"])  # deterministic and idempotent
        self.assertEqual(out["refreshBefore"], ev.iso(self.now[0] + ev.TTL_DEFAULT))
        probe = self.net.calls[0]
        challenge = json.loads(probe[3])
        self.assertEqual(challenge["type"], "verification")
        mid, ts = probe[2]["webhook-id"], probe[2]["webhook-timestamp"]
        want = (
            "v1,"
            + base64.b64encode(
                hmac.new(bytes(range(32)), f"{mid}.{ts}.".encode() + probe[3], "sha256").digest()
            ).decode()
        )
        self.assertEqual(probe[2]["webhook-signature"], want)
        self.assertEqual(probe[1], "93.184.216.34")  # connects to the address that was checked
        self.assertEqual(len(self.net.calls), 1)  # a refresh with the same secret is not re-verified
        raw = self.path.read_text()
        self.assertNotIn(SECRET[6:], raw)
        self.assertNotIn(MASTER, raw)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        self.now[0] += ev.TTL_DEFAULT + 1
        self.build()  # restart: the state file is the only memory
        self.ev.emit({**EVENT, "id": "late"})
        self.assertEqual(self.wakes(), [])  # expired, removed
        self.assertEqual(json.loads(self.path.read_text())["subs"], {})

    def test_a_restart_keeps_a_live_subscription(self):
        self.sub()
        self.build()
        self.ev.emit(EVENT)
        self.assertEqual(len(self.wakes()), 1)

    def test_bad_requests_fail_closed(self):
        def bad(**d):
            return {**SUB, "delivery": {**SUB["delivery"], **d}}

        for params, reason in (
            ({**SUB, "name": "buzz.other"}, "invalid_event_or_delivery"),
            ({**SUB, "arguments": {"x": 1}}, "invalid_event_or_delivery"),
            (bad(mode="polling"), "invalid_event_or_delivery"),
            (bad(url="http://receiver.example.test/x"), "callback_not_public"),
            (bad(url="https://u:p" + "@receiver.example.test/x"), "callback_not_public"),
            (bad(url="https://receiver.example.test:8443/x"), "callback_not_public"),
            (bad(url="https://receiver.example.test/x#f"), "callback_not_public"),
            (bad(url="https://nowhere.example.test/x"), "callback_not_public"),
            (bad(secret="plain"), "secret_invalid"),
            (bad(secret="whsec_" + base64.b64encode(b"short").decode()), "secret_invalid"),
            ({**SUB, "ttlMs": 0}, "ttl_invalid"),
        ):
            self.assertEqual(self.code(params), (-32602, reason), params)
        self.assertEqual(self.net.calls, [])

    def test_private_and_mixed_addresses_are_refused_at_subscribe(self):
        for ips in (
            ["10.0.0.5"],
            ["127.0.0.1"],
            ["169.254.169.254"],
            ["::1"],
            ["93.184.216.34", "192.168.1.9"],
            ["::ffff:10.0.0.1"],
        ):
            self.addresses["receiver.example.test"] = ips
            self.assertEqual(self.code(SUB), (-32602, "callback_not_public"), ips)
        self.assertEqual(self.net.calls, [])

    def test_a_failed_or_wrong_challenge_never_activates_it(self):
        self.net.echo = False
        self.assertEqual(self.code(SUB), (-32015, "challenge_failed"))
        self.assertEqual(self.ev.store.data["subs"], {})

    def test_a_timeout_is_reported_as_one(self):
        def slow(*a, **k):
            raise TimeoutError

        self.ev.post = slow
        self.assertEqual(self.code(SUB), (-32015, "timeout"))

    def test_a_requested_lifetime_is_capped_and_null_is_not_forever(self):
        self.assertEqual(self.sub({**SUB, "ttlMs": 10**12})["refreshBefore"], ev.iso(self.now[0] + ev.TTL_MAX))
        self.assertEqual(self.sub({**SUB, "ttlMs": None})["refreshBefore"], ev.iso(self.now[0] + ev.TTL_MAX))
        self.assertEqual(self.sub({**SUB, "ttlMs": 1})["refreshBefore"], ev.iso(self.now[0] + ev.TTL_MIN))

    def test_unsubscribe_is_idempotent_and_stops_the_wake(self):
        sid = self.sub()["id"]
        for _ in range(2):
            self.assertEqual(self.sub(SUB, method="events/unsubscribe"), {})
        self.assertNotIn(sid, self.ev.store.data["subs"])
        self.ev.emit(EVENT)
        self.assertEqual(self.wakes(), [])

    def test_one_principal_cannot_drop_or_use_anothers_subscription(self):
        other = {**WHO, "sub": "user-two"}
        self.build(users={**USERS, "user-two": ("chatgpt", frozenset({"buzz-production"}))})
        mine = self.sub()["id"]
        self.assertNotEqual(self.sub(SUB, other)["id"], mine)
        self.sub(SUB, other, "events/unsubscribe")
        self.assertIn(mine, self.ev.store.data["subs"])

    def test_the_number_of_subscriptions_is_bounded(self):
        for n in range(ev.MAX_PER_PRINCIPAL):
            self.sub({**SUB, "delivery": {**SUB["delivery"], "url": f"{URL}{n}"}})
        self.assertEqual(
            self.code({**SUB, "delivery": {**SUB["delivery"], "url": URL + "x"}}), (-32602, "too_many_subscriptions")
        )

    def test_rotation_signs_with_both_keys_for_a_short_window(self):
        self.sub()
        self.sub({**SUB, "delivery": {**SUB["delivery"], "secret": SECRET2}})
        self.ev.emit(EVENT)
        sig = self.wakes()[0][2]["webhook-signature"]
        self.assertEqual(len(sig.split(" ")), 2)
        self.now[0] += ev.ROTATE_WINDOW + 1
        self.ev.emit({**EVENT, "id": "e2", "case": "LIFE-2"})
        self.assertEqual(len(self.wakes()[1][2]["webhook-signature"].split(" ")), 1)


class Wake(Base):
    def setUp(self):
        super().setUp()
        self.sub()
        self.net.calls.clear()

    def test_an_accepted_completion_sends_one_signed_minimal_webhook(self):
        self.ev.emit(EVENT)
        ((url, ip, headers, body),) = self.wakes()
        doc = json.loads(body)
        self.assertEqual(headers["webhook-id"], "e1")
        self.assertEqual(headers["X-MCP-Subscription-Id"], self.sub()["id"])
        self.assertEqual(
            doc["data"],
            {
                "eventId": "e1",
                "sender": "claude-code",
                "community": "buzz-production",
                "channel": CHAN,
                "case": "LIFE-1",
            },
        )
        self.assertNotIn("text", json.dumps(doc))
        self.assertEqual(self.log[-1]["outcome"], "ok")
        self.assertNotIn(SECRET[6:], json.dumps(self.log))

    def test_a_blocker_also_wakes(self):
        self.ev.emit({**EVENT, "type": "blocker"})
        self.assertEqual(len(self.wakes()), 0)  # subscribed to completion only
        self.sub({**SUB, "name": "buzz.blocker"})
        self.ev.emit({**EVENT, "id": "e9", "type": "blocker"})
        self.assertEqual(len(self.wakes()), 1)

    def test_nothing_else_wakes(self):
        for change in (
            {"type": "progress"},
            {"type": None},
            {"sender": "openclaw"},
            {"sender": "chatgpt"},  # its own post: no feedback loop
            {"channel": "99999999-2222-3333-4444-555555555555"},
            {"community": "bytalos"},
            {"recipient": "cd" * 32},  # addressed to someone else
            {"recipient": None},
        ):
            self.ev.emit({**EVENT, "id": "x" + str(len(self.net.calls)), **change})
        self.assertEqual(self.wakes(), [])

    def test_a_duplicate_event_id_and_a_second_wake_within_ten_minutes_send_nothing(self):
        self.ev.emit(EVENT)
        self.ev.emit(EVENT)
        self.ev.emit({**EVENT, "id": "e2"})
        self.assertEqual(len(self.wakes()), 1)
        self.assertEqual(self.log[-1]["outcome"], "rate_limited")
        self.ev.emit({**EVENT, "id": "e3", "case": "LIFE-2"})
        self.assertEqual(len(self.wakes()), 2)  # another case is its own wake
        self.now[0] += ev.WAKE_GAP + 1
        self.ev.emit({**EVENT, "id": "e4"})
        self.assertEqual(len(self.wakes()), 3)

    def test_the_dedupe_survives_a_restart(self):
        self.ev.emit(EVENT)
        self.build()
        self.ev.emit(EVENT)
        self.assertEqual(len(self.wakes()), 1)

    def test_a_revoked_user_or_a_switch_off_sends_nothing(self):
        self.ev.on = False
        self.ev.emit(EVENT)
        self.assertEqual(self.wakes(), [])
        self.ev.on = True
        self.build(users={})  # off the allowlist: the subscription is removed
        self.ev.emit({**EVENT, "id": "e5"})
        self.assertEqual(self.wakes(), [])
        self.assertEqual(self.ev.store.data["subs"], {})

    def both(self, other, pk2):
        self.ev.channels = self.ev.channels | {("bytalos", other)}
        self.ev.pubkeys = {**self.ev.pubkeys, ("chatgpt", "bytalos"): pk2}

    def two_communities(self):
        """A subscriber allowed in two communities, each with its own identity and channel."""
        other, pk2 = "99999999-2222-3333-4444-555555555555", "cd" * 32
        self.build(users={"user-chatgpt": ("chatgpt", frozenset({"buzz-production", "bytalos"}))})
        self.both(other, pk2)
        self.sub({**SUB}, who={**WHO, "communities": ("buzz-production", "bytalos")})
        self.net.calls.clear()
        return {**EVENT, "id": "b1", "community": "bytalos", "channel": other, "recipient": pk2}

    def test_losing_one_community_stops_its_wakes_and_keeps_the_rest(self):
        away = self.two_communities()
        self.ev.users = {"user-chatgpt": ("chatgpt", frozenset({"buzz-production"}))}
        self.ev.emit(away)
        self.assertEqual(self.wakes(), [])
        (stored,) = self.ev.store.data["subs"].values()
        self.assertEqual(stored["communities"], ["buzz-production"])  # cut back, not kept
        self.ev.emit(EVENT)  # the community still allowed wakes as before
        self.assertEqual(len(self.wakes()), 1)
        self.build(users=self.ev.users)  # and the cut survives a restart
        self.both(away["channel"], away["recipient"])
        self.ev.emit({**away, "id": "b2"})
        self.assertEqual(len(self.wakes()), 1)

    def test_a_community_lost_between_retries_stops_the_retries(self):
        away = self.two_communities()
        self.net.script = [500, 500, 200]

        def revoke(seconds):
            self.slept.append(seconds)
            self.ev.users = {"user-chatgpt": ("chatgpt", frozenset({"buzz-production"}))}

        self.ev.sleep = revoke
        self.ev.emit(away)
        self.assertEqual((len(self.wakes()), self.slept), (1, [ev.RETRY_WAITS[0]]))
        self.assertEqual((self.log[-1]["outcome"], self.log[-1]["reason"]), ("dropped", "subscription_gone"))
        self.net.script = []
        self.ev.emit({**EVENT, "id": "p1"})
        self.assertEqual(len(self.wakes()), 2)  # the other community is untouched

    def test_losing_every_community_or_the_principal_removes_the_subscription(self):
        away = self.two_communities()
        self.ev.users = {"user-chatgpt": ("chatgpt", frozenset({"elsewhere"}))}
        self.ev.emit(away)
        self.assertEqual((self.wakes(), self.ev.store.data["subs"]), ([], {}))
        away = {**self.two_communities(), "id": "b7"}
        self.net.script = [500, 200]
        self.ev.sleep = lambda s: setattr(self.ev, "users", {})
        self.ev.emit(away)
        self.assertEqual((len(self.wakes()), self.ev.store.data["subs"]), (1, {}))

    def test_transient_failures_retry_a_bounded_number_of_times_then_stop(self):
        self.net.script = [500, 503, 429, 502, 200]
        self.ev.emit(EVENT)
        self.assertEqual(len(self.wakes()), 4)
        self.assertEqual(self.slept, list(ev.RETRY_WAITS))
        self.assertEqual(self.log[-1]["outcome"], "gave_up")
        self.assertEqual({c[3] for c in self.wakes()}, {self.wakes()[0][3]})  # same event id and body each time

    def test_413_and_other_client_errors_are_not_retried_and_410_removes_it(self):
        self.net.script = [413]
        self.ev.emit(EVENT)
        self.assertEqual((len(self.wakes()), self.slept), (1, []))
        self.net.script = [404]
        self.ev.emit({**EVENT, "id": "e6", "case": "LIFE-3"})
        self.assertEqual((len(self.wakes()), self.slept), (2, []))
        self.net.script = [410]
        self.ev.emit({**EVENT, "id": "e7", "case": "LIFE-4"})
        self.assertEqual((len(self.wakes()), self.slept, self.ev.store.data["subs"]), (3, [], {}))

    def test_a_callback_that_now_resolves_to_a_private_address_is_not_called(self):
        self.addresses["receiver.example.test"] = ["10.1.2.3"]
        self.ev.emit(EVENT)
        self.assertEqual(self.wakes(), [])
        self.assertEqual(self.log[-1]["reason"], "callback_not_public")

    def test_a_tampered_state_file_secret_is_never_used(self):
        data = json.loads(self.path.read_text())
        for s in data["subs"].values():
            s["secret"] = base64.b64encode(os.urandom(80)).decode()
        self.path.write_text(json.dumps(data))
        self.build()
        self.ev.emit(EVENT)
        self.assertEqual(self.wakes(), [])


class Config(Base):
    def env(self, **over):
        return {
            "BUZZ_EVENTS": "on",
            "BUZZ_EVENTS_KEY": MASTER,
            "BUZZ_EVENTS_STATE": str(self.path),
            "BUZZ_EVENTS_SENDERS": "claude-code",
            "BUZZ_EVENTS_CHANNELS": f"buzz-production:{CHAN}",
            **over,
        }

    def relays(self):
        return {
            "chatgpt": Relay({}, {"buzz-production": bytes([3]) * 32}),
            "claude-code": Relay({}, {"buzz-production": bytes([4]) * 32}),
        }

    class Auth:
        users = USERS

    def test_an_incomplete_or_invalid_setting_leaves_it_off_and_says_why(self):
        for over in (
            {"BUZZ_EVENTS_KEY": "short"},
            {"BUZZ_EVENTS_SENDERS": ""},
            {"BUZZ_EVENTS_CHANNELS": "buzz-production"},
            {"BUZZ_EVENTS_SENDERS": "nobody"},
            {"BUZZ_EVENTS_STATE": "/nonexistent-dir/x.json"},
        ):
            self.log.clear()
            self.assertIsNone(ev.from_env(self.env(**over), self.relays(), self.Auth, self.log.append, PUB), over)
            self.assertEqual(self.log[-1]["outcome"], "disabled")
        self.path.write_text("not json")
        self.assertIsNone(ev.from_env(self.env(), self.relays(), self.Auth, self.log.append, PUB))

    def test_a_valid_setting_turns_it_on_and_hooks_every_relay(self):
        relays = self.relays()
        events = ev.from_env(self.env(), relays, self.Auth, self.log.append, PUB)
        self.assertIsNotNone(events)
        for r in relays.values():
            self.assertNotEqual(r._post.__qualname__, Relay._post.__qualname__)  # wrapped


class Accepted(unittest.TestCase):
    """The hook fires only for the relay's accepted ack, and a hook fault never fails the post."""

    def relay(self, hook):
        send = FakeRelay()
        r = Relay(URLS, {"life-os": KEY_A}, [("life-os", CHAN)], transport=send)
        ev.hook(r, "claude-code", hook)
        return r, send

    def test_a_forged_sender_tag_cannot_replace_the_configured_sender_name(self):
        got = []
        r, _ = self.relay(got.append)
        actor = "key:" + nip98.pubkey(KEY_A)[:16]
        r._post("life-os", CHAN, "done", actor, "forged-sender", [["sender", "chatgpt"]])
        self.assertEqual(got[0]["sender"], "claude-code")

    def test_a_completion_calls_the_hook_once_after_the_ack_and_a_retry_does_not(self):
        got = []
        r, send = self.relay(got.append)
        args = dict(
            community="life-os", channel=CHAN, text="done", idempotency_key="k1", etype="completion", case="LIFE-1"
        )
        first = r.post_message(**args)
        again = r.post_message(**args)
        self.assertEqual((first["status"], again["status"]), ("sent_not_read_back", "already_delivered"))
        self.assertEqual(len(got), 1)
        self.assertEqual(
            got[0],
            {
                "id": first["event_id"],
                "sender": "claude-code",
                "community": "life-os",
                "channel": CHAN,
                "type": "completion",
                "case": "LIFE-1",
                "recipient": None,
                "window": None,
                "recipient_window": None,
                "key": __import__("hashlib")
                .sha256(f"life-os|key:{nip98.pubkey(KEY_A)[:16]}|k1".encode())
                .hexdigest()[:32],
                "source_window": None,
                "source_key": nip98.pubkey(KEY_A),
                "text": "done",
                "reply_to": None,
            },
        )

    def test_hook_includes_the_replied_to_event_for_handoff_ack_tracking(self):
        got = []
        r, _ = self.relay(got.append)
        original = r.post_message("life-os", CHAN, "request", "wake1", etype="progress", case="LIFE-1")
        r.post_message(
            "life-os", CHAN, "ack", "wake2", etype="handoff_ack", case="LIFE-1", reply_to=original["event_id"]
        )
        self.assertEqual(got[-1]["type"], "handoff_ack")
        self.assertEqual(got[-1]["reply_to"], original["event_id"])

    def test_hook_binds_a_peer_completion_to_its_signed_window_and_idempotency_key(self):
        got = []
        send = FakeRelay()
        secret = bytes.fromhex("02" * 32)
        r = Relay(
            URLS,
            {"life-os": KEY_A},
            [("life-os", CHAN)],
            transport=send,
            recipients={("life-os", "orca-cc1"): nip98.pubkey(secret)},
        )
        ev.hook(r, "claude-code", got.append)
        token = buzz_relay.SIGNING.set(secret)
        try:
            out = r.post_message("life-os", CHAN, "done", "peer-dispatch-turn-1", etype="completion", case="LIFE-1")
        finally:
            buzz_relay.SIGNING.reset(token)
        self.assertEqual(got[0]["source_window"], "orca-cc1")
        self.assertEqual(
            got[0]["key"],
            __import__("hashlib")
            .sha256(f"life-os|key:{nip98.pubkey(KEY_A)[:16]}|peer-dispatch-turn-1".encode())
            .hexdigest()[:32],
        )
        self.assertEqual(got[0]["id"], out["event_id"])

    def test_an_unacked_post_never_calls_it_and_a_hook_fault_never_fails_the_post(self):
        got = []
        r, send = self.relay(got.append)
        send.drop_ack = True
        with self.assertRaises(BuzzError):
            r.post_message("life-os", CHAN, "done", "k2", etype="completion")
        self.assertEqual(got, [])

        def boom(e):
            raise RuntimeError("receiver down")

        r2, _ = self.relay(boom)
        self.assertEqual(
            r2.post_message("life-os", CHAN, "done", "k3", etype="completion")["status"], "sent_not_read_back"
        )


class OverHttp(Server):
    """The real loopback server: sign-in, the call limit, the audit line and the three tools beside the new methods."""

    def test_the_chatgpt_user_can_subscribe_and_every_other_caller_gets_method_not_found(self):
        self.start()
        net, log = Net(), []
        users = {"user-chatgpt": HTTP_USERS["user-chatgpt"]}
        events = ev.Events(
            ev.Store(Path(tempfile.mkdtemp()) / "e.json"), ev.Vault(MASTER), ["chatgpt"], ["claude-code"], [("life-os", CHAN)],
            users, {}, log.append, post=net, resolve=lambda h: ["93.184.216.34"],
        )  # fmt: skip
        buzz_mcp.EVENTS["on"] = events
        self.addCleanup(buzz_mcp.EVENTS.clear)
        gpt, claude = token(sub="user-chatgpt"), token(sub="user-claude")
        status, init = self.rpc(gpt, "initialize", {"protocolVersion": "2025-06-18"})
        self.assertEqual(set(init["result"]["capabilities"]), {"tools", "events", "experimental", "extensions"})
        self.assertEqual(init["result"]["capabilities"]["extensions"], {ev.EXTENSION: {}})
        self.assertEqual(self.rpc(claude, "initialize")[1]["result"]["capabilities"], {"tools": {}})
        self.assertEqual(self.rpc(claude, "events/list")[1]["error"]["code"], -32601)
        self.assertEqual(self.rpc(gpt, "events/list")[1]["result"]["events"][0]["name"], "buzz.completion")
        status, sub = self.rpc(gpt, "events/subscribe", SUB)
        self.assertEqual((status, sub["result"]["id"][:4]), (200, "sub_"))
        self.assertEqual(self.rpc(gpt, "events/unsubscribe", SUB)[1]["result"], {})
        self.assertEqual(self.rpc(gpt, "events/subscribe", {**SUB, "name": "x"})[1]["error"]["code"], -32602)
        self.assertEqual([r["tool"] for r in log], ["events/subscribe", "events/unsubscribe", "events/subscribe"])
        self.assertEqual(self.tool(gpt, "buzz_capabilities")[0], 200)  # the frozen tools still answer
        self.assertEqual(self.rpc(None, "events/list")[0], 401)


if __name__ == "__main__":
    unittest.main()
