"""Two governed steps around the block batch, for a section that is itself a child of a reconstructed master.

`unwrap`: a page whose whole text sits inside one toggle heading cannot be split, because the batch moves top-level
blocks. A plain copy of the heading and copies of its blocks are appended, then the toggle goes to the trash with the
originals inside it (the API cannot turn a toggle heading plain). The page's text is the same lines in the same order, so its SHA-256 must not change; if it does, everything
is put back and the result says so.

`mark_logical`: once the section is a master itself, its parent's `reconstruction/v1` segment for it gets `logical`, so
the reader assembles the section from its own sections. The parent's strict rebuild must still equal its recorded
original; if it does not, the old manifest is written back.

Both default to a dry run, refuse a page that changed since the plan, and print ids, counts and hashes only."""

import copy
import json

from lifeos.platform.notion import block_batch as B

HEADINGS = ("heading_1", "heading_2", "heading_3")


def _view(read):
    return {"length": read["length"], "sha256": read["sha256"], "revision": read["revision"]}


def _append_top(client, page_id, trees):
    """Copy top-level trees in order to the end of the page (the heading is its only block, so they land right after it;
    the API version in use has no plain `after`); -> the new top-level ids."""
    made = []
    for start in range(0, len(trees), B.CHUNK):
        chunk = trees[start : start + B.CHUNK]
        body = {"children": [B._payload(t) for t in chunk]}
        results = (B._write(client, "PATCH", f"/blocks/{B._key(page_id)}/children", body) or {}).get("results") or []
        if len(results) != len(chunk):
            raise B.BatchError("append_incomplete")
        for tree, new in zip(chunk, results, strict=True):
            made.append(new["id"])
            if tree["kids"] and tree["block"]["type"] != "table":
                B._append(client, new["id"], tree["kids"])
    return made


def unwrap(client, page_id, expect_sha256="", apply=False):
    read = B.read_page(client, page_id, B._titles({}))
    if read["ours"]:
        raise B.BatchError("already_split", page=B._key(page_id))
    top = read["top"]
    head = top[0] if len(top) == 1 else None
    kind = head["block"].get("type") if head else None
    if kind not in HEADINGS or not (head["block"].get(kind) or {}).get("is_toggleable") or not head["kids"]:
        raise B.BatchError("not_one_toggle", page=B._key(page_id), top=len(top))
    bad = sorted({why for why in (B._unsupported(k) for k in head["kids"]) if why})
    if bad:
        raise B.BatchError("unsupported_block", why=bad)
    result = {"page_id": B._key(page_id), "original": _view(read), "blocks": len(head["kids"]), "state": "planned"}
    if not apply:
        return result
    if read["sha256"] != expect_sha256:
        raise B.BatchError("revision_or_hash_changed", page=B._key(page_id))
    head_id = head["block"]["id"]
    plain = {**head, "kids": [], "block": {**head["block"], kind: {**head["block"][kind], "is_toggleable": False}}}
    made, trashed, step = [], False, "copy"
    try:
        made = _append_top(client, page_id, [plain, *head["kids"]])  # a plain copy of the heading, then its blocks
        step = "trash_toggle"
        B._write(client, "DELETE", f"/blocks/{B._key(head_id)}")  # the toggle goes with the originals inside it
        trashed = True
        step = "proof"
        after = B.read_page(client, page_id, B._titles({}))
        if after["sha256"] != read["sha256"] or len(after["top"]) != 1 + len(head["kids"]):
            raise B.BatchError("unwrap_mismatch")
    except Exception as error:
        if trashed:
            B._write(client, "PATCH", f"/blocks/{B._key(head_id)}", {"in_trash": False})
        for block_id in made:
            B._write(client, "DELETE", f"/blocks/{B._key(block_id)}")
        back = B.read_page(client, page_id, B._titles({}))
        return {
            **result,
            "state": "restored" if back["sha256"] == read["sha256"] else "restore_unverified",
            "reason": getattr(error, "reason", None) or str(error)[:40] or type(error).__name__,
            "failed_step": step,
        }
    return {**result, "state": "done", "verified": True, "moved": len(made)}


