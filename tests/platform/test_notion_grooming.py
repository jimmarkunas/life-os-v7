"""Notion grooming scanner: synthetic fixtures only; no real page ids, titles or text."""

import io
import json
from datetime import datetime, timezone

from lifeos.platform import agent_inbox, notion_credential_audit as audit, notion_grooming as g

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


def test_each_check_flags_only_what_is_wrong():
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


def test_stale_candidates_only_under_a_freshness_policy():
    m = manifest(
        (1, page(1, edited="2026-01-01T00:00:00.000Z")),
        (2, page(2, edited="2026-01-01T00:00:00.000Z", parent=["page_id", pid(77)])),
    )
    assert not [f for f in g.evaluate(m, NOW)[0] if f.check == "stale_candidate"]
    flags, coverage = g.evaluate(m, NOW, {"freshness": {pid(77): 90}})
    assert [(f.check, int(f.page, 16)) for f in flags if f.check == "stale_candidate"] == [("stale_candidate", 2)]
    assert coverage["stale_check"] == "on"


def test_old_manifest_records_without_title_fingerprint_are_counted_not_flagged():
    rec = page(1)
    rec.pop("title_key")
    flags, coverage = g.evaluate(manifest((1, rec)), NOW)
    assert flags == [] and coverage["pages_without_title_fingerprint"] == 1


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


def deliver_spy(monkeypatch, inbox):
    sent = []

    def deliver(item, client, now=None, details_max=None):
        agent_inbox.normalize(item, now, details_max)  # the real checks: no secret, no personal data, valid key
        sent.append(item)
        created = item["key"] not in inbox.rows
        inbox.rows[item["key"]] = item
        return {"ok": True, "created" if created else "updated": 1}

    monkeypatch.setattr(g.inbox_send, "deliver", deliver)
    return sent


def test_live_run_writes_once_per_day_and_never_repeats_a_flag(tmp_path, monkeypatch):
    inbox = Inbox()
    sent = deliver_spy(monkeypatch, inbox)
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


def test_backlog_drips_twenty_nine_rows_a_day(tmp_path, monkeypatch):
    inbox = Inbox()
    deliver_spy(monkeypatch, inbox)
    env = {"NOTION_GROOMING_STATE": str(tmp_path / "groom.json")}
    m = manifest(*[(n, page(n, chars=25_000)) for n in range(1, 46)])
    _, day1 = g.run(m, [], True, env, now=NOW, writer=inbox)
    _, day2 = g.run(m, [], True, env, now=NOW.replace(day=4), writer=inbox)
    assert (day1["rows_today"], day1["waiting"], day2["rows_today"], day2["waiting"]) == (29, 16, 16, 0)


def test_incomplete_scan_fails_closed_without_writing(tmp_path, monkeypatch):
    inbox = Inbox()
    sent = deliver_spy(monkeypatch, inbox)
    env = {"NOTION_GROOMING_STATE": str(tmp_path / "groom.json")}
    code, out = g.run(
        manifest((1, page(1, chars=40_000))), ["search_results_incomplete_unverified"], True, env, now=NOW
    )
    assert code == 2 and out["written"] == "refused" and sent == [] and not (tmp_path / "groom.json").exists()


def test_refused_delivery_keeps_state_so_the_rerun_shows_the_same_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(g.inbox_send, "deliver", lambda *a, **k: {"ok": False, "reason": "notion_timeout"})
    env = {"NOTION_GROOMING_STATE": str(tmp_path / "groom.json")}
    code, out = g.run(manifest((1, page(1, chars=40_000))), [], True, env, now=NOW, writer=Inbox())
    assert code == 2 and out["reason"] == "notion_timeout" and not (tmp_path / "groom.json").exists()


def test_dry_run_writes_nothing_and_preview_holds_no_secret(tmp_path):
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


def test_item_body_renders_a_linked_table():
    rows = [g.Flag(pid(1), "size_remediation", "40,000")]
    subject, key, urgency, details = g.render(rows, 0, 1, NOW, {pid(1): "Runbook"})
    assert key == "notion-grooming-2026-12-03" and subject == "Notion grooming Thu Dec 3"
    blocks = agent_inbox.body_blocks(details)
    assert [b["type"] for b in blocks] == ["callout", "table", "heading_2", "paragraph"]
    cell = blocks[1]["table"]["children"][1]["table_row"]["cells"][0][0]
    assert cell["text"] == {"content": "Runbook", "link": {"url": f"https://www.notion.so/{pid(1)}"}}


def test_cli_judges_a_manifest_file_with_zero_notion_calls(tmp_path):
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest((1, page(1, chars=120_000)))))
    out = io.StringIO()
    code = g.main(["--manifest", str(path)], {"NOTION_GROOMING_STATE": str(tmp_path / "s.json")}, out)
    summary = json.loads(out.getvalue())
    assert code == 0 and summary["written"] == "dry_run" and summary["by_check"] == {"size_critical": 1}


def test_cli_without_state_or_manifest_fails_closed():
    out = io.StringIO()
    assert g.main([], {"NOTION_API_TOKEN": "x"}, out) == 2
    assert json.loads(out.getvalue())["written"] == "nothing"


def test_audit_records_title_fingerprint_and_page_links():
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


def test_old_audit_records_are_read_once_more_to_gain_new_fields():
    class Client:
        calls = 0

        def __init__(self):
            self.children_reads = 0

        def call(self, method, path, body=None):
            if path == "/search":
                results = (
                    []
                    if body["filter"].get("in_trash") or body["filter"]["value"] != "page"
                    else [{"id": pid(1), "last_edited_time": "2026-12-01T00:00:00.000Z", "properties": {}}]
                )
                return {"results": results, "has_more": False, "next_cursor": None}
            self.children_reads += 1
            return {"results": [], "has_more": False, "next_cursor": None}

        call_once = call

        def get_page(self, page_id):
            raise AssertionError("not needed")

    old = {"edited": "2026-12-01T00:00:00.000Z", "ok": True, "findings": [], "children": []}
    client = Client()
    state = {"pages": {pid(1): dict(old)}}
    audit.audit_workspace(client, state=state)
    assert (
        client.children_reads == 1
        and state["pages"][pid(1)]["title_key"] == ""
        and state["pages"][pid(1)]["links"] == []
    )
    client2 = Client()
    audit.audit_workspace(client2, state=state)
    assert client2.children_reads == 0  # now unchanged: not read again
