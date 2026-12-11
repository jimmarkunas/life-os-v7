"""Governed block-native batch: move a page's text blocks into ordered child pages as block objects, never as text.

An item names one exact page, the revision and SHA-256 it was planned against, and parts (block ranges, or an automatic split).
Dry run (the default) lists the plan and writes nothing. Apply stages each part as a child page by copying the block objects,
checks every child's text equals its part, writes a `reconstruction/v1` manifest, then (only with remove) archives the moved
blocks and proves the logical read equals the original; a failed proof restores them and proves the page is back in its
original order with its original hash (else `restore_unverified`, never `restored`). Unsupported blocks, hidden markers,
attachments, child pages and named ids stay where they are. Copies get new block ids; kept blocks keep theirs. The manifest
records `moved_ids`, each moved block's old id with its copy's new id, so a reference to an old id can be followed.
"""

import hashlib
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from lifeos.platform import hidden, source_lookup
from lifeos.platform.notion import full_width, notion_adapter, reconstruction

MOVABLE = frozenset(
    {
        "paragraph",
        "heading_1",
        "heading_2",
        "heading_3",
        "heading_4",
        "bulleted_list_item",
        "numbered_list_item",
        "to_do",
        "quote",
        "callout",
        "toggle",
        "code",
        "divider",
        "table",
        "table_row",
    }
)
KEEP = {
    "paragraph": ("rich_text", "color"),
    "heading_1": ("rich_text", "color", "is_toggleable"),
    "heading_2": ("rich_text", "color", "is_toggleable"),
    "heading_3": ("rich_text", "color", "is_toggleable"),
    "heading_4": ("rich_text", "color", "is_toggleable"),
    "bulleted_list_item": ("rich_text", "color"),
    "numbered_list_item": ("rich_text", "color"),
    "to_do": ("rich_text", "checked", "color"),
    "quote": ("rich_text", "color"),
    "callout": ("rich_text", "icon", "color"),
    "toggle": ("rich_text", "color"),
    "code": ("rich_text", "language", "caption"),
    "divider": (),
    "table": ("table_width", "has_column_header", "has_row_header"),
    "table_row": ("cells",),
}
MENTIONS = ("page", "database", "user", "date")
LEAF = ("child_page", "child_database")
MAX_ITEMS, MAX_BLOCKS, CHUNK, MAX_PART = 25, 5000, 90, 20_000
TEXT_LIMIT = 1900
STAGE_KEEP = ("v7-", "Source: Granola transcript")
MAX_MANIFEST = (
    100 * 1900
)  # one code block holds at most 100 text elements of the 1,900 characters each `_text_parts` writes


class BatchError(RuntimeError):
    """A fixed reason in `reason`; `detail` carries ids and counts only, never text."""

    def __init__(self, reason, **detail):
        super().__init__(reason)
        self.reason, self.detail = reason, detail


def _key(page_id):
    return str(page_id).lower().replace("-", "")


def _digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _write(client, method, path, body=None):
    """One non-retried write when the client offers it: an uncertain outcome is inspected, never blindly repeated."""
    return (getattr(client, "call_once", None) or client.call)(method, path, body)


def _kids(client, block_id, budget):
    out, cursor = [], None
    while True:
        budget[0] -= 1
        if budget[0] < 0:
            raise BatchError("too_many_calls")
        reply = client.call(
            "GET", f"/blocks/{block_id}/children?page_size=100" + (f"&start_cursor={cursor}" if cursor else "")
        )
        out += [b for b in reply.get("results") or [] if isinstance(b, dict)]
        if not reply.get("has_more"):
            return out
        cursor = reply.get("next_cursor")
        if not isinstance(cursor, str) or not cursor:
            raise BatchError("incomplete_source")


def _tree(client, block, budget, depth=0):
    """{"block", "kids", "lines"}: the block, its nested trees (child pages and databases are not entered) and its text lines."""
    kind = block.get("type")
    kids = []
    if block.get("has_children") and kind not in LEAF:
        if depth > source_lookup.MAX_DEPTH:
            raise BatchError("too_deep")
        kids = [_tree(client, b, budget, depth + 1) for b in _kids(client, block["id"], budget)]
    lines = [line for line in source_lookup._block_lines(block, kind) if line or kind == "code"]
    for kid in kids:
        lines += kid["lines"]
    return {"block": block, "kids": kids, "lines": lines}


