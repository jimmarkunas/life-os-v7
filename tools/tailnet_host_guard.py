"""Reject tracked files containing a tailnet DNS suffix without echoing it."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path
from typing import Mapping


_TAILNET_DOMAIN = re.compile(r"(?i)(?<![a-z0-9.-])(?:[a-z0-9-]+\.)*ts[.]net(?![a-z0-9.-])")
_CATEGORY = "tailnet domain"


def find_tailnet_domains(text: str) -> list[str]:
    """Return safe category labels, never the matched hostname or domain."""
    if _TAILNET_DOMAIN.search(text):
        return [_CATEGORY]
    return []


def scan_files(files: Mapping[str, str]) -> list[tuple[str, str]]:
    """Return one path/category pair for each file containing a match."""
    findings = []
    for path, text in files.items():
        findings.extend((path, category) for category in find_tailnet_domains(text))
    return findings


def tracked_files(root: Path) -> dict[str, str]:
    result = subprocess.run(["git", "ls-files", "-z"], cwd=root, check=True, capture_output=True)
    files: dict[str, str] = {}
    for raw_path in result.stdout.split(b"\0"):
        if not raw_path:
            continue
        relative = raw_path.decode("utf-8", errors="surrogateescape")
        path = root / relative
        try:
            content = path.read_bytes()
        except OSError:
            continue
        if b"\0" in content:
            continue
        files[relative] = content.decode("utf-8", errors="replace")
    return files


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    try:
        findings = scan_files(tracked_files(args.root.resolve()))
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"tailnet guard could not scan tracked files ({type(exc).__name__})", file=sys.stderr)
        return 2
    for path, category in findings:
        print(f"{path}: {category} detected")
    if findings:
        print(f"tailnet guard: {len(findings)} finding(s)")
        return 1
    print("tailnet guard: no tracked tailnet domains found")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
