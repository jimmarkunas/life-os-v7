"""Notion grooming scanner: synthetic fixtures only; no real page ids, titles or text."""

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from datetime import datetime, timezone

from lifeos.platform.inbox import agent_inbox
from lifeos.platform.notion import notion_credential_audit as audit, notion_grooming as g

NOW = datetime(2026, 12, 3, 15, 0, tzinfo=timezone.utc)  # 9:00 AM CT
SECRET = "ghp_" + "A" * 30


def pid(n):
    return f"{n:032x}"


def page(n, chars=100, **extra):
    rec = {
        "edited": "2026-12-01T00:00:00.000Z",
        "ok": True,
        "findings": [],
        "children": [],
        "parent": ["page_id", pid(999)],
        "created": "2025-01-01T00:00:00.000Z",
        "blocks": 3,
        "chars": chars,
        "chars_v": audit.CHARS_VERSION,
        "depth": 1,
        "trashed": False,
        "archived": False,
        "title_key": f"t{n:015d}",
        "links": [],
    }
    rec.update(extra)
    return rec


def manifest(*pages, gaps=()):
    return {"pages": {pid(n): rec for n, rec in pages}, "data_sources": {}, "gaps": list(gaps)}


def kinds(flags):
    return sorted((f.check, int(f.page, 16)) for f in flags)


