"""Notion fixer: four of the grooming scan's flags become changes or a list for Jim (ARCH-P section 2a; Jim, Dec 26 2026).

The fixer never trashes a page. Copies and empty pages only go on a list for Jim, one entry per page with his yes
left blank; it does nothing with that list. By itself it only repairs links, sets titles and splits long pages:

    broken_link      a mention of a page that is really in the trash points to its one replacement (a live page with
                     the same title under the same parent, never a numbered section page), else becomes its plain words;
                     in a paragraph, heading, callout, list item, to-do, toggle, quote or table cell. A mention in any
                     other block, a link block, a link by web address or a text piece over 1,900 characters is skipped
    duplicate_title  of two pages under one parent that are the same in every block and its nesting (images, link
                     targets, tick boxes, bookmarks, embeds), property, icon and cover, and have no comments, the copy
                     no page links to goes on Jim's list
    untitled         an empty page (no blocks, cover or icon) that no page links to goes on Jim's list; any other takes
                     its first heading as its title
    size             a page over 30,000 characters that starts with a heading, keeps no block in place, has no comments,
                     no links to its own headings and no page linking to it (by mention, link block or Notion web
                     address, once every page was scanned for web addresses), is split at its headings into subpages by
                     the existing block batch, which proves the text unchanged and puts the page back when the proof
                     fails. LIMIT: a web link from another page to one of its headings opens the page at its top after
                     the split; the scan records the page such a link opens, so a page linked that way is skipped.

Nothing is changed unless the page's whole parent chain, through pages, databases, data sources, rows and blocks such
as toggles, was read live up to the workspace and no step of it is protected, creative or a system page; any gap is a
skip. A page holding any block Notion reports as "unsupported" is skipped.

Preview is the default and reads only. A change needs `--apply` and NOTION_FIXER_SWITCH=on, which no unit, timer or
workflow sets, so the switch stays off. Nothing runs without the policy file (protected and creative pages) and the
system's own page ids (LIFEOS_NOTION_IDS: canon, rule pages, the Job Ledger and every page the code names). Database
rows, databases and their views and pages with a credential flag are never changed; credentials and stale pages are
only counted. Any doubt is a skip with a fixed reason; a skipped page is remembered in NOTION_FIXER_STATE until it
changes. One run at a time holds a lock beside that file, and a damaged state file stops the run. Before each change
the page and its blocks (not its comments) are saved to a new file (mode 0600) in NOTION_FIXER_BACKUP_DIR, outside the
repository. At most 10 pages change per day, and a split counts as the number of pages it makes. Output is counts and
fixed reasons only; page ids go only to `--report FILE` (mode 0600), never to a log.

    python -m lifeos.platform.notion.notion_fixer --manifest FILE [--report FILE]   # preview
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from lifeos.platform.clock import CT
from lifeos.platform.notion import block_batch as B
from lifeos.platform.notion import notion_credential_audit as audit
from lifeos.platform.notion import notion_grooming as G
from lifeos.platform.notion.notion_adapter import NotionError, rich_text

MAX_PER_DAY = 10
INSPECT_MAX = 100  # live reads per run: candidates beyond this wait for the next run
COMMENT_CHECK_MAX = 400  # blocks whose comments are read before a page may be trashed or split; more is a skip
TEXT_PIECE_MAX = 1900  # a longer text piece would be cut in two on write: skip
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
CHAIN_MAX = 40  # parent steps read up to the workspace; a longer chain is a gap
PARENT_PATHS = {"page_id": "pages", "database_id": "databases", "data_source_id": "data_sources", "block_id": "blocks"}
FOR_JIM = ("for_jim_trash_copy", "for_jim_trash_empty")  # never done by the fixer: Jim says yes per page
# Fields that differ between two copies of the same content; everything else (link targets, tick boxes, captions,
# bookmark and embed addresses, external image addresses) must be equal. A Notion-hosted file's signed address changes
# on every read, so only its address without the signature is compared.
VOLATILE = frozenset(
    {"id", "created_time", "last_edited_time", "created_by", "last_edited_by", "parent", "request_id", "expiry_time"}
)
SAVED_COPY = "the page and its blocks; comments are not in it"
LIMITS = (
    "the fixer trashes nothing: copies and empty pages are only listed for Jim's yes, page by page",
    "a page linked by Notion web address is known only once every page was scanned for web addresses; splits wait",
)
REPO = Path(__file__).resolve().parents[3]


class Skip(Exception):
    """A fixed reason to leave a page as it is."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def system_ids(environ) -> set[str]:
    """Every page and data-source id the code itself names (LIFEOS_NOTION_IDS and LIFEOS_NOTION_<NAME>): canon, rule
    pages, the Job Ledger and the other system pages. Never changed, nor anything under them."""
    try:
        mapped = json.loads(environ.get("LIFEOS_NOTION_IDS") or "{}")
    except ValueError:
        mapped = {}
    values = list(mapped.values()) if isinstance(mapped, dict) else []
    values += [v for k, v in environ.items() if k.startswith("LIFEOS_NOTION_") and k != "LIFEOS_NOTION_IDS"]
    return {G._id(v) for v in values if isinstance(v, str) and len(G._id(v)) == 32}


