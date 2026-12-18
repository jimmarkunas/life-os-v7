"""Find and remove exact duplicate nonblank lines in the two S-09 rule masters."""

from __future__ import annotations

from collections import defaultdict
import hashlib
from pathlib import Path

TARGETS = ("AGENTS.md", "lifeos/platform/assistant_rules.md")


def _line_key(line: str) -> str:
    return line.rstrip("\r\n")


def findings_for_text(path: str, text: str) -> list[dict]:
    """Return one content-blind finding for each repeated nonblank line in a target file."""
    places: dict[str, list[int]] = defaultdict(list)
    for number, line in enumerate(text.splitlines(keepends=True), start=1):
        value = _line_key(line)
        if value.strip():
            places[value].append(number)
    found = []
    for value, numbers in places.items():
        if len(numbers) < 2:
            continue
        digest = hashlib.sha256((path + "\0" + value).encode("utf-8")).hexdigest()[:16]
        found.append({"id": digest, "path": path, "line_hash": digest, "line_numbers": numbers})
    return sorted(found, key=lambda item: (item["path"], item["line_numbers"][0], item["id"]))


def find(root: Path) -> list[dict]:
    """Scan only the approved rule masters; missing inputs fail closed."""
    found = []
    for name in TARGETS:
        path = root / name
        found.extend(findings_for_text(name, path.read_text(encoding="utf-8")))
    return found


def without_duplicate(text: str, finding: dict) -> str:
    """Keep the first matching line and remove later copies for one finding."""
    if not isinstance(finding, dict) or not isinstance(finding.get("id"), str):
        raise ValueError("bad_finding")
    path = finding.get("path")
    if path not in TARGETS:
        raise ValueError("bad_path")
    matches = findings_for_text(path, text)
    if not any(item["id"] == finding["id"] for item in matches):
        return text
    kept, seen, removed = [], False, 0
    for line in text.splitlines(keepends=True):
        if hashlib.sha256((path + "\0" + _line_key(line)).encode("utf-8")).hexdigest()[:16] == finding["id"]:
            if seen:
                removed += 1
                continue
            seen = True
        kept.append(line)
    if not removed:
        raise ValueError("finding_changed")
    return "".join(kept)