def _manifest_block(read):
    for tree in read["ours"]:
        if tree["block"].get("type") == "code":
            return tree["block"]["id"], B._manifest_of(read)
    return None, None


def _write_manifest(client, block_id, manifest):
    body = {"code": {"language": "json", "rich_text": B._text_parts(json.dumps(manifest))}}
    B._write(client, "PATCH", f"/blocks/{B._key(block_id)}", body)


def mark_logical(client, parent_id, child_id, apply=False):
    parent = B.read_page(client, parent_id, set(), ())
    block_id, manifest = _manifest_block(parent)
    if not manifest:
        raise B.BatchError("parent_not_reconstructed", page=B._key(parent_id))
    segments = [s for s in manifest.get("segments") or [] if B._key(s.get("page_id", "")) == B._key(child_id)]
    if len(segments) != 1 or segments[0].get("type") != "child":
        raise B.BatchError("not_a_section", page=B._key(child_id))
    if not B._manifest_of(B.read_page(client, child_id, B._titles({}))):
        raise B.BatchError("section_not_split", page=B._key(child_id))
    result = {"page_id": B._key(parent_id), "section": B._key(child_id), "original": manifest["original"]}
    if segments[0].get("logical") is True:
        text, _ = B._verify_logical(client, parent_id)
        return {**result, "state": "already_done", "verified": B._digest(text) == manifest["original"]["sha256"]}
    if not apply:
        return {**result, "state": "planned"}
    updated = copy.deepcopy(manifest)
    for segment in updated["segments"]:
        if B._key(segment.get("page_id", "")) == B._key(child_id):
            segment["logical"] = True
    _write_manifest(client, block_id, updated)
    try:
        text, _ = B._verify_logical(client, parent_id)
        if len(text) != manifest["original"]["length"] or B._digest(text) != manifest["original"]["sha256"]:
            raise B.BatchError("logical_mismatch")
    except Exception as error:
        _write_manifest(client, block_id, manifest)
        return {**result, "state": "restored", "reason": getattr(error, "reason", type(error).__name__)}
    return {**result, "state": "done", "verified": True}


# --- reorganize: split a master's kept text further, rebuilding its manifest from the live document ---------------------

from datetime import datetime, timezone  # noqa: E402

from lifeos.platform import source_lookup as S  # noqa: E402
from lifeos.platform.notion import full_width, reconstruction as R  # noqa: E402


def _live_plan(master, manifest):
    """The live document's units in order, as the reader builds them: ("master", [block ids]) or ("child", segment)."""
    fence = R._fence(master["text"])
    segments = manifest["segments"]
    if not all(isinstance(s.get("block_ids"), list) for s in segments if s["type"] == "master"):
        raise B.BatchError("needs_anchor_upgrade")
    top = master["top"]
    _, unit, other = R._classify(segments, top, fence)
    units = R._units(segments)
    arrangement = manifest.get("arrangement") or units
    excluded = {R.page_key(e["id"]) for e in manifest.get("excluded_blocks") or [] if isinstance(e, dict)}
    new = {b["id"] for b in other if b["id"] not in excluded}
    if any(b["type"] == "child_page" and b["id"] in new for b in top):
        raise B.BatchError("unlisted_child")
    plan = []
    if arrangement == units:
        for block in top:
            n = unit.get(block["id"])
            if n is not None and segments[n]["type"] == "child":
                plan.append(("child", segments[n]))
            elif n is not None or block["id"] in new:
                if not plan or plan[-1][0] != "master":
                    plan.append(("master", []))
                plan[-1][1].append(block["id"])
    else:
        kept, after = {n: [] for n in units if segments[n]["type"] == "master"}, None
        for block in top:
            n = unit.get(block["id"])
            if n is not None:
                after = n if segments[n]["type"] == "master" else None
                if after is not None:
                    kept[n].append(block["id"])
            elif block["id"] in new:
                if after is None:
                    raise B.BatchError("live_layout_ambiguous")
                kept[after].append(block["id"])
        plan = [("master", kept[n]) if segments[n]["type"] == "master" else ("child", segments[n]) for n in units]
    return [unit_ for unit_ in plan if unit_[0] == "child" or unit_[1]]