def _never(policy: dict | None, held: set[str]) -> set[str]:
    return {G._id(k) for name in ("protected", "creative") for k in ((policy or {}).get(name) or {})} | set(held)


def candidates(
    manifest: dict, policy: dict | None, now: datetime, held: set[str] = frozenset()
) -> tuple[list[tuple[str, list[str]]], dict, dict]:
    """-> ([(case, page ids)], counts listed only, counts skipped) from a manifest. Pure: no Notion calls."""
    flags, _ = G.evaluate(manifest, now, policy)
    pages = {G._id(k): v for k, v in manifest["pages"].items() if isinstance(v, dict)}
    parents = {k: G._id(v.get("parent_page") or (v.get("parent") or ["", ""])[1]) for k, v in pages.items()}
    never = _never(policy, held)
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


def _chain(client: Any, found: dict, never: set[str]) -> None:
    """Read every parent live, through pages, databases, data sources, rows and blocks, up to the workspace. A step
    that is protected, creative or a system page, or any step that cannot be read, is a skip."""
    seen: set[str] = set()
    parent = found.get("parent") or {}
    for _ in range(CHAIN_MAX):
        kind = parent.get("type") if isinstance(parent, dict) else None
        if kind == "workspace":
            return
        if kind not in PARENT_PATHS or not isinstance(parent.get(kind), str):
            raise Skip("parent_chain_incomplete")
        steps = {G._id(v) for k, v in parent.items() if k.endswith("_id") and isinstance(v, str)}
        if steps & never:
            raise Skip("protected_or_creative")
        ident = G._id(parent[kind])
        if ident in seen:
            raise Skip("parent_chain_incomplete")
        seen.add(ident)
        try:
            above = client.call("GET", f"/{PARENT_PATHS[kind]}/{ident}")
        except Exception:  # noqa: BLE001 - a step the login cannot read is a gap
            raise Skip("parent_chain_incomplete") from None
        if not isinstance(above, dict):
            raise Skip("parent_chain_incomplete")
        parent = above.get("parent") or {}
    raise Skip("parent_chain_incomplete")


def _fresh(client: Any, pid: str, rec: dict, never: set[str]) -> dict:
    """The live page, or a skip when it is gone, changed since the scan read it, or not reached from the workspace by
    a parent chain with no protected step."""
    if G._id(pid) in never:
        raise Skip("protected_or_creative")
    page = client.get_page(pid)
    if not isinstance(page, dict) or page.get("in_trash") or page.get("archived"):
        raise Skip("gone")
    if rec.get("edited") and str(page.get("last_edited_time") or "")[:30] != rec["edited"]:
        raise Skip("changed_since_scan")
    _chain(client, page, never)
    return page