NOTE = reconstruction.NAV_NOTE


def _is_ours(tree, titles, ids=()):
    """This operation's own artifacts on the master: its child pages, its navigation note and its manifest block."""
    block = tree["block"]
    kind = block.get("type")
    if kind == "child_page":
        return _key(block["id"]) in ids or (block.get("child_page") or {}).get("title") in titles
    first = tree["lines"][0] if tree["lines"] else ""
    if kind == "paragraph":
        return first == NOTE
    if kind == "code" and '"reconstruction/v1"' in first:
        return True
    return False


def read_page(client, page_id, titles=(), ids=(), budget=None):
    """The page's blocks as trees, split into the original content (`top`) and this operation's own artifacts (`ours`)."""
    budget = budget or [source_lookup.MAX_BLOCK_CALLS]
    page = client.get_page(page_id)
    every = [_tree(client, b, budget) for b in _kids(client, _key(page_id), budget)]
    if len(every) > MAX_BLOCKS:
        raise BatchError("too_many_blocks")
    top = [t for t in every if not _is_ours(t, titles, ids)]
    ours = [t for t in every if _is_ours(t, titles, ids)]
    lines = [line for tree in top for line in tree["lines"]]
    text = "\n".join(lines)
    return {
        "revision": str(page.get("last_edited_time") or ""),
        "top": top,
        "ours": ours,
        "length": len(text),
        "sha256": _digest(text),
    }


def _walk(tree):
    yield tree
    for kid in tree["kids"]:
        yield from _walk(kid)


def _unsupported(tree):
    """The first reason a block cannot be copied as an object, or None."""
    for node in _walk(tree):
        block = node["block"]
        kind = block.get("type")
        body = block.get(kind) or {}
        if kind not in MOVABLE:
            return f"type:{kind}"
        if kind == "callout" and (body.get("icon") or {}).get("type") == "file":
            return "icon:file"
        rich = list(body.get("rich_text") or []) + [part for cell in body.get("cells") or [] for part in cell]
        for part in rich:
            if part.get("type") == "mention" and (part.get("mention") or {}).get("type") not in MENTIONS:
                return "mention"
            if part.get("type") not in ("text", "mention", "equation"):
                return "rich_text"
    return None


def _retained(tree, protect):
    """Why a top-level block stays on the page, or None when it may move."""
    block = tree["block"]
    text = " ".join(tree["lines"][:1])
    if block.get("id") and _key(block["id"]) in protect:
        return "named"
    if hidden.refs(block):
        return "hidden_marker"
    if text.startswith(STAGE_KEEP):
        return "writer_marker"
    return _unsupported(tree)


