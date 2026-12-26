"""Notion fixer: four of the grooming scan's flags become changes (ARCH-P section 2a; Jim, Dec 26 2026, 5:08 PM CT).

    broken_link      an @mention of a trashed page becomes its plain words, in a paragraph, heading, callout, list item,
                     to-do, toggle, quote or table cell; a mention in any other block, or a link block, is skipped
    duplicate_title  of two identical pages under one parent, the copy no page links to goes to the trash
    untitled         an empty page goes to the trash; any other takes its first heading as its title
    size             a page over 30,000 characters is split at its headings into subpages by the existing block batch,
                     which proves the text unchanged and puts the page back when the proof fails

Preview is the default and reads only. A change needs `--apply` and NOTION_FIXER_SWITCH=on, which no unit, timer or
workflow sets, so the switch stays off. It judges the nightly scan's saved manifest (NOTION_AUDIT_MANIFEST) and changes
nothing about that scan. Credential flags, stale pages, database rows and the policy file's protected and creative pages
are never changed, only counted; any doubt is a skip with a fixed reason. Before each change the page and its blocks are
saved to a new file (mode 0600) in NOTION_FIXER_BACKUP_DIR, outside the repository. At most 10 pages change per run.
Output is counts and fixed reasons only; page ids go only to `--report FILE` (mode 0600), never to a log.

    python -m lifeos.platform.notion.notion_fixer --manifest FILE [--report FILE]   # preview
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from lifeos.platform.notion import block_batch as B
from lifeos.platform.notion import notion_credential_audit as audit
from lifeos.platform.notion import notion_grooming as G
from lifeos.platform.notion.notion_adapter import NotionError, rich_text

MAX_CHANGES = 10
INSPECT_MAX = 100  # live reads per run: candidates beyond this wait for the next run
SWITCH = "NOTION_FIXER_SWITCH"
SIZE = ("size_critical", "size_remediation")
CASES = ("broken_link", "duplicate_title", "untitled", *SIZE)
DOUBT = ("credential", "read_incomplete")  # a page with either flag is never changed
STANDALONE = ("page_id", "workspace", "block_id")  # database rows are never changed
EDITABLE = ("paragraph", "heading_1", "heading_2", "heading_3", "callout")  # the kinds Client.update_block writes
# Written with the same one-field PATCH through the client's single, unretried call; the page is read back after.
MORE_TEXT = ("bulleted_list_item", "numbered_list_item", "to_do", "toggle", "quote")
HEADINGS = ("heading_1", "heading_2", "heading_3")
TITLE_MAX = 120
REPO = Path(__file__).resolve().parents[3]


class Skip(Exception):
    """A fixed reason to leave a page as it is."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def candidates(manifest: dict, policy: dict | None, now: datetime) -> tuple[list[tuple[str, list[str]]], dict, dict]:
    """-> ([(case, page ids)], counts listed only, counts skipped) from a manifest. Pure: no Notion calls."""
    flags, _ = G.evaluate(manifest, now, policy)
    pages = {G._id(k): v for k, v in manifest["pages"].items() if isinstance(v, dict)}
    parents = {k: G._id(v.get("parent_page") or (v.get("parent") or ["", ""])[1]) for k, v in pages.items()}
    never = {G._id(k) for name in ("protected", "creative") for k in ((policy or {}).get(name) or {})}
    doubt = {f.page for f in flags if f.check in DOUBT}
    listed: dict[str, int] = {}
    skipped: dict[str, int] = {}
    out: list[tuple[str, list[str]]] = []
    groups: dict[tuple[str, str], list[tuple[str, int]]] = {}
    for f in flags:
        if f.check not in CASES:
            listed[f.check] = listed.get(f.check, 0) + 1
            continue
        rec = pages.get(f.page) or {}
        why = ""
        if never & {f.page, *G._ancestors(f.page, parents)}:
            why = "protected_or_creative"
        elif f.page in doubt:
            why = "credential_or_unread"
        elif (rec.get("parent") or [""])[0] not in STANDALONE:
            why = "database_row"
        if why:
            skipped[why] = skipped.get(why, 0) + 1
        elif f.check == "duplicate_title":
            groups.setdefault((parents.get(f.page, ""), str(rec.get("title_key"))), []).append((f.page, int(f.detail)))
        else:
            out.append(("size" if f.check in SIZE else f.check, [f.page]))
    for same in groups.values():
        ids = sorted(p for p, _ in same)
        if any(others + 1 != len(ids) for _, others in same):
            skipped["duplicate_partly_held"] = skipped.get("duplicate_partly_held", 0) + len(ids)
        else:
            out.append(("duplicate_title", ids))
    return out, listed, skipped


