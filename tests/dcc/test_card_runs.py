import io
import json

from lifeos.dcc import briefing
from tests.dcc.test_card import *


class RunTests(unittest.TestCase):
    def shape(self, notion):
        """The Command Center's blocks as the page shows them: type and text, nested, in order."""

        def walk(block_id):
            return [(b["type"], report_region.plain(b), walk(b["id"])) for b in notion.children.get(block_id, [])]

        return walk("dcc-callout")

    def test_a_card_with_its_stamp_in_the_heading_reads_the_same_as_one_with_it_in_the_first_line(self):
        old, new = page(), page()
        for key, title, stamp, body in (
            (
                "bills",
                "Bills: This Week",
                "Updated 10:07 PM CT",
                "0 due through one week from now · 26 bills due · 26 overdue · Bill Tracker",
            ),
            ("mail", "Mail Alerts", "Updated 10:12 PM CT", "13 waiting · 0 need review"),
            (
                "amazon",
                "Amazon Orders",
                "Updated 10:08 PM CT",
                "0 in transit · 2 delivered (last 7 days) · 0 need review",
            ),
        ):
            new.children[f"{key}-callout"][0] = text_block(
                new, f"heading-{key}-callout", "heading_3", f"{title} ({stamp})"
            )
            new.children[f"{key}-callout"][1] = text_block(new, f"{key}-status-old", "paragraph", body)
        before, after = card.read_areas(old, ENV), card.read_areas(new, ENV)
        for label in ("Bills", "Mail Alerts", "Amazon"):
            self.assertEqual(after[label]["status"], before[label]["status"], label)
            self.assertEqual(card.classify(after[label], NOW), card.classify(before[label], NOW))
            self.assertEqual(card.classify(after[label], NOW)[0], "fresh")
        degraded = page()
        degraded.children["mail-callout"][0] = text_block(
            degraded, "heading-mail-callout", "heading_3", "Mail Alerts (DEGRADED at 10:12 PM CT)"
        )
        degraded.children["mail-callout"][1] = text_block(
            degraded,
            "mail-status-old",
            "paragraph",
            "Physical Mail sync failed · showing last accepted state (Oct 12, 9:12 PM CT) · 13 waiting · 0 need review",
        )
        self.assertEqual(card.classify(card.read_areas(degraded, ENV)["Mail Alerts"], NOW), ("degraded", "10:12 PM"))

    def test_the_first_live_run_installs_the_layout_removes_the_old_lines_and_keeps_every_other_region(self):
        notion = page()
        before = {
            k: notion.full_tree(k)
            for k in (
                "calendar-callout",
                "jira-callout",
                "bills-callout",
                "amazon-callout",
                "attention-callout",
                "mail-callout",
            )
        }
        counts = go(notion)
        kids = notion.children["dcc-callout"]
        self.assertEqual([b["type"] for b in kids][1:], ["column_list"])
        self.assertEqual(
            (report_region.plain(kids[0]), kids[0]["id"]),
            (router.DCC_REGION + " · Mon 10/12 · 10:20 PM CT", "heading-dcc-callout"),
        )
        self.assertNotIn("Protected DCC content", str(self.shape(notion)))
        kpi_row = kids[1]["id"]
        self.assertEqual([len(notion.children[c["id"]]) for c in notion.children[kpi_row]], [1, 1, 1, 1])
        self.assertEqual({k: notion.full_tree(k) for k in before}, before)
        self.assertEqual((counts["fresh"], counts["not_current"], counts["removed"]), (5, 0, 1))
        self.assertEqual(set(counts["states"].values()), {"fresh"})
        others = {k["id"] for key in before for k in notion.children.get(key, [])}
        self.assertFalse({p.split("/")[2] for m, p in notion.log if m == "DELETE"} & others)

    def test_the_briefing_is_written_once_a_day_from_six_and_the_hourly_rows_leave_it_alone(self):
        notion, asked, answers = page(), [], []

        def at(day, hour):
            with mock.patch.object(briefing.write, "__defaults__", (lambda _e: asked.append(hour) or answers[-1],)):
                return go(notion, now=datetime(2026, 10, day, hour, 4, tzinfo=TZ))["briefing"]

        def shown():
            held, last = briefing.find(notion, "dcc-callout", card._fail)
            return [report_region.plain(b) for b in notion.children[held["id"]][1:-1]], last

        one = {"title": "Call A", "code": "sig-x"}
        text = "1. Call A (confirmed): due. Sources: todoist, t1 (2026-10-12). Code sig-x"
        self.assertEqual(at(12, 5), "not_due")
        answers.append((None, "unreachable"))
        self.assertEqual(at(12, 6), "unreachable")
        self.assertEqual(shown(), (["No briefing yet. The next hourly run asks again."], "Tried 10/12 · 6:04 AM CT"))
        answers.append(
            ({"status": "partial", "items": [one, one], "text": f"{text}\n{text}", "not_checked": ["Jira"]}, "")
        )
        self.assertEqual(at(12, 7), "written_2")
        self.assertEqual(shown(), ([text[3:]] * 2, "Written 10/12 · 7:04 AM CT · Could not be read: Jira"))
        self.assertEqual((at(12, 8), at(13, 5), asked), ("not_due", "not_due", [6, 7]))
        answers.append(({"status": "ok", "items": [], "text": "Nothing new: every source was read."}, ""))
        self.assertEqual(at(13, 6), "written_0")
        self.assertEqual(shown(), (["Nothing new to raise."], "Written 10/13 · 6:04 AM CT"))
        self.assertEqual([b["type"] for b in notion.children["dcc-callout"]][1:], ["column_list", "callout"])

    def test_the_briefing_is_read_from_the_envelope_the_gateway_puts_around_it(self):
        environ = {"LIFEOS_MCP_URL": "https://gateway.invalid/mcp", "LIFEOS_MCP_DCC_BRIEFING": "made-up"}

        def ask(said):
            body = {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(said)}]}}
            return briefing.ask(environ, lambda request, timeout: io.BytesIO(json.dumps(body).encode()))

        data = {"status": "ok", "items": [], "text": "Nothing new."}
        around = {"ok": True, "contract": "1.0", "operation": "daily_briefing", "next_cursor": None}
        self.assertEqual(ask({**around, "data": data}), (data, ""))
        self.assertEqual(ask({**around, "data": {"status": "off"}}), (None, "no_briefing"))
        self.assertEqual(ask({"error": "access_denied", "reason": "no_grant"}), (None, "no_briefing"))

    def test_the_second_run_changes_nothing_and_a_later_run_rewrites_only_text_in_the_same_blocks(self):
        notion = page()
        go(notion)
        ids = {
            k: [b["id"] for b in v]
            for k, v in notion.children.items()
            if k in ("dcc-callout",) or k.startswith("agenda-")
        }
        first, mark, made = self.shape(notion), len(notion.log), sum(1 for m, _ in notion.log if m == "APPEND")
        counts = go(notion)
        self.assertEqual((counts["blocks_written"], counts["removed"]), (0, 0))
        self.assertEqual(writes(notion, mark), [])
        self.assertEqual(self.shape(notion), first)
        notion.children["bills-callout"][1] = text_block(
            notion,
            "bills-status-old",
            "paragraph",
            "Updated 10:07 PM CT · 0 due through one week from now · 27 bills due · 27 overdue · Bill Tracker",
        )
        counts = go(notion)
        self.assertEqual(counts["blocks_written"], 1)
        self.assertEqual({k: [b["id"] for b in notion.children[k]] for k in ids}, ids)
        self.assertEqual(sum(1 for m, _ in notion.log if m == "APPEND"), made)

    def test_the_command_center_text_says_what_the_cards_said(self):
        notion = page()
        go(notion)
        text = str(self.shape(notion))
        self.assertFalse(any(t in text for t in ("Primary focus", "Suggested next decisions", "Current focus")))
        self.assertNotIn("Source health", text)
        self.assertNotIn("Hiring Pipeline", text)

    def test_an_install_that_does_not_read_back_complete_keeps_the_old_lines_and_fails(self):
        notion = page()
        real = notion.call_once

        def call_once(method, path, body=None):
            parent = next(
                (b for blocks in notion.children.values() for b in blocks if b["id"] == path.split("/")[2]), {}
            )
            if parent.get("type") == "callout":
                result = real(method, path, body)
                row = next(b for b in notion.children["dcc-callout"] if b["type"] == "column_list")
                notion.children[row["id"]] = []
                return result
            return real(method, path, body)

        notion.call_once = call_once
        with self.assertRaises(NotionError) as error:
            go(notion)
        self.assertIn("CARD_VERIFY_FAILED", str(error.exception))
        self.assertIn("Protected DCC content", "\n".join(lines_of(notion)))
        self.assertEqual([p for m, p in notion.log if m == "DELETE"], [])

    def test_a_foreign_child_inside_a_valid_component_is_never_deleted_and_nothing_is_written(self):
        notion = page()
        go(notion)
        kpi_row = notion.children["dcc-callout"][1]["id"]
        kpi = notion.children[notion.children[notion.children[kpi_row][2]["id"]][0]["id"]]
        kpi.append(text_block(notion, "human-note", "paragraph", "my own note"))
        mark = len(notion.log)
        with self.assertRaises(NotionError) as error:
            go(notion)
        self.assertIn("CARD_STRUCTURE_CHANGED", str(error.exception))
        self.assertEqual(writes(notion, mark), [])
        self.assertIn("my own note", str(self.shape(notion)))

    def test_a_later_branch_mismatch_stops_everything_even_when_an_earlier_branch_has_a_pending_change(self):
        notion = page()
        go(notion)
        kpi_row = notion.children["dcc-callout"][1]["id"]
        last = notion.children[notion.children[notion.children[kpi_row][2]["id"]][0]["id"]]
        last[0]["type"], last[0]["paragraph"] = (
            "paragraph",
            {"rich_text": []},
        )
        notion.children["bills-callout"][1] = text_block(
            notion,
            "bills-status-old",
            "paragraph",
            "Updated 10:07 PM CT · 0 due · 7 bills due · 7 overdue · Bill Tracker",
        )
        mark = len(notion.log)
        with self.assertRaises(NotionError) as error:
            go(notion)
        self.assertIn("CARD_STRUCTURE_CHANGED", str(error.exception))
        self.assertEqual(writes(notion, mark), [])

    def test_a_tile_row_and_a_divider_inside_the_callout_are_left_exactly_as_they_are(self):
        """they are another writer's, so this card never reads them as its own, writes to them or deletes them."""
        notion = page()
        go(notion)

        def rich(text):
            return {"rich_text": [{"type": "text", "text": {"content": text}}]}

        notion.children["tile-row"] = [{"id": "tile-col", "type": "column", "has_children": True, "column": {}}]
        notion.children["tile-col"] = [
            {"id": "tile-callout", "type": "callout", "has_children": True, "callout": rich("")}
        ]
        notion.children["tile-callout"] = [
            {"id": "tile-n", "type": "heading_3", "has_children": False, "heading_3": rich("3")},
            {"id": "tile-l", "type": "paragraph", "has_children": False, "paragraph": rich("FYI")},
        ]
        kids = notion.children["dcc-callout"]
        kids.insert(2, {"id": "tile-row", "type": "column_list", "has_children": True, "column_list": {}})
        kids.insert(3, {"id": "tile-divider", "type": "divider", "has_children": False, "divider": {}})
        import copy

        keep = ("tile-row", "tile-col", "tile-callout")
        before = {k: copy.deepcopy(notion.children[k]) for k in keep}
        mark = len(notion.log)
        counts = go(notion)
        self.assertEqual(counts["status"], "fresh")
        self.assertEqual(writes(notion, mark), [])
        self.assertEqual([b["id"] for b in notion.children["dcc-callout"]][2:4], ["tile-row", "tile-divider"])
        self.assertEqual({k: notion.children[k] for k in keep}, before)

    def test_a_block_that_is_not_ours_or_a_changed_structure_stops_the_write(self):
        notion = page()
        notion.children["dcc-callout"].append(
            {"id": "extra-view", "type": "child_database", "has_children": False, "child_database": {}}
        )
        with self.assertRaises(NotionError) as error:
            go(notion)
        self.assertIn("CARD_NOT_OWNED", str(error.exception))
        self.assertEqual(writes(notion), [])
        notion = page()
        go(notion)
        kpi_row = notion.children["dcc-callout"][1]["id"]
        kpi = notion.children[notion.children[notion.children[kpi_row][0]["id"]][0]["id"]]
        first = kpi[0]
        first["type"], first["paragraph"] = (
            "paragraph",
            {"rich_text": []},
        )
        mark = len(notion.log)
        with self.assertRaises(NotionError) as error:
            go(notion)
        self.assertIn("CARD_STRUCTURE_CHANGED", str(error.exception))
        self.assertEqual(writes(notion, mark), [])

    def test_a_dry_run_and_a_missing_secret_write_nothing(self):
        notion = page()
        counts = go(notion, live=False)
        self.assertEqual(writes(notion), [])
        self.assertEqual(counts["status"], "fresh")
        self.assertEqual(card.run(0, True, environ={}, client=page())["status"], "not_configured")

    def test_one_unreadable_card_does_not_stop_the_others(self):
        notion = page()
        broken = notion.call

        def call(method, path, body=None):
            if path.startswith("/blocks/bills-callout/children"):
                raise NotionError("NOTION_HTTP_500")
            return broken(method, path, body)

        notion.call = call
        go(notion)
        areas = card.read_areas(notion, ENV)
        self.assertEqual(areas["Bills"], {"unreadable": True})
        self.assertIn("status", areas["Jira"])

    def test_nothing_readable_writes_nothing_and_says_why(self):
        notion = page()
        notion.call = lambda *a, **k: (_ for _ in ()).throw(NotionError("NOTION_HTTP_500"))
        with self.assertRaises(NotionError) as error:
            go(notion)
        self.assertEqual(str(error.exception), "DCC_NO_EVIDENCE")

    def test_another_cards_write_during_ours_no_longer_fails_the_run(self):
        """Jira's callout changing while the DCC card writes is another card doing its own job, not a violation."""
        notion = page(change_on="APPEND", change_region="jira-callout")
        go(notion)

    def test_a_write_into_another_cards_block_is_refused_before_it_is_sent(self):
        """mutation proof for the tree writer: a sync aimed at Jira's callout fails with the out-of-scope code and Jira's
        block stays as it was.
        """
        notion = page()
        foreign = notion.children["jira-callout"][0]["id"]
        before = notion.full_tree("jira-callout")

        def buggy_sync(client, *args, **kwargs):
            client.call(
                "PATCH",
                f"/blocks/{foreign}",
                {"heading_2": {"rich_text": [{"type": "text", "text": {"content": "overwritten"}}]}},
            )
            return 0

        with mock.patch.object(report_region, "_sync", buggy_sync):
            with self.assertRaises(NotionError) as error:
                go(notion)
        self.assertIn("WRITE_OUT_OF_SCOPE", str(error.exception))
        self.assertEqual(notion.full_tree("jira-callout"), before)

    def test_a_wrong_target_is_refused_before_any_write(self):
        notion = page()
        with self.assertRaises(NotionError) as error:
            go(notion, env={"DCC_CARD_BLOCK_ID": "jira-callout"})
        self.assertIn("NOT_OWNED", str(error.exception))
        self.assertEqual(writes(notion), [])

    def test_the_region_has_one_owner_and_the_card_is_a_stage(self):
        self.assertEqual(router.OWNERS[router.DCC_REGION], card.MODULE)
        from lifeos import run as entry

        self.assertEqual(entry.STAGES["dcc-card"].target, ("lifeos.dcc.card", "run"))