def plan_item(page, item):
    """The dry-run plan for one read page: parts, what is kept, and the manifest segments (child ids still to come)."""
    protect = {_key(i) for i in item.get("protect") or []}
    top = page["top"]
    why = [_retained(tree, protect) for tree in top]
    index = {_key(tree["block"]["id"]): n for n, tree in enumerate(top)}
    spans = []
    if item.get("parts"):
        for part in item["parts"]:
            first, last = index.get(_key(part.get("from_block", ""))), index.get(_key(part.get("to_block", "")))
            if first is None or last is None or first > last:
                raise BatchError("part_not_found")
            bad = [_key(top[n]["block"]["id"]) for n in range(first, last + 1) if why[n]]
            if bad:
                raise BatchError("part_has_kept_block", blocks=bad)
            spans.append((first, last, str(part.get("title") or "")))
    else:
        limit, n = int((item.get("auto") or {}).get("max_chars") or MAX_PART), 0
        while n < len(top):
            if why[n]:
                n += 1
                continue
            first, size = n, 0
            while (
                n < len(top) and not why[n] and (size == 0 or size + sum(len(x) + 1 for x in top[n]["lines"]) <= limit)
            ):
                size += sum(len(x) + 1 for x in top[n]["lines"])
                n += 1
            if not any(top[i]["lines"] for i in range(first, n)):
                for i in range(
                    first, n
                ):  # a run with no text (a lone divider) is no child page: its empty text would add a stray line
                    why[i] = "no_text"
                continue
            spans.append((first, n - 1, ""))
    if not spans:
        raise BatchError("nothing_to_move")
    prefix = str(item.get("title_prefix") or "Section")
    parts = []
    for number, (first, last, title) in enumerate(spans, 1):
        lines = [line for tree in top[first : last + 1] for line in tree["lines"]]
        parts.append(
            {
                "title": title or f"{number:02d} — {prefix}",
                "blocks": [tree["block"]["id"] for tree in top[first : last + 1]],
                "first": first,
                "last": last,
                "lines": lines,
                "chars": len("\n".join(lines)),
            }
        )
    for a, b in zip(parts, parts[1:]):
        if a["last"] >= b["first"]:
            raise BatchError("parts_overlap")
    moved = {n for part in parts for n in range(part["first"], part["last"] + 1)}
    segments, kept_lines, cursor = [], [], 0

    def kept_run(
        first, last
    ):  # a master fragment: its offsets and hash for the strict proof, its block ids as live anchors
        run = [line for n in range(first, last) for line in top[n]["lines"]]
        if run:
            text, start = "\n".join(run), len("\n".join(kept_lines)) + (1 if kept_lines else 0)
            segments.append(
                {
                    "type": "master",
                    "start": start,
                    "end": start + len(text),
                    "sha256": _digest(text),
                    "block_ids": [_key(top[n]["block"]["id"]) for n in range(first, last)],
                }
            )
            kept_lines.extend(run)

    for part in parts:
        kept_run(cursor, part["first"])
        segments.append({"type": "child", "title": part["title"]})
        cursor = part["last"] + 1
    kept_run(cursor, len(top))
    return {
        "original": {"length": page["length"], "sha256": page["sha256"], "revision": page["revision"]},
        "parts": parts,
        "segments": segments,
        "kept": [
            {"block": top[n]["block"]["id"], "why": why[n] or "outside_parts"}
            for n in range(len(top))
            if n not in moved
        ],
    }


def _rich(parts):
    out = []
    for part in parts or []:
        kind = part.get("type")
        item = {"type": kind, kind: part.get(kind)}
        if kind == "text":
            link = (part.get("text") or {}).get("link")
            item["text"] = {"content": part["text"].get("content", ""), **({"link": link} if link else {})}
        elif kind == "mention":
            item["mention"] = {
                "type": part["mention"]["type"],
                part["mention"]["type"]: part["mention"][part["mention"]["type"]],
            }
        if part.get("annotations"):
            item["annotations"] = part["annotations"]
        pieces = (
            notion_adapter.split_text((item.get("text") or {}).get("content", ""), TEXT_LIMIT) if kind == "text" else []
        )
        if len(pieces) > 1:  # Notion refuses more than 2,000 UTF-16 units in one text element (an emoji counts as two)
            out += [{**item, "text": {**item["text"], "content": piece}} for piece in pieces]
            continue
        out.append(item)
    return out


def _payload(tree):
    block = tree["block"]
    kind = block["type"]
    body = block.get(kind) or {}
    out = {key: body[key] for key in KEEP[kind] if key in body and key not in ("rich_text", "cells", "caption")}
    if "rich_text" in KEEP[kind]:
        out["rich_text"] = _rich(body.get("rich_text"))
    if "caption" in KEEP[kind]:
        out["caption"] = _rich(body.get("caption"))
    if kind == "table_row":
        out["cells"] = [_rich(cell) for cell in body.get("cells") or []]
    payload = {"object": "block", "type": kind, kind: out}
    if kind == "table":
        payload[kind]["children"] = [_payload(kid) for kid in tree["kids"]]
    return payload


def _append(client, parent_id, trees):
    created = []
    for start in range(0, len(trees), CHUNK):
        chunk = trees[start : start + CHUNK]
        reply = _write(client, "PATCH", f"/blocks/{parent_id}/children", {"children": [_payload(t) for t in chunk]})
        results = (reply or {}).get("results") or []
        if len(results) != len(chunk):
            raise BatchError("append_incomplete")
        for tree, made in zip(chunk, results):
            created.append((tree["block"]["id"], made["id"]))
            if tree["kids"] and tree["block"]["type"] != "table":
                created += _append(client, made["id"], tree["kids"])
    return created