def _slice_rich(parts, start, end):
    """The rich-text items covering characters [start, end) of their joined plain text, cut inside text items only."""
    out, at = [], 0
    for part in parts:
        text = str(part.get("plain_text") or "")
        a, b = max(start, at), min(end, at + len(text))
        if a < b:
            if part.get("type") != "text" and (a > at or b < at + len(text)):
                raise B.BatchError("cut_inside_mention")
            piece = dict(part)
            if part.get("type") == "text":
                piece["text"] = {**part["text"], "content": text[a - at : b - at]}
                piece["plain_text"] = text[a - at : b - at]
            out.append(piece)
        at += len(text)
    return out


def _line_starts(text):
    starts, at = [0], 0
    for line in text.split("\n")[:-1]:
        at += len(line) + 1
        starts.append(at)
    return starts


def reorganize(client, page_id, apply=False, max_chars=10_000, cuts=None, drop=None, prefix="Part", make_page=None):
    """Split a reconstructed master's kept text into more sections; rebuild its manifest from the live document.

    Every movable run of kept blocks becomes sections of at most `max_chars`; blocks the batch cannot copy stay as kept
    fragments. A kept run that is one long paragraph is cut at line starts (`cuts`, else by size) into one-paragraph
    sections. `drop` = [first line, last line] of that paragraph removes an exact duplicate of an earlier span. The new
    manifest's original is the live document (less the dropped span); the strict proof and the live read must both equal
    it, or everything is put back. -> result with ids, counts and hashes only."""
    key = B._key(page_id)
    fetch = S.notion_fetch(client)
    now = datetime.now(timezone.utc)
    master = fetch(key)
    live, info = R.live_text(master, lambda k: fetch(k), S.SERIALIZER, now, (key,))
    read = B.read_page(client, page_id, set())
    code_id, manifest = _manifest_block(read)
    if not manifest:
        raise B.BatchError("not_reconstructed", page=key)
    trees = {B._key(t["block"]["id"]): t for t in read["top"]}
    lines_of = {b["id"]: b["lines"] for b in master["top"]}
    units, drop_text = [], ""  # ("keep", [ids]) | ("child", segment) | ("new", {"trees"} or {"rich", "text"})
    for kind, item in _live_plan(master, manifest):
        if kind == "child":
            units.append(("child", item))
            continue
        run = []
        for block_id in item:
            tree = trees.get(block_id)
            body = (tree["block"].get("paragraph") or {}) if tree else {}
            text = "\n".join(lines_of.get(block_id) or [])
            long_paragraph = tree and tree["block"]["type"] == "paragraph" and "\n" in text and len(text) > max_chars
            if long_paragraph or tree is None or B._unsupported(tree):
                units.extend(_parts(run, trees, max_chars))
                run = []
            if long_paragraph:
                pieces, drop_text = _cut_paragraph(text, body.get("rich_text") or [], max_chars, cuts, drop)
                units.extend(("new", piece) for piece in pieces)
                units.append(("gone", [block_id]))
            elif tree is None or B._unsupported(tree):
                units.append(("keep", [block_id]))
            else:
                run.append(block_id)
        units.extend(_parts(run, trees, max_chars))
    want = live
    if drop_text:  # the second, duplicate copy goes; the first stays
        first = live.find(drop_text)
        second = live.find(drop_text, first + 1)
        if first < 0 or second < 0 or live.count(drop_text) != 2:
            raise B.BatchError("drop_not_a_duplicate")
        want = live[:second] + live[second + len(drop_text) :]
    texts = []
    for kind, item in units:
        if kind == "keep":
            kept_text = "\n".join(line for b in item for line in lines_of.get(b) or [])
            if kept_text:
                texts.append(kept_text)
        elif kind == "child":
            got = fetch(B._key(item["page_id"]))
            texts.append(
                got["text"]
                if item.get("logical") is not True
                else R.live_text(got, lambda k: fetch(k), S.SERIALIZER, now, (key, B._key(item["page_id"])))[0]
            )
        elif kind == "new":
            texts.append(item["text"])
    joined = manifest["join"].join(texts)
    new_parts = [item for kind, item in units if kind == "new"]
    result = {
        "page_id": key,
        "live": {"length": len(live), "sha256": B._digest(live)},
        "new_original": {"length": len(want), "sha256": B._digest(want)},
        "sections_now": sum(1 for k, _ in units if k == "child"),
        "new_sections": [len(p["text"]) for p in new_parts],
        "kept_fragments": sum(1 for k, _ in units if k == "keep"),
        "dropped": len(drop_text),
    }
    if joined != want:
        raise B.BatchError("plan_does_not_rebuild", **{k: result[k] for k in ("live", "new_original")})
    if not new_parts:
        raise B.BatchError("nothing_to_move")
    if not apply:
        return {**result, "state": "planned"}
    return _apply_reorganize(client, key, read, code_id, manifest, units, want, info, result, prefix, make_page)


