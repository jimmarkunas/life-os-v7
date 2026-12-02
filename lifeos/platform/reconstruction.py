"""Logical documents rebuilt from a master and its ordered child pages: a strict proof against the original, or a live current read.

`logical_text` is the strict proof (migration, restore, historical read): text only when it equals the original's recorded length and
SHA-256. `live_text` is the current document of a page people edit: the contract's sections as they are now, in manifest order, with
its own length and hash and `matches_original`. Both read through the caller's authorized reader and never write.
The master holds one fenced JSON block, `reconstruction/v1` (shape: docs/buzz-remote-mcp-deploy.md). Its segments are `child` (a page's own
text, or its logical text with `logical`), `master` (a hashed fragment of the master with the block cut out) and `reference` (not text).
A child the master does not list, a cycle, too many segments or levels, or an unknown transform fails closed in both.
"""

import hashlib
import json
import re

SCHEMA = "reconstruction/v1"
MAX_SEGMENTS, MAX_LEVELS = 64, 3
_HEX = re.compile(r"^[0-9a-f]{64}$")
_FENCE = re.compile(r"```json\n(.*?)\n```", re.S)
_MARKER = re.compile(r"^\[child_page ([0-9a-f-]{32,36}) ", re.M)
_MARKER_LINE = re.compile(r"^\[child_page ([0-9a-f-]{32,36}) .*\]$")
NAV_NOTE = (
    "Source navigation: the original is kept in the ordered full-width sections above."  # the batch's navigation line
)


class ReconstructionError(ValueError):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def page_key(value):
    return str(value).lower().replace("-", "")


def _collapse(pattern, repl):
    return lambda text: re.subn(pattern, repl, text)


# The closed set of reversible serializer repairs. Each rewrites a link the editor added on its own back to the bare label, only where the
# link target is exactly the label (so a link someone made on purpose is never touched), and reports how many it changed.
TRANSFORMS = {
    "mailto_self_link": _collapse(r"\[([^\[\]\s]+)\]\(mailto:\1\)", r"\1"),
    "bold_domain_autolink": _collapse(r"</b>\[<b>([^\s<>\[\]()]+)</b>\]\(https?://\1/?\)<b>", r"\1"),
}


def _manifest_block(text):
    """-> (manifest, text without its block) or (None, text). More than one reconstruction block is ambiguous."""
    found = []
    for match in _FENCE.finditer(text):
        try:
            body = json.loads(match.group(1))
        except ValueError:
            continue
        if isinstance(body, dict) and body.get("schema") == SCHEMA:
            found.append((match, body))
    if not found:
        return None, text
    if len(found) > 1:
        raise ReconstructionError("reconstruction_invalid")
    match, body = found[0]
    start, end = match.span()
    end += 1 if text[end : end + 1] == "\n" else 0
    return body, text[:start] + text[end:]


def _digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _check_manifest(manifest, serializer):
    segments = manifest.get("segments")
    original = manifest.get("original")
    if (
        manifest.get("serializer") != serializer
        or manifest.get("unit") != "code_points"
        or manifest.get("hash") != "sha256"
        or not isinstance(manifest.get("join"), str)
        or not isinstance(segments, list)
        or not 1 <= len(segments) <= MAX_SEGMENTS
    ):
        raise ReconstructionError("reconstruction_invalid")
    if not isinstance(original, dict) or not (
        type(original.get("length")) is int
        and isinstance(original.get("sha256"), str)
        and _HEX.match(original["sha256"])
    ):
        raise ReconstructionError("reconstruction_unverified")  # legacy cutover: no captured original, so no PASS
    return segments, original


def _apply(text, transforms):
    if not isinstance(transforms, list):
        raise ReconstructionError("reconstruction_invalid")
    for step in transforms:
        fix = TRANSFORMS.get(step.get("id")) if isinstance(step, dict) else None
        if fix is None or type(step.get("count")) is not int:
            raise ReconstructionError("reconstruction_invalid")
        text, changed = fix(text)
        if changed != step["count"]:
            raise ReconstructionError(
                "reconstruction_mismatch"
            )  # a different count than the manifest recorded: not the page it described
    return text


