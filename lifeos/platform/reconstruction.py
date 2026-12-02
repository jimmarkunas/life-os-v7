"""Logical documents rebuilt from a master and its ordered child pages: a strict proof against the original, or a live current read.

`logical_text` is the strict proof (migration, restore, historical read): text only when it equals the original's recorded length and
SHA-256. `live_text` is the current document of a page people edit: the contract's sections as they are now, in manifest order, with
its own length and hash and `matches_original`. Both read through the caller's authorized reader and never write.
The master holds one fenced JSON block, `reconstruction/v1` (shape: docs/buzz-remote-mcp-deploy.md). Its segments are `child` (a page's own
text, or its logical text with `logical`), `master` (a hashed fragment of the master with the block cut out) and `reference` (not text).
A child the master does not list, a cycle, too many segments or levels, or an unknown transform fails closed in both.
"""

import hashlib
from datetime import datetime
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


def _fence(text):
    """-> the exact fenced text of the one parsed manifest in `text`, or raise (none, or more than one real manifest)."""
    found = [m for m in _FENCE.finditer(text) if _is_reconstruction(m.group(1))]
    if len(found) != 1:
        raise ReconstructionError("reconstruction_invalid" if found else "no_reconstruction")
    return found[0].group(0)


def _is_reconstruction(raw):
    try:
        body = json.loads(raw)
    except ValueError:
        return False
    return isinstance(body, dict) and body.get("schema") == SCHEMA