def _fresh(client: Any, pid: str, rec: dict) -> dict:
    """The live page, or a skip when it is gone or changed since the scan read it."""
    page = client.get_page(pid)
    if not isinstance(page, dict) or page.get("in_trash") or page.get("archived"):
        raise Skip("gone")
    if rec.get("edited") and str(page.get("last_edited_time") or "")[:30] != rec["edited"]:
        raise Skip("changed_since_scan")
    return page


def _gone_mention(part: dict, gone: set[str]) -> bool:
    mention = part.get("mention") or {}
    return (
        part.get("type") == "mention"
        and mention.get("type") == "page"
        and G._id((mention.get("page") or {}).get("id", "")) in gone
    )


def _words(part: dict) -> dict:
    """A page mention as the same words with no link."""
    out = {"type": "text", "text": {"content": str(part.get("plain_text") or "")}}
    if part.get("annotations"):
        out["annotations"] = part["annotations"]
    return out


def _unlink(client: Any, pid: str, rec: dict, gone: set[str]) -> dict:
    page, read = _fresh(client, pid, rec), B.read_page(client, pid)
    edits = []
    for tree in read["top"]:
        for node in B._walk(tree):
            block = node["block"]
            kind = block.get("type")
            if kind == "link_to_page" and G._id((block.get(kind) or {}).get("page_id", "")) in gone:
                raise Skip("link_block_has_no_words")
            body = block.get(kind) or {}
            if kind == "table_row":
                cells = body.get("cells") or []
                if not any(_gone_mention(p, gone) for cell in cells for p in cell):
                    continue
                new = [[_words(p) if _gone_mention(p, gone) else B._rich([p])[0] for p in cell] for cell in cells]
                old = [B._rich(cell) for cell in cells]
                edits.append({"block": block["id"], "kind": kind, "field": "cells", "new": new, "old": old})
                continue
            rich = body.get("rich_text") or []
            if not any(_gone_mention(p, gone) for p in rich):
                continue
            if kind not in EDITABLE + MORE_TEXT:
                raise Skip("block_kind_not_editable")
            new = [_words(p) if _gone_mention(p, gone) else B._rich([p])[0] for p in rich]
            edits.append({"block": block["id"], "kind": kind, "field": "rich_text", "new": new, "old": B._rich(rich)})
    if not edits:
        raise Skip("link_not_found")
    return {"case": "broken_link", "action": "unlink", "pages": [pid], "page": page, "read": read, "edits": edits}


def _shape(read: dict) -> list[str]:
    return [node["block"].get("type", "") for tree in read["top"] + read["ours"] for node in B._walk(tree)]


def _duplicate(client: Any, ids: list[str], recs: dict, inbound: dict[str, int]) -> dict:
    if len(ids) != 2:
        raise Skip("more_than_two")
    got = []
    for pid in ids:
        page = _fresh(client, pid, recs.get(pid) or {})
        got.append((pid, page, B.read_page(client, pid)))
    (a, pa, ra), (b, pb, rb) = got
    looks = [(p.get("icon"), p.get("cover")) for p in (pa, pb)]
    if ra["sha256"] != rb["sha256"] or _shape(ra) != _shape(rb) or looks[0] != looks[1]:
        raise Skip("pages_differ")
    if any(kind in B.LEAF for kind in _shape(ra) + _shape(rb)):
        raise Skip("has_subpages")
    linked = [pid for pid in ids if inbound.get(pid)]
    if len(linked) == 2:
        raise Skip("both_linked")
    if linked:
        keep = linked[0]
    elif pa.get("created_time") and pb.get("created_time") and pa["created_time"] != pb["created_time"]:
        keep = a if pa["created_time"] < pb["created_time"] else b
    else:
        raise Skip("no_way_to_choose")
    drop, page, read = next((pid, p, r) for pid, p, r in got if pid != keep)
    return {"case": "duplicate_title", "action": "trash_copy", "pages": [drop], "page": page, "read": read}