def _parts(block_ids, trees, max_chars):
    """Consecutive movable blocks -> new sections of at most max_chars (a block larger than that is one section)."""
    out, group, size = [], [], 0
    for block_id in block_ids:
        lines = trees[block_id]["lines"]
        add = sum(len(x) + 1 for x in lines)
        if group and size + add > max_chars:
            out.append(group)
            group, size = [], 0
        group.append(block_id)
        size += add
    if group:
        out.append(group)
    units = []
    for g in out:  # a divider or blank line travels with its text; a group with no text at all stays where it is
        text = "\n".join(line for b in g for line in trees[b]["lines"])
        units.append(("new", {"blocks": g, "text": text, "trees": [trees[b] for b in g]}) if text else ("keep", g))
    return units


def _cut_paragraph(text, rich, max_chars, cuts, drop):
    """One long paragraph -> one-paragraph pieces at line starts, the dropped span (with its newline) left out."""
    lines = text.split("\n")
    starts = _line_starts(text)
    gone = set()
    dropped = ""
    if drop:
        first, last = int(drop[0]), int(drop[1])
        span = "\n".join(lines[first : last + 1])
        if text.count(span) != 2 or text.find(span) == starts[first]:
            raise B.BatchError("drop_not_a_duplicate")
        gone = set(range(first, last + 1))
        dropped = span + "\n" if last + 1 < len(lines) else "\n" + span
    marks = sorted({0, *[int(c) for c in cuts or []]})
    pieces = []
    for n, a in enumerate(marks):
        b = marks[n + 1] if n + 1 < len(marks) else len(lines)
        kept = [i for i in range(a, b) if i not in gone]
        while kept:  # within a reading, more pieces by size
            take, size = [], 0
            for i in kept:
                if take and size + len(lines[i]) + 1 > max_chars:
                    break
                take.append(i)
                size += len(lines[i]) + 1
            kept = kept[len(take) :]
            groups = [[take[0]]]
            for i in take[1:]:  # a dropped span inside a piece splits its character range
                if i == groups[-1][-1] + 1:
                    groups[-1].append(i)
                else:
                    groups.append([i])
            piece_rich, piece_text = [], []
            for g in groups:
                s, e = starts[g[0]], starts[g[-1]] + len(lines[g[-1]])
                if piece_rich:
                    piece_rich.append({"type": "text", "text": {"content": "\n", "link": None}, "plain_text": "\n"})
                piece_rich += _slice_rich(rich, s, e)
                piece_text.append(text[s:e])
            pieces.append({"rich": piece_rich, "text": "\n".join(piece_text)})
    return pieces, dropped