def logical_text(master_text, read_page, serializer, now, max_age, _path=(), historical=False):
    """-> (text, details). `read_page(page_id)` -> {"id", "modified", "text"} through the caller's own authorized reader."""
    manifest, body = _manifest_block(master_text)
    if manifest is None:
        raise ReconstructionError("no_reconstruction")
    if len(_path) >= MAX_LEVELS:
        raise ReconstructionError("reconstruction_invalid")
    segments, original = _check_manifest(manifest, serializer)
    listed = {
        page_key(m) for m in _MARKER.findall(body)
    }  # the master's own child pages: the only pages a segment may name
    parts, used = [], []
    for segment in segments:
        kind = segment.get("type") if isinstance(segment, dict) else None
        if kind == "reference":
            continue
        if kind == "master":
            start, end = segment.get("start"), segment.get("end")
            if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(body):
                raise ReconstructionError("reconstruction_invalid")
            piece = body[start:end]
            if segment.get("sha256") != _digest(piece):
                raise ReconstructionError("reconstruction_mismatch")
            parts.append(piece)
        elif kind == "child":
            key = page_key(segment.get("page_id", ""))
            if key not in listed:
                raise ReconstructionError("unauthorized_segment")
            if key in _path:
                raise ReconstructionError("reconstruction_invalid")  # a cycle
            got = read_page(key)
            if now - got["modified"] > max_age and not (historical and segment.get("revision") is not None):
                raise ReconstructionError(
                    "stale_source"
                )  # a historical read skips age only for a child the manifest pins
            if segment.get("revision") is not None and segment["revision"] != got["modified"].isoformat():
                raise ReconstructionError("revision_changed")
            used.append({"page_id": key, "revision": got["modified"].isoformat()})
            text = got["text"]
            if segment.get("logical") is True:
                text, inner = logical_text(text, read_page, serializer, now, max_age, _path + (key,), historical)
                used.extend(inner["children"])
            parts.append(_apply(text, segment.get("transforms", [])))
        else:
            raise ReconstructionError("reconstruction_invalid")
    if not parts:
        raise ReconstructionError("reconstruction_invalid")
    joined = manifest["join"].join(parts)
    if len(joined) != original["length"] or _digest(joined) != original["sha256"]:
        raise ReconstructionError("reconstruction_mismatch")
    return joined, {
        "schema": SCHEMA,
        "serializer": serializer,
        "verified": True,
        "original_length": original["length"],
        "original_sha256": original["sha256"],
        "segments": len(segments),
        "children": used,
    }


def _shape(manifest, serializer):
    """The manifest's own structure, without the migration proof: -> segments, or raise reconstruction_invalid."""
    segments = manifest.get("segments")
    if (
        manifest.get("serializer") != serializer
        or manifest.get("unit") != "code_points"
        or manifest.get("hash") != "sha256"
        or not isinstance(manifest.get("join"), str)
        or not isinstance(segments, list)
        or not 1 <= len(segments) <= MAX_SEGMENTS
        or any(not isinstance(s, dict) or s.get("type") not in ("child", "master", "reference") for s in segments)
    ):
        raise ReconstructionError("reconstruction_invalid")
    named = [page_key(s.get("page_id", "")) for s in segments if s["type"] != "master"]
    if len(set(named)) != len(named) or not all(named):
        raise ReconstructionError("reconstruction_invalid")
    return segments


def _is_manifest(block):
    return block["type"] == "code" and any('"reconstruction/v1"' in line for line in block["lines"])