def _find_child(top, title):
    for tree in top:
        block = tree["block"]
        if block.get("type") == "child_page" and (block.get("child_page") or {}).get("title") == title:
            return block["id"]
    return None


def _pair(originals, copies, out):
    """Pair each moved block with its copy by position, nested blocks too; a different shape is refused, never guessed."""
    if len(originals) != len(copies):
        raise BatchError("id_map_mismatch")
    for old, new in zip(originals, copies):
        if old["block"].get("type") != new["block"].get("type"):
            raise BatchError("id_map_mismatch")
        out[_key(old["block"]["id"])] = _key(new["block"]["id"])
        _pair(old["kids"], new["kids"], out)
    return out


def _moved_ids(client, plan, top, child_ids, budget):
    """{old block id: new block id} for every moved block, read back from the child pages (copied now or by an earlier run)."""
    out = {}
    for part, child in zip(plan["parts"], child_ids):
        wanted = set(part["blocks"])
        originals = [t for t in top if t["block"]["id"] in wanted]
        copies = [_tree(client, b, budget) for b in _kids(client, _key(child), budget)]
        if len(copies) == len(originals) + 1 and _empty_paragraph(copies[0]["block"]):
            copies = copies[1:]  # the page template's blank first block is not a copy
        _pair(originals, copies, out)
    return out


def _manifest(plan, child_ids, moved_ids=None):
    segments, ids, parts = [], iter(child_ids), iter(plan["parts"])
    for seg in plan["segments"]:
        segments.append(
            {"type": "child", "page_id": next(ids), "blocks": len(next(parts)["blocks"])}
            if seg["type"] == "child"
            else seg
        )
    return {
        "schema": reconstruction.SCHEMA,
        "serializer": source_lookup.SERIALIZER,
        "unit": "code_points",
        "hash": "sha256",
        "join": "\n",
        "original": {"length": plan["original"]["length"], "sha256": plan["original"]["sha256"]},
        "segments": segments,
        "excluded_blocks": [],  # a batch master holds only its fragments, sections and navigation: nothing else to leave out
        "arrangement": reconstruction._batch_layout(segments),  # kept fragments stay in place; sections follow them
        "moved_ids": moved_ids or {},
    }


def _verify_logical(client, page_id):
    fetch = source_lookup.notion_fetch(client)
    now = datetime.now(timezone.utc)
    master = fetch(_key(page_id))
    text, info = reconstruction.logical_text(
        master["text"], lambda k: fetch(k), source_lookup.SERIALIZER, now, timedelta(days=36500), (_key(page_id),)
    )
    return text, info


def _empty_paragraph(block):
    body = block.get("paragraph") or {}
    return (
        block.get("type") == "paragraph"
        and not block.get("has_children")
        and not source_lookup._plain(body.get("rich_text")).strip()
    )


def _trim_template(client, page_id, expected):
    """The Full Width template can leave one blank first block on a new page. Archive it (and only it) so the page holds
    exactly the copied blocks; any other surplus is an error, never trimmed."""
    kids = _kids(client, page_id, [source_lookup.MAX_BLOCK_CALLS])
    extra = len(kids) - expected
    if extra == 0:
        return
    if extra < 0 or extra > 1 or not _empty_paragraph(kids[0]):
        raise BatchError("child_block_count", child=page_id)
    _write(client, "DELETE", f"/blocks/{_key(kids[0]['id'])}")


def _text_parts(text, size=1900):
    """Notion allows 2,000 characters in one text element, so a long manifest is several elements (the reader joins them)."""
    return [{"type": "text", "text": {"content": text[n : n + size]}} for n in range(0, len(text), size)]


def _stage(client, page_id, plan, top, make_page, made, copied):
    """Create or reuse each part's child page and prove its text; -> child ids in part order."""
    fetch = source_lookup.notion_fetch(client)
    ids = []
    for part in plan["parts"]:
        want = "\n".join(part["lines"])
        existing = _find_child(top, part["title"])
        if existing:
            if fetch(_key(existing))["text"] != want:
                raise BatchError("child_exists_mismatch", child=existing)
            ids.append(existing)
            continue
        child = make_page(client, _key(page_id), part["title"])
        made.append(child)
        trees = [t for t in top if t["block"]["id"] in set(part["blocks"])]
        copied.append(len(_append(client, _key(child), trees)))
        _trim_template(client, _key(child), len(part["blocks"]))
        if fetch(_key(child))["text"] != want:
            raise BatchError("child_text_differs", child=child)
        ids.append(child)
    return ids