def _read(client: Any, pid: str) -> dict:
    """The page's blocks; a block Notion reports as unsupported hides content, so the page is a skip."""
    read = B.read_page(client, pid)
    if any(block.get("type") == "unsupported" for block in _blocks(read)):
        raise Skip("unsupported_block")
    return read


def _blocks(read: dict) -> list[dict]:
    return [node["block"] for tree in read["top"] + read["ours"] for node in B._walk(tree)]


def _shape(tree: dict) -> dict:
    """A block with its children under it: the same words nested differently are not the same page."""
    return {"block": tree["block"], "kids": [_shape(kid) for kid in tree["kids"]]}


def _tree(read: dict) -> list[dict]:
    return [_shape(tree) for tree in read["top"] + read["ours"]]


def _has_comments(client: Any, pid: str, read: dict) -> bool:
    """True when the page or any of its blocks holds a comment. A page too large to check is a skip."""
    ids = [pid, *(b["id"] for b in _blocks(read))]
    if len(ids) > COMMENT_CHECK_MAX:
        raise Skip("too_many_blocks_to_check_comments")
    for ident in ids:
        found = client.call("GET", f"/comments?block_id={G._id(ident)}&page_size=1") or {}
        if found.get("results"):
            return True
    return False


def _canon(value: Any) -> Any:
    """The content of a page or block with ids, times and file signatures left out."""
    if isinstance(value, dict):
        return {k: _canon(v) for k, v in sorted(value.items()) if k not in VOLATILE}
    if isinstance(value, list):
        return [_canon(v) for v in value]
    if isinstance(value, str) and value.startswith("https://") and ("X-Amz-" in value or "amazonaws.com" in value):
        return value.split("?", 1)[0]
    return value


def _same(pa: dict, ra: dict, pb: dict, rb: dict) -> bool:
    """Every block (in order, with its nesting), every property, the icon and the cover are equal."""
    page_a = _canon({k: pa.get(k) for k in ("properties", "icon", "cover")})
    page_b = _canon({k: pb.get(k) for k in ("properties", "icon", "cover")})
    return page_a == page_b and _canon(_tree(ra)) == _canon(_tree(rb)) and ra["sha256"] == rb["sha256"]


def _target(part: dict) -> str:
    mention = part.get("mention") or {}
    if part.get("type") == "mention" and mention.get("type") == "page":
        return G._id((mention.get("page") or {}).get("id", ""))
    return ""


def _parts(block: dict) -> list[dict]:
    body = block.get(block.get("type")) or {}
    return list(body.get("rich_text") or []) + [p for cell in body.get("cells") or [] for p in cell]


def replacement(gone_id: str, recs: dict) -> str:
    """The one live page with the trashed page's title under its parent, "" when there is none; a skip when several.
    Numbered section pages share one title key whatever their titles, so a link is never repointed to one."""
    rec = recs.get(gone_id) or {}
    key, parent = rec.get("title_key"), G._id(rec.get("parent_page") or (rec.get("parent") or ["", ""])[1])
    if not key or not parent or key == "section" or key in G.SECTION_KEYS:
        return ""
    found = [
        pid
        for pid, other in recs.items()
        if pid != gone_id
        and not other.get("trashed")
        and not other.get("archived")
        and other.get("title_key") == key
        and G._id(other.get("parent_page") or (other.get("parent") or ["", ""])[1]) == parent
    ]
    if len(found) > 1:
        raise Skip("replacement_unclear")
    return found[0] if found else ""


def _relink(part: dict, to: dict[str, str]) -> dict:
    """A mention of a trashed page -> a mention of its replacement, or the same words with no link."""
    new = to.get(_target(part), "")
    if new:
        out: dict = {"type": "mention", "mention": {"type": "page", "page": {"id": new}}}
    else:
        out = {"type": "text", "text": {"content": str(part.get("plain_text") or "")}}
    if part.get("annotations"):
        out["annotations"] = part["annotations"]
    return out