class ChecksTest(unittest.TestCase):
    def test_each_check_flags_only_what_is_wrong(self):
        m = manifest(
            (1, page(1)),
            (2, page(2, chars=25_000)),
            (3, page(3, chars=40_000)),
            (4, page(4, chars=150_000)),
            (5, page(5, findings=[["blocks[0].paragraph", "token"], ["title", "password"]])),
            (6, page(6, ok=False)),
            (7, page(7, links=[pid(8)])),
            (8, page(8, trashed=True)),
            (9, page(9, title_key="same")),
            (10, page(10, title_key="same")),
            (11, page(11, title_key="")),
            (12, page(12, title_key="same", parent=["data_source_id", pid(500)])),
            gaps=[["data_source_rows_incomplete", pid(500)]],
        )
        flags, coverage = g.evaluate(m, NOW)
        assert kinds(flags) == sorted(
            [
                ("size_review", 2),
                ("size_remediation", 3),
                ("size_critical", 4),
                ("credential", 5),
                ("read_incomplete", 6),
                ("broken_link", 7),
                ("duplicate_title", 9),
                ("duplicate_title", 10),
                ("untitled", 11),
                ("read_incomplete", 500),
            ]
        )
        assert [f.detail for f in flags if f.check == "credential"] == ["password, token"]
        assert flags[0].check == "credential"  # most serious first
        assert coverage["live_pages_checked"] == 11 and coverage["trashed_or_archived_pages"] == 1
        assert coverage["llm_tokens"] == 0 and "full_width" in coverage["not_checked"]
        assert coverage["stale_check"].startswith("off")

    def test_stale_candidates_only_under_a_freshness_policy(self):
        m = manifest(
            (1, page(1, edited="2026-01-01T00:00:00.000Z")),
            (2, page(2, edited="2026-01-01T00:00:00.000Z", parent=["page_id", pid(77)])),
        )
        assert not [f for f in g.evaluate(m, NOW)[0] if f.check == "stale_candidate"]
        flags, coverage = g.evaluate(m, NOW, {"freshness": {pid(77): 90}})
        assert [(f.check, int(f.page, 16)) for f in flags if f.check == "stale_candidate"] == [("stale_candidate", 2)]
        assert coverage["stale_check"] == "on"

    def test_old_manifest_records_without_title_fingerprint_are_counted_not_flagged(self):
        rec = page(1)
        rec.pop("title_key")
        flags, coverage = g.evaluate(manifest((1, rec)), NOW)
        assert flags == [] and coverage["pages_without_title_fingerprint"] == 1

    def test_numbered_section_pages_are_not_duplicate_titles(self):
        for name in ("01 — Section", "02 — Transcript section", "R1 section 01", "R1 section 01 — intact original"):
            assert audit.title_key(name) == "section", name
        assert audit.title_key("Section notes") not in ("section", "")
        old = audit.title_digest("01 — section01 — section")  # saved when titles were read twice over
        m = manifest(
            (1, page(1, title_key="section", parent=["page_id", pid(70)])),
            (2, page(2, title_key="section", parent=["page_id", pid(71)])),
            (3, page(3, title_key=old, parent=["page_id", pid(72)])),
            (4, page(4, title_key=old, parent=["page_id", pid(73)])),
            (5, page(5, title_key="real")),
            (6, page(6, title_key="real")),
        )
        flags, coverage = g.evaluate(m, NOW)
        assert kinds(flags) == [("duplicate_title", 5), ("duplicate_title", 6)]
        assert coverage["numbered_section_pages_not_compared"] == 4

    def test_split_piece_names_are_not_duplicate_titles(self):
        for name in (
            "03 — Requirement section",
            "01 — Interview transcript — paragraphs 1–103",
            "02 — Rules — source sections 20–37",
            "01 — Archived jobs backlog · rows 1–31",
            "Continuation 02",
            "Section 04 — Prayers V — Part 01",
            "Organization receipt",
            "Supporting reference — continued",
        ):
            assert audit.title_key(name) == "section", name
        for name in ("Life", "Employment", "Psalm 43", "01 — Candidate market identity", "Interview notes"):
            assert audit.title_key(name) not in ("section", ""), name

    def test_stale_duplicate_candidates_are_re_read_once(self):
        titles = {pid(1): "Continuation 02", pid(2): "Continuation 02", pid(3): "Weekly plan", pid(4): "Weekly plan"}

        class Reader:
            reads = []

            def get_page(self, page_id):
                self.reads.append(page_id)
                return {"properties": {"Name": {"type": "title", "title": [{"plain_text": titles[page_id]}]}}}

        m = manifest(
            (1, page(1, title_key="old1")),
            (2, page(2, title_key="old1")),
            (3, page(3, title_key=audit.title_key("Weekly plan"), title_v=audit.TITLE_VERSION)),
            (4, page(4, title_key=audit.title_key("Weekly plan"), title_v=audit.TITLE_VERSION)),
        )
        reader = Reader()
        fresh = g.refresh_duplicate_titles(m, reader, NOW)
        assert sorted(reader.reads) == [pid(1), pid(2)]  # current fingerprints are not read again
        assert set(fresh) == {pid(1), pid(2)} and m["pages"][pid(1)]["title_key"] == "section"
        assert kinds(g.evaluate(m, NOW)[0]) == [("duplicate_title", 3), ("duplicate_title", 4)]

    def test_standalone_pages_without_a_title_fingerprint_are_read_then_compared(self):
        titles = {pid(5): "Trip notes", pid(6): "Trip notes"}

        class Reader:
            reads = []

            def get_page(self, page_id):
                self.reads.append(page_id)
                return {"properties": {"Name": {"type": "title", "title": [{"plain_text": titles[page_id]}]}}}

        def untitled(n, **extra):
            rec = page(n, **extra)
            del rec["title_key"]
            return rec

        m = manifest(
            (5, untitled(5)),
            (6, untitled(6)),
            (7, untitled(7, parent=["data_source_id", pid(900)])),  # a database row: titles repeat by design
            (8, untitled(8, parent=["page_id", pid(60)])),  # under a protected root: never judged
            (9, untitled(9, trashed=True)),
        )
        policy = {"protected": {pid(60): "archive"}}
        flags, coverage = g.evaluate(m, NOW, policy)
        assert kinds(flags) == [] and coverage["standalone_pages_not_compared_for_duplicates"] == 2
        reader = Reader()
        fresh = g.refresh_duplicate_titles(m, reader, NOW, policy)
        assert sorted(reader.reads) == [pid(5), pid(6)] and set(fresh) == {pid(5), pid(6)}
        flags, coverage = g.evaluate(m, NOW, policy)
        assert kinds(flags) == [("duplicate_title", 5), ("duplicate_title", 6)]
        assert coverage["standalone_pages_not_compared_for_duplicates"] == 0

    def test_only_same_name_siblings_are_duplicates(self):
        same = audit.title_key("Graphics")
        m = manifest(
            (1, page(1, title_key=same, parent=["page_id", pid(100)])),
            (2, page(2, title_key=same, parent=["page_id", pid(200)])),  # same name, another project: by design
            (3, page(3, title_key=same, parent=["page_id", pid(300)])),
            (4, page(4, title_key=same, parent=["page_id", pid(300)])),  # side by side: a real duplicate
        )
        assert kinds(g.evaluate(m, NOW)[0]) == [("duplicate_title", 3), ("duplicate_title", 4)]

    def test_a_page_inside_a_block_inherits_protection_through_its_page(self):
        class Blocks:
            reads = 0

            def call(self, method, path, body=None):
                self.reads += 1
                return {
                    f"/blocks/{pid(80)}": {"parent": {"type": "block_id", "block_id": pid(81)}},
                    f"/blocks/{pid(81)}": {"parent": {"type": "page_id", "page_id": pid(70)}},
                }[path]

        m = manifest(
            (70, page(70, parent=["page_id", pid(60)])),
            (1, page(1, chars=150_000, parent=["block_id", pid(80)])),
            (2, page(2, chars=150_000, parent=["block_id", pid(80)])),
        )
        assert (
            len([f for f in g.evaluate(m, NOW, {"protected": {pid(60): "archive"}})[0] if f.check == "size_critical"])
            == 2
        )
        reader = Blocks()
        found = g.resolve_block_parents(m, reader)
        assert found == {pid(1): pid(70), pid(2): pid(70)} and reader.reads == 2  # the second page reuses the walk
        flags, coverage = g.evaluate(m, NOW, {"protected": {pid(60): "archive"}})
        assert flags == [] and coverage["protected_pages_skipped"] == 3
        assert g.resolve_block_parents(m, reader) == {}  # resolved once

    def test_creative_chapters_are_never_size_flagged_but_still_checked_for_credentials(self):
        m = manifest(
            (90, page(90, parent=["workspace", ""])),
            (1, page(1, chars=60_000, parent=["page_id", pid(90)])),
            (2, page(2, chars=60_000, parent=["page_id", pid(1)], findings=[["blocks[0].paragraph", "password"]])),
            (3, page(3, chars=60_000)),
        )
        flags, coverage = g.evaluate(m, NOW, {"creative": {pid(90): "Writing"}})
        assert kinds(flags) == [("credential", 2), ("size_remediation", 3)]
        assert coverage["creative_pages_not_size_checked"] == 3

    def test_review_band_is_counted_but_not_queued(self):
        m = manifest((1, page(1, chars=25_000)), (2, page(2, chars=40_000)))
        code, out = g.run(m, [], False, {}, now=NOW)
        assert code == 0 and out["rows_today"] == 1 and out["flags_open"] == 1
        assert out["by_check"] == {"size_review": 1, "size_remediation": 1}
        assert out["counted_not_queued"] == {"size_review": 1}

    def test_job_board_ids_and_notion_file_links_are_not_tokens(self):
        assert audit.scan_text("Apply: https://job-boards.greenhouse.io/acme/jobs?for=acme&token=7712345", "url") == []
        signed = (
            "https://prod-files-secure.s3.us-west-2.amazonaws.com/a/b.png?X-Amz-Expires=3600&X-Amz-Security-Token="
            + "Q" * 40
        )
        assert audit.scan_text(signed, "embed") == []
        assert [d.category for d in audit.scan_text("token=" + "Zx9" * 10, "p")] == [
            "token"
        ]  # a real value still counts
        assert audit.scan_text("https://example.com/?token=" + "Zx9" * 10, "url") != []

    def test_accepted_checks_are_skipped_per_page_and_counted(self):
        m = manifest((1, page(1, chars=40_000, findings=[["blocks[0].embed", "token"]])), (2, page(2, chars=40_000)))
        policy = {"accepted": {pid(1): {"credential": "Notion file link", "size_remediation": "saved article"}}}
        flags, coverage = g.evaluate(m, NOW, policy)
        assert kinds(flags) == [("size_remediation", 2)] and coverage["accepted_flags_skipped"] == 2

    def test_page_title_reads_each_piece_once(self):
        piece = {"type": "text", "plain_text": "Weekly plan", "text": {"content": "Weekly plan"}}
        assert audit.page_title({"properties": {"Name": {"type": "title", "title": [piece]}}}) == "Weekly plan"
        assert audit.page_title({"title": [{"text": {"content": "Db"}}]}) == "Db"
        assert audit.page_title({"properties": {}}) == "[title unavailable]"


