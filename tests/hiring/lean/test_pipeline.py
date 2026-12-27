"""The Hiring Pipeline: the compiler's holds and retired pages, the region others protect, and the hourly stage."""

import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from lifeos.hiring import auto_close, compile as C, models as M, outcomes, render, snapshot
from lifeos.jobs import hiring_pipeline
from lifeos.platform import router
from lifeos.platform.notion import report_region as R
from lifeos.sources.pipeline import hiring as stage
from tests.hiring.lean.ledger import SIBLING, TARGET, ledger, pipeline
from tests.lean import Db, Notion, example, make, rows as table

NOW = datetime(2026, 10, 6, 14, 0, tzinfo=ZoneInfo("America/Chicago"))
PAUSED = M.hold_line(M.PAUSED, "2026-10-05T19:00:00-05:00", "0123456789abcdef")
EVENT = {"id": "e1", "title": "Interview Acme", "start": "2026-10-08T10:00:00-05:00", "updated": NOW.isoformat()}

KEY, COUNTED = "acme|manager|program|senior", ("unsupported", "unmatched_events", "untitled_pages", "closed", "due")


def held(hand=(PAUSED,), page=TARGET):
    return make("hiring_applied_row", id=page, hand=hand)


def compiled(rows, parents=(), events=(), prior=None, now=NOW):
    ok = dict.fromkeys(("ledger", "parents", "calendar"), True)
    return C.compile_rows(rows, list(parents), list(events), prior, ok, now)


def drawn(given):
    """The status line and table rows the page shows for what the sources hold, and what the run counted. `given` lays
    values over one application; `before` is an earlier run whose snapshot this one starts from."""
    now, prior = datetime.fromisoformat(given.get("now", NOW.isoformat())), None
    if "before" in given:
        *_, prior = drawn({"now": (now - timedelta(hours=1)).isoformat(), **given["before"]})
    ok = {**dict.fromkeys(("ledger", "parents", "calendar"), True), **given.get("ok", {})}
    applied = [make("hiring_applied_row") | row for row in given.get("applied", [{}])]
    pages = [{"rounds": 0, "company": "Acme", "role": "Senior Program Manager", **p} for p in given.get("pages", [])]
    events = [dict(zip(("title", "start", "updated"), e, strict=False)) for e in given.get("events", [])]
    heard = [{KEY: given[k]} if k in given else None for k in ("mail", "contact")]
    got = C.compile_rows(applied, pages, events, prior, ok, now, *heard)
    got["reasons"] += given.get("reasons", [])
    kept = (snapshot.build(got, prior, now) or {}) | given.get("kept", {})
    got |= {"outcome_unread": given.get("unread"), "due": len(auto_close.due(got["rows"]))}
    text, cells, _ = render.render(got, kept, now, (given.get("close", ""), {KEY: given.get("close_id", TARGET)}))
    cells = [[cell if isinstance(cell, list) else [cell] for cell in row] for row in cells or []]
    lines = [" | ".join("".join(t + (f"<{u}>" if u else "") for t, u in cell) for cell in row) for row in cells]
    return [text, lines, {k: v for k, v in got.items() if v and k in COUNTED}, kept]


def grown(notion, parent, kids):  # each kid is [kind, text, its own kids]
    for kind, text, *under in kids:
        page = kind == "child_page"
        block = notion.block(parent, kind, None if page else text, **({"title": text} if page else {}))
        grown(notion, block, under[0] if under else [])


