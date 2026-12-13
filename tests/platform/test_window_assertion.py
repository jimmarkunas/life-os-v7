"""A signed window claim: what the gateway checks itself (signature, time, nonce, request binding) and what it leaves to the Mac (which window).
Fabricated tokens and fake attest answers only; nothing here reads a Keychain, a process table or production."""

import unittest

from lifeos.platform import window_assertion as wa
from tools import lifeos_mcp_stdio as client

TOKEN = "lm1.mac-claude-code." + "A" * 43
OTHER = "lm1.codex." + "I" * 43
NOW = 1_800_000_000
START = "Fri_Dec__4_20:58:10_2026".replace("__", "_")
CALL = {
    "jsonrpc": "2.0",
    "id": 7,
    "method": "tools/call",
    "params": {"name": "buzz_read", "arguments": {"operation": "x"}},
}


def signed(message=CALL, token=TOKEN, cred="mac-claude-code", pid=4242, start=START, ts=NOW, nonce="a" * 32):
    return wa.sign(token, cred, pid, start, ts, nonce, message)


class Check(unittest.TestCase):
    def setUp(self):
        wa.forget_all()

    def test_a_good_claim_is_accepted_once_and_remembered_for_that_credential_only(self):
        self.assertEqual(wa.check(signed(), TOKEN, "mac-claude-code", CALL, NOW), (4242, START))
        self.assertEqual(wa.claims_for("mac-claude-code", NOW), [(4242, START)])
        self.assertEqual(wa.claims_for("codex", NOW), [])  # another principal never inherits it

    def test_a_replayed_claim_is_refused_even_on_the_same_request(self):
        wa.check(signed(), TOKEN, "mac-claude-code", CALL, NOW)
        with self.assertRaises(wa.Refused) as caught:
            wa.check(signed(), TOKEN, "mac-claude-code", CALL, NOW + 1)
        self.assertEqual(str(caught.exception), "replayed")

    def test_a_stale_or_future_claim_is_refused(self):
        for ts in (NOW - 61, NOW + 61):
            with self.assertRaises(wa.Refused) as caught:
                wa.check(signed(ts=ts, nonce=f"{ts % 10}" * 32), TOKEN, "mac-claude-code", CALL, NOW)
            self.assertEqual(str(caught.exception), "stale")

    def test_a_claim_is_bound_to_its_request_its_credential_and_its_key(self):
        other = {**CALL, "params": {"name": "buzz_read", "arguments": {"operation": "y"}}}
        cases = (
            ("another request", signed(), TOKEN, "mac-claude-code", other),
            ("another key", signed(token=OTHER, cred="mac-claude-code"), TOKEN, "mac-claude-code", CALL),
            ("another credential", signed(), TOKEN, "codex", CALL),
            ("another pid", {**signed(nonce="b" * 32), "pid": 4243}, TOKEN, "mac-claude-code", CALL),
            (
                "another start",
                {**signed(nonce="c" * 32), "start": "Sat_Dec_5_20:58:10_2026"},
                TOKEN,
                "mac-claude-code",
                CALL,
            ),
        )
        for name, claim, token, cred, message in cases:
            with self.assertRaises(wa.Refused, msg=name) as caught:
                wa.check(claim, token, cred, message, NOW)
            self.assertEqual(str(caught.exception), "bad_signature", name)
        self.assertEqual(wa.claims_for("mac-claude-code", NOW), [])  # a refused claim is never remembered

    def test_the_chat_id_is_read_from_meta_only_when_it_is_a_uuid(self):
        chat = "aaaaaaaa-0000-4000-8000-000000000001"
        self.assertEqual(wa.thread_id({"_meta": {"x": {"threadId": chat}}}), chat)
        self.assertEqual(wa.thread_id({"arguments": {"thread_id": chat}}), "")  # only `_meta` names the chat
        self.assertEqual(wa.thread_id({"_meta": {"thread_id": "not-a-uuid"}}), "")

    def test_a_malformed_claim_is_refused_before_any_work(self):
        good = signed()
        for bad in (
            None,
            "x",
            {},
            {**good, "v": 2},
            {**good, "pid": "4242"},
            {**good, "pid": 1},
            {**good, "start": "a b"},
            {**good, "nonce": "z"},
            {**good, "sig": "0"},
            {**good, "extra": 1},
        ):
            with self.assertRaises(wa.Refused) as caught:
                wa.check(bad, TOKEN, "mac-claude-code", CALL, NOW)
            self.assertEqual(str(caught.exception), "bad_shape", bad)

    def test_the_field_is_stripped_from_the_request_and_never_seen_downstream(self):
        message = {**CALL, "params": {**CALL["params"], "_meta": {wa.KEY: signed(), "progressToken": 1}}}
        stripped, claim = wa.take(message)
        self.assertEqual(stripped["params"]["_meta"], {"progressToken": 1})
        self.assertEqual(claim["pid"], 4242)
        bare, none = wa.take(CALL)
        self.assertEqual((bare, none), (CALL, None))
        only, _ = wa.take({**CALL, "params": {**CALL["params"], "_meta": {wa.KEY: signed()}}})
        self.assertNotIn("_meta", only["params"])

    def test_claims_are_bounded_and_expire(self):
        for n in range(wa.CLAIM_MAX + 30):
            wa.check(signed(pid=1000 + n, nonce=f"{n:032x}"), TOKEN, "mac-claude-code", CALL, NOW)
        self.assertLessEqual(len(wa.claims_for("mac-claude-code", NOW)), wa.ATTEST_MAX)
        self.assertEqual(wa.claims_for("mac-claude-code", NOW + wa.CLAIM_SECONDS + 1), [])


