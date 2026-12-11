"""QA acceptance probe: render real, read-only evidence into QA pages under the QA Opportunity Parent only.

Manual only (typed confirmation QA); never on a tick. Prints fixed codes, block-type outlines and counts only,
never content or ids.
"""

import difflib
import os
from lifeos.platform.notion import full_width
from lifeos.platform.notion.notion_ids import notion_id
from lifeos.platform.notion.notion_adapter import Client, NotionError
from . import create, notion, template, view
from .models import ParentQuery, RoundQuery

QA_PARENT = notion_id("QA_PARENT")
UI3C = notion_id("UI3C")
UI4 = notion_id("UI4")
LEDGER_ROW = notion_id("LEDGER_ROW")
ROUND_PAGE = notion_id("ROUND_PAGE")
RENDER_TITLE = "UI 3c — V7 render · Walmart (QA, full width)"
CONTROL_TITLE = "UI 3c — V7 render · wrong-job control (QA, machine-written)"
SEED = "QA synthetic note — written once by the QA probe; every refresh must keep it."


def _code(error):
    return " ".join(part for part in (str(error)[:40], getattr(error, "detail", "")) if part)


def _one(client, parent, title, kind="child_page"):
    found = [
        b["id"]
        for b in notion.children(client, parent, [notion.MAX_CALLS])
        if b.get("type") == kind
        and ((b.get("child_page") or {}).get("title") if kind == "child_page" else notion.text(b)) == title
    ]
    if len(found) > 1:
        raise NotionError("UI_PROBE_DUPLICATE_PAGE")
    return found[0] if found else None


def _seed(client, parent, title):
    box = _one(client, parent, title, "toggle") or _one(client, parent, title, "paragraph")
    if box and SEED not in [notion.text(b) for b in notion.children(client, box, [notion.MAX_CALLS])]:
        notion.write_tree(client, box, [template.para(SEED)])


def _round_parts(client, page):
    left = notion.children(
        client,
        notion.children(
            client,
            [b for b in notion.children(client, page, [notion.MAX_CALLS]) if b.get("type") == "column_list"][0]["id"],
            [notion.MAX_CALLS],
        )[0]["id"],
        [notion.MAX_CALLS],
    )
    return [b["id"] for b in left if b.get("type") == "tab"][0], left