def anchor_manifest(manifest, top, body):
    """The one-time upgrade of a v1 manifest to block anchors: each master fragment becomes the ids of the top-level blocks it covers,
    and every other own block of the master is recorded as `excluded`. Derived only while the master is exactly as migrated (every
    fragment's hash at its offsets) and fragments fall on block boundaries; otherwise `needs_anchor_upgrade`, never guessed. Pure:
    whoever writes the upgraded manifest to the page does so once, under its own release control."""
    blocks = [b for b in top if not _is_manifest(b)]
    joined, offsets = "", []
    for block in blocks:
        if not block["lines"]:
            offsets.append((len(joined), len(joined)))
            continue
        if joined:
            joined += "\n"
        start = len(joined)
        joined += "\n".join(block["lines"])
        offsets.append((start, len(joined)))
    if body not in (joined, joined + "\n"):  # the manifest block last on the page leaves the newline before it
        raise ReconstructionError("needs_anchor_upgrade")  # the blocks do not serialize to the master: no safe mapping
    out, used = [], set()
    for segment in manifest["segments"]:
        if segment["type"] != "master":
            out.append(segment)
            continue
        start, end = segment.get("start"), segment.get("end")
        if (
            type(start) is not int
            or type(end) is not int
            or not 0 <= start < end <= len(body)
            or _digest(body[start:end]) != segment.get("sha256")
        ):
            raise ReconstructionError("needs_anchor_upgrade")  # edited since migration, before any upgrade
        inside = [n for n, (a, b) in enumerate(offsets) if a >= start and b <= end and (a < b or start < a < end)]
        texted = [n for n in inside if offsets[n][0] < offsets[n][1]]
        if not texted or offsets[texted[0]][0] != start or offsets[texted[-1]][1] != end:
            raise ReconstructionError("needs_anchor_upgrade")  # a fragment that splits a block
        out.append({**segment, "block_ids": [blocks[n]["id"] for n in inside]})
        used.update(blocks[n]["id"] for n in inside)
    sections = {page_key(s["page_id"]) for s in manifest["segments"] if s["type"] != "master"}
    excluded = [b["id"] for b in blocks if b["id"] not in used and b["id"] not in sections]
    return {**manifest, "segments": out, "excluded_blocks": excluded}


def _proof(parts_by_kind, manifest, original):
    """True when the current sections, with the migration's own link repairs at their recorded counts, equal the original."""
    pieces = []
    for kind, text, transforms in parts_by_kind:
        if kind == "child":
            for step in transforms:
                fix = TRANSFORMS.get(step.get("id")) if isinstance(step, dict) else None
                if fix is None:
                    return False
                text, changed = fix(text)
                if changed != step.get("count"):
                    return False  # the repairs described the migrated text; a different count is not that text
        pieces.append(text)
    joined = manifest["join"].join(pieces)
    return len(joined) == original["length"] and _digest(joined) == original["sha256"]