class Inbox:
    """A fake Agent Inbox data source: one row per key, as agent_inbox.send keeps it."""

    def __init__(self):
        self.rows, self.calls = {}, []

    def call_once(self, method, path, body=None, **_):
        self.calls.append((method, path))
        if method == "POST" and path == "/pages":
            key = body["properties"]["Key"]["rich_text"][0]["text"]["content"]
            self.rows[key] = body
            return {"id": f"{len(self.rows):032x}"}
        return {}

    call = call_once


def deliver_spy(case, inbox):
    sent = []

    def deliver(item, client, now=None, details_max=None):
        agent_inbox.normalize(item, now, details_max)  # the real checks: no secret, no personal data, valid key
        sent.append(item)
        created = item["key"] not in inbox.rows
        inbox.rows[item["key"]] = item
        return {"ok": True, "created" if created else "updated": 1}

    patcher = mock.patch.object(g.inbox_send, "deliver", deliver)
    patcher.start()
    case.addCleanup(patcher.stop)
    return sent


class InboxRunTest(unittest.TestCase):
    def test_live_run_writes_once_per_day_and_never_repeats_a_flag(self):
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        inbox = Inbox()
        sent = deliver_spy(self, inbox)
        env = {"NOTION_GROOMING_STATE": str(tmp_path / "groom.json")}
        m = manifest((1, page(1, chars=40_000)), (2, page(2, findings=[["title", "token"]])))
        code, first = g.run(m, [], True, env, now=NOW, writer=inbox)
        assert code == 0 and first["written"] == "created" and first["rows_today"] == 2 and first["urgency"] == "Today"
        # restart the same day: same key, same rows, an update not a second item
        code, again = g.run(m, [], True, env, now=NOW, writer=inbox)
        assert again["written"] == "updated" and again["rows_today"] == 2 and len(inbox.rows) == 1
        # next day nothing new: no item at all (no routine noise)
        code, next_day = g.run(m, [], True, env, now=NOW.replace(day=4), writer=inbox)
        assert next_day["written"] == "nothing_new" and len(sent) == 2
        # a new problem the day after is the only row
        m["pages"][pid(3)] = page(3, chars=31_000)
        code, later = g.run(m, [], True, env, now=NOW.replace(day=5), writer=inbox)
        assert later["rows_today"] == 1 and later["urgency"] == "This week" and len(inbox.rows) == 2
        state = json.loads((tmp_path / "groom.json").read_text())
        assert set(state) == {"shown", "last_run"} and len(state["shown"]) == 3

    def test_backlog_drips_twenty_nine_rows_a_day(self):
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        inbox = Inbox()
        deliver_spy(self, inbox)
        env = {"NOTION_GROOMING_STATE": str(tmp_path / "groom.json")}
        m = manifest(*[(n, page(n, chars=40_000)) for n in range(1, 46)])
        _, day1 = g.run(m, [], True, env, now=NOW, writer=inbox)
        _, day2 = g.run(m, [], True, env, now=NOW.replace(day=4), writer=inbox)
        assert (day1["rows_today"], day1["waiting"], day2["rows_today"], day2["waiting"]) == (29, 16, 16, 0)

    def test_incomplete_scan_fails_closed_without_writing(self):
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        inbox = Inbox()
        sent = deliver_spy(self, inbox)
        env = {"NOTION_GROOMING_STATE": str(tmp_path / "groom.json")}
        code, out = g.run(
            manifest((1, page(1, chars=40_000))), ["search_results_incomplete_unverified"], True, env, now=NOW
        )
        assert code == 2 and out["written"] == "refused" and sent == [] and not (tmp_path / "groom.json").exists()

    def test_refused_delivery_keeps_state_so_the_rerun_shows_the_same_rows(self):
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            mock.patch.object(g.inbox_send, "deliver", lambda *a, **k: {"ok": False, "reason": "notion_timeout"})
        )
        env = {"NOTION_GROOMING_STATE": str(tmp_path / "groom.json")}
        code, out = g.run(manifest((1, page(1, chars=40_000))), [], True, env, now=NOW, writer=Inbox())
        assert code == 2 and out["reason"] == "notion_timeout" and not (tmp_path / "groom.json").exists()

    def test_dry_run_writes_nothing_and_preview_holds_no_secret(self):
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        env = {"NOTION_GROOMING_STATE": str(tmp_path / "groom.json")}
        m = manifest((1, page(1, findings=[["blocks[0]", "token"]])))

        class Reader:
            def get_page(self, page_id):
                return {"properties": {"Name": {"type": "title", "title": [{"plain_text": f"keys {SECRET}"}]}}}

        code, out = g.run(m, [], False, env, now=NOW, reader=Reader())
        assert code == 0 and out["written"] == "dry_run" and not (tmp_path / "groom.json").exists()
        assert (
            SECRET not in json.dumps(out) and "page 00000000" in out["preview"]
        )  # a credential-shaped title is never shown
        agent_inbox.normalize({"from": g.SENDER, "subject": "x", "details": out["preview"]}, NOW, g.DETAILS_MAX)

    def test_item_body_renders_a_linked_table(self):
        rows = [g.Flag(pid(1), "size_remediation", "40,000")]
        subject, key, urgency, details = g.render(rows, 0, 1, NOW, {pid(1): "Runbook"})
        assert key == "notion-grooming-2026-12-03" and subject == "Notion grooming Thu Dec 3"
        blocks = agent_inbox.body_blocks(details)
        assert [b["type"] for b in blocks] == ["callout", "table", "heading_2", "paragraph"]
        cell = blocks[1]["table"]["children"][1]["table_row"]["cells"][0][0]
        assert cell["text"] == {"content": "Runbook", "link": {"url": f"https://www.notion.so/{pid(1)}"}}

    def test_cli_judges_a_manifest_file_with_zero_notion_calls(self):
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = tmp_path / "manifest.json"
        path.write_text(json.dumps(manifest((1, page(1, chars=120_000)))))
        out = io.StringIO()
        code = g.main(["--manifest", str(path)], {"NOTION_GROOMING_STATE": str(tmp_path / "s.json")}, out)
        summary = json.loads(out.getvalue())
        assert code == 0 and summary["written"] == "dry_run" and summary["by_check"] == {"size_critical": 1}

    def test_cli_without_state_or_manifest_fails_closed(self):
        out = io.StringIO()
        assert g.main([], {"NOTION_API_TOKEN": "x"}, out) == 2
        assert json.loads(out.getvalue())["written"] == "nothing"

    def test_audit_records_title_fingerprint_and_page_links(self):
        assert audit.title_key("  Weekly  Plan ") == audit.title_key("weekly plan") != ""
        assert audit.title_key("") == "" and audit.title_key(f"token: {SECRET}") == "withheld"
        block = {
            "type": "paragraph",
            "paragraph": {
                "rich_text": [
                    {
                        "type": "mention",
                        "mention": {"type": "page", "page": {"id": "0" * 8 + "-0000-0000-0000-" + "0" * 11 + "1"}},
                    }
                ]
            },
        }
        link = {"type": "link_to_page", "link_to_page": {"type": "page_id", "page_id": pid(2)}}
        assert audit.page_links(block) == [pid(1)] and audit.page_links(link) == [pid(2)]


