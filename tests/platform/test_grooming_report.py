"""The weekly grooming report: synthetic stores only; no real ids, texts or credentials."""

import datetime as dt
import json
import unittest

from lifeos.platform import grooming_report as gr, memory_honcho as mh
from lifeos.platform.graph import graph_index as gi

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 6, 4, 0, tzinfo=UTC)  # Sunday 10 PM CT


def row(cid, kind="decision", text="a", **extra):
    return {"id": cid, "content": json.dumps({"lifeos_memory": 1, "kind": kind, "text": text, **extra})}


def tomb(cid, of, why):
    return {"id": cid, "content": json.dumps({"lifeos_memory": 1, "kind": "tombstone", "of": of, "why": why})}


class FakeHoncho:
    def __init__(self, rows=None, fail=False):
        self.rows, self.fail = rows or [], fail

    def listing(self, workspace, peer=mh.PEER):
        if self.fail:
            raise mh.MemoryError_("memory_unavailable")
        return self.rows


class FakeAura:
    def __init__(self, nodes=None, edges=None, dup=(0, 0, 0, 0), fail=()):
        self.nodes, self.edges, self.dup, self.fail = nodes or {}, edges or {}, dup, fail

    def read_namespace(self, ns):
        if ns in self.fail:
            raise gi.Failed("AURA_UNREACHABLE")
        return self.nodes, self.edges, 0

    def duplicate_counts(self, ns):
        return (
            self.dup
            if self.dup != (0, 0, 0, 0)
            else (len(self.nodes), len(self.nodes), len(self.edges), len(self.edges))
        )


class FakeStore:
    def __init__(self, age_hours=1, status="published"):
        self.age, self.status = age_hours, status

    def latest(self, ns):
        return {"generation": 7, "status": self.status, "published_at": NOW - dt.timedelta(hours=self.age)}


def person(name, suppressed=False):
    return {"kind": "Person", "person": name, "suppressed": suppressed}


class Honcho(unittest.TestCase):
    def test_exact_duplicates_and_hidden_memories_are_counted_and_no_text_leaves(self):
        rows = [
            row("m1", text="same words"),
            row("m2", text="same words"),
            row("m3", text="other"),
            row("m4", text="gone"),
            row("m5", text="replaced"),
            tomb("t1", "m4", "revoked"),
            tomb("t2", "m5", "superseded"),
        ]
        got = gr.honcho_report(FakeHoncho(rows))["Personal"]
        self.assertEqual(got["status"], "ACTION")
        self.assertEqual((got["duplicate_groups"], got["duplicate_extra"]), (1, 1))
        self.assertEqual((got["hidden_revoked"], got["hidden_superseded"]), (1, 1))
        self.assertEqual(got["duplicate_ids"], ["m2"])
        self.assertEqual(got["expiry"], "UNKNOWN")
        self.assertNotIn("same words", json.dumps(got))

    def test_a_clean_store_is_ok_and_an_unreadable_listing_is_unknown_never_clean(self):
        self.assertEqual(
            gr.honcho_report(FakeHoncho([row("m1", text="x"), row("m2", text="y")]))["Personal"]["status"], "OK"
        )
        self.assertEqual(
            gr.honcho_report(FakeHoncho(fail=True))["Personal"], {"status": "UNKNOWN", "code": "memory_unavailable"}
        )

    def test_a_hidden_duplicate_is_not_also_counted_as_a_duplicate(self):
        rows = [row("m1", text="x"), row("m2", text="x"), tomb("t1", "m2", "superseded")]
        got = gr.honcho_report(FakeHoncho(rows))["Personal"]
        self.assertEqual((got["duplicate_groups"], got["hidden_superseded"]), (0, 1))


