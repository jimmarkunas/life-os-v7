"""(synthetic): agent_rename renames a live window through one fixed ssh call to the Mac's registry; the refusals are fixed words, a repeat of one
idempotency key never renames or posts twice, a window whose screen cannot be read is renamed the same, and one audit post goes to the pilot channel only."""

import unittest

from lifeos.buzz import mcp
from lifeos.platform import mcp_access as M
from lifeos.platform import orchestrator as O
from tests.platform.test_agent_start import Ssh, wired

OK = "renamed app-cc5 app-cc2 claude-app 4242 notified"
ARGS = {"_client": "claude-chat", "agent": "app-cc5", "new_name": "app-cc2", "idempotency_key": "ren-1"}
CHANNEL = "11111111-2222-3333-4444-555555555555"


class Relay:
    def __init__(self, writes=(("buzz-production", CHANNEL),), fail=False):
        self.writes, self.posts, self.fail = set(writes), [], fail

    def post_message(self, community, channel, text, key, recipient=None, etype=None, **rest):
        if self.fail:
            raise RuntimeError("down")
        self.posts.append((community, channel, text, key, etype))


def make(answer=(0, OK), relay=None):
    ssh = Ssh({"rename": answer})
    st = wired(ssh)
    st["relay"] = relay if relay is not None else Relay()
    return ssh, st


def reason(st, **over):
    try:
        O.run("agent_rename", {**ARGS, **over}, st)
    except O.OrchestratorError as error:
        return error
    raise AssertionError("not refused")