def _unlink(client: Any, pid: str, rec: dict, gone: set[str], recs: dict, never: set[str]) -> dict:
    page, read = _fresh(client, pid, rec, never), _read(client, pid)
    hits = []
    for block in _blocks(read):
        kind = block.get("type")
        if kind == "link_to_page" and G._id((block.get(kind) or {}).get("page_id", "")) in gone:
            raise Skip("link_block_has_no_words")
        parts = _parts(block)
        if any(_target(p) in gone for p in parts):
            if kind != "table_row" and kind not in EDITABLE + MORE_TEXT:
                raise Skip("block_kind_not_editable")
            if any(len(str((p.get("text") or {}).get("content") or "")) > TEXT_PIECE_MAX for p in parts):
                raise Skip("long_text_piece")
            hits.append(block)
    if not hits:
        raise Skip("link_not_found")
    targets = {_target(p) for block in hits for p in _parts(block)} & gone
    to = {}
    for target in sorted(targets):
        live = client.get_page(target)  # the manifest may be a day old: the target must be in the trash now
        if not isinstance(live, dict) or not (live.get("in_trash") or live.get("archived")):
            raise Skip("target_not_in_trash")
        to[target] = replacement(target, recs)
    edits = []
    for block in hits:
        kind = block["type"]
        body = block.get(kind) or {}

        def swap(parts, to=to):
            return [_relink(p, to) if _target(p) in to else B._rich([p])[0] for p in parts]

        if kind == "table_row":
            cells = body.get("cells") or []
            new, old, field = [swap(c) for c in cells], [B._rich(c) for c in cells], "cells"
        else:
            rich = body.get("rich_text") or []
            new, old, field = swap(rich), B._rich(rich), "rich_text"
        edits.append({"block": block["id"], "kind": kind, "field": field, "new": new, "old": old})
    action = "relink" if any(to.values()) else "unlink"
    return {"case": "broken_link", "action": action, "pages": [pid], "page": page, "read": read, "edits": edits}


def _duplicate(client: Any, ids: list[str], recs: dict, inbound: dict[str, int], never: set[str]) -> dict:
    if len(ids) != 2:
        raise Skip("more_than_two")
    got = []
    for pid in ids:
        page = _fresh(client, pid, recs.get(pid) or {}, never)
        got.append((pid, page, _read(client, pid)))
    (a, pa, ra), (b, pb, rb) = got
    if not _same(pa, ra, pb, rb):
        raise Skip("pages_differ")
    if any(block.get("type") in B.LEAF for block in _blocks(ra) + _blocks(rb)):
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
    if any(_has_comments(client, pid, read) for pid, _, read in got):
        raise Skip("has_comments")
    drop, page, read = next((pid, p, r) for pid, p, r in got if pid != keep)
    return {"case": "duplicate_title", "action": "for_jim_trash_copy", "pages": [drop], "page": page, "read": read}


def _untitled(client: Any, pid: str, rec: dict, inbound: dict[str, int], never: set[str]) -> dict:
    page = _fresh(client, pid, rec, never)
    if audit.title_key(audit.page_title(page)):
        raise Skip("has_title_now")
    read = _read(client, pid)
    plan = {"case": "untitled", "pages": [pid], "page": page, "read": read}
    if not read["top"] and not read["ours"] and not page.get("cover") and not page.get("icon"):
        if inbound.get(pid):
            raise Skip("linked_from_other_pages")
        if _has_comments(client, pid, read):
            raise Skip("has_comments")
        return {**plan, "action": "for_jim_trash_empty"}
    heading = next((t for t in read["top"] if t["block"].get("type") in HEADINGS and t["lines"]), None)
    if heading is None:
        raise Skip("no_heading")
    title = " ".join(heading["lines"][0].split())[:TITLE_MAX]
    if not title or audit.scan_text(title, "title"):
        raise Skip("heading_not_usable")
    return {**plan, "action": "title_from_heading", "title": title}


