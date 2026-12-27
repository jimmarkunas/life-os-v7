import unittest
from datetime import date, timedelta

from lifeos.platform.graph import graph_proactive as gp

TODAY = date(2026, 12, 27)


def d(days):
    return (TODAY + timedelta(days=days)).isoformat()


def node(i, kind, ws="Personal", **kw):
    return {"id": i, "kind": kind, "ws": ws, "name": i.upper(), "src": "src-" + i, "seen": d(-3), **kw}


def link(a, kind, b, ws="Personal", seen=-3, src="s"):
    return {"a": a, "type": kind, "b": b, "ws": ws, "src": src, "seen": d(seen)}


def world():
    """Ten planted signals (made up) and extras that must stay out."""
    n = [
        node("g1", "Goal", state="active"),
        node("e1", "Evidence", state="open"),  # 1 missing prerequisite
        node("p1", "Project"),
        node("c0", "Commitment", state="open"),  # 2 prerequisite
        node("c1", "Commitment", state="open", due=d(3)),
        node("g2", "Goal", state="active"),  # 3 risk soon
        node("c2", "Commitment", state="open", due=d(-2)),
        node("p2", "Project"),  # 4 risk overdue
        node("g3", "Goal", state="active"),
        node("x3", "Task"),  # 5 neglected
        node("dc", "Decision"),
        node("pg", "Page", changed=d(-1)),  # 6 decision to revisit
        node("r1", "Role", state="open", due=d(10)),
        node("s1", "Skill"),
        node("v1", "Evidence"),  # 7 opportunity
        node("r2", "Company", state="open", due=d(5)),
        node("s2", "Skill"),
        node("v2", "Evidence"),  # 8 opportunity
        node("k1", "Concept", topic="pricing"),
        node("k2", "Concept", "Bytalos", topic="pricing"),  # 9 connection
        node("b1", "Task", "Build", state="open"),
        node("b2", "Task", "Build"),  # 10 build risk
        node("t1", "Goal", "TGP", state="active"),
        node("t2", "Evidence", "TGP", state="open"),  # not allowed
        node("g9", "Goal", state="active"),
        node("e9", "Evidence", state="open"),  # will be dismissed
        node("g8", "Goal", state="active"),
        node("e8", "Evidence", state="open", src=""),  # no source
    ]
    k = [
        link("g1", "REQUIRES", "e1"),
        link("p1", "REQUIRES", "c0"),
        link("c1", "DUE_BEFORE", "g2"),
        link("c2", "DUE_BEFORE", "p2"),
        link("g3", "DOCUMENTED_IN", "x3", seen=-90),
        link("dc", "DOCUMENTED_IN", "pg"),
        link("r1", "REQUIRES", "s1"),
        link("s1", "SUPPORTED_BY", "v1"),
        link("r2", "REQUIRES", "s2"),
        link("s2", "SUPPORTED_BY", "v2"),
        link("b1", "BLOCKS", "b2", "Build"),
        link("t1", "REQUIRES", "t2", "TGP"),
        link("g9", "REQUIRES", "e9"),
        link("g8", "REQUIRES", "e8"),
    ]
    return n, k


def found(allowed=("Personal", "Bytalos")):
    n, k = world()
    return {s["key"]: s for s in gp.detect(n, k, allowed, TODAY)}


