"""The live-proof checker's verdicts, on snapshots shaped like Concord's real ownership history (tools/life1232_proof.py)."""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3] / "tools"))
import life1232_proof as P  # noqa: E402


def row(id, transition, actor, frm, to, v0, v1, reason=None):
    return {
        "id": id, "transition": transition, "actorAgentId": actor, "fromAgentId": frm, "toAgentId": to,
        "fromVersion": v0, "toVersion": v1, "reason": reason, "createdAt": "t",
    }  # fmt: skip


def snap(holder, version, history):
    return {
        "ticket": "LIFE-1232",
        "holder": holder,
        "version": version,
        "status": "active",
        "liveness": None,
        "history": history,
    }


OLD, NEW, ORCH = "claude-code:11111111", "claude-code:22222222", "orchestrator-claude-code"
HIST = [row(10, "accept", OLD, None, OLD, 4, 5)]
BEFORE = snap(OLD, 5, HIST)


class Checks(unittest.TestCase):
    def test_a_dead_windows_claim_freed_by_the_orchestrator_is_a_pass_and_an_untouched_claim_is_not(self):
        freed = HIST + [
            row(11, "force_reassign", ORCH, OLD, ORCH, 5, 6),
            row(12, "accept", ORCH, OLD, ORCH, 6, 7),
            row(13, "release", ORCH, ORCH, None, 7, 8),
        ]
        ok, lines = P.check_dead_window(BEFORE, snap(None, 8, freed))
        self.assertTrue(ok)
        self.assertIn("PASS dead_window", lines[0])
        self.assertIn("history 11..13", lines[0])
        ok, lines = P.check_dead_window(BEFORE, snap(OLD, 5, HIST))
        self.assertFalse(ok)
        self.assertIn("NOT PASS", lines[0])

    def test_one_claim_needs_the_named_window_as_the_only_receiver(self):
        once = HIST + [row(11, "assign", NEW, None, NEW, 5, 6), row(12, "accept", NEW, None, NEW, 6, 7)]
        self.assertTrue(P.check_one_claim(BEFORE, snap(NEW, 7, once), window=NEW)[0])
        twice = once + [row(13, "assign", ORCH, None, ORCH, 7, 8)]  # a second taker: two claims
        self.assertFalse(P.check_one_claim(BEFORE, snap(NEW, 7, twice), window=NEW)[0])
        self.assertFalse(P.check_one_claim(BEFORE, snap(OLD, 5, HIST), window=NEW)[0])
        self.assertFalse(P.check_one_claim(BEFORE, snap(NEW, 7, once))[0])  # no window named

    def test_a_takeover_passes_only_with_the_recorded_move_and_every_window_fact(self):
        moved = HIST + [
            row(11, "force_reassign", ORCH, OLD, NEW, 5, 6, "owner-directed takeover"),
            row(12, "accept", NEW, OLD, NEW, 6, 7),
        ]
        after = snap(NEW, 7, moved)
        facts = {"old": OLD, "receiver": NEW, "old_told_stop": "yes", "old_write": "refused", "old_window_open": "yes"}
        self.assertTrue(P.check_takeover(BEFORE, after, **facts)[0])
        for bad in (
            {"old_told_stop": "no"},
            {"old_write": "accepted"},
            {"old_window_open": "no"},
            {"old_told_stop": None},
        ):
            self.assertFalse(P.check_takeover(BEFORE, after, **{**facts, **bad})[0], bad)
        plain = HIST + [
            row(11, "force_reassign", ORCH, OLD, NEW, 5, 6, "moved"),
            row(12, "accept", NEW, OLD, NEW, 6, 7),
        ]
        self.assertFalse(P.check_takeover(BEFORE, snap(NEW, 7, plain), **facts)[0])  # no recorded takeover reason

    def test_a_hand_back_is_the_takeover_in_reverse(self):
        taken = HIST + [
            row(11, "force_reassign", ORCH, OLD, NEW, 5, 6, "owner-directed takeover"),
            row(12, "accept", NEW, OLD, NEW, 6, 7),
        ]
        back = taken + [
            row(13, "force_reassign", ORCH, NEW, OLD, 7, 8, "owner-directed takeover"),
            row(14, "accept", OLD, NEW, OLD, 8, 9),
        ]
        self.assertTrue(P.check_hand_back(snap(NEW, 7, taken), snap(OLD, 9, back), old=NEW, receiver=OLD)[0])
        self.assertFalse(P.check_hand_back(snap(NEW, 7, taken), snap(NEW, 7, taken), old=NEW, receiver=OLD)[0])

    def test_a_rollback_needs_the_marker_gone_and_a_window_claiming_for_itself(self):
        mine = HIST + [row(11, "assign", NEW, None, NEW, 5, 6)]
        self.assertTrue(
            P.check_rollback(BEFORE, snap(NEW, 6, mine), old_code="ACT_AS", gateway_text="def claim(): pass")[0]
        )
        self.assertFalse(
            P.check_rollback(BEFORE, snap(NEW, 6, mine), old_code="ACT_AS", gateway_text="ACT_AS = True")[0]
        )
        self.assertFalse(P.check_rollback(BEFORE, snap(None, 6, HIST), old_code="ACT_AS", gateway_text="")[0])
        self.assertFalse(P.check_rollback(BEFORE, snap(NEW, 6, mine), gateway_text="")[0])  # no marker named

    def test_snap_reads_the_last_line_of_the_remote_answer_and_keeps_only_the_history_fields(self):
        class Done:
            stdout = 'noise\n{"ticket": "LIFE-1232", "holder": null, "version": 3, "history": [{"id": 1, "transition": "release", "extra": 9}]}\n'
            stderr = ""

        out = P.snap("LIFE-1232", run=lambda *a, **k: Done())
        self.assertEqual((out["holder"], out["version"]), (None, 3))
        self.assertEqual(out["history"][0]["id"], 1)
        self.assertNotIn("extra", out["history"][0])


if __name__ == "__main__":
    unittest.main()