def _split(client: Any, pid: str, rec: dict, inbound: dict[str, int], never: set[str], addresses: bool) -> dict:
    if not addresses:
        raise Skip("links_by_address_not_scanned")  # a page linked by web address may not be counted yet
    page, read = _fresh(client, pid, rec, never), _read(client, pid)
    if read["ours"]:
        raise Skip("already_split")
    if inbound.get(pid):
        raise Skip("linked_from_other_pages")  # a link to one of its headings would break; the manifest cannot tell
    top = read["top"]
    level = next((h for h in HEADINGS if sum(t["block"].get("type") == h for t in top) >= 2), None)
    if level is None:
        raise Skip("no_headings")
    if top[0]["block"].get("type") != level:
        raise Skip("text_before_first_heading")  # it would stay above the index
    if any(B._retained(t, set()) for t in top):
        raise Skip("blocks_that_stay")  # a block left in place would sit above the index
    anchors = {G._id(t["block"]["id"]) for t in top if t["block"].get("type") in HEADINGS}
    for block in _blocks(read):
        for part in _parts(block):
            link = (part.get("text") or {}).get("link") or {}
            href = str(part.get("href") or link.get("url") or "")
            if "#" in href and G._id(href.rsplit("#", 1)[1]) in anchors:
                raise Skip("links_to_its_headings")
    starts = [n for n, t in enumerate(top) if t["block"].get("type") == level]
    parts = []
    for i, first in enumerate(starts):
        last = starts[i + 1] - 1 if i + 1 < len(starts) else len(top) - 1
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
    if _has_comments(client, pid, read):
        raise Skip("has_comments")
    return {"case": "size", "action": "split_at_headings", "pages": [pid], "page": page, "read": read, "item": item}


def _backup(folder: str, plan: dict) -> str:
    """A new file holding the page and its blocks (not its comments), written before any change; -> its path."""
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


def _shown(parts: list) -> list:
    """What a block's text is made of, for the read-back: words of text, the target of a mention."""
    flat = [p for item in parts for p in (item if isinstance(item, list) else [item])]
    return [_target(p) or ("text", (p.get("text") or {}).get("content", p.get("plain_text", ""))) for p in flat]


def _changed_as_planned(client: Any, plan: dict) -> bool:
    if plan["action"] == "unlink":  # the words must be exactly the same
        return B.read_page(client, plan["pages"][0])["sha256"] == plan["read"]["sha256"]
    for edit in plan["edits"]:  # a new mention shows its own title, so each block is checked part by part
        block = client.call("GET", f"/blocks/{G._id(edit['block'])}") or {}
        if _shown(_parts(block)) != _shown(edit["new"]):
            return False
    return True


def _change(client: Any, plan: dict) -> str:
    """Make one planned change; -> a fixed outcome."""
    pid = plan["pages"][0]
    if plan["action"] in FOR_JIM:
        raise ValueError("for_jim")  # never reached: the run only lists these
    if plan["action"] == "title_from_heading":
        client.update_page_properties(pid, {"title": {"title": rich_text(plan["title"])}})
        return "titled"
    if plan["action"] in ("unlink", "relink"):
        done = []
        try:
            for edit in plan["edits"]:
                _put(client, edit, edit["new"])
                done.append(edit)
            if _changed_as_planned(client, plan):
                return plan["action"] + "ed"
        except NotionError:
            pass
        for edit in done:  # the words changed or a write failed: every edited block gets its old text back
            _put(client, edit, edit["old"])
        return "put_back"
    result = B.apply_item(client, {**plan["item"], "apply": True}, {pid}, remove=True)
    return "split" if result.get("state") == "done" else f"split_{result.get('state')}"


