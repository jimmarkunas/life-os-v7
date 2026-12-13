"""(synthetic): the Weekly LIFE OS Review stage against an in-memory Notion and GitHub."""

import itertools
import unittest
import unittest.mock
from datetime import date, datetime
from zoneinfo import ZoneInfo

from lifeos.dcc import weekly_lanes as wl
from lifeos.dcc import weekly_review as wr
from lifeos.platform.notion.notion_adapter import rich_text

CT = ZoneInfo("America/Chicago")
SOURCE, REPORT, CARD, HUB = "1" * 32, "2" * 32, "3" * 32, "4" * 32
ENV = {
    "WEEKLY_REVIEW": "on",
    "NOTION_WEEKLY_REVIEWS_DATA_SOURCE_ID": SOURCE,
    "JIRA_CARD_BLOCK_ID": CARD,
    "WEEKLY_REVIEW_PAGE_ID": HUB,
    "NOTION_JIRA_TOKEN": "x",
    "GITHUB_REPOSITORY": "o/r",
    "GITHUB_TOKEN": "t",
}
TUE = datetime(2026, 11, 24, 13, 30, tzinfo=CT)
FRI = datetime(2026, 11, 27, 22, 5, tzinfo=CT)


class Notion:
    """Blocks, pages and Weekly Reviews rows in memory."""

    def __init__(self, fresh=True, missing=(), dup=False):
        self.blocks, self.rows, self.writes, self.ids = {}, [], [], itertools.count(100)
        self.add(REPORT, "page", None)
        self.add(HUB, "page", None)
        self.report_edited = "2026-11-24T19:20:00.000Z" if fresh else "2026-11-23T01:00:00.000Z"
        # the Daily Report as it is now: the Command Center header, then cards in columns; no source-card line
        self.card(
            "ChatGPT · Daily Command Center", "ChatGPT · Daily Command Center · Tue 11/24 · 1:20 PM CT", [], fresh
        )
        cols = self.add(f"{next(self.ids):032x}", "column_list", REPORT)
        left = self.add(f"{next(self.ids):032x}", "column", cols)
        right = self.add(f"{next(self.ids):032x}", "column", cols)
        stamp = "(11/24 · 1:20 PM CT)"
        for name, heading, lines, where in (
            (
                "Calendar",
                f"Calendar {stamp}",
                ["Next · 2:00 PM–3:00 PM — A", "2:30 PM–3:30 PM — B", "5:00 PM–5:30 PM — C"],
                left,
            ),
            (
                "JIRA Execution",
                "JIRA Execution (11/24 · 1:25 PM CT)",
                ["JFM Sprint 22 · 16 Overdue/Blocked · 8 Today · 87 This Week · 1 Done"],
                right,
            ),
            ("Bills: This Week", f"Bills: This Week {stamp}", ["7 bills due"], left),
            ("Mail Alerts", f"Mail Alerts {stamp}", ["No alerts"], left),
            ("Amazon Orders", f"Amazon Orders {stamp}", ["2 in transit"], left),
            ("Hiring Pipeline", "Hiring Pipeline", ["Status"], REPORT),
        ):
            if name not in missing:
                self.card(name, heading, lines, fresh, parent=where, bid=CARD if name == "JIRA Execution" else None)
        if "Recruiter Outreach" not in missing:
            # a callout whose own first line is the name, then the count line; no heading and no emoji
            self.add(
                f"{next(self.ids):032x}",
                "callout",
                REPORT,
                "Recruiter Outreach\n2 need action · 1 overdue · All recruiter records",
            )
        if dup:
            self.rows.append(self.row("2026-11-20", "Healthy", False))
            self.rows.append(self.row("2026-11-20", "Healthy", False))

    def add(self, bid, kind, parent, text=""):
        self.blocks[bid] = {
            "id": bid,
            "type": kind,
            "has_children": False,
            "kids": [],
            "parent": (
                {"type": "page_id", "page_id": parent}
                if parent and self.blocks[parent]["type"] == "page"
                else {"type": "block_id", "block_id": parent}
                if parent
                else {}
            ),
            kind: {"rich_text": rich_text(text)},
        }
        if parent:
            self.blocks[parent]["kids"].append(bid)
            self.blocks[parent]["has_children"] = True
        return bid

    def card(self, name, heading, lines, fresh, parent=REPORT, bid=None):
        if not fresh:
            heading = heading.replace("(11/24 · 1:", "(11/20 · 1:")
        box = self.add(bid or f"{next(self.ids):032x}", "callout", parent)
        self.add(f"{next(self.ids):032x}", "heading_3", box, heading)
        for line in lines:
            self.add(f"{next(self.ids):032x}", "paragraph", box, line)

    def row(self, ending, health, current):
        rid = f"{next(self.ids):032x}"
        self.blocks[rid] = {"id": rid, "type": "page", "kids": [], "has_children": False}
        return {
            "id": rid,
            "created_time": "2026-11-21T04:00:00.000Z",
            "properties": {
                "Week Ending": {"date": {"start": ending}},
                "Source Health": {"select": {"name": health}},
                "Current": {"checkbox": current},
            },
        }

    def view(self, bid):
        return {k: v for k, v in self.blocks[bid].items() if k != "kids"}

    def call(self, method, path, body=None):
        if method == "GET" and "/children" in path:
            bid = path.split("/blocks/")[1].split("/children")[0]
            return {
                "results": [self.view(k) for k in self.blocks[bid]["kids"] if not self.blocks[k].get("archived")],
                "has_more": False,
            }
        if method == "GET" and path.startswith("/blocks/"):
            return self.view(path.split("/blocks/")[1])
        if method == "GET" and path.startswith("/pages/"):
            return {"id": path.split("/pages/")[1], "last_edited_time": self.report_edited}
        if method == "GET" and path.startswith("/data_sources/"):
            return {"properties": {"Status": {"type": "select"}, "Source Health": {"type": "select"}}}
        if method == "PATCH" and path.endswith("/children"):
            parent = (
                path.split("/blocks/")[1].split("/children")[0]
                if "/blocks/" in path
                else path.split("/pages/")[1].split("/children")[0]
            )
            self.writes.append(("children", parent, len(body["children"])))
            for node in body["children"]:
                self.add(f"{next(self.ids):032x}", node["type"], parent)
            return {}
        raise AssertionError((method, path))

    def call_once(self, method, path, body=None):
        target = path.split("/")[2]
        self.writes.append((method, path))
        if path.startswith("/blocks/") and "paragraph" in body:
            self.blocks[target]["paragraph"] = {
                "rich_text": [
                    {
                        "type": "text",
                        "plain_text": "".join(t["text"]["content"] for t in body["paragraph"]["rich_text"]),
                    }
                ]
            }
            return {}
        if path.startswith("/blocks/") and body.get("archived"):
            self.blocks[target]["archived"] = True
            return {}
        if path.startswith("/pages/"):
            row = next((r for r in self.rows if r["id"] == target), None)
            if row is None:
                raise AssertionError(("a write outside the review's rows", path))
            for key, value in body["properties"].items():
                row["properties"][key] = value
            return {}
        raise AssertionError((method, path))

    def query_data_source(self, source, body):
        assert source == SOURCE
        rows = self.rows
        if "filter" in body:
            rows = [r for r in rows if r["properties"]["Current"].get("checkbox")]
        return {"results": rows, "has_more": False}

    def create(self, props, blocks):
        rid = f"{next(self.ids):032x}"
        self.blocks[rid] = {"id": rid, "type": "page", "kids": [], "has_children": False}
        for node in blocks:
            self.add(f"{next(self.ids):032x}", node["type"], rid)
        self.writes.append(("create", rid, len(blocks)))
        row = {"id": rid, "created_time": "2026-11-24T19:30:00.000Z", "properties": props, "blocks": blocks}
        self.rows.append(row)
        return rid