class SameFormAsTheClient(unittest.TestCase):
    def setUp(self):
        wa.forget_all()

    def test_what_the_client_signs_the_gateway_accepts_and_the_two_canonical_forms_agree(self):
        message = {**CALL, "params": {**CALL["params"], "_meta": {"progressToken": "p"}}}
        self.assertEqual(client._canonical(message), wa.canonical(message))
        sign = client.make_signer(TOKEN, "mac-claude-code", 4242, START, clock=lambda: NOW, nonce=lambda: "d" * 32)
        claim = sign(message)
        self.assertEqual(wa.check(claim, TOKEN, "mac-claude-code", message, NOW), (4242, START))

    def test_the_client_adds_the_claim_only_to_a_tool_call_and_changes_nothing_else(self):
        sent = []

        def fake_run(argv, input, **kw):
            sent.append(input.split("\n", 1)[1])
            return type("R", (), {"returncode": 0, "stdout": '{"jsonrpc":"2.0","id":1,"result":{}}'})()

        sign = client.make_signer(TOKEN, "mac-claude-code", 4242, START)
        import json

        client.relay_line(json.dumps(CALL), TOKEN, "/tmp/x", run=fake_run, signer=sign)
        client.relay_line(
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}), TOKEN, "/tmp/x", run=fake_run, signer=sign
        )
        client.relay_line(json.dumps(CALL), TOKEN, "/tmp/x", run=fake_run)  # no signer: byte-for-byte the old behaviour
        call, listing, plain = (json.loads(x) for x in sent)
        self.assertIn(wa.KEY, call["params"]["_meta"])
        self.assertNotIn("_meta", listing.get("params", {}))
        self.assertEqual(plain, CALL)
        self.assertEqual(wa.take(call)[0], CALL)  # stripped, it is the original request

    def test_the_token_never_appears_in_the_claim(self):
        claim = client.make_signer(TOKEN, "mac-claude-code", 4242, START)(CALL)
        self.assertNotIn(TOKEN.split(".")[2], repr(claim))