def live_text(master, read_page, serializer, now, _path=()):
    """-> (text, details): the current logical document. `master` and `read_page(id)` give {"id", "modified", "text", "top"}.

    The structure is the page's own blocks now: master fragments are their anchored block ids (recorded, or derived once from an
    unchanged v1 master), a new block joins the fragment it follows, kept blocks keep their current order, and sections follow the
    current order of their child pages (a child-only document) or must keep the manifest's order (refused otherwise). Section text is
    returned as it is now: migration link repairs are never applied to it, so a link someone adds stays; they are used only to say
    whether the document still equals the migrated original. No original hash is `matches_original: None`, never a pass. Refused,
    never guessed: needs_anchor_upgrade, section_missing, unlisted_child, section_order_changed, live_layout_ambiguous, a changed
    pinned child or a page that moved during assembly (revision_changed), a bad shape or cycle (reconstruction_invalid)."""
    manifest, body = _manifest_block(master["text"])
    if manifest is None:
        raise ReconstructionError("no_reconstruction")
    if len(_path) >= MAX_LEVELS:
        raise ReconstructionError("reconstruction_invalid")
    segments = _shape(manifest, serializer)
    original = manifest.get("original")
    proven = (
        isinstance(original, dict) and type(original.get("length")) is int and _HEX.match(str(original.get("sha256")))
    )
    top = [b for b in master.get("top") or [] if not _is_manifest(b)]
    masters = [s for s in segments if s["type"] == "master"]
    if masters and not all(isinstance(s.get("block_ids"), list) for s in masters):
        manifest = anchor_manifest(
            manifest, master.get("top") or [], body
        )  # v1, still as migrated: anchors derived now
        segments = manifest["segments"]
    owner = {page_key(b): n for n, s in enumerate(segments) if s["type"] == "master" for b in s["block_ids"]}
    children = [page_key(s["page_id"]) for s in segments if s["type"] == "child"]
    references = {page_key(s["page_id"]) for s in segments if s["type"] == "reference"}
    upgraded = isinstance(
        manifest.get("excluded_blocks"), list
    )  # anchors recorded once: new text can be placed by structure
    excluded = {page_key(b) for b in manifest.get("excluded_blocks") or []}
    if not top and (owner or children):
        raise ReconstructionError(
            "live_layout_ambiguous"
        )  # the reader gave no block structure: nothing can be anchored
    kept, order, after = {n: [] for n in owner.values()}, [], None
    for block in top:
        key = page_key(block["id"])
        if key in owner:
            kept[owner[key]].append(block)
            after = owner[key]
        elif block["type"] == "child_page":
            if key in children:
                order.append(key)
            elif key not in references and key not in excluded:
                raise ReconstructionError("unlisted_child")  # a new page is never silently left out or taken in
            after = None
        elif key in excluded or block["lines"] == [NAV_NOTE] or not any(line.strip() for line in block["lines"]):
            continue
        elif not upgraded:
            raise ReconstructionError(
                "needs_anchor_upgrade"
            )  # v1 cannot tell this text's origin: the one-time upgrade decides
        elif after is None:
            raise ReconstructionError(
                "live_layout_ambiguous"
            )  # new text that follows no kept fragment: no place for it
        else:
            kept[after].append(block)  # new text after a kept block belongs to that fragment
    if sorted(order) != sorted(children):
        raise ReconstructionError("section_missing")
    if owner and order != children:
        raise ReconstructionError("section_order_changed")  # sections moved around kept text: refused, not guessed
    sequence = iter(order)
    parts, used, proof = [], [], []
    for index, segment in enumerate(segments):
        if segment["type"] == "reference":
            continue
        if segment["type"] == "master":
            text = "\n".join(line for block in kept[index] for line in block["lines"])
            proof.append(("master", text, []))
            if text:
                parts.append(text)
            continue
        key = next(sequence)
        if key in _path:
            raise ReconstructionError("reconstruction_invalid")  # a cycle
        got = read_page(key)
        listed = next(s for s in segments if s["type"] == "child" and page_key(s["page_id"]) == key)
        if listed.get("revision") is not None and listed["revision"] != got["modified"].isoformat():
            raise ReconstructionError("revision_changed")  # a pinned child is immutable
        used.append({"page_id": key, "revision": got["modified"].isoformat()})
        text = got["text"]
        if listed.get("logical") is True:
            text, inner = live_text(got, read_page, serializer, now, _path + (key,))
            used.extend(inner["children"])
        proof.append(("child", text, listed.get("transforms", [])))
        parts.append(text)
    if not parts:
        raise ReconstructionError("reconstruction_invalid")
    joined = manifest["join"].join(parts)
    for child in used:  # one consistent snapshot: every page still at the revision its text came from
        if read_page(child["page_id"])["modified"].isoformat() != child["revision"]:
            raise ReconstructionError("revision_changed")
    same = _proof(proof, manifest, original) if proven else None
    return joined, {
        "schema": SCHEMA,
        "serializer": serializer,
        "mode": "live",
        "verified": bool(same),
        "matches_original": same,
        "historical_proof": "available" if proven else "unavailable",
        "original_length": original["length"] if proven else None,
        "original_sha256": original["sha256"] if proven else None,
        "length": len(joined),
        "sha256": _digest(joined),
        "segments": len(segments),
        "anchors": "recorded"
        if not masters or all(isinstance(s.get("block_ids"), list) for s in masters)
        else "derived",
        "children": used,
    }