def runs(ok=True):
    class Reply:
        def __init__(self, doc):
            self.doc = doc

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            import json

            return json.dumps(self.doc).encode()

    def opener(req, timeout=0):
        return Reply(
            {"workflow_runs": [{"conclusion": "success" if ok else "failure", "updated_at": "2026-11-23T20:00:00Z"}]}
        )

    return opener


def drive_ok():
    return {"new": 4, "missing_metadata": 0}


def go(n, now=TUE, live=True, drive=None, opener=None, env=None):
    return wr.run(0, live, {**ENV, **(env or {})}, client=n, now=now, drive_read=drive, opener=opener or runs())


class Schedule(unittest.TestCase):
    def test_the_review_is_due_from_friday_10_pm_ct_and_covers_saturday_to_friday(self):
        self.assertEqual(wr.latest_friday(datetime(2026, 11, 27, 21, 59, tzinfo=CT)), date(2026, 11, 20))
        self.assertEqual(wr.latest_friday(datetime(2026, 11, 27, 22, 0, tzinfo=CT)), date(2026, 11, 27))
        self.assertEqual(wr.latest_friday(datetime(2026, 11, 28, 0, 30, tzinfo=CT)), date(2026, 11, 27))
        self.assertEqual(wr.wanted(FRI, {}), [(date(2026, 11, 27), "natural"), (date(2026, 11, 20), "backfill")])
        self.assertEqual(wr.wanted(FRI, {date(2026, 11, 27): 1, date(2026, 11, 20): 1}), [])

    def test_a_missed_week_is_caught_up_only_inside_48_hours_and_the_backfill_is_made_once(self):
        self.assertEqual(
            wr.wanted(datetime(2026, 11, 29, 20, 0, tzinfo=CT), {date(2026, 11, 20): 1}),
            [(date(2026, 11, 27), "natural")],
        )
        self.assertEqual(wr.wanted(datetime(2026, 11, 29, 23, 0, tzinfo=CT), {date(2026, 11, 20): 1}), [])
        self.assertEqual(wr.wanted(TUE, {}), [(date(2026, 11, 20), "backfill")])

    def test_the_properties_use_the_friday_as_week_ending_and_the_saturday_before_as_the_start(self):
        props = wr.properties(
            {"Status": {"type": "status"}, "Source Health": {"type": "select"}},
            date(2026, 11, 27),
            "Degraded",
            3,
            FRI,
            True,
        )
        self.assertEqual(props["Week Ending"]["date"]["start"], "2026-11-27")
        self.assertEqual(props["Week Start"]["date"]["start"], "2026-11-21")
        self.assertEqual(props["Status"], {"status": {"name": "Generated"}})
        self.assertEqual(props["Source Health"], {"select": {"name": "Degraded"}})
        self.assertEqual(props["Open Decisions"], {"number": 3})