class MacConfirmation(unittest.TestCase):
    """Which window it is comes only from the Mac's answer."""

    def setUp(self):
        wa.forget_all()
        for n, pid in enumerate((4242, 4343)):
            wa.check(signed(pid=pid, nonce=f"{n + 1:032x}"), TOKEN, "mac-claude-code", CALL, NOW)

    def windows(self, answers):
        calls = []

        def attest(cred, pid, start):
            calls.append((cred, pid))
            return answers[pid]

        return wa.verified_windows("mac-claude-code", attest, NOW), calls

    def test_two_claims_in_one_window_are_one_window_and_two_windows_are_two(self):
        a = {"agent": "vsc-cc3", "id": "61803", "surface": "vscode", "window_start": "w1"}
        b = {"agent": "vsc-cc2", "id": "63086", "surface": "vscode", "window_start": "w2"}
        (found, refused), _ = self.windows({4242: a, 4343: a})
        self.assertEqual((list(found), refused), ([("vsc-cc3", "61803")], []))
        (found, _), _ = self.windows({4242: a, 4343: b})
        self.assertEqual(sorted(found), [("vsc-cc2", "63086"), ("vsc-cc3", "61803")])

    def test_one_concord_id_claimed_by_two_windows_is_ambiguous_for_both(self):
        a = {
            "agent": "vsc-cc3",
            "id": "61803",
            "surface": "vscode",
            "window_start": "w1",
            "concord": "claude-code:1fa45d5b",
        }
        b = {
            "agent": "vsc-cc2",
            "id": "63086",
            "surface": "vscode",
            "window_start": "w2",
            "concord": "claude-code:1fa45d5b",
        }
        (found, _), _ = self.windows({4242: a, 4343: b})
        self.assertEqual({v["concord"] for v in found.values()}, {"ambiguous"})
        c = {**b, "concord": "claude-code:2bb2bb22"}
        (found, _), _ = self.windows({4242: a, 4343: c})
        self.assertEqual(
            {k[0]: v["concord"] for k, v in found.items()},
            {"vsc-cc3": "claude-code:1fa45d5b", "vsc-cc2": "claude-code:2bb2bb22"},
        )

    def test_a_window_id_seen_with_two_start_times_is_ambiguous_and_dropped(self):
        a = {"agent": "vsc-cc3", "id": "61803", "surface": "vscode", "window_start": "w1"}
        (found, _), _ = self.windows({4242: a, 4343: {**a, "window_start": "w9"}})
        self.assertEqual(found, {})

    def test_a_refusal_or_an_unreachable_mac_confirms_nothing_and_says_why(self):
        (found, refused), _ = self.windows({4242: {"refused": "proxy_reused"}, 4343: {"refused": "no_window"}})
        self.assertEqual((found, refused), ({}, ["no_window", "proxy_reused"]))

        def down(cred, pid, start):
            raise OSError("down")

        found, refused = wa.verified_windows("mac-claude-code", down, NOW)
        self.assertEqual((found, refused), ({}, ["attest_unavailable"]))

    def test_an_idle_live_window_stays_known_for_hours_and_a_dead_one_is_asked_about_once(self):
        later = NOW + 3 * 3600  # long past the old ten-minute limit: the Mac still confirms the same process is alive
        a = {"agent": "vsc-cc3", "id": "61803", "surface": "vscode", "window_start": "w1"}
        asked = []

        def attest(cred, pid, start):
            asked.append(pid)
            return a if pid == 4242 else {"refused": "proxy_gone"}

        found, refused = wa.verified_windows("mac-claude-code", attest, later)
        self.assertEqual((list(found), refused), ([("vsc-cc3", "61803")], ["proxy_gone"]))
        asked.clear()
        found, refused = wa.verified_windows("mac-claude-code", attest, later)
        self.assertEqual(
            (asked, list(found), refused), ([4242], [("vsc-cc3", "61803")], [])
        )  # the dead client is forgotten
        self.assertEqual(
            wa.claims_for("mac-claude-code", NOW + wa.CLAIM_SECONDS + 1), []
        )  # and nothing lives past a day

    def test_another_credentials_claims_are_never_sent_to_the_mac_for_this_one(self):
        wa.check(signed(token=OTHER, cred="codex", pid=9999, nonce="e" * 32), OTHER, "codex", CALL, NOW)
        _, calls = self.windows({4242: {"refused": "x"}, 4343: {"refused": "x"}})
        self.assertEqual({c[0] for c in calls}, {"mac-claude-code"})
        self.assertNotIn(9999, [c[1] for c in calls])


if __name__ == "__main__":
    unittest.main()


class AttestFromTheMacsWindowList(unittest.TestCase):
    """The identity binding on the Mac's own `window_of` and live window list; fake Mac, fabricated names and ids."""

    @staticmethod
    def mac(name, sessions, boom=False):
        class Mac:
            @staticmethod
            def window_of(*_a):
                if boom:
                    raise OSError("ssh")
                return name

            @staticmethod
            def sessions():
                return {"sessions": sessions}

        return Mac

    def test_the_window_the_mac_names_is_found_once_in_its_live_list(self):
        rows = [{"agent": "vsc-cc3", "id": "61803", "surface": "vscode"}, {"agent": "vsc-cc2", "id": "63086"}]
        got = wa.attest_from(self.mac("vsc-cc3", rows))("mac-claude-code", 4242, "Fri_Dec_4_20:58:10_2026")
        self.assertEqual((got["agent"], got["id"], got["surface"]), ("vsc-cc3", "61803", "vscode"))

    def test_an_unknown_gone_duplicate_or_unreachable_window_is_a_fixed_refusal(self):
        row = {"agent": "vsc-cc3", "id": "61803", "surface": "vscode"}
        for label, mac, word in (
            ("unknown", self.mac("", [row]), "window_unknown"),
            ("not live", self.mac("vsc-cc9", [row]), "window_not_live"),
            ("two windows", self.mac("vsc-cc3", [row, row]), "window_ambiguous"),
            ("unreachable", self.mac("vsc-cc3", [row], boom=True), "attest_unavailable"),
        ):
            self.assertEqual(
                wa.attest_from(mac)("mac-claude-code", 4242, "Fri_Dec_4_20:58:10_2026"), {"refused": word}, label
            )