def _untitled(client: Any, pid: str, rec: dict) -> dict:
    page = _fresh(client, pid, rec)
    if audit.title_key(audit.page_title(page)):
        raise Skip("has_title_now")
    read = B.read_page(client, pid)
    plan = {"case": "untitled", "pages": [pid], "page": page, "read": read}
    if not read["top"] and not read["ours"]:
        return {**plan, "action": "trash_empty"}
    heading = next((t for t in read["top"] if t["block"].get("type") in HEADINGS and t["lines"]), None)
    if heading is None:
        raise Skip("no_heading")
    title = " ".join(heading["lines"][0].split())[:TITLE_MAX]
    if not title or audit.scan_text(title, "title"):
        raise Skip("heading_not_usable")
    return {**plan, "action": "title_from_heading", "title": title}


def _split(client: Any, pid: str, rec: dict) -> dict:
    page, read = _fresh(client, pid, rec), B.read_page(client, pid)
    if read["ours"]:
        raise Skip("already_split")
    top = read["top"]
    level = next((h for h in HEADINGS if sum(t["block"].get("type") == h for t in top) >= 2), None)
    if level is None:
        raise Skip("no_headings")
    starts = [n for n, t in enumerate(top) if t["block"].get("type") == level]
    parts = []
    for i, first in enumerate(starts):
        last = starts[i + 1] - 1 if i + 1 < len(starts) else len(top) - 1
        while last > first and B._retained(top[last], set()):  # a subpage or file just before the next heading stays
            last -= 1
        title = " ".join((top[first]["lines"] or [""])[0].split())[:TITLE_MAX]
        parts.append({"from_block": top[first]["block"]["id"], "to_block": top[last]["block"]["id"], "title": title})
    titles = [p["title"] for p in parts]
    if not all(titles) or len(set(titles)) != len(titles) or any(audit.scan_text(t, "title") for t in titles):
        raise Skip("headings_not_usable")
    item = {"page_id": pid, "expect_sha256": read["sha256"], "expect_revision": read["revision"], "parts": parts}
    try:
        B.plan_item(read, item)
    except B.BatchError as error:
        raise Skip(f"split_{error.reason}") from None
    return {"case": "size", "action": "split_at_headings", "pages": [pid], "page": page, "read": read, "item": item}


def _backup(folder: str, plan: dict) -> str:
    """A new file holding the page and its blocks, written before any change; -> its path."""
    pid = plan["pages"][0]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    path = os.path.join(folder, f"{pid}-{stamp}.json")
    handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(handle, "w") as out:
        json.dump({"page": plan["page"], "top": plan["read"]["top"], "ours": plan["read"]["ours"]}, out)
    return path


def _put(client: Any, edit: dict, value: list) -> None:
    """Write one block's text: Client.update_block where it can, else the same one-field PATCH by the single call."""
    if edit["kind"] in EDITABLE:
        client.update_block(edit["block"], edit["kind"], value)
    else:
        client.call_once("PATCH", f"/blocks/{G._id(edit['block'])}", {edit["kind"]: {edit["field"]: value}})


def _change(client: Any, plan: dict) -> str:
    """Make one planned change; -> a fixed outcome."""
    pid = plan["pages"][0]
    if plan["action"] in ("trash_copy", "trash_empty"):
        client.call_once("PATCH", f"/pages/{pid}", {"in_trash": True})
        return "trashed"
    if plan["action"] == "title_from_heading":
        client.update_page_properties(pid, {"title": {"title": rich_text(plan["title"])}})
        return "titled"
    if plan["action"] == "unlink":
        done = []
        try:
            for edit in plan["edits"]:
                _put(client, edit, edit["new"])
                done.append(edit)
            if B.read_page(client, pid)["sha256"] == plan["read"]["sha256"]:
                return "unlinked"
        except NotionError:
            pass
        for edit in done:  # the words changed or a write failed: every edited block gets its old text back
            _put(client, edit, edit["old"])
        return "put_back"
    result = B.apply_item(client, {**plan["item"], "apply": True}, {pid}, remove=True)
    return "split" if result.get("state") == "done" else f"split_{result.get('state')}"