class Run(unittest.TestCase):
    def test_off_means_no_call_and_a_missing_setting_means_not_configured(self):
        n = Notion()
        self.assertEqual(go(n, env={"WEEKLY_REVIEW": ""}), {"status": "off"})
        self.assertEqual(go(n, env={"NOTION_WEEKLY_REVIEWS_DATA_SOURCE_ID": ""}), {"status": "not_configured"})
        self.assertEqual(n.writes, [])

    def test_a_dry_run_reads_and_reports_and_writes_nothing(self):
        n = Notion()
        out = go(n, live=False, drive=drive_ok)
        self.assertEqual(out["weeks"][0]["action"], "would_create")
        self.assertEqual(n.writes, [])

    def test_one_risk_item_with_the_six_qualifiers_is_sent_once_per_week_and_a_refusal_never_stops_the_page(self):
        n, sent = Notion(), []
        with unittest.mock.patch.object(
            wr.inbox_send, "deliver", lambda item, client, now: sent.append(item) or {"ok": True, "created": 1}
        ):
            first = go(n, drive=drive_ok)
            go(n, drive=drive_ok)  # the row exists: the item is still sent, by the same key
        self.assertEqual(first["weeks"][0]["risk_item"], "created")
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[0]["key"], sent[1]["key"])
        self.assertEqual(
            [line.split(":")[0] for line in sent[0]["details"].split("\n")],
            ["Relevance", "Evidence", "Value", "Timing", "Next action", "Effort"],
        )
        with unittest.mock.patch.object(wr.inbox_send, "deliver", side_effect=OSError):
            self.assertEqual(go(Notion(), drive=drive_ok)["weeks"][0]["risk_item"], "failed")
        self.assertIsNone(wl.risk_item([wl.Lane("Jira")], date(2026, 11, 27)))

    def test_the_risk_item_names_the_quarter_goal_with_the_open_commitments_and_labels_estimates(self):
        def b(kind, text, depth, kids=False):
            return {
                "type": kind,
                kind: {"rich_text": [{"plain_text": text}]},
                "has_children": kids,
                "_depth": depth,
            }

        blocks = [
            b("heading_3", "Overdue — 3", 0),
            b("bulleted_list_item", "Epic · JFM-106 — Relationships Q4 2026", 0, True),
            b("bulleted_list_item", "JFM-232 — x · due Dec 1 · To Do", 1),
            b("bulleted_list_item", "JFM-240 — y · due Dec 5 · To Do", 1),
            b("heading_3", "Blocked — 1", 0),
            b("bulleted_list_item", "Epic · JFM-9 — Career Q4 2026", 0, True),
            b("bulleted_list_item", "JFM-9x — z · due Dec 9 · Blocked", 1),
        ]
        lane = wl.Lane("Jira", at="Dec 11")
        lane.groups = wl._groups(blocks)
        item = wl.risk_item([lane], date(2026, 12, 11), (2, "Dec 15"))
        text = item["details"]
        self.assertIn("JFM-106", item["subject"] + text)
        self.assertIn("Open commitments in the Followup lane: 2 (next due Dec 15)", text)
        self.assertIn("Decide JFM-232 now", text)
        self.assertIn("Value: Estimate:", text)
        self.assertIn("Effort: Estimate:", text)
        self.assertIn("20 days", text)
        self.assertIsNone(wl.risk_item([wl.Lane("Jira")], date(2026, 11, 27)))

    def test_the_backfill_week_is_made_once_current_with_the_old_current_cleared(self):
        n = Notion()
        old = n.row("2026-08-30", "Degraded", True)
        n.rows.append(old)
        out = go(n, drive=drive_ok)
        self.assertEqual([w["action"] for w in out["weeks"]], ["created"])
        made = n.rows[-1]
        self.assertEqual(made["properties"]["Week Ending"]["date"]["start"], "2026-11-20")
        self.assertEqual(made["properties"]["Status"], {"select": {"name": "Generated"}})
        self.assertTrue(made["properties"]["Current"]["checkbox"])
        self.assertEqual(old["properties"]["Current"], {"checkbox": False})
        again = go(n, drive=drive_ok)
        self.assertEqual(again["weeks"], [])
        self.assertEqual(len([r for r in n.rows if r["properties"]["Week Ending"]["date"]["start"] == "2026-11-20"]), 1)

    def test_the_page_body_is_the_callout_the_decision_queue_and_the_drive_hygiene_note_and_open_decisions_is_the_queue_length(
        self,
    ):
        n = Notion()
        go(n, drive=drive_ok)
        row = n.rows[-1]
        heads = [b["heading_2"]["rich_text"][0]["text"]["content"] for b in row["blocks"] if b["type"] == "heading_2"]
        self.assertEqual(heads, ["Decision Queue", "Drive hygiene"])
        self.assertEqual(row["blocks"][0]["type"], "callout")
        self.assertEqual(
            list(row["properties"]),
            [
                "Review",
                "Week Ending",
                "Week Start",
                "Generated At",
                "Status",
                "Source Health",
                "Open Decisions",
                "Current",
            ],
        )
        todos = [b for b in row["blocks"] if b["type"] == "to_do"]
        self.assertEqual(row["properties"]["Open Decisions"], {"number": len(todos)})
        self.assertGreaterEqual(len(todos), 3)
        self.assertTrue(
            any(
                "Backfill" in b["callout"]["rich_text"][0]["text"]["content"]
                for b in row["blocks"]
                if b["type"] == "callout"
            )
        )

    def test_source_health_is_healthy_only_when_all_six_lanes_read_cleanly_and_a_down_drive_alone_marks_only_drive(
        self,
    ):
        healthy = Notion()
        go(healthy, drive=drive_ok)
        self.assertEqual(healthy.rows[-1]["properties"]["Source Health"], {"select": {"name": "Healthy"}})
        n = Notion()
        out = go(n)  # no governed reader connected
        self.assertEqual(n.rows[-1]["properties"]["Source Health"], {"select": {"name": "Degraded"}})
        self.assertEqual(out["weeks"][0]["degraded"], ["Drive"])
        text = " ".join(
            b[b["type"]]["rich_text"][0]["text"]["content"]
            for b in n.rows[-1]["blocks"]
            if b.get("type") in ("paragraph", "bulleted_list_item")
        )
        self.assertIn("Drive: Degraded (DRIVE_ROUTE_NOT_CONNECTED)", text)

    def test_a_stale_report_a_failed_github_read_and_a_missing_card_each_degrade_only_their_lane(self):
        n = Notion(fresh=False, missing=("Amazon Orders",))
        out = go(n, drive=drive_ok, opener=runs(ok=False))
        self.assertEqual(
            set(out["weeks"][0]["degraded"]), {"Jira", "Calendar", "Gmail and Outlook", "Notion", "Automation"}
        )

    def test_the_natural_friday_run_makes_that_week_current_and_the_backfill_is_not_current_once_a_newer_week_exists(
        self,
    ):
        n = Notion()
        n.rows.append(n.row("2026-11-20", "Healthy", True))
        out = go(n, now=FRI, drive=drive_ok)
        self.assertEqual([w["week_ending"] for w in out["weeks"]], ["2026-11-27"])
        self.assertEqual(n.rows[0]["properties"]["Current"], {"checkbox": False})
        self.assertTrue(n.rows[-1]["properties"]["Current"]["checkbox"])
        late = Notion()
        late.rows.append(late.row("2026-11-27", "Healthy", True))
        go(late, now=FRI, drive=drive_ok)
        self.assertFalse(late.rows[-1]["properties"]["Current"]["checkbox"])

    def test_a_degraded_row_inside_48_hours_is_rebuilt_in_place_and_after_48_hours_it_is_left_alone(self):
        n = Notion()
        n.rows.append(n.row("2026-11-20", "Healthy", False))
        n.rows.append(n.row("2026-11-27", "Degraded", True))
        n.rows[1]["created_time"] = "2026-11-28T04:05:00.000Z"
        out = go(n, now=datetime(2026, 11, 28, 20, 0, tzinfo=CT), drive=drive_ok)
        self.assertEqual([w["action"] for w in out["weeks"]], ["rebuilt"])
        self.assertEqual(len(n.rows), 2)
        self.assertTrue(n.rows[1]["properties"]["Generated At"]["date"]["start"].startswith("2026-11-28T20:00"))
        old = Notion()
        old.rows.append(old.row("2026-11-20", "Healthy", False))
        old.rows.append(old.row("2026-11-27", "Degraded", True))
        old.rows[1]["created_time"] = "2026-11-28T04:05:00.000Z"
        self.assertEqual(go(old, now=datetime(2026, 11, 30, 9, 0, tzinfo=CT), drive=drive_ok)["weeks"], [])

    def test_two_rows_for_one_week_fail_closed_and_nothing_is_written(self):
        n = Notion(dup=True)
        out = go(n, drive=drive_ok)
        self.assertEqual(out["status"], "duplicate_weeks")
        self.assertEqual(n.writes, [])

    def test_the_only_writes_are_the_new_row_its_body_the_old_current_flag(self):
        n = Notion()
        n.rows.append(n.row("2026-08-30", "Degraded", True))
        go(n, drive=drive_ok)
        kinds = {w[0] for w in n.writes}
        self.assertTrue(kinds <= {"create", "PATCH", "children"})
        self.assertTrue(
            all(w[1].startswith("/pages/") or w[1].startswith("/blocks/") for w in n.writes if w[0] == "PATCH")
        )
        self.assertEqual(sum(1 for w in n.writes if w[0] == "create"), 1)


