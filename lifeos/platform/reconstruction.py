"""Logical documents rebuilt from a master and its ordered child pages, checked against the original's length and SHA-256.

The master holds one fenced JSON block, `reconstruction/v1` (shape: docs/buzz-remote-mcp-deploy.md). Its segments are `child` (a page's own
text, or its logical text with `logical`), `master` (a hashed fragment of the master with the block cut out) and `reference` (not text).
Text is returned only when the join equals the recorded length and hash. No original hash is unverified and refused, never passed. A child the
master does not list as its own child page, a missing or edited page, an unknown transform or a different count, a cycle, or too many
segments or levels all fail closed. The reader supplies the text; this module checks and joins.
"""

import hashlib
import json
import re

SCHEMA = "reconstruction/v1"
MAX_SEGMENTS, MAX_LEVELS = 64, 3
_HEX = re.compile(r"^[0-9a-f]{64}$")
_FENCE = re.compile(r"```json\n(.*?)\n```", re.S)
_MARKER = re.compile(r"^\[child_page ([0-9a-f-]{32,36}) ", re.M)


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