def _titles(item):
    given = [str(p.get("title")) for p in item.get("parts") or [] if p.get("title")]
    prefix = str(item.get("title_prefix") or "Section")
    return set(given) | {f"{n:02d} — {prefix}" for n in range(1, 100)}


def _manifest_of(read):
    for tree in read["ours"]:
        if tree["block"].get("type") == "code":
            try:
                return json.loads(tree["lines"][0].split("\n", 1)[1].rsplit("\n```", 1)[0])
            except (ValueError, IndexError):
                return None
    return None


def apply_item(client, item, allow, remove=False, make_page=None, budget=None):
    """Run one item. -> {"page_id", "state", ...ids and counts}. States: planned, already_done, staged, done, restored."""
    page_id = _key(item.get("page_id", ""))
    if page_id not in allow:
        raise BatchError("not_allowlisted", page=page_id)
    titles = _titles(item)
    page = read_page(client, page_id, titles, (), budget)
    manifest = _manifest_of(page)
    want = item.get("expect_sha256")
    if item.get("apply") and manifest and manifest["original"]["sha256"] == want and page["sha256"] != want:
        text, _ = _verify_logical(client, page_id)  # the blocks are already moved: prove it, change nothing
        if _digest(text) != want or len(text) != manifest["original"]["length"]:
            raise BatchError("done_but_unverified", page=page_id)
        return {"page_id": page_id, "state": "already_done", "verified": True, "original": manifest["original"]}
    plan = plan_item(page, item)
    base = {
        "page_id": page_id,
        "original": plan["original"],
        "parts": [{"title": p["title"], "blocks": len(p["blocks"]), "chars": p["chars"]} for p in plan["parts"]],
        "kept": len(plan["kept"]),
    }
    if not item.get("apply"):
        return {**base, "state": "planned"}
    fresh = not page["ours"]
    if plan["original"]["sha256"] != want or (fresh and item.get("expect_revision") != plan["original"]["revision"]):
        raise BatchError("revision_or_hash_changed", page=page_id)
    make_page = make_page or full_width.create
    made, copied = [], []
    try:
        child_ids = _stage(client, page_id, plan, page["top"] + page["ours"], make_page, made, copied)
    except Exception:
        for stub in made:  # a half-copied child made by this run goes; one that was already there is never touched
            try:
                _write(client, "PATCH", f"/pages/{_key(stub)}", {"archived": True})
            except Exception:  # noqa: BLE001
                pass
        raise
    mine = [_key(c) for c in child_ids]
    again = read_page(client, page_id, titles, mine, budget)
    if again["sha256"] != want:
        raise BatchError("page_changed_while_staging", page=page_id)
    cleanup = [t["block"]["id"] for t in again["ours"] if t["block"].get("type") != "child_page"]
    moved_ids = {}
    if not manifest:
        moved_ids = _moved_ids(client, plan, page["top"], child_ids, budget or [source_lookup.MAX_BLOCK_CALLS])
        body = _manifest(plan, child_ids, moved_ids)
        if len(json.dumps(body)) > MAX_MANIFEST:
            raise BatchError("manifest_too_large", page=page_id, mapped=len(moved_ids))
        code = {
            "object": "block",
            "type": "code",
            "code": {"language": "json", "rich_text": _text_parts(json.dumps(body))},
        }
        note = {
            "object": "block",
            "type": "paragraph",
            "paragraph": {"rich_text": [{"type": "text", "text": {"content": NOTE}}]},
        }
        made_blocks = (_write(client, "PATCH", f"/blocks/{page_id}/children", {"children": [note, code]}) or {}).get(
            "results"
        ) or []
        cleanup += [m["id"] for m in made_blocks]
    result = {**base, "children": mine, "state": "staged", "copied_blocks": sum(copied), "mapped": len(moved_ids)}
    if not remove:
        return result
    moved = [b for p in plan["parts"] for b in p["blocks"]]
    done = []
    try:
        for block_id in moved:
            _write(client, "DELETE", f"/blocks/{_key(block_id)}")
            done.append(block_id)
        text, _ = _verify_logical(client, page_id)
        if len(text) != plan["original"]["length"] or _digest(text) != plan["original"]["sha256"]:
            raise BatchError("logical_mismatch")
    except Exception as error:
        for block_id in done:
            _write(client, "PATCH", f"/blocks/{_key(block_id)}", {"in_trash": False})
        for block_id in cleanup:
            _write(client, "DELETE", f"/blocks/{_key(block_id)}")
        order = [_key(t["block"]["id"]) for t in again["top"]]
        check = _restore_order(client, page_id, order, titles, mine, want, budget)
        return {
            **result,
            "state": "restored" if check["ok"] else "restore_unverified",
            "reason": getattr(error, "reason", "verify_failed"),
            "restored": len(done),
            **{k: v for k, v in check.items() if k != "ok"},
        }
    return {**result, "state": "done", "moved": len(moved), "verified": True}