class LiveShape(unittest.TestCase):
    """The Nov 27 inputs replayed: the Daily Report as it was on Sat Nov 28, 3:04 AM CT, on a synthetic page."""

    NOW = datetime(2026, 11, 28, 3, 4, tzinfo=CT)

    def page(self, **kwargs):
        n = Notion(**kwargs)
        for block in n.blocks.values():
            for kind in ("heading_3", "paragraph", "callout"):
                part = block.get(kind)
                if part and part["rich_text"]:
                    text = part["rich_text"][0]["text"]["content"]
                    part["rich_text"] = rich_text(
                        text.replace("11/24 · 1:20 PM", "11/28 · 3:01 AM").replace("11/24 · 1:25 PM", "11/28 · 3:01 AM")
                    )
        n.report_edited = "2026-11-28T09:03:00.000Z"
        return n

    def test_with_every_card_present_the_row_is_healthy_and_holds_only_the_three_parts(self):
        n = self.page()
        out = go(n, now=datetime(2026, 11, 28, 3, 4, tzinfo=CT), drive=drive_ok)
        self.assertEqual(out["weeks"][0]["degraded"], [])
        row = n.rows[-1]
        self.assertEqual(row["properties"]["Source Health"], {"select": {"name": "Healthy"}})
        kinds = [b["type"] for b in row["blocks"]]
        self.assertEqual(kinds[0], "callout")
        self.assertEqual({k for k in kinds if k.startswith("heading_2")}, {"heading_2"})
        self.assertNotIn("Recruiter", " ".join(out["weeks"][0]["reasons"].values()))
        todos = [b for b in row["blocks"] if b["type"] == "to_do"]
        self.assertEqual(row["properties"]["Open Decisions"], {"number": len(todos)})
        self.assertIn(
            "2 Recruiter Outreach rows", " ".join(b["to_do"]["rich_text"][0]["text"]["content"] for b in todos)
        )

    def test_the_recruiter_and_hiring_cards_are_found_without_their_old_emoji_and_by_the_callout_first_line(self):
        n = self.page()
        regions = wl.read_regions(n, REPORT)
        self.assertEqual(regions["🤝 Recruiter Outreach"][0], "Recruiter Outreach")
        self.assertEqual(regions["📈 Hiring Pipeline"][0], "Hiring Pipeline")
        lane = wl.mail(regions, self.NOW)
        self.assertEqual((lane.health, lane.items[0][0]), ("Healthy", "Waiting On"))
        legacy = {
            "Mail Alerts": ("Mail Alerts (11/28 · 3:01 AM CT)", []),
            "📈 Hiring Pipeline": ("📈 Hiring Pipeline (11/28 · 3:01 AM CT)", []),
            "🤝 Recruiter Outreach": (
                "🤝 Recruiter Outreach (11/28 · 3:01 AM CT)",
                [{"type": "table_row", "table_row": {}}] * 3,
            ),
        }
        self.assertEqual(wl.mail(legacy, self.NOW).items[0][1].split(" ")[0], "2")

    def test_the_jira_late_count_reads_the_split_form_and_the_older_slash_form(self):
        for line, total in (("7 Overdue · 6 Blocked", 13), ("16 Overdue/Blocked", 16)):
            n = self.page()
            for block in n.blocks.values():
                for kind in ("paragraph", "callout"):
                    part = block.get(kind)
                    if part and part["rich_text"]:
                        text = part["rich_text"][0]["text"]["content"]
                        part["rich_text"] = rich_text(text.replace("16 Overdue/Blocked", line))
            go(n, now=self.NOW, drive=drive_ok)
            todos = " ".join(
                b["to_do"]["rich_text"][0]["text"]["content"] for b in n.rows[-1]["blocks"] if b["type"] == "to_do"
            )
            self.assertIn(f"{total} Jira items are Overdue or Blocked", todos)

    def test_a_missing_card_degrades_gmail_and_outlook_with_card_missing(self):
        for gone in ("Hiring Pipeline", "Recruiter Outreach", "Mail Alerts"):
            n = self.page(missing=(gone,))
            out = go(n, now=self.NOW, drive=drive_ok)
            self.assertEqual(out["weeks"][0]["reasons"]["Gmail and Outlook"], "CARD_MISSING", gone)

    def test_the_source_cards_are_counted_from_their_headings_and_a_report_with_none_is_degraded_with_its_code(self):
        n = self.page(missing=("Amazon Orders",))
        out = go(n, now=self.NOW, drive=drive_ok)
        self.assertEqual(out["weeks"][0]["reasons"]["Notion"], "SOURCE_CARDS_NOT_CURRENT")
        text = " ".join(
            b["to_do"]["rich_text"][0]["text"]["content"] for b in n.rows[-1]["blocks"] if b["type"] == "to_do"
        )
        self.assertIn("Only 4 of 5 Daily Report source cards", text)
        none = self.page(missing=("Calendar", "JIRA Execution", "Bills: This Week", "Mail Alerts", "Amazon Orders"))
        lane = wl.notion_hygiene(wl.read_regions(none, REPORT), True, self.NOW, self.NOW)
        self.assertEqual((lane.health, lane.reason), ("Degraded", "SOURCE_CARD_LINE_MISSING"))

    def test_a_second_run_in_the_same_week_makes_nothing_new(self):
        n = self.page()
        go(n, now=self.NOW, drive=drive_ok)
        again = go(n, now=datetime(2026, 11, 28, 4, 4, tzinfo=CT), drive=drive_ok)
        self.assertEqual(again["weeks"], [])
        self.assertEqual(len([r for r in n.rows if r["properties"]["Week Ending"]["date"]["start"] == "2026-11-27"]), 1)