class Aura(unittest.TestCase):
    def test_a_clean_fresh_namespace_is_ok_and_reads_only(self):
        nodes = {gi.node_id(person("a")): person("a")}
        got = gr.aura_report(FakeAura(nodes), FakeStore(), NOW, (gi.NS_PROD,))[gi.NS_PROD]
        self.assertEqual(got["status"], "OK")
        self.assertEqual((got["node_duplicates"], got["edge_duplicates"], got["foreign_rows"]), (0, 0, 0))
        self.assertEqual(got["active_orphans"], 1)  # reported, never a candidate
        self.assertEqual(got["constraints"], "UNKNOWN")

    def test_a_stale_checkpoint_or_a_duplicate_is_action_and_an_unread_namespace_is_unknown(self):
        stale = gr.aura_report(FakeAura(), FakeStore(age_hours=40), NOW, (gi.NS_PROD,))[gi.NS_PROD]
        self.assertEqual((stale["status"], stale["checkpoint"]["fresh"]), ("ACTION", False))
        dup = gr.aura_report(FakeAura(dup=(3, 2, 0, 0)), FakeStore(), NOW, (gi.NS_PROD,))[gi.NS_PROD]
        self.assertEqual((dup["status"], dup["node_duplicates"]), ("ACTION", 1))
        down = gr.aura_report(FakeAura(fail=(gi.NS_PROD,)), FakeStore(), NOW, (gi.NS_PROD, gi.NS_BUILD))
        self.assertEqual(down[gi.NS_PROD]["status"], "UNKNOWN")
        self.assertNotEqual(down[gi.NS_BUILD]["status"], "UNKNOWN")  # one failure does not stop the others

    def test_the_fixture_and_pilot_are_never_cleanup_candidates(self):
        self.assertNotIn(gi.NS_FIXTURE, gr.CLEANUP_SCOPE)
        for ns in gi.PILOT_NAMESPACES:
            self.assertNotIn(ns, gr.CLEANUP_SCOPE)

    def test_suppressed_leftovers_above_the_threshold_make_a_purge_proposal_and_below_it_do_not(self):
        def ticket(n, suppressed=True):
            return {"kind": "Ticket", "key": f"LIFE-{n}", "suppressed": suppressed}

        def graph(count):
            nodes = {}
            for n in range(count):
                nodes[gi.node_id(ticket(n))] = ticket(n)
            return nodes

        few = gr.aura_report(FakeAura(graph(gr.PURGE_THRESHOLD)), FakeStore(), NOW, (gi.NS_BUILD,))[gi.NS_BUILD]
        self.assertEqual((few["status"], few["purge_proposal"], few["suppressed_nodes"]), ("OK", False, 100))
        many = gr.aura_report(FakeAura(graph(gr.PURGE_THRESHOLD + 1)), FakeStore(), NOW, (gi.NS_BUILD,))[gi.NS_BUILD]
        self.assertEqual((many["status"], many["purge_proposal"], many["suppressed_nodes"]), ("ACTION", True, 101))
        item = gr.render({"Personal": {"status": "OK"}}, {gi.NS_BUILD: many}, NOW)
        self.assertIn("PURGE PROPOSAL", item[3])
        self.assertIn("--ns build", item[3])
        self.assertIn("101 suppressed", item[3])
        self.assertNotIn("LIFE-1", item[3])  # counts and a digest only, never a key

    def test_an_emptied_rebuild_twin_with_an_old_checkpoint_is_not_degraded(self):
        got = gr.aura_report(FakeAura(), FakeStore(age_hours=400), NOW, (gi.NS_REBUILD, gi.NS_PROD))
        self.assertEqual(got[gi.NS_REBUILD]["status"], "OK")
        self.assertEqual(got[gi.NS_PROD]["status"], "ACTION")  # a served namespace that is stale still is


class Digest(unittest.TestCase):
    def test_a_clean_week_writes_nothing_and_an_actionable_week_has_a_stable_weekly_key(self):
        ok = {"Personal": {"status": "OK"}}
        self.assertIsNone(gr.render(ok, {gi.NS_PROD: {"status": "OK"}}, NOW))
        action = {
            "Personal": {
                "status": "ACTION",
                "duplicate_groups": 1,
                "duplicate_extra": 1,
                "hidden_revoked": 0,
                "hidden_superseded": 0,
                "duplicate_ids": ["m2"],
                "hidden_ids": [],
            }
        }
        a = gr.render(action, {gi.NS_PROD: {"status": "OK"}}, NOW)
        b = gr.render(action, {gi.NS_PROD: {"status": "OK"}}, NOW + dt.timedelta(hours=3))
        self.assertEqual(a[1], b[1])
        self.assertEqual((a[1], a[2]), ("grooming-report-2026-W49", "This week"))
        self.assertLessEqual(len(a[3]), gr.DETAILS_MAX)
        self.assertIn("m2", a[3])

    def test_an_unreadable_store_makes_the_item_urgent_and_never_a_clean_week(self):
        item = gr.render({"Personal": {"status": "UNKNOWN", "code": "memory_unavailable"}}, {}, NOW)
        self.assertEqual(item[2], "Today")
        self.assertIn("UNKNOWN", item[3])

    def test_the_honcho_reading_must_be_recent_and_well_formed(self):
        good = {"at": "2026-12-06T03:59:00Z", "honcho": {}}
        self.assertTrue(gr.honcho_reading_ok(good, NOW))
        self.assertFalse(gr.honcho_reading_ok({**good, "at": "2026-12-01T03:59:00Z"}, NOW))
        self.assertFalse(gr.honcho_reading_ok({"at": "x"}, NOW))
        self.assertFalse(gr.honcho_reading_ok({"at": "2026-12-06T04:30:00Z", "honcho": {}}, NOW))  # from the future


if __name__ == "__main__":
    unittest.main()