def _page_order(client, page_id, titles, mine, budget):
    """-> (every live top-level block id in page order, the hash of the page's own content)."""
    page = read_page(client, page_id, titles, mine, budget)
    return [_key(b["id"]) for b in _kids(client, _key(page_id), budget or [source_lookup.MAX_BLOCK_CALLS])], page[
        "sha256"
    ]


def _restore_order(client, page_id, order, titles, mine, want, budget):
    """Prove a restore put the page back exactly: its own blocks in their original order, then this run's child pages, and its
    hash the original.

    Notion can put an un-trashed block at the end of the page instead of its old place. Then every block from the first one
    out of place onward (the page's own blocks and this run's child pages) is trashed and un-trashed again in the expected
    order, so each lands last in turn: the order comes back and every block keeps its id. Anything still not exact is
    `restore_unverified` with the page id and positions, never reported as restored. -> {"ok", ...ids and counts}."""
    live, digest = _page_order(client, page_id, titles, mine, budget)
    children = set(mine)
    expected = order + [i for i in live if i in children]
    if live == expected and digest == want:
        return {"ok": True}
    if sorted(live) != sorted(expected):
        return {
            "ok": False,
            "restore_problem": "blocks_missing_or_extra",
            "live_blocks": len(live),
            "blocks": len(expected),
        }
    first = next((n for n, (a, b) in enumerate(zip(live, expected)) if a != b), len(expected))
    for block_id in expected[first:]:
        _write(client, "DELETE", f"/blocks/{block_id}")
    for block_id in expected[first:]:
        _write(client, "PATCH", f"/blocks/{block_id}", {"in_trash": False})
    live, digest = _page_order(client, page_id, titles, mine, budget)
    if live == expected and digest == want:
        return {"ok": True, "reordered": len(expected) - first}
    return {
        "ok": False,
        "restore_problem": "order_or_hash_differs",
        "first_out_of_place": next((n for n, (a, b) in enumerate(zip(live, expected)) if a != b), None),
        "reordered": len(expected) - first,
    }


def run_batch(client, spec, apply=False, remove=False, make_page=None, workers=1):
    """Allowlist, bounds and a worker pool around apply_item. Items never share a page. Each item succeeds or fails alone."""
    allow = {_key(i) for i in spec.get("allow") or []}
    items = list(spec.get("items") or [])
    if not allow or not items or len(items) > MAX_ITEMS:
        raise BatchError("bad_batch", items=len(items))
    pages = [_key(item.get("page_id", "")) for item in items]
    if len(set(pages)) != len(pages):
        raise BatchError("duplicate_page")
    lock = threading.Lock()
    out = {}

    def one(item):
        key = _key(item.get("page_id", ""))
        try:
            result = apply_item(client, {**item, "apply": apply}, allow, remove, make_page)
        except BatchError as error:
            result = {"page_id": key, "state": "refused", "reason": error.reason, **error.detail}
        except Exception as error:  # noqa: BLE001
            result = {"page_id": key, "state": "failed", "reason": type(error).__name__}
        with lock:
            out[key] = result

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        list(pool.map(one, items))
    return [out[key] for key in pages]