class Proactive(unittest.TestCase):
    def test_eight_of_ten_planted_signals_are_found_and_nothing_from_outside(self):
        keys = set(found(("Personal", "Bytalos"))) | set(found(("Build",)))
        planted = [
            "prerequisite:e1,g1",
            "prerequisite:c0,p1",
            "risk:c1,g2",
            "risk:c2,p2",
            "neglected:g3",
            "decision:dc,pg",
            "opportunity:r1,s1",
            "opportunity:r2,s2",
            "connection:k1,k2",
            "risk:b1,b2",
        ]
        self.assertGreaterEqual(sum(p in keys for p in planted), 8)
        self.assertFalse([x for x in keys if "t1" in x or "t2" in x])  # TGP was not allowed
        self.assertNotIn("risk:b1,b2", found(("Personal", "Bytalos")))  # Build is never mixed in

    def test_at_most_three_each_with_a_source_and_none_without(self):
        shown, _, text = gp.brief(list(found().values()), {}, TODAY)
        self.assertEqual(len(shown), 3)
        self.assertTrue(all(s["evidence"] for s in shown))
        self.assertNotIn("prerequisite:e8,g8", found())  # a record without a source gives no signal
        self.assertEqual(text.count("Sources:"), 3)

    def test_dismissed_and_shown_signals_stay_out_until_evidence_changes(self):
        cands = list(found().values())
        shown, memory, _ = gp.brief(cands, {}, TODAY)
        for s in shown:
            memory = gp.answer(memory, s["key"], "dismiss", TODAY)
        again, memory, _ = gp.brief(cands, memory, TODAY)
        self.assertFalse({s["key"] for s in again} & {s["key"] for s in shown})
        n, k = world()
        n[4]["seen"] = k[2]["seen"] = d(-1)  # new evidence for the soon-due commitment (c1)
        changed = [s for s in gp.detect(n, k, ("Personal", "Bytalos"), TODAY) if s["key"] == "risk:c1,g2"]
        self.assertIn("risk:c1,g2", {s["key"] for s in shown})
        self.assertEqual([s["key"] for s in gp.brief(changed, memory, TODAY)[0]], ["risk:c1,g2"])

    def test_snooze_returns_after_its_date(self):
        cands = list(found().values())
        shown, memory, _ = gp.brief(cands, {}, TODAY)
        key = shown[0]["key"]
        memory = gp.answer(memory, key, "snooze", TODAY, days=7)
        self.assertNotIn(key, [s["key"] for s in gp.brief(cands, memory, TODAY)[0]])
        self.assertIn(key, [s["key"] for s in gp.brief(cands, memory, TODAY + timedelta(days=8))[0]])

    def test_quiet_when_nothing_is_worth_it_and_degraded_is_not_quiet(self):
        shown, _, text = gp.brief([], {}, TODAY)
        self.assertEqual((shown, text), ([], ""))
        self.assertIn("Not checked", gp.brief([], {}, TODAY, degraded=("Drive",))[2])

    def test_analytics_may_give_nothing_or_fail(self):
        n, k = world()
        self.assertEqual(gp.hints(None, n, k, ("Personal",), TODAY), [])
        self.assertEqual(gp.hints(lambda *a: 1 / 0, n, k, ("Personal",), TODAY), [])
        self.assertEqual(gp.hints(lambda *a: [{"x": 1}], n, k, ("Personal",), TODAY), [])

    def test_tgp_never_comes_out_whatever_is_asked_for(self):
        n, k = world()
        self.assertEqual(gp.detect(n, k, ("TGP",), TODAY), [])
        self.assertFalse([s for s in gp.detect(n, k, ("TGP", "Personal"), TODAY) if "TGP" in s["workspaces"]])

    def test_analytics_hints_without_a_source_or_from_a_workspace_not_allowed_are_dropped(self):
        n, k = world()
        good = {
            "key": "x",
            "kind": "risk",
            "score": 5,
            "evidence": [{"source": "s", "seen": "2026-12-01"}],
            "workspaces": ["Personal"],
        }
        bad = [
            {**good, "evidence": []},
            {**good, "evidence": [{"source": "", "seen": "2026-12-01"}]},
            {**good, "workspaces": ["TGP"]},
            {**good, "workspaces": ["Personal", "Bytalos", "TGP"]},
            {**good, "workspaces": []},
            {**good, "workspaces": ["Bytalos"]},
        ]
        kept = gp.hints(lambda *a: [good, *bad], n, k, ("Personal",), TODAY)
        self.assertEqual(kept, [good])

    def test_off_by_default(self):
        self.assertFalse(gp.enabled(None))
        self.assertTrue(gp.enabled("on"))


if __name__ == "__main__":
    unittest.main()
