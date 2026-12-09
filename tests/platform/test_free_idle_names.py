"""(synthetic): an idle, claim-free window gives its name back by itself; a working, claim-holding or unproved window never does."""

import unittest
from datetime import datetime

from lifeos.platform import ct_stamp
from lifeos.platform import orchestrator as O

NOW = datetime(2026, 12, 8, 0, 30, tzinfo=ct_stamp.CENTRAL)  # Dec 8, 12:30 AM CT
HOLDER = "claude-code:0600a342"


def row(agent="app-cc3", id_="4242", screen="idle", last="Dec 07, 11:30 PM CT"):
    return {
        "agent": agent,
        "ticket": "-",
        "surface": "claude-app",
        "key": "registered",
        "id": id_,
        "started": "-",
        "screen": screen,
        "last_line_at": last,
    }


class Mac:
    def __init__(self, holders=None, freed=True, asked=None):
        self.holders, self.freed, self.free_calls, self.asked, self.started = holders or {}, freed, [], asked or [], []

    def wanted(self):
        return list(self.asked)

    def start(self, *a, **k):
        self.started.append(a)
        return {"state": "delivered", "surface": "claude-app", "id": "4242", "via": "socket", "confirmed": True}

    def holder(self, agent, window=None):
        return {"holder": self.holders[agent]} if agent in self.holders else {"refused": "no_identity"}

    def free_name(self, agent, window):
        self.free_calls.append((agent, window))
        return {"freed": f"{agent} {window}"} if self.freed else {"refused": "not_idle"}


class Gate:
    def __init__(self, agents=None, down=False):
        self.agents, self.down, self.calls = agents or [], down, []

    def __call__(self, op, client, args):
        self.calls.append(op)
        if self.down:
            raise O.OrchestratorError("gateway_unavailable")
        return {"ok": True, "data": {"agents": self.agents}}


def run(rows, mac=None, gate=None, state_extra=None, caller="mac-claude-code"):
    mac, gate = mac or Mac({"app-cc3": HOLDER}), gate or Gate()
    state = {"mac": mac, "gateway": gate, "clock": lambda: NOW, **(state_extra or {})}
    return O.free_idle_names(rows, {"_client": caller}, state), mac, gate, state


class SlotWanted(unittest.TestCase):
    RECENT = "Dec 08, 12:25 AM CT"  # idle for only five minutes

    def test_a_fresh_chat_waiting_for_the_slot_frees_an_idle_claim_free_holder_now_and_tells_it(self):
        mac = Mac({"app-cc3": HOLDER}, asked=["app-cc"])
        freed, mac, _, _ = run([row(last=self.RECENT)], mac=mac)
        self.assertEqual(freed, [{"agent": "app-cc3", "id": "4242"}])
        self.assertEqual(len(mac.started), 1)
        self.assertEqual(mac.started[0][0], "app-cc3")
        self.assertIn("You no longer hold the name APP-CC3; a new chat took it on Jim's order", mac.started[0][3])
        self.assertEqual(mac.free_calls, [("app-cc3", "4242")])

    def test_nobody_waiting_means_a_five_minute_idle_window_keeps_its_name_and_hears_nothing(self):
        freed, mac, _, _ = run([row(last=self.RECENT)])
        self.assertEqual((freed, mac.started, mac.free_calls), ([], [], []))

    def test_a_waiting_chat_never_takes_a_window_that_holds_a_claim_or_is_working_or_is_another_slot(self):
        for rows, gate in (
            ([row(last=self.RECENT)], Gate([{"id": HOLDER, "claim": "LIFE-1232"}])),
            ([row(last=self.RECENT, screen="working")], Gate()),
            ([row(agent="orca-cc2", last=self.RECENT)], Gate()),
        ):
            mac = Mac({"app-cc3": HOLDER, "orca-cc2": HOLDER}, asked=["app-cc"])
            freed, mac, _, _ = run(rows, mac=mac, gate=gate)
            self.assertEqual((freed, mac.started, mac.free_calls), ([], [], []))