def _print(case: str, ids: list[str], recs: dict) -> str:
    """A fingerprint of a candidate as it stands: it changes when any of its pages is edited."""
    text = "|".join([case, *(f"{i}:{(recs.get(i) or {}).get('edited', '')}" for i in ids)])
    return hashlib.sha256(text.encode()).hexdigest()[:20]


def _save(path: str, state: dict) -> None:
    if path:
        audit.save_state(path, state)


class Damaged(Exception):
    """The state file cannot be trusted: the day's count would be lost."""


def _state(path: str) -> dict:
    """The saved state; {} when there is no file yet. A file that is cut short or of the wrong shape is damaged."""
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        raise Damaged from None
    ok = isinstance(data, dict) and isinstance(data.get("day", ""), str) and isinstance(data.get("changed", 0), int)
    if not ok or not isinstance(data.get("skipped", {}), dict):
        raise Damaged
    return data


def _cost(plan: dict) -> int:
    """Pages a change counts toward the day's limit: a split makes one page per part."""
    return len(plan["item"]["parts"]) if plan["action"] == "split_at_headings" else 1


def run(
    manifest: dict,
    policy: dict | None,
    client: Any,
    apply: bool = False,
    environ=None,
    now: datetime | None = None,
    report: list | None = None,
) -> dict:
    """-> counts only. Refuses everything without the policy file and the system's page ids; refuses a change unless
    the switch is on, a state file is set and a backup folder outside the repository exists."""
    env = os.environ if environ is None else environ
    now = now or datetime.now(timezone.utc)
    if not isinstance(manifest, dict) or not isinstance(manifest.get("pages"), dict):
        return {"mode": "refused", "reason": "manifest_invalid"}
    if not isinstance(policy, dict) or not policy.get("protected") or not policy.get("creative"):
        return {"mode": "refused", "reason": "policy_missing"}  # protected and creative pages must be named
    held = system_ids(env)
    if not held:
        return {"mode": "refused", "reason": "system_ids_missing"}  # canon, rules and the Job Ledger must be known
    folder = (env.get("NOTION_FIXER_BACKUP_DIR") or "").strip()
    state_path = (env.get("NOTION_FIXER_STATE") or "").strip()
    if apply:
        if (env.get("NOTION_FIXER_SWITCH") or "").strip().lower() != "on":
            return {"mode": "refused", "reason": "switch_off"}
        where = Path(folder).resolve() if folder else None
        if where is None or not where.is_dir() or where == REPO or REPO in where.parents:
            return {"mode": "refused", "reason": "backup_dir_missing_or_in_repo"}
        if not state_path:
            return {"mode": "refused", "reason": "state_path_missing"}  # the daily limit lives there
    lock = None
    if state_path:
        lock = os.open(state_path + ".lock", os.O_WRONLY | os.O_CREAT, 0o600)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(lock)
            return {"mode": "refused", "reason": "another_run_holds_the_lock"}
    try:
        return _run(manifest, policy, client, apply, now, report, held, folder, state_path)
    except Damaged:
        return {"mode": "refused", "reason": "state_damaged"}
    finally:
        if lock is not None:
            os.close(lock)  # closing releases the lock