class Workspace:
    """A fake Notion: search honours the newest-first sort, row queries honour the edited-since filter."""

    def __init__(self, pages, trash=None):
        self.pages, self.trash, self.calls, self.block_reads, self.searches = pages, trash or {}, 0, [], []

    def call(self, method, path, body=None):
        self.calls += 1
        if path == "/search":
            self.searches.append(body)
            if body["filter"]["value"] != "page":
                return {"results": [], "has_more": False, "next_cursor": None}
            trashed = bool(body["filter"].get("in_trash"))
            found = [
                {
                    "id": i,
                    "last_edited_time": t,
                    "properties": {},
                    "in_trash": trashed,
                    "parent": {"type": "page_id", "page_id": pid(999)},
                }
                for i, t in (self.trash if trashed else self.pages).items()
            ]
            if body.get("sort"):
                found.sort(key=lambda p: p["last_edited_time"], reverse=True)
            return {"results": found, "has_more": False, "next_cursor": None}
        self.block_reads.append(path)
        return {"results": [], "has_more": False, "next_cursor": None}

    call_once = call

    def get_page(self, page_id):
        raise AssertionError("not needed")


class IncrementalScanTest(unittest.TestCase):
    def test_incremental_scan_reads_only_edits_since_the_checkpoint_and_keeps_the_rest(self):
        old = {
            "edited": "2026-11-30T00:00:00.000Z",
            "ok": True,
            "findings": [],
            "children": [pid(9)],
            "chars": 50_000,
            "chars_v": audit.CHARS_VERSION,
            "links_v": audit.LINKS_VERSION,
        }
        state = {"pages": {pid(1): dict(old), pid(2): dict(old)}, "checkpoint": "2026-12-01T00:00:00.000Z"}
        notion = Workspace(
            {pid(1): "2026-11-30T00:00:00.000Z", pid(2): "2026-12-02T00:00:00.000Z", pid(3): "2026-12-02T01:00:00.000Z"}
        )
        report = audit.audit_workspace(notion, state=state, incremental=True)
        assert notion.searches[0]["sort"] == {"direction": "descending", "timestamp": "last_edited_time"}
        assert len(notion.block_reads) == 2  # page 2 (edited) and page 3 (new); page 1 and its child are not read
        assert set(report.manifest["pages"]) == {pid(1), pid(2), pid(3)}
        assert report.manifest["pages"][pid(1)]["chars"] == 50_000 and report.manifest["pages"][pid(2)]["chars"] == 0
        assert state["checkpoint"] > "2026-12-03" and set(state["pages"]) == {pid(1), pid(2), pid(3)}

    def test_a_page_trashed_since_the_checkpoint_is_seen_though_its_edit_time_is_old(self):
        old = {"edited": "2026-11-30T00:00:00.000Z", "ok": True, "findings": [], "children": [], "chars": 10}
        old["links_v"] = audit.LINKS_VERSION
        state = {"pages": {pid(1): dict(old), pid(2): dict(old)}, "checkpoint": "2026-12-01T00:00:00.000Z"}
        notion = Workspace({pid(1): "2026-11-30T00:00:00.000Z"}, trash={pid(2): "2026-11-30T00:00:00.000Z"})
        report = audit.audit_workspace(notion, state=state, incremental=True)
        assert [
            b.get("sort") for b in notion.searches if b["filter"].get("in_trash") and b["filter"]["value"] == "page"
        ] == [None]
        assert report.manifest["pages"][pid(2)]["trashed"] is True and not report.manifest["pages"][pid(1)].get(
            "trashed"
        )
        assert notion.block_reads == []  # a trashed page is listed, never read

    def test_a_trashed_data_source_is_listed_but_its_rows_are_not_queried(self):
        source = {
            "object": "data_source",
            "id": pid(40),
            "in_trash": True,
            "title": [],
            "parent": {"type": "database_id", "database_id": pid(41)},
        }

        class Trashy(Workspace):
            def call(self, method, path, body=None):
                if path == "/search" and body["filter"]["value"] == "data_source" and body["filter"].get("in_trash"):
                    self.calls += 1
                    return {"results": [source], "has_more": False, "next_cursor": None}
                return super().call(method, path, body)

            call_once = call

            def query_data_source(self, source_id, body):
                raise AssertionError("a trashed source is never queried")

        state = {"pages": {}, "checkpoint": "2026-12-01T00:00:00.000Z"}
        report = audit.audit_workspace(Trashy({}), state=state, incremental=True)
        assert report.manifest["gaps"] == [] and report.manifest["data_sources"][pid(40)]["trashed"] is True

    def test_a_page_that_failed_last_time_is_read_again_though_not_edited(self):
        old = {"edited": "2026-11-30T00:00:00.000Z", "ok": False, "findings": [], "children": [], "chars": 0}
        state = {
            "pages": {pid(1): dict(old), pid(2): {**old, "trashed": True}},
            "checkpoint": "2026-12-01T00:00:00.000Z",
        }

        class Retry(Workspace):
            def get_page(self, page_id):
                return {
                    "id": page_id,
                    "last_edited_time": old["edited"],
                    "properties": {},
                    "parent": {"type": "workspace"},
                }

        notion = Retry({})
        report = audit.audit_workspace(notion, state=state, incremental=True)
        assert report.manifest["pages"][pid(1)]["ok"] is True and len(notion.block_reads) == 1  # the trashed one is not
        assert state["pages"][pid(1)]["ok"] is True

    def test_a_data_source_search_skips_keeps_its_record_so_its_rows_stay_protected(self):
        kept = {"parent": ["database_id", pid(50)], "rows": 3, "ok": True}
        row = {**page(1, chars=150_000), "parent": ["data_source_id", pid(51)]}
        state = {"pages": {pid(1): row}, "data_sources": {pid(51): kept}, "checkpoint": "2026-12-01T00:00:00.000Z"}
        report = audit.audit_workspace(Workspace({}), state=state, incremental=True)
        assert report.manifest["data_sources"][pid(51)] == kept and state["data_sources"][pid(51)] == kept
        flags, coverage = g.evaluate(report.manifest, NOW, {"protected": {pid(50): "ledger"}})
        assert flags == [] and coverage["protected_pages_skipped"] == 1

    def test_characters_are_counted_once_and_old_counts_are_halved(self):
        piece = {"type": "text", "text": {"content": "Hello world", "link": {"url": "https://x.example/a"}}}
        block = {"type": "paragraph", "paragraph": {"rich_text": [{**piece, "plain_text": "Hello world"}]}}
        assert audit.char_count(block, "blocks") == 11
        old = page(1, chars=50_000)
        old.pop("chars_v")
        flags, _ = g.evaluate(manifest((1, old)), NOW)
        assert [f.check for f in flags] == ["size_review"]  # 25k once halved, not 50k

    def test_a_split_pages_manifest_is_not_content(self):
        text = '{"schema": "reconstruction/v1", "segments": []}' + " " * 5000
        manifest = {
            "type": "code",
            "code": {"rich_text": [{"plain_text": text, "text": {"content": text}}], "language": "json"},
        }
        sample = {"type": "code", "code": {"rich_text": [{"plain_text": "x = 1", "text": {"content": "x = 1"}}]}}
        assert audit.char_count(manifest, "blocks") == 0 and audit.char_count(sample, "blocks") == 5
        assert audit.remeasure({"chars_v": 2, "chars": 25_000}) and not audit.remeasure({"chars_v": 2, "chars": 9_000})

    def test_a_large_page_counted_the_old_way_is_read_again_once(self):
        old = {"edited": "2026-11-30T00:00:00.000Z", "ok": True, "findings": [], "children": []}
        old["links_v"] = audit.LINKS_VERSION
        state = {
            "pages": {pid(1): {**old, "chars": 80_000}, pid(2): {**old, "chars": 9_000}},
            "checkpoint": "2026-12-01T00:00:00.000Z",
        }

        class Again(Workspace):
            def get_page(self, page_id):
                return {
                    "id": page_id,
                    "last_edited_time": old["edited"],
                    "properties": {},
                    "parent": {"type": "workspace"},
                }

        notion = Again({})
        report = audit.audit_workspace(notion, state=state, incremental=True)
        assert len(notion.block_reads) == 1 and report.manifest["pages"][pid(1)]["chars_v"] == audit.CHARS_VERSION
        assert "chars_v" not in report.manifest["pages"][pid(2)]  # small: kept, and halved when judged

    def test_unchanged_pages_without_the_link_marker_are_read_again_a_few_per_run(self):
        edited = "2026-11-30T00:00:00.000Z"
        old = {"edited": edited, "ok": True, "findings": [], "children": []}
        state = {
            "pages": {
                pid(1): dict(old),
                pid(2): dict(old),
                pid(3): {**old, "links_v": audit.LINKS_VERSION},
                pid(4): {**old, "trashed": True},
            },
            "checkpoint": "2026-12-01T00:00:00.000Z",
        }

        class Again(Workspace):
            def get_page(self, page_id):
                return {"id": page_id, "last_edited_time": edited, "properties": {}, "parent": {"type": "workspace"}}

        def night(max_calls=0):
            notion = Again({})
            audit.audit_workspace(notion, state=state, incremental=True, max_calls=max_calls)
            return notion.block_reads

        self.enterContext(mock.patch.object(audit, "LINKS_FILL_PER_RUN", 1))
        assert night(max_calls=6) == []  # the run has used half its calls on search: the fill waits
        assert state["checkpoint"] > "2026-12-03" and "links_v" not in state["pages"][pid(1)]
        assert len(night()) == 1 and state["pages"][pid(1)]["links_v"] == audit.LINKS_VERSION
        assert len(night()) == 1 and state["pages"][pid(2)]["links_v"] == audit.LINKS_VERSION
        assert (
            night() == [] and "links_v" not in state["pages"][pid(4)]
        )  # all live pages have it; trashed is never read

    def test_a_fill_page_not_read_completely_keeps_its_old_record_without_the_marker(self):
        edited = "2026-11-30T00:00:00.000Z"
        old = {"edited": edited, "ok": True, "findings": [["blocks[0]", "token"]], "children": [], "links": [pid(7)]}
        state = {"pages": {pid(1): dict(old)}, "checkpoint": "2026-12-01T00:00:00.000Z"}

        class Broken(Workspace):
            def get_page(self, page_id):
                return {"id": page_id, "last_edited_time": edited, "properties": {}, "parent": {"type": "workspace"}}

            def call(self, method, path, body=None):
                if path.startswith("/blocks/"):
                    raise RuntimeError("block read failed")
                return super().call(method, path, body)

            call_once = call

        report = audit.audit_workspace(Broken({}), state=state, incremental=True)
        kept = report.manifest["pages"][pid(1)]
        assert "links_v" not in kept and kept["findings"] == old["findings"] and kept["links"] == [pid(7)]
        assert kept["fill_tries"] == 1 and [f.category for f in report.findings] == ["token"]
        assert audit.links_fill({pid(0): {**old, "fill_tries": 1}, pid(9): dict(old)}) == {pid(0), pid(9)}
        with mock.patch.object(audit, "LINKS_FILL_PER_RUN", 1):  # a page that keeps failing moves behind the others
            assert audit.links_fill({pid(0): {**old, "fill_tries": 1}, pid(9): dict(old)}) == {pid(9)}

    def test_the_fill_checks_the_room_before_each_page_so_the_run_still_saves(self):
        edited = "2026-11-30T00:00:00.000Z"
        old = {"edited": edited, "ok": True, "findings": [], "children": []}
        state = {"pages": {pid(n): dict(old) for n in range(1, 21)}, "checkpoint": "2026-12-01T00:00:00.000Z"}

        class Counted(Workspace):
            def get_page(self, page_id):
                self.calls += 1
                return {"id": page_id, "last_edited_time": edited, "properties": {}, "parent": {"type": "workspace"}}

        notion = Counted({})
        report = audit.audit_workspace(notion, state=state, incremental=True, max_calls=20)
        assert "budget_exceeded_unverified" not in report.coverage.unverified and notion.calls <= 12
        assert state["checkpoint"] > "2026-12-03" and len(state["pages"]) == 20  # the run saved
        filled = [k for k, v in state["pages"].items() if v.get("links_v") == audit.LINKS_VERSION]
        assert 0 < len(filled) < 20  # the rest keep their old record for the next night

    def test_first_incremental_run_starts_from_the_newest_saved_edit(self):
        state = {
            "pages": {pid(1): {"edited": "2026-12-01T03:51:00.000Z"}, pid(2): {"edited": "2026-11-01T00:00:00.000Z"}}
        }
        assert audit.checkpoint_of(state) == "2026-12-01T02:51:00.000Z"
        assert audit.checkpoint_of({"pages": {}}) == ""

    def test_over_budget_scan_keeps_the_old_state_and_writes_nothing(self):
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        state = {
            "pages": {pid(1): {"edited": "2026-11-30T00:00:00.000Z", "ok": True}},
            "checkpoint": "2026-12-01T00:00:00.000Z",
        }
        before = json.dumps(state, sort_keys=True)
        notion = Workspace({pid(n): "2026-12-02T00:00:00.000Z" for n in range(2, 6)})
        notion.calls = 10
        report = audit.audit_workspace(notion, state=state, incremental=True, max_calls=5)
        assert (
            "budget_exceeded_unverified" in report.coverage.unverified and json.dumps(state, sort_keys=True) == before
        )
        sent = deliver_spy(self, Inbox())
        code, out = g.run(
            report.manifest, report.coverage.unverified, True, {"NOTION_GROOMING_STATE": str(tmp_path / "s")}, now=NOW
        )
        assert code == 2 and out["written"] == "refused" and sent == []

    def test_protected_pages_and_descendants_are_judged_only_for_credentials(self):
        m = manifest(
            (1, page(1, chars=150_000)),
            (2, page(2, chars=150_000, parent=["page_id", pid(1)], findings=[["title", "token"]])),
            (3, page(3, chars=150_000)),
        )
        m["pages"][pid(4)] = page(4, chars=150_000, parent=["data_source_id", pid(70)])  # a row of a protected database
        m["data_sources"][pid(70)] = {"parent": ["database_id", pid(71)], "rows": 1, "ok": True}
        flags, coverage = g.evaluate(m, NOW, {"protected": {pid(1): "historical original", pid(71): "job ledger"}})
        assert kinds(flags) == [("credential", 2), ("size_critical", 3)]
        assert coverage["protected_pages_skipped"] == 3