def _apply_reorganize(client, key, read, code_id, manifest, units, want, info, result, prefix, make_page):
    make_page = make_page or full_width.create
    taken = {
        (t["block"].get("child_page") or {}).get("title") for t in read["top"] if t["block"]["type"] == "child_page"
    }
    made, archived, written = {}, [], False
    number = 0
    try:
        for index, (kind, item) in enumerate(units):
            if kind != "new":
                continue
            number += 1
            title = f"{number:02d} — {prefix}"
            if title in taken:
                raise B.BatchError("title_taken")
            page = B._key(make_page(client, key, title))
            made[index] = page
            if "trees" in item:
                B._append(client, page, item["trees"])
                B._trim_template(client, page, len(item["trees"]))
            else:
                block = {"object": "block", "type": "paragraph", "paragraph": {"rich_text": B._rich(item["rich"])}}
                B._write(client, "PATCH", f"/blocks/{page}/children", {"children": [block]})
                B._trim_template(client, page, 1)
            if S.notion_fetch(client)(page)["text"] != item["text"]:
                raise B.BatchError("section_text_differs")
        for kind, item in units:
            for block_id in item["blocks"] if kind == "new" and "blocks" in item else item if kind == "gone" else []:
                B._write(client, "DELETE", f"/blocks/{B._key(block_id)}")
                archived.append(block_id)
        master = S.notion_fetch(client)(key)
        fence = R._fence(master["text"])
        blocks = [b for b in master["top"] if not (b["type"] == "code" and "\n".join(b["lines"]) == fence)]
        joined, spans = "", {}
        for block in blocks:
            if not block["lines"]:
                continue
            if joined:
                joined += "\n"
            start = len(joined)
            joined += "\n".join(block["lines"])
            spans[block["id"]] = (start, len(joined))
        segments, unit = [], {}
        for index, (kind, item) in enumerate(units):
            if kind == "keep":
                ids = [b for b in item if b in spans]
                if not ids:
                    continue
                order = [n for n, b in enumerate(blocks) if b["id"] in set(ids)]
                start, end = spans[ids[0]][0], spans[ids[-1]][1]
                segments.append(
                    {
                        "type": "master",
                        "start": start,
                        "end": end,
                        "sha256": B._digest(joined[start:end]),
                        "block_ids": ids,
                    }
                )
                if order != list(range(order[0], order[0] + len(order))):
                    raise B.BatchError("kept_fragment_split")
                for b in item:
                    unit[b] = len(segments) - 1
            elif kind == "child":
                segments.append(item)
                unit[B._key(item["page_id"])] = len(segments) - 1
            elif kind == "new":
                segments.append({"type": "child", "page_id": made[index], "blocks": len(item.get("trees") or [1])})
                unit[made[index]] = len(segments) - 1
        arrangement = R._projection(master["top"], unit)
        if arrangement is None:
            raise B.BatchError("layout_not_projectable")
        updated = {
            **{k: v for k, v in manifest.items() if k != "moved_ids"},
            "original": {"length": len(want), "sha256": B._digest(want)},
            "segments": segments,
            "arrangement": arrangement,
        }
        _write_manifest(client, code_id, updated)
        written = True
        strict, _ = B._verify_logical(client, key)
        fetch = S.notion_fetch(client)
        live, details = R.live_text(fetch(key), lambda k: fetch(k), S.SERIALIZER, datetime.now(timezone.utc), (key,))
        if strict != want or live != want or details.get("matches_original") is not True:
            raise B.BatchError("rebuild_mismatch")
    except Exception as error:
        if written:
            _write_manifest(client, code_id, manifest)
        for block_id in archived:
            B._write(client, "PATCH", f"/blocks/{B._key(block_id)}", {"in_trash": False})
        for page in made.values():
            B._write(client, "PATCH", f"/pages/{page}", {"archived": True})
        fetch = S.notion_fetch(client)
        try:
            back, _ = R.live_text(fetch(key), lambda k: fetch(k), S.SERIALIZER, datetime.now(timezone.utc), (key,))
            same = B._digest(back) == result["live"]["sha256"]
        except Exception:  # noqa: BLE001
            same = False
        return {
            **result,
            "state": "restored" if same else "restore_unverified",
            "reason": getattr(error, "reason", None) or str(error)[:40] or type(error).__name__,
        }
    return {**result, "state": "done", "verified": True, "segments": len(segments)}