def _run(manifest, policy, client, apply, now, report, held, folder, state_path) -> dict:
    today = now.astimezone(CT).strftime("%Y-%m-%d")
    state = _state(state_path)
    never = _never(policy, held)
    done_today = int(state.get("changed") or 0) if state.get("day") == today else 0
    found, listed, skipped = candidates(manifest, policy, now, held)
    recs = {G._id(k): v for k, v in manifest["pages"].items() if isinstance(v, dict)}
    gone = {k for k, v in recs.items() if v.get("trashed") or v.get("archived")}
    addresses = all(int(v.get("links_v") or 0) >= audit.LINKS_VERSION for k, v in recs.items() if k not in gone)
    inbound: dict[str, int] = {}
    for pid, rec in recs.items():
        if pid not in gone:
            for link in set(rec.get("links") or []):
                inbound[G._id(link)] = inbound.get(G._id(link), 0) + 1
    by_case: dict[str, int] = {}
    for case, _ in found:
        by_case[case] = by_case.get(case, 0) + 1
    before = state.get("skipped") if isinstance(state.get("skipped"), dict) else {}
    prints = {_print(case, ids, recs) for case, ids in found}
    remembered = {p: d for p, d in before.items() if p in prints}  # a fixed or edited page drops out
    would: dict[str, int] = {}
    for_jim: dict[str, int] = {}
    changed: dict[str, int] = {}
    inspected = passed_over = 0
    for case, ids in found:
        if inspected >= INSPECT_MAX or (apply and done_today >= MAX_PER_DAY):
            break
        mark = _print(case, ids, recs)
        if mark in remembered:
            passed_over += 1  # skipped on an earlier run and unchanged since: later pages get the reads
            continue
        inspected += 1
        try:
            if case == "broken_link":
                plan = _unlink(client, ids[0], recs.get(ids[0]) or {}, gone, recs, never)
            elif case == "duplicate_title":
                plan = _duplicate(client, ids, recs, inbound, never)
            elif case == "untitled":
                plan = _untitled(client, ids[0], recs.get(ids[0]) or {}, inbound, never)
            else:
                plan = _split(client, ids[0], recs.get(ids[0]) or {}, inbound, never, addresses)
        except Skip as why:
            skipped[why.reason] = skipped.get(why.reason, 0) + 1
            remembered[mark] = today
            if report is not None:
                report.append({"case": case, "pages": ids, "skip": why.reason})
            continue
        except (NotionError, B.BatchError):
            skipped["read_failed"] = skipped.get("read_failed", 0) + 1  # not remembered: tried again next run
            continue
        if plan["action"] in FOR_JIM:  # listed only: Jim says yes or no to each page himself
            for_jim[plan["action"]] = for_jim.get(plan["action"], 0) + 1
            if report is not None:
                report.append({"case": case, "pages": plan["pages"], "for_jim": plan["action"], "jim_yes": ""})
            continue
        if apply and done_today + _cost(plan) > MAX_PER_DAY:
            skipped["day_limit"] = skipped.get("day_limit", 0) + 1  # not remembered: tried again another day
            continue
        would[plan["action"]] = would.get(plan["action"], 0) + 1
        if apply:
            backup = _backup(folder, plan)
            try:
                outcome = _change(client, plan)
            except Exception as error:  # noqa: BLE001 - one page fails alone; the saved copy stays
                outcome = f"failed_{type(error).__name__}"
            changed[outcome] = changed.get(outcome, 0) + 1
            done_today += _cost(plan)
            _save(state_path, {"day": today, "changed": done_today, "skipped": remembered})
            if report is not None:
                report.append({"case": case, "pages": plan["pages"], "done": outcome, "backup": backup})
        elif report is not None:
            report.append({"case": case, "pages": plan["pages"], "would": plan["action"]})
    _save(state_path, {"day": today, "changed": done_today, "skipped": remembered})
    return {
        "mode": "apply" if apply else "preview",
        "candidates": by_case,
        "inspected": inspected,
        "skipped_on_an_earlier_run": passed_over,
        "not_inspected": len(found) - inspected - passed_over,
        "would_change": would,
        "for_jim": for_jim,
        "per_day_at_most": MAX_PER_DAY,
        "changed_today": done_today,
        "changed": changed,
        "skipped": skipped,
        "listed_only": listed,
        "saved_copy_holds": SAVED_COPY,
        "limits": list(LIMITS),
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
            json.dump({"saved_copy_holds": SAVED_COPY, "limits": list(LIMITS), "pages": report}, file, indent=1)
    out.write(json.dumps(summary, sort_keys=True) + "\n")
    return 0 if summary.get("mode") != "refused" else 2


if __name__ == "__main__":
    raise SystemExit(main())