def _render(client):
    """Render the evidence into one QA opportunity page and its QA Interview 1, then check that replay writes
    nothing, a source change updates the page in place, protected notes survive, and the view refuses another
    job's page. Returns fixed codes and structural diffs against the approved pages."""
    out, today = {}, create.today()
    props = client.call("GET", f"/pages/{LEDGER_ROW}").get("properties") or {}
    parent_query = ParentQuery(view._plain(props.get("Company")) or "", view._plain(props.get("Job")) or "")
    found = notion.explicit_child(client, ROUND_PAGE)
    out["evidence"] = {"ledger_row": "read", "round_identity": "valid" if found and found.identity_valid else "invalid"}
    if not found or not found.identity_valid:
        raise NotionError("UI_PROBE_EVIDENCE_INVALID")
    query = RoundQuery(
        True,
        found.interview_date,
        found.interviewer,
        found.ordinal,
        stable_job_key=view._plain(props.get("Stable Job Key")),
        ledger_page_id=LEDGER_ROW,
    )
    before_rounds = view.opportunity(client, parent_query, query, QA_PARENT, None, today)
    out["ledger"] = before_rounds.ledger
    page = _one(client, QA_PARENT, RENDER_TITLE)
    counts = {"writes": 0, "readback_ok": 0, "readback_failed": 0, "writes_planned": 0}
    if page is None:
        blocks = create.rendered(before_rounds, tail=None)[0]
        page = notion.write_tree(
            client,
            QA_PARENT,
            blocks,
            title=RENDER_TITLE,
            icon=template.PAGE_ICONS["opportunity"],
            template=notion.FULL_WIDTH,
        )
        out["create"] = create.finalize(client, page, before_rounds, blocks)
    else:
        out["source_a"] = create.refresh(client, page, before_rounds, True, counts)
    out["replay"] = create.refresh(client, page, before_rounds, True, counts)
    round_page = _one(client, page, "Interview 1")
    if round_page is None:
        round_page = notion.write_tree(
            client,
            page,
            template.round_page(before_rounds, query, page, create.identity_text(query)),
            title="Interview 1",
            icon=template.PAGE_ICONS["round"],
            template=notion.FULL_WIDTH,
        )
        full_width.create_page(
            client,
            round_page,
            "Full Transcript",
            [template.para(create.TRANSCRIPT_MARKER + "qa-placeholder")],
            post=client.call,
        )
        tab, left = _round_parts(client, round_page)
        _seed(client, tab, notion.LIVE_PANE)
        raw = [b["id"] for i, b in enumerate(left) if i and notion.text(left[i - 1]) == notion.RAW_HEADING]
        notion.write_tree(client, raw[0], [template.para(SEED)])
    heads = [b["id"] for b in notion.children(client, page, [notion.MAX_CALLS]) if notion.text(b) == notion.JIM_NOTES]
    _seed(client, page, "Live Notes · protected space")
    out["transcript_state"] = create.transcript_state(client, round_page)[0]
    out["transcript_link"] = create.link_transcript(client, round_page, True, {})
    out["transcript_replay"] = create.link_transcript(client, round_page, True, {})
    kept = (
        notion.human_tail(client, page),
        notion.protected_snapshot(client, round_page),
        [b["id"] for b in notion.children(client, round_page, [notion.MAX_CALLS]) if b.get("type") == "child_page"],
    )
    out["jim_notes_heading"] = len(heads)
    children = notion.child_scan(client, page)
    after_rounds = view.opportunity(client, parent_query, query, QA_PARENT, children, today)
    out["rounds_seen"] = len(after_rounds.rounds)
    out["source_b"] = create.refresh(client, page, after_rounds, True, counts)
    out["protected_after_b"] = (
        "unchanged"
        if kept
        == (
            notion.human_tail(client, page),
            notion.protected_snapshot(client, round_page),
            [b["id"] for b in notion.children(client, round_page, [notion.MAX_CALLS]) if b.get("type") == "child_page"],
        )
        else "CHANGED"
    )
    out["pages_under_qa_render"] = len(notion.child_scan(client, page).items)
    control = _one(client, QA_PARENT, CONTROL_TITLE)
    if control is None:
        other = view.Opportunity(
            "QA Control", "Wrong-job control", "qa-control-not-this-job", None, None, "not_linked", None, QA_PARENT
        )
        blocks = create.rendered(other, tail=None)[0]
        control = notion.write_tree(
            client,
            QA_PARENT,
            blocks,
            title=CONTROL_TITLE,
            icon=template.PAGE_ICONS["opportunity"],
            template=notion.FULL_WIDTH,
        )
        create.finalize(client, control, other, blocks)
    snap = notion.tree_digest(notion.read_tree(client, control, [notion.TREE_MAX_CALLS]))
    out["wrong_job"] = create.refresh(client, control, after_rounds, True, counts)
    out["wrong_job_page"] = (
        "unchanged"
        if snap == notion.tree_digest(notion.read_tree(client, control, [notion.TREE_MAX_CALLS]))
        else "CHANGED"
    )
    for name, approved, rendered_page in (("ui3c", UI3C, page), ("ui4", UI4, round_page)):
        try:
            want = notion.outline(notion.read_tree(client, approved, [notion.TREE_MAX_CALLS]))
        except NotionError as error:
            out[f"compare_{name}"] = [_code(error)]
            continue
        got = notion.outline(notion.read_tree(client, rendered_page, [notion.TREE_MAX_CALLS]))
        out[f"compare_{name}"] = [d for d in difflib.ndiff(want, got) if d[:1] in "+-"] or ["identical"]
    return out


def _check(counts, name, action):
    try:
        result = action()
        counts["checks"][name] = "ok"
        return result
    except NotionError as error:
        counts["checks"][name] = _code(error)
        counts["failed"] += 1
        return None


def run(limit, live, environ=os.environ, client=None):
    if not live or (environ.get("PROBE_CONFIRM") or "").strip() != "QA":
        raise NotionError("UI_PROBE_CONFIRM_REQUIRED")
    client = client or Client(
        {"NOTION_API_TOKEN": environ.get("NOTION_INTERVIEW_TOKEN") or "", "UNUSED": "interview-unused"},
        source_name="UNUSED",
    )
    counts = {"interview_ui_probe": "live", "checks": {}, "failed": 0}
    counts["qa_render"] = _check(counts, "qa_render", lambda: _render(client)) or {}
    return counts