class HiringPipeline(unittest.TestCase):
    def pursued(self, tree, applied=None, rounds=True, unread=()):
        """Every pursuit read from the page tree and the Ledger rows ([row, page content]), and what is known of it."""
        rows = [(f"{n:x}" * 32, over) for n, (over, _) in enumerate(applied or [], 10)]
        notion = ledger(*rows)
        for (page, _), (_, kids) in zip(rows, applied or [], strict=True):
            grown(notion, page, kids)
        grown(notion, root := notion.page(), tree)
        notion.fail_reads = {f"/blocks/{int(n):032x}/": "NOTION_HTTP_500" for n in unread}
        got, status = hiring_pipeline.snapshot(notion, root, rounds, None if applied is None else notion)
        known = [[o.section, o.rounds, o.lead, o.replied, len(o.holds), o.from_row, bool(o.tree_id)] for o in got]
        return [status, {o.title: [v for v in row if v] for o, row in zip(got, known, strict=True)}]

    def protected(self, company, title, opportunities):
        """Whether a job is protected by the pursuits ([section, company, role, rounds]) and how far they are."""
        pursuits = [hiring_pipeline.Opportunity("p", "t", s, n, c, r) for s, c, r, n in opportunities]
        got = hiring_pipeline.handoff_for(company, title, pursuits)
        return [got.protected, got.progression_state, len(got.evidence)]

    def test_each_page_and_row_is_read_as_the_pursuit_it_is_and_protects_only_its_own_job(self):
        case = lambda name, act, given, want: self.assertEqual(getattr(self, act)(*given), want)  # noqa: E731
        table(self, example("hiring_cases", "pursuits"), case)

    def shown(self, given):
        return drawn(given)[:3]

    def test_the_page_shows_each_pursuit_with_its_stage_next_step_and_date_at_every_limit(self):
        case = lambda name, given, want: self.assertEqual(self.shown(given), want)  # noqa: E731
        table(self, example("hiring_cases", "pipelines"), case)

    def test_a_cleared_hold_stays_cleared_after_its_evidence_leaves_the_window_until_jim_sets_a_new_one(self):
        first, later = compiled([held()], events=[EVENT]), NOW + timedelta(days=40)
        again = compiled([held()], prior=first, now=later)["rows"][0]
        cleared = "cleared" in render.row_cells(again, later)[2][0]  # the note shows for a week only
        self.assertEqual(("hold" in again, cleared), (False, False))
        fresh = held((M.hold_line(M.PAUSED, "2026-11-10T09:00:00-06:00", "e" * 16),))
        self.assertEqual(compiled([fresh], prior=first, now=later)["rows"][0]["hold"]["state"], M.PAUSED)

    def test_two_ledger_rows_for_one_pursuit_carry_no_hold(self):
        self.assertNotIn("hold", compiled([held(), held((), SIBLING)])["rows"][0])

    def test_a_retired_page_closes_the_pursuit_it_names_and_only_that_one(self):
        rows = [make("hiring_applied_row", company="Fabrikam", role=r) for r in ("Senior Manager", "Director")]
        retired = {"id": "r1", "company": "Fabrikam", "role": "Senior Manager", "retired": True}
        got = compiled(rows + [make("hiring_applied_row", role="PM")], [retired])
        pursuits = sorted((r["company"], r["role"]) for r in got["rows"])
        self.assertEqual((pursuits, got["closed"]), ([("Acme", "PM"), ("Fabrikam", "Director")], 1))

    def test_other_writers_digest_the_hiring_region_and_notice_a_change_to_it(self):
        notion, cell = Notion(), lambda text: [{"plain_text": text, "text": {"content": text}}]
        right = notion.block(notion.block(notion.page(), "column_list"), "column")
        heading = notion.block(right, "heading_3", M.TITLE)
        table = notion.block(right, "table", table_width=4)
        row = [notion.block(table, "table_row", cells=[*map(cell, r)]) for r in (M.HEADERS, ("old", "s", "a", "N"))][1]
        notion.block(jira := notion.block(right, "callout"), "heading_3", "JIRA Execution")
        after = notion.block(notion.block(right, "callout"), "heading_3", "Clients & Projects")
        ids = {router.JIRA_REGION: jira, router.HIRING_REGION: heading}
        self.assertEqual(set(before := R.protected(notion, ids, RuntimeError)), set(ids))

        def intact(part=None, text=""):  # after `part` (a block's rich text or cell) is changed to `text`
            if part is not None:
                part[:] = cell(text)
            return router.protected_intact("v7-mail-alerts", before, R.protected(notion, ids, RuntimeError))

        self.assertTrue(intact())
        self.assertFalse(intact(notion.blocks[row]["table_row"]["cells"][0], "edited"))
        before = R.protected(notion, ids, RuntimeError)
        self.assertTrue(
            intact(notion.blocks[after]["heading_3"]["rich_text"], "the block after the table is not in the region")
        )
        self.assertFalse(intact(notion.blocks[heading]["heading_3"]["rich_text"], "another heading"))

    def test_the_ledger_is_read_only_and_a_stale_partial_outcome_record_is_reported(self):
        notion, db = ledger((TARGET, {"company": "Acme", "role": "Senior Program Manager"})), Db()
        root, _ = pipeline(notion, "Acme — Senior Program Manager")
        found = {"acme|manager|program|senior": {"kind": "REJECTED", "received": NOW.isoformat(), "match": "role"}}

        def hourly(found=None, hours_ago=2, unread=()):
            if found is not None:
                at = (NOW - timedelta(hours=hours_ago)).astimezone(timezone.utc).isoformat()
                record = {"schema": 1, "taken_at": at, "scanned_at": at, "outcomes": found, "unread": list(unread)}
                outcomes.STORE.save_verified(db, outcomes.KEY, record, outcomes.fail)
            environ = {"HIRING_PIPELINE_PAGE_ID": root, "HIRING_AUTO_CLOSE": "off"}
            calendar = SimpleNamespace(list_events=lambda *a, **k: [])
            return stage.run(0, True, environ, notion, notion, calendar, db, None, NOW)

        self.assertEqual(hourly()["status"], "fresh")  # no accepted state yet and nothing for the scan to look for
        counts = hourly(found)
        self.assertEqual((counts["applied"], counts["mail_outcomes"], counts["saved"], notion.writes()), (1, 1, 1, []))
        self.assertEqual(len(db.rows(snapshot.STORE.table)), 1)
        self.assertEqual(hourly(found, 19, ["Outlook work"])["reasons"], ["OUTCOME_MAIL_PARTIAL", "OUTCOME_MAIL_STALE"])