def _when(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _units(segments):
    """The document's units in manifest order: kept fragments and sections (a reference is recorded, not text)."""
    return [n for n, s in enumerate(segments) if s["type"] in ("master", "child")]


def _batch_layout(segments):
    """How the batch leaves a master: its kept fragments in place, then its sections, each in manifest order."""
    return [n for n, s in enumerate(segments) if s["type"] == "master"] + [
        n for n, s in enumerate(segments) if s["type"] == "child"
    ]


def _classify(segments, top, fence):
    """-> (manifest block, {block id: unit index}, other blocks) over the master's own top-level blocks.

    The manifest block is the one code block whose text is exactly the parsed manifest fence (a code sample that merely contains the
    schema name is content). Sections are their child pages; references, the navigation line and empty blocks are not content."""
    own = [b for b in top if b["type"] == "code" and "\n".join(b["lines"]) == fence]
    if len(own) != 1:
        raise ReconstructionError("reconstruction_invalid")
    unit = {page_key(s["page_id"]): n for n, s in enumerate(segments) if s["type"] == "child"}
    for n, s in enumerate(segments):
        for block in s.get("block_ids") or [] if s["type"] == "master" else []:
            unit[page_key(block)] = n
    skip = {page_key(s["page_id"]) for s in segments if s["type"] == "reference"} | {own[0]["id"]}
    other = [
        b
        for b in top
        if b["id"] not in unit
        and b["id"] not in skip
        and b["lines"] != [NAV_NOTE]
        and any(line.strip() for line in b["lines"])
    ]
    return own[0], unit, other


def _projection(top, unit):
    """The units in the order their blocks now stand, or None when one unit's blocks are split by another (a cross-boundary move)."""
    seen, out = set(), []
    for block in top:
        n = unit.get(block["id"])
        if n is None or (out and out[-1] == n):
            continue
        if n in seen:
            return None
        seen.add(n)
        out.append(n)
    return out


def anchor_manifest(manifest, top, body, fence, proven=False):
    """The one-time upgrade of a v1 manifest: anchors, exclusions and arrangement, derived only from proven evidence. Pure.

    Each master fragment becomes the ids of the blocks it covers, while every fragment still hashes at its offsets and falls on block
    boundaries. A block outside the fragments is excluded only with both kinds of evidence: it was created and last edited no later
    than the manifest block (its edit time is recorded, so a later edit is caught), and `proven` says the whole unchanged legacy
    document without it equals the recorded original (`live_text` checks this; age alone never makes a block non-content). Any other
    unknown block, a page in neither known arrangement, or an edited fragment is `needs_anchor_upgrade`: owner review, never a guess."""
    segments = manifest["segments"]
    blocks = [b for b in top if not (b["type"] == "code" and "\n".join(b["lines"]) == fence)]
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
        raise ReconstructionError("needs_anchor_upgrade")
    out = []
    for segment in segments:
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
    upgraded = {**manifest, "segments": out}
    manifest_block, unit, other = _classify(out, top, fence)
    born = _when(manifest_block.get("created_time"))
    excluded = []
    for block in other:
        made, edited = _when(block.get("created_time")), _when(block.get("last_edited_time"))
        if not proven or born is None or made is None or edited is None or made > born or edited > born:
            raise ReconstructionError("needs_anchor_upgrade")  # not proven non-content: owner review
        excluded.append({"id": block["id"], "last_edited_time": block.get("last_edited_time")})
    arrangement = _projection(top, unit)
    if arrangement not in (_units(out), _batch_layout(out)):
        raise ReconstructionError("needs_anchor_upgrade")  # neither known layout: its migration arrangement is unknown
    return {**upgraded, "excluded_blocks": excluded, "arrangement": arrangement}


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

    Units are the manifest's kept fragments (block ids) and sections (child pages); `arrangement` records how they stood when the
    manifest was written. When that arrangement is the document's own order, the page's native order is the document: moves and new
    blocks are read where they now stand. Otherwise (the batch puts sections after kept text) a moved unit is `section_order_changed`
    and a new block may only extend the kept fragment it follows. Text is returned exactly as written; migration link repairs and
    the original hash only decide `matches_original` (None with no recorded original). A child `revision` is a migration snapshot,
    reported not enforced; `immutable: true` pins it. An older manifest is upgraded in memory (`anchor_manifest`) or refused."""
    manifest, body = _manifest_block(master["text"])
    if manifest is None:
        raise ReconstructionError("no_reconstruction")
    if len(_path) >= MAX_LEVELS:
        raise ReconstructionError("reconstruction_invalid")
    segments = _shape(manifest, serializer)
    fence = _fence(master["text"])
    original = manifest.get("original")
    proven = (
        isinstance(original, dict) and type(original.get("length")) is int and _HEX.match(str(original.get("sha256")))
    )
    top = master.get("top") or []
    recorded = all(isinstance(s.get("block_ids"), list) for s in segments if s["type"] == "master") and (
        isinstance(manifest.get("arrangement"), list) or not any(s["type"] == "master" for s in segments)
    )
    if not recorded:  # derived now, written by no one; an exclusion holds only if the original proof below confirms it
        manifest = anchor_manifest(manifest, top, body, fence, proven=True)
        segments = manifest["segments"]
    _, unit, other = _classify(segments, top, fence)
    units = _units(segments)
    arrangement = manifest.get("arrangement") or units  # a child-only manifest: its sections are the document
    native = arrangement == units
    excluded = {
        page_key(e["id"]): e.get("last_edited_time")
        for e in manifest.get("excluded_blocks") or []
        if isinstance(e, dict)
    }
    for block in other:
        if block["id"] in excluded and block.get("last_edited_time") != excluded[block["id"]]:
            raise ReconstructionError("live_layout_ambiguous")  # recorded non-content was edited: the owner decides
    new = {b["id"] for b in other if b["id"] not in excluded}
    for block in top:
        if block["type"] == "child_page" and block["id"] in new:
            raise ReconstructionError("unlisted_child")  # a new page is never silently left out or taken in
    sections = [page_key(segments[n]["page_id"]) for n in units if segments[n]["type"] == "child"]
    present = [b["id"] for b in top if b["type"] == "child_page" and b["id"] in set(sections)]
    if sorted(present) != sorted(sections):
        raise ReconstructionError("section_missing")
    plan = []  # [("master", [blocks]) | ("child", segment index)] in document order
    if native:
        for block in top:
            n = unit.get(block["id"])
            if n is not None and segments[n]["type"] == "child":
                plan.append(("child", n))
            elif n is not None or block["id"] in new:
                if not plan or plan[-1][0] != "master":
                    plan.append(("master", []))
                plan[-1][1].append(block)
    else:
        current = _projection(top, unit)
        if current is None or current != [n for n in arrangement if n in set(current)]:
            raise ReconstructionError("section_order_changed")  # a unit moved across the recorded layout: never guessed
        kept, after = {n: [] for n in units if segments[n]["type"] == "master"}, None
        for block in top:
            n = unit.get(block["id"])
            if n is not None:
                after = n if segments[n]["type"] == "master" else None
                if after is not None:
                    kept[n].append(block)
            elif block["id"] in new:
                if after is None:
                    raise ReconstructionError("live_layout_ambiguous")  # new text after a section: no place for it
                kept[after].append(block)
        plan = [("master", kept[n]) if segments[n]["type"] == "master" else ("child", n) for n in units]
    parts, proof, used = [], [], []
    for kind, item in plan:
        if kind == "master":
            text = "\n".join(line for block in item for line in block["lines"])
            if text:
                parts.append(text)
                proof.append(("master", text, []))
            continue
        segment = segments[item]
        key = page_key(segment["page_id"])
        if key in _path:
            raise ReconstructionError("reconstruction_invalid")  # a cycle
        got = read_page(key)
        if segment.get("immutable") is True and segment.get("revision") != got["modified"].isoformat():
            raise ReconstructionError(
                "revision_changed"
            )  # explicitly immutable (a pin without a revision is refused too)
        entry = {"page_id": key, "revision": got["modified"].isoformat()}
        if segment.get("revision") is not None:
            entry["changed_since_migration"] = segment["revision"] != entry["revision"]
        used.append(entry)
        text = got["text"]
        if segment.get("logical") is True:
            text, inner = live_text(got, read_page, serializer, now, _path + (key,))
            used.extend(inner["children"])
        parts.append(text)
        proof.append(("child", text, segment.get("transforms", [])))
    if not parts:
        raise ReconstructionError("reconstruction_invalid")
    joined = manifest["join"].join(parts)
    for child in used:  # one consistent snapshot: every page still at the revision its text came from
        if read_page(child["page_id"])["modified"].isoformat() != child["revision"]:
            raise ReconstructionError("revision_changed")
    same = _proof(proof, manifest, original) if proven else None
    if not recorded and manifest.get("excluded_blocks") and same is not True:
        raise ReconstructionError(
            "needs_anchor_upgrade"
        )  # an exclusion the unchanged original does not confirm: never omitted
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
        "anchors": "recorded" if recorded else "derived",
        "order": "native" if native else "recorded",
        "children": used,
    }
