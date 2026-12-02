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
MAX_SEGMENTS, MAX_LEVELS, MAX_SEARCH = 64, 3, 200_000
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


def _fragments(body, segments):
    """-> [(start, end)] of every master fragment in the current master, in manifest order, or raise.

    A fragment is found at its recorded offsets when its hash still matches there, else at its one exact occurrence after the previous
    fragment (text around it moved, the fragment did not). A fragment that is not found was itself edited: `live_master_edited`, because
    v1 records offsets, not block anchors, so where the edited text begins and ends cannot be known without guessing."""
    out, after = [], 0
    for n, segment in enumerate(segments):
        if segment.get("type") != "master":
            continue
        start, end = segment.get("start"), segment.get("end")
        if type(start) is not int or type(end) is not int or not 0 <= start < end:
            raise ReconstructionError("reconstruction_invalid")
        if end <= len(body) and start >= after and _digest(body[start:end]) == segment.get("sha256"):
            out.append((start, end))
            after = end
            continue
        size = end - start  # v1 keeps a fragment's hash and length, not its text: slide that length over the master
        if len(body) > MAX_SEARCH:
            raise ReconstructionError("live_master_edited")
        found = [i for i in range(after, len(body) - size + 1) if _digest(body[i : i + size]) == segment.get("sha256")]
        if len(found) != 1:
            raise ReconstructionError("live_master_edited")
        out.append((found[0], found[0] + size))
        after = found[0] + size
    return out


def live_text(master_text, read_page, serializer, now, _path=()):
    """-> (text, details): the current logical document, assembled at read time. `read_page(page_id)` -> {"id", "modified", "text"}.

    The manifest is the structure contract: its sections in its order, each child a page the master lists as its own. Children are read
    as they are now (an edit is the document, not a failure; an old unchanged child is not stale). Refused, never guessed: a section
    the master no longer lists (`unauthorized_segment`), a child page on the master the contract does not name (`unlisted_child`, a new
    section is never silently left out), the same page twice or a cycle (`reconstruction_invalid`), an edited master fragment
    (`live_master_edited`), master text outside the contract (`live_layout_ambiguous`: outside the master fragments a batch master holds
    only child markers and the navigation line; an older master may keep other lines only while its document is still the original,
    and their count is reported), a
    child whose segment pins a revision and has changed (`revision_changed`: a pin means immutable, as for a transcript), and a page
    that changed while the document was assembled (`revision_changed`). Reader refusals (access, budget, completeness) pass through."""
    manifest, body = _manifest_block(master_text)
    if manifest is None:
        raise ReconstructionError("no_reconstruction")
    if len(_path) >= MAX_LEVELS:
        raise ReconstructionError("reconstruction_invalid")
    segments, original = _check_manifest(manifest, serializer)
    if any(not isinstance(s, dict) or s.get("type") not in ("child", "master", "reference") for s in segments):
        raise ReconstructionError("reconstruction_invalid")
    named = [page_key(s.get("page_id", "")) for s in segments if s["type"] in ("child", "reference")]
    if len(set(named)) != len(named):
        raise ReconstructionError("reconstruction_invalid")
    listed = {page_key(m) for m in _MARKER.findall(body)}
    spans = iter(_fragments(body, segments))
    located = []
    parts, used = [], []
    for segment in segments:
        kind = segment["type"]
        if kind == "reference":
            continue
        if kind == "master":
            start, end = next(spans)
            located.append((start, end))
            parts.append(body[start:end])
            continue
        key = page_key(segment.get("page_id", ""))
        if key not in listed:
            raise ReconstructionError("unauthorized_segment")
        if key in _path:
            raise ReconstructionError("reconstruction_invalid")  # a cycle
        got = read_page(key)
        if segment.get("revision") is not None and segment["revision"] != got["modified"].isoformat():
            raise ReconstructionError("revision_changed")  # a pinned child is immutable
        used.append({"page_id": key, "revision": got["modified"].isoformat()})
        text = got["text"]
        if segment.get("logical") is True:
            text, inner = live_text(text, read_page, serializer, now, _path + (key,))
            used.extend(inner["children"])
        if not isinstance(segment.get("transforms", []), list):
            raise ReconstructionError("reconstruction_invalid")
        for step in segment.get(
            "transforms", []
        ):  # the same reversible link repairs; their count described the original only
            fix = TRANSFORMS.get(step.get("id")) if isinstance(step, dict) else None
            if fix is None:
                raise ReconstructionError("reconstruction_invalid")
            text = fix(text)[0]
        parts.append(text)
    if not parts:
        raise ReconstructionError("reconstruction_invalid")
    outside = body
    for start, end in sorted(located, reverse=True):
        outside = outside[:start] + outside[end:]
    extra = [line for line in outside.split("\n") if line.strip()]
    unlisted = {page_key(m.group(1)) for line in extra if (m := _MARKER_LINE.match(line))} - set(named)
    if unlisted:
        raise ReconstructionError("unlisted_child")
    joined = manifest["join"].join(parts)
    same = len(joined) == original["length"] and _digest(joined) == original["sha256"]
    loose = sum(1 for line in extra if not _MARKER_LINE.match(line) and line != NAV_NOTE)
    kids = [s for s in segments if s["type"] == "child"]
    batch = bool(kids) and all(type(s.get("blocks")) is int for s in kids)  # the batch records each child's block count
    if loose and (batch or not same):  # master text the contract does not place is never silently left out
        raise ReconstructionError("live_layout_ambiguous")
    for child in used:  # one consistent snapshot: every page still at the revision its text came from
        if read_page(child["page_id"])["modified"].isoformat() != child["revision"]:
            raise ReconstructionError("revision_changed")
    return joined, {
        "schema": SCHEMA,
        "serializer": serializer,
        "mode": "live",
        "verified": same,
        "matches_original": same,
        "original_length": original["length"],
        "original_sha256": original["sha256"],
        "length": len(joined),
        "sha256": _digest(joined),
        "segments": len(segments),
        "master_lines_outside_contract": loose,
        "children": used,
    }