class FreeIdleNames(unittest.TestCase):
    def test_an_idle_claim_free_window_gives_its_name_back(self):
        freed, mac, _, _ = run([row()])
        self.assertEqual(freed, [{"agent": "app-cc3", "id": "4242"}])
        self.assertEqual(mac.free_calls, [("app-cc3", "4242")])

    def test_a_finished_window_also_gives_its_name_back(self):
        self.assertEqual(len(run([row(screen="finished")])[0]), 1)

    def test_a_window_holding_a_claim_keeps_its_name(self):
        gate = Gate([{"id": HOLDER, "claim": "LIFE-1232"}])
        freed, mac, _, _ = run([row()], gate=gate)
        self.assertEqual((freed, mac.free_calls), ([], []))

    def test_a_holder_with_no_claim_listed_is_free_to_go(self):
        gate = Gate([{"id": HOLDER, "claim": ""}, {"id": "claude-code:11111111", "claim": "LIFE-9"}])
        self.assertEqual(len(run([row()], gate=gate)[0]), 1)

    def test_a_window_the_mac_cannot_prove_stays_named(self):
        freed, mac, _, _ = run([row()], mac=Mac({}))
        self.assertEqual((freed, mac.free_calls), ([], []))

    def test_a_working_unknown_or_recently_active_window_is_never_a_candidate(self):
        for r in (
            row(screen="working"),
            row(screen="unknown"),
            row(screen="unreadable"),
            row(last="Dec 08, 12:10 AM CT"),
            row(last="-"),
            row(last=""),
            row(last="whenever"),
        ):
            freed, mac, gate, _ = run([r])
            self.assertEqual((freed, mac.free_calls, gate.calls), ([], [], []), r)

    def test_the_mac_having_the_last_word_keeps_the_name(self):
        self.assertEqual(run([row()], mac=Mac({"app-cc3": HOLDER}, freed=False))[0], [])

    def test_an_unreachable_gateway_frees_nothing(self):
        freed, mac, _, _ = run([row()], gate=Gate(down=True))
        self.assertEqual((freed, mac.free_calls), ([], []))

    def test_at_most_three_per_pass_and_one_pass_in_five_minutes(self):
        names = {f"app-cc{i}": f"claude-code:0000000{i}" for i in range(1, 6)}
        rows = [row(agent=n, id_=str(100 + i)) for i, n in enumerate(names)]
        freed, _, _, state = run(rows, mac=Mac(names))
        self.assertEqual(len(freed), 3)
        again = O.free_idle_names(rows, {"_client": "mac-claude-code"}, state)
        self.assertEqual(again, [])

    def test_a_caller_without_a_gateway_client_or_a_mac_without_the_verb_does_nothing(self):
        self.assertEqual(run([row()], caller="nobody")[0], [])
        self.assertEqual(
            O.free_idle_names([row()], {"_client": "mac-claude-code"}, {"mac": object(), "clock": lambda: NOW}), []
        )

    def test_a_stamp_from_late_december_read_in_early_january_is_last_year(self):
        january = datetime(2027, 1, 2, 9, 0, tzinfo=ct_stamp.CENTRAL)
        seen = O._last_seen("Dec 31, 11:30 PM CT", january)
        self.assertEqual((seen.year, seen.month, seen.day, seen.hour), (2026, 12, 31, 23))
        self.assertEqual(O._last_seen("Dec 07, 12:05 AM CT", NOW).hour, 0)
        self.assertEqual(O._last_seen("Dec 07, 12:05 PM CT", NOW).hour, 12)

    def test_the_sessions_list_drops_freed_windows_and_says_which(self):
        class Listing(Mac):
            def sessions(self):
                return {"sessions": [row(), row(agent="app-cc1", id_="5", screen="working")], "partial": False}

        state = {
            "mac": Listing({"app-cc3": HOLDER}),
            "gateway": Gate(),
            "clock": lambda: NOW,
            "ticket_state": lambda t: {},
        }
        out = O.run("agent_sessions", {"_client": "mac-claude-code"}, state)
        self.assertEqual(out["freed_names"], ["app-cc3"])
        self.assertEqual([r["agent"] for r in out["sessions"]], ["app-cc1"])


if __name__ == "__main__":
    unittest.main()


class FixedSlots(unittest.TestCase):
    """The 11:09 PM CT restart: the sweep gave back vsc-cx1 and app-cc2 (idle over 30 minutes, no claim) and the restore job had nothing left to reopen."""

    def test_a_fixed_named_window_idle_for_hours_with_no_claim_is_never_freed_unless_a_fresh_chat_asked(self):
        for agent in ("vsc-cc1", "vsc-cx1", "app-cc1", "app-cc2"):
            freed, mac, _gate, _state = run([row(agent=agent)], mac=Mac({agent: HOLDER}))
            self.assertEqual((freed, mac.free_calls), ([], []), agent)
        freed, mac, _gate, _state = run([row(agent="app-cc3")], mac=Mac({"app-cc3": HOLDER}))
        self.assertEqual(freed, [{"agent": "app-cc3", "id": "4242"}])  # any other name still goes back
        asked = Mac({"app-cc2": HOLDER}, asked=["app-cc"])
        freed, _mac, _gate, _state = run([row(agent="app-cc2")], mac=asked)
        self.assertEqual(
            freed, [{"agent": "app-cc2", "id": "4242"}]
        )  # a fresh chat that asked for the slot still gets it
        fresh = run([row(agent="app-cc3", last="Dec 08, 12:25 AM CT")], mac=Mac({"app-cc3": HOLDER}))[0]
        self.assertEqual(fresh, [])  # a window written to a minute ago is not idle long enough