class Lanes(unittest.TestCase):
    NOW = datetime(2026, 11, 24, 13, 30, tzinfo=CT)

    def test_heading_times_parse_and_a_stale_or_old_card_degrades_with_its_reason(self):
        when, stale = wl.heading_time("Calendar (11/24 · 1:01 PM CT)", self.NOW)
        self.assertEqual((when.hour, when.minute, stale), (13, 1, False))
        self.assertEqual(
            wl.heading_time("JIRA Execution (STALE · last accepted 11/24 · 9:00 AM CT)", self.NOW)[1], True
        )
        jira = wl.jira({"JIRA Execution": ("JIRA Execution (11/24 · 12:40 PM CT)", [])}, self.NOW)
        self.assertEqual((jira.health, jira.reason), ("Degraded", "CARD_OLDER_THAN_30_MINUTES"))
        self.assertEqual(wl.calendar({}, self.NOW).reason, "CARD_MISSING")

    def test_overlapping_commitments_become_one_schedule_item(self):
        lane = wl.calendar(
            {
                "Calendar": (
                    "Calendar (11/24 · 1:20 PM CT)",
                    [
                        {"type": "paragraph", "paragraph": {"rich_text": rich_text(t)}}
                        for t in ("2:00 PM–3:00 PM — A", "2:30 PM–3:30 PM — B")
                    ],
                )
            },
            self.NOW,
        )
        self.assertEqual(lane.items[0][0], "Schedule")

    def test_a_drive_reader_that_fails_gives_a_degraded_lane_with_the_fixed_code_and_never_raises(self):
        def down():
            raise OSError("DRIVE_ORACLE_UNREACHABLE")

        lane = wl.drive(down)
        self.assertEqual((lane.health, lane.reason), ("Degraded", "DRIVE_ORACLE_UNREACHABLE"))
        self.assertEqual(wl.drive(lambda: {"new": 1, "missing_metadata": 2}).items[0][0], "System Maintenance")


