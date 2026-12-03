"""Two governed steps around the block batch, for a section that is itself a child of a reconstructed master.

`unwrap`: a page whose whole text sits inside one toggle heading cannot be split, because the batch moves top-level
blocks. The toggle's blocks are copied out beside the heading, the originals go to the trash and the heading stops being
a toggle. The page's text is the same lines in the same order, so its SHA-256 must not change; if it does, everything
is put back and the result says so.

`mark_logical`: once the section is a master itself, its parent's `reconstruction/v1` segment for it gets `logical`, so
the reader assembles the section from its own sections. The parent's strict rebuild must still equal its recorded
original; if it does not, the old manifest is written back.

Both default to a dry run, refuse a page that changed since the plan, and print ids, counts and hashes only."""

import copy
import json

from lifeos.platform import block_batch as B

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
    made, trashed, flat, step = [], [], False, "copy"
    try:
        made = _append_top(client, page_id, head["kids"])
        step = "trash_originals"
        for kid in head["kids"]:
            B._write(client, "DELETE", f"/blocks/{B._key(kid['block']['id'])}")
            trashed.append(kid["block"]["id"])
        step = "plain_heading"
        B._write(client, "PATCH", f"/blocks/{B._key(head_id)}", {kind: {"is_toggleable": False}})
        flat = True
        step = "proof"
        after = B.read_page(client, page_id, B._titles({}))
        if after["sha256"] != read["sha256"] or len(after["top"]) != 1 + len(head["kids"]):
            raise B.BatchError("unwrap_mismatch")
    except Exception as error:
        if flat:
            B._write(client, "PATCH", f"/blocks/{B._key(head_id)}", {kind: {"is_toggleable": True}})
        for block_id in trashed:
            B._write(client, "PATCH", f"/blocks/{B._key(block_id)}", {"in_trash": False})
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