def _lines_of(block, children):
    kind = block.get("type")
    out = [line for line in source_lookup._block_lines(block, kind) if line or kind == "code"]
    if block.get("has_children") and kind not in LEAF:
        for kid in children(block["id"]):
            out += _lines_of(kid, children)
    return out


def rebuilt_top_level(top, children):
    """The original ordered top-level blocks of a compacted page, or None when the page has no manifest (an intact page).

    `top` is the page's own blocks and `children(block_id)` lists a page's or block's blocks. A page that has a manifest must check
    out completely or this raises BatchError with a fixed reason: an unreadable or second manifest, a wrong serializer, a child
    page the manifest names but the page does not hold, a kept fragment that no longer matches its hash, blocks the manifest does
    not account for, or a rebuilt text whose length or SHA-256 differs from the recorded original.
    """
    code = [
        b
        for b in top
        if b.get("type") == "code"
        and '"reconstruction/v1"' in source_lookup._plain((b.get("code") or {}).get("rich_text"))
    ]
    if not code:
        return None
    if len(code) > 1:
        raise BatchError("manifest_ambiguous")
    try:
        manifest = json.loads(source_lookup._plain(code[0]["code"]["rich_text"]))
        original, segments = manifest["original"], manifest["segments"]
        valid = (
            manifest.get("schema") == reconstruction.SCHEMA
            and manifest.get("serializer") == source_lookup.SERIALIZER
            and manifest.get("join") == "\n"
            and type(original["length"]) is int
            and isinstance(original["sha256"], str)
            and isinstance(segments, list)
            and segments
        )
    except (ValueError, KeyError, TypeError):
        raise BatchError("manifest_invalid") from None
    if not valid:
        raise BatchError("manifest_invalid")
    named = [_key(seg.get("page_id", "")) for seg in segments if isinstance(seg, dict) and seg.get("type") == "child"]
    held = {_key(b["id"]) for b in top if b.get("type") == "child_page"}
    if len(set(named)) != len(named) or not set(named) <= held:
        raise BatchError("child_missing")
    mine = {_key(code[0]["id"])} | set(named)
    kept = []
    for block in top:
        if _key(block["id"]) in mine or (
            block.get("type") == "paragraph" and " ".join(source_lookup._block_lines(block, "paragraph")) == NOTE
        ):
            continue
        if block.get("has_children") and block.get("type") not in LEAF:
            raise BatchError("kept_block_nested")
        kept.append(block)
    spans, cursor, lines = [], 0, []
    for block in kept:
        own = [
            line for line in source_lookup._block_lines(block, block.get("type")) if line or block.get("type") == "code"
        ]
        if not own:
            raise BatchError("kept_block_empty")
        text = "\n".join(own)
        spans.append((cursor, cursor + len(text)))
        cursor += len(text) + 1
        lines += own
    body, out, at = "\n".join(lines), [], 0
    for seg in segments:
        kind = seg.get("type") if isinstance(seg, dict) else None
        if kind == "master":
            start, end = seg.get("start"), seg.get("end")
            if (
                type(start) is not int
                or type(end) is not int
                or not 0 <= start < end <= len(body)
                or seg.get("sha256") != _digest(body[start:end])
            ):
                raise BatchError("fragment_mismatch")
            first = at
            while at < len(kept) and spans[at][0] >= start and spans[at][1] <= end:
                out.append(kept[at])
                at += 1
            if at == first or spans[at - 1][1] != end:
                raise BatchError("fragment_misaligned")
        elif kind == "child":
            kids = children(_key(seg["page_id"]))
            if kids and _empty_paragraph(kids[0]):  # the page template's blank first block holds no transcript
                kids = kids[1:]
            if seg.get("blocks") is not None and len(kids) != seg["blocks"]:
                raise BatchError("child_block_count")
            out += kids
        else:
            raise BatchError("manifest_invalid")
    if at != len(kept):
        raise BatchError("blocks_unaccounted")
    text = "\n".join(line for block in out for line in _lines_of(block, children))
    if len(text) != original["length"] or _digest(text) != original["sha256"]:
        raise BatchError("transcript_changed")
    return out