if __name__ == "__main__":
    unittest.main()


class OracleDrive(unittest.TestCase):
    GOOD = b'{"changed":3,"complete":true,"duplicates":1,"missing_metadata":2,"new":5,"ok":true,"unfiled":2}\n'

    def test_a_clean_reply_gives_counts_and_a_lane_with_its_two_decisions(self):
        from lifeos.platform import oracle_drive

        read = oracle_drive.reader("host", 7, fetcher=lambda host, days: self.GOOD)
        self.assertEqual(read()["new"], 5)
        lane = wl.drive(read)
        self.assertEqual(lane.health, "Healthy")
        self.assertEqual({g for g, _ in lane.items}, {"System Maintenance", "Close / Drop"})

    def test_every_failure_is_a_fixed_code_and_degrades_only_the_drive_lane(self):
        from lifeos.platform import oracle_drive

        def down(host, days):
            raise OSError("detail that must not appear")

        for fetcher, code in (
            (down, "DRIVE_ORACLE_UNREACHABLE"),
            (lambda h, d: b"", "DRIVE_ORACLE_REFUSED"),
            (lambda h, d: b"not json", "DRIVE_REPLY_OFF_CONTRACT"),
            (lambda h, d: b'{"ok":false,"code":"DRIVE_CONSENT_REVOKED"}', "DRIVE_CONSENT_REVOKED"),
            (lambda h, d: b'{"ok":false,"code":"WHATEVER"}', "DRIVE_REPLY_OFF_CONTRACT"),
            (lambda h, d: b'{"ok":true,"new":"5"}', "DRIVE_REPLY_OFF_CONTRACT"),
        ):
            lane = wl.drive(oracle_drive.reader("host", 7, fetcher=fetcher))
            self.assertEqual((lane.health, lane.reason), ("Degraded", code))
        self.assertEqual(wl.drive(oracle_drive.reader("", 7)).reason, "DRIVE_HOST_NOT_SET")

    def test_the_stage_builds_the_reader_from_the_oracle_address_setting_and_a_down_oracle_leaves_the_other_five_lanes_healthy(
        self,
    ):
        n = Notion()
        out = go(n, env={"IMESSAGE_ALERTS_HOST": "127.0.0.1:1"})  # nothing listens: the connection fails
        self.assertEqual(out["weeks"][0]["degraded"], ["Drive"])
        text = " ".join(
            b[b["type"]]["rich_text"][0]["text"]["content"]
            for b in n.rows[-1]["blocks"]
            if b.get("type") in ("paragraph", "bulleted_list_item")
        )
        self.assertIn("Drive: Degraded (DRIVE_ORACLE_UNREACHABLE)", text)


