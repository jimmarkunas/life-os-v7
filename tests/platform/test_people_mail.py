"""The Gmail people cache: new mail is read forward, older months are filled a little more on every run, nothing is read twice."""

import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

from lifeos.platform import people_mail
from lifeos.platform.graph import graph_people_sources as P

HORIZON = "2026-01-01"  # twelve months before TODAY
TODAY = date(2027, 1, 1)


class MemoryCache:
    """The cache's own interface held in memory; the real one is proved against the Hostinger store in a live run."""

    held, covered = {}, {}

    def __init__(self, connect=None):
        pass

    def cover(self):
        return self.covered.get("newest"), self.covered.get("oldest")

    def commit_page(self, messages, newest=None, oldest=None):
        for mid, day, people in messages:
            self.held.setdefault(mid, (day, people))
        for key, day in (("newest", newest), ("oldest", oldest)):
            if day is not None:
                self.covered[key] = day

    def load(self, since_day):
        return sorted((d, p) for d, p in self.held.values() if d >= since_day)

    @classmethod
    def reset(cls):
        cls.held, cls.covered = {}, {}


def message(mid, day):
    ms = int(datetime(day.year, day.month, day.day, 12, tzinfo=timezone.utc).timestamp() * 1000)
    return {"id": mid, "internal_date": str(ms), "from": f"Alex {mid} <{mid}@example.com>", "to": ""}


class Gateway:
    """A Gmail that holds messages (id, day) and answers gmail_headers newest-first in pages of two, with after/before."""

    def __init__(self, items):
        self.items, self.calls = sorted(items, key=lambda i: i[1], reverse=True), []

    def __call__(self, operation, arguments):
        self.calls.append(arguments.copy())
        after = date.fromisoformat(arguments["after"])
        before = date.fromisoformat(arguments["before"]) if arguments.get("before") else None
        window = [i for i in self.items if after <= i[1] and (before is None or i[1] < before)]
        start = int(arguments.get("page_token") or 0)
        page = window[start : start + 2]
        more = start + 2 < len(window)
        return {
            "ok": True,
            "data": {
                "results": [message(mid, day) for mid, day in page],
                "truncated": more,
                "next_page_token": str(start + 2) if more else None,
            },
        }


class PeopleMail(unittest.TestCase):
    def setUp(self):
        MemoryCache.reset()
        self.addCleanup(MemoryCache.reset)

    def run_once(self, gateway, seconds=240, today=TODAY):
        excluded = {}
        after = (today - timedelta(days=P.GMAIL_DAYS)).isoformat()
        with patch.object(P, "GMAIL_SECONDS", seconds):
            rows = P._gmail_people(gateway, after, excluded, cache=MemoryCache())
        return rows, excluded

    def test_the_first_run_reads_newest_first_and_a_time_cap_keeps_what_it_stored(self):
        items = [(f"m{n:02d}", TODAY - timedelta(days=n * 10)) for n in range(1, 30)]  # 29 messages over ~290 days
        gateway = Gateway(items)
        ticks = iter(range(0, 1000))
        with patch.object(P.time, "monotonic", lambda: next(ticks) * 100.0):  # the cap is reached after a few pages
            rows, excluded = self.run_once(gateway, seconds=450)
        self.assertGreater(len(rows), 0)
        self.assertLess(len(MemoryCache.held), 29)
        self.assertEqual(excluded["people_gmail_reason"], "time_cap")
        self.assertEqual(excluded["people_gmail_partial"], 1)
        self.assertNotIn("people_gmail_unavailable", excluded)
        self.assertEqual(MemoryCache.covered["newest"], TODAY)
        self.assertEqual(MemoryCache.covered["oldest"], min(d for d, _ in MemoryCache.held.values()))

    def test_later_runs_read_only_new_mail_then_resume_the_older_months_without_rereading(self):
        items = [(f"m{n:02d}", TODAY - timedelta(days=n * 10)) for n in range(1, 30)]
        first = Gateway(items)
        ticks = iter(range(0, 1000))
        with patch.object(P.time, "monotonic", lambda: next(ticks) * 100.0):
            self.run_once(first, seconds=450)
        held_after_first = len(MemoryCache.held)
        # one new message arrives, then a run with a generous budget finishes the backfill
        items.append(("new01", TODAY + timedelta(days=1)))
        second = Gateway(items)
        rows, excluded = self.run_once(second, today=TODAY + timedelta(days=1))
        self.assertEqual(len(MemoryCache.held), 30)
        self.assertNotIn("people_gmail_partial", excluded)
        self.assertEqual(MemoryCache.covered["oldest"], date(2026, 1, 2))
        self.assertEqual(excluded["people_gmail_messages"], 30 - sum(1 for _, d in items if d < date(2026, 1, 2)))
        first_calls_forward = [c for c in second.calls if "before" not in c]
        self.assertTrue(
            first_calls_forward and first_calls_forward[0]["after"] == (TODAY - timedelta(days=2)).isoformat()
        )
        self.assertGreater(len(MemoryCache.held), held_after_first)

    def test_a_complete_cache_makes_one_small_forward_read_per_run(self):
        items = [("m01", TODAY - timedelta(days=5)), ("m02", TODAY - timedelta(days=100))]
        self.run_once(Gateway(items))
        again = Gateway(items)
        rows, excluded = self.run_once(again, today=TODAY + timedelta(days=1))
        self.assertEqual(len(again.calls), 1)
        self.assertNotIn("people_gmail_partial", excluded)
        self.assertEqual(len(rows), 2)

    def test_a_store_fault_is_a_fixed_reason_not_a_fallback_to_an_uncached_read(self):
        class Broken:
            def __init__(self):
                raise RuntimeError("private driver detail")

        excluded = {}
        rows = P._gmail_people(
            lambda op, a: self.fail("no gateway read without a cache"), HORIZON, excluded, cache=None
        )
        self.assertEqual(rows, [])
        with patch.object(P.people_mail, "Cache", Broken):
            excluded = {}
            self.assertEqual(P._gmail_people(lambda op, a: self.fail("no read"), HORIZON, excluded), [])
        self.assertEqual((excluded["people_gmail_unavailable"], excluded["people_gmail_reason"]), (1, "store_error"))

    def test_both_tables_are_in_the_store_registry_so_every_agent_finds_them(self):
        from lifeos.jobs import store

        self.assertIn(people_mail.CREATE, store.SCHEMA)
        self.assertIn(people_mail.CREATE_COVER, store.SCHEMA)
        self.assertIn(people_mail.TABLE, store.TABLES)
        self.assertIn(people_mail.COVER, store.TABLES)


if __name__ == "__main__":
    unittest.main()