class Rename(unittest.TestCase):
    def test_a_rename_is_one_fixed_ssh_word_and_answers_the_new_name_and_the_notice(self):
        ssh, st = make()
        out = O.run("agent_rename", ARGS, st)
        self.assertEqual(
            out,
            {
                "state": "renamed",
                "agent": "app-cc5",
                "new_name": "app-cc2",
                "surface": "claude-app",
                "id": "4242",
                "notice": "notified",
                "audit": "posted",
            },
        )
        self.assertEqual(ssh.calls[-1][0][-1], "rename app-cc5 app-cc2")

    def test_the_window_id_is_passed_and_must_be_digits(self):
        ssh, st = make()
        O.run("agent_rename", {**ARGS, "window": "4242"}, st)
        self.assertEqual(ssh.calls[-1][0][-1], "rename app-cc5 app-cc2 4242")
        for bad in ("42;id", "x", "123456789"):
            self.assertEqual(reason(make()[1], window=bad).reason, "invalid_argument")

    def test_one_audit_post_on_the_pilot_channel_names_old_new_and_who_asked(self):
        relay = Relay((("buzz-production", CHANNEL), ("life-os", CHANNEL.replace("1", "2"))))
        _, st = make(relay=relay)
        O.run("agent_rename", ARGS, st)
        self.assertEqual(len(relay.posts), 1)
        community, channel, text, key, etype = relay.posts[0]
        self.assertEqual((community, channel, etype, key), ("buzz-production", CHANNEL, "progress", "rename-ren-1"))
        for word in ("app-cc5", "app-cc2", "claude-chat"):
            self.assertIn(word, text)

    def test_a_repeat_of_the_same_key_answers_the_first_result_and_never_renames_or_posts_again(self):
        ssh, st = make()
        first = O.run("agent_rename", ARGS, st)
        again = O.run("agent_rename", ARGS, st)
        self.assertEqual(again, {**first, "repeat": True})
        self.assertEqual(len([c for c in ssh.calls if c[0][-1].startswith("rename")]), 1)
        self.assertEqual(len(st["relay"].posts), 1)

    def test_a_failed_audit_post_never_undoes_the_rename(self):
        _, st = make(relay=Relay(fail=True))
        self.assertEqual(O.run("agent_rename", ARGS, st)["audit"], "unavailable")
        _, st = make(relay=Relay(writes=()))
        self.assertEqual(O.run("agent_rename", ARGS, st)["audit"], "unavailable")

    def test_a_window_whose_screen_cannot_be_read_is_renamed_the_same(self):
        _, st = make((0, "renamed app-cc5 app-cc2 claude-app 4242 not_delivered"))
        self.assertEqual(O.run("agent_rename", ARGS, st)["notice"], "not_delivered")

    def test_the_same_name_is_unchanged_and_posts_nothing(self):
        _, st = make((0, "renamed app-cc5 app-cc5 claude-app 4242 unchanged"))
        out = O.run("agent_rename", {**ARGS, "new_name": "app-cc5"}, st)
        self.assertEqual((out["notice"], "audit" in out, st["relay"].posts), ("unchanged", False, []))

    def test_a_name_held_by_a_live_window_is_name_taken_and_names_the_holder(self):
        _, st = make((13, "refused name_taken app-cc2 claude-app 777"))
        error = reason(st)
        self.assertEqual(error.reason, "name_taken")
        self.assertEqual(error.detail, {"holder": {"agent": "app-cc2", "surface": "claude-app", "id": "777"}})
        self.assertEqual(st["relay"].posts, [])

    def test_a_refusal_is_not_remembered_so_the_same_key_can_be_tried_again(self):
        ssh, st = make((13, "refused name_taken app-cc2 claude-app 777"))
        reason(st)
        ssh.answers["rename"] = (0, OK)
        self.assertEqual(O.run("agent_rename", ARGS, st)["state"], "renamed")

    def test_a_bad_pattern_never_reaches_the_mac(self):
        ssh, st = make()
        for new in ("app-cc0", "app-cc100", "app-cc01", "root", "claude", "orca;id", "", "app-cc"):
            self.assertEqual(reason(st, new_name=new).reason, "bad_pattern", new)
        self.assertEqual(ssh.calls, [])

    def test_a_wrong_place_or_program_is_the_macs_bad_pattern(self):
        _, st = make((2, "refused bad_pattern"))
        self.assertEqual(reason(st, new_name="vsc-cc2").reason, "bad_pattern")

    def test_an_unknown_agent_is_refused(self):
        ssh, st = make()
        for agent in ("root", "claude", "oc", "mc01", ""):
            self.assertEqual(reason(st, agent=agent).reason, "unknown_agent", agent)
        self.assertEqual(ssh.calls, [])
        _, st = make((11, "refused unknown_agent app-cc5"))
        self.assertEqual(reason(st).reason, "unknown_agent")

    def test_the_macs_other_refusals_are_fixed_words(self):
        for word in ("ambiguous_window", "sessions_unreadable", "rename_failed"):
            _, st = make((14, f"refused {word} app-cc5"))
            self.assertEqual(reason(st).reason, word)
        _, st = make((0, "garbage"))
        self.assertEqual(reason(st).reason, "ssh_failed")

    def test_arguments_and_clients_are_checked_and_the_mac_must_be_placed(self):
        _, st = make()
        for bad in ({"idempotency_key": "has space"}, {"idempotency_key": 5}, {"idempotency_key": None}):
            self.assertEqual(reason(st, **bad).reason, "invalid_argument")
        with self.assertRaises(O.OrchestratorError) as raised:
            O.run("agent_rename", {**ARGS, "_client": "someone-else"}, st)
        self.assertEqual(raised.exception.reason, "client_not_allowed")
        st["mac"] = None
        self.assertEqual(reason(st).reason, "mac_unavailable")

    def test_the_operation_is_a_write_and_is_listed_in_the_bridge_and_granted_to_the_chats_and_coding_agents(self):
        self.assertEqual(O.route("agent_rename", {}, "x"), ("personal", "write", "orchestrator", "buzz"))
        self.assertEqual(sorted(O.OPS["agent_rename"][1]), ["agent", "idempotency_key", "new_name", "window"])
        self.assertIn("agent_rename", mcp.READ)
        self.assertNotIn("agent_rename", str(mcp.FROZEN))
        access = M.load()
        for principal in ("claude-chat", "chatgpt-chat", "mac-claude-code", "oracle-claude-code", "codex"):
            self.assertTrue(
                any(
                    g.principal == principal and g.tool == "agent_rename" and g.actions == ("write",)
                    for g in access.grants
                ),
                principal,
            )

    def test_the_gateway_hands_the_operation_the_relay_and_the_post_goes_through_the_bridge(self):
        relay = Relay()
        ssh = Ssh({"rename": (0, OK)})
        state = mcp.ORCH
        keep = {k: state.get(k) for k in ("mac", "relay")}
        try:
            state["mac"] = wired(ssh)["mac"]
            out, _ = mcp.READ["agent_rename"][2](relay, "buzz-production", {**ARGS})
            self.assertEqual((out["state"], out["audit"]), ("renamed", "posted"))
            self.assertEqual(relay.posts[0][0], "buzz-production")
        finally:
            for k, v in keep.items():
                if v is None:
                    state.pop(k, None)
                else:
                    state[k] = v


if __name__ == "__main__":
    unittest.main()