class NoDashboardLine(unittest.TestCase):
    """The stage neither writes one nor treats its absence as a fault."""

    def test_the_stage_runs_clean_with_no_dashboard_line_and_writes_none(self):
        n = Notion()
        out = go(n, drive=drive_ok)
        self.assertEqual(out["weeks"][0]["action"], "created")
        self.assertNotIn("pointer", out)
        self.assertNotIn("pointer_line", out)
        self.assertEqual(out["status"], "ok")
        self.assertFalse(any("Latest review" in str(w) for w in n.writes))
        self.assertFalse([k for k in dir(wr) if "pointer" in k.lower()])


class AutomationLane(unittest.TestCase):
    NOW = datetime(2026, 11, 24, 13, 30, tzinfo=CT)

    def test_a_cancelled_latest_run_is_not_a_failure_but_a_failed_one_is_and_the_receipt_names_the_reason(self):
        ok = {"hourly.yml": [("cancelled", self.NOW), ("failure", self.NOW)], "domains.yml": [("success", self.NOW)]}
        lane = wl.automation(ok, self.NOW)
        self.assertEqual(lane.health, "Healthy")
        self.assertEqual(lane.items[0][0], "System Maintenance")  # the one failed run in the week is still a decision
        bad = wl.automation({"hourly.yml": [("failure", self.NOW)], "domains.yml": [("success", self.NOW)]}, self.NOW)
        self.assertEqual((bad.health, bad.reason), ("Degraded", "LATEST_RUN_FAILED_HOURLY"))
        n = Notion(fresh=False)
        out = go(n, drive=drive_ok, opener=runs(ok=False))
        self.assertIn("Automation", out["weeks"][0]["reasons"])