def run(
    manifest: dict,
    policy: dict | None,
    client: Any,
    apply: bool = False,
    environ=None,
    now: datetime | None = None,
    report: list | None = None,
) -> dict:
    """-> counts only. Refuses a change unless the switch is on and a backup folder outside the repository exists."""
    env = os.environ if environ is None else environ
    now = now or datetime.now(timezone.utc)
    if not isinstance(manifest, dict) or not isinstance(manifest.get("pages"), dict):
        return {"mode": "refused", "reason": "manifest_invalid"}
    folder = (env.get("NOTION_FIXER_BACKUP_DIR") or "").strip()
    if apply:
        if (env.get("NOTION_FIXER_SWITCH") or "").strip().lower() != "on":
            return {"mode": "refused", "reason": "switch_off"}
        where = Path(folder).resolve() if folder else None
        if where is None or not where.is_dir() or where == REPO or REPO in where.parents:
            return {"mode": "refused", "reason": "backup_dir_missing_or_in_repo"}
    found, listed, skipped = candidates(manifest, policy, now)
    recs = {G._id(k): v for k, v in manifest["pages"].items() if isinstance(v, dict)}
    gone = {k for k, v in recs.items() if v.get("trashed") or v.get("archived")}
    inbound: dict[str, int] = {}
    for pid, rec in recs.items():
        if pid not in gone:
            for link in set(rec.get("links") or []):
                inbound[G._id(link)] = inbound.get(G._id(link), 0) + 1
    by_case: dict[str, int] = {}
    for case, _ in found:
        by_case[case] = by_case.get(case, 0) + 1
    would: dict[str, int] = {}
    changed: dict[str, int] = {}
    inspected = 0
    for case, ids in found:
        if inspected >= INSPECT_MAX or (apply and sum(changed.values()) >= MAX_CHANGES):
            break
        inspected += 1
        try:
            if case == "broken_link":
                plan = _unlink(client, ids[0], recs.get(ids[0]) or {}, gone)
            elif case == "duplicate_title":
                plan = _duplicate(client, ids, recs, inbound)
            elif case == "untitled":
                plan = _untitled(client, ids[0], recs.get(ids[0]) or {})
            else:
                plan = _split(client, ids[0], recs.get(ids[0]) or {})
        except Skip as why:
            skipped[why.reason] = skipped.get(why.reason, 0) + 1
            if report is not None:
                report.append({"case": case, "pages": ids, "skip": why.reason})
            continue
        except (NotionError, B.BatchError):
            skipped["read_failed"] = skipped.get("read_failed", 0) + 1
            continue
        would[plan["action"]] = would.get(plan["action"], 0) + 1
        outcome = "previewed"
        if apply:
            backup = _backup(folder, plan)
            try:
                outcome = _change(client, plan)
            except Exception as error:  # noqa: BLE001 - one page fails alone; the saved copy stays
                outcome = f"failed_{type(error).__name__}"
            changed[outcome] = changed.get(outcome, 0) + 1
            if report is not None:
                report.append({"case": case, "pages": plan["pages"], "done": outcome, "backup": backup})
        elif report is not None:
            report.append({"case": case, "pages": plan["pages"], "would": plan["action"]})
    return {
        "mode": "apply" if apply else "preview",
        "candidates": by_case,
        "inspected": inspected,
        "not_inspected": len(found) - inspected,
        "would_change": would,
        "this_run_at_most": MAX_CHANGES,
        "changed": changed,
        "skipped": skipped,
        "listed_only": listed,
    }


def main(argv=None, environ=None, stdout=None) -> int:
    env = os.environ if environ is None else environ
    out = stdout or sys.stdout
    parser = argparse.ArgumentParser(prog="notion_fixer")
    parser.add_argument("--manifest", help="the nightly scan's saved manifest (default NOTION_AUDIT_MANIFEST)")
    parser.add_argument("--apply", action="store_true", help=f"change pages; also needs {SWITCH}=on")
    parser.add_argument("--report", help="write page ids and outcomes to this new file (mode 0600)")
    args = parser.parse_args(argv)
    manifest = G.load(args.manifest or (env.get("NOTION_AUDIT_MANIFEST") or "").strip())
    policy_path = (env.get("NOTION_GROOMING_POLICY") or "").strip()
    report: list | None = [] if args.report else None
    try:
        client = audit.scan_clients(env)[0]
        summary = run(manifest, G.load(policy_path) if policy_path else {}, client, args.apply, env, report=report)
    except NotionError as error:
        summary = {"mode": "refused", "reason": str(error)[:40]}
    if args.report and report is not None:
        handle = os.open(args.report, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(handle, "w") as file:
            json.dump(report, file, indent=1)
    out.write(json.dumps(summary, sort_keys=True) + "\n")
    return 0 if summary.get("mode") != "refused" else 2


if __name__ == "__main__":
    raise SystemExit(main())