class RowQuality(unittest.TestCase):
    NOW = datetime(2026, 11, 24, 13, 30, tzinfo=CT)

    def test_overlaps_are_counted_within_a_day_only_and_the_recruiter_item_carries_its_number(self):
        def blocks(*rows):
            return [{"type": kind, kind: {"rich_text": rich_text(text)}} for kind, text in rows]

        two_days = blocks(
            ("heading_3", "Today"),
            ("paragraph", "2:00 PM–3:00 PM — A"),
            ("heading_3", "Tomorrow"),
            ("paragraph", "2:30 PM–3:30 PM — B"),
        )
        self.assertEqual(wl.calendar({"Calendar": ("Calendar (11/24 · 1:20 PM CT)", two_days)}, self.NOW).items, [])
        same_day = blocks(
            ("heading_3", "Today"), ("paragraph", "2:00 PM–3:00 PM — A"), ("paragraph", "2:30 PM–3:30 PM — B")
        )
        self.assertEqual(
            wl.calendar({"Calendar": ("Calendar (11/24 · 1:20 PM CT)", same_day)}, self.NOW).items[0][0], "Schedule"
        )
        n = Notion()
        out = go(n, drive=drive_ok)
        text = " ".join(
            b["to_do"]["rich_text"][0]["text"]["content"] for b in n.rows[-1]["blocks"] if b["type"] == "to_do"
        )
        self.assertIn("2 Recruiter Outreach rows", text)
