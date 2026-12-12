"""Reject tracked files, and on a pull request its title, body and commit messages, containing a tailnet DNS suffix without echoing it."""

from __future__ import annotations

import argparse
import json
import os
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


def pr_findings(event_name: str, event: Mapping, repo: str, token: str, fetch=None) -> list[tuple[str, str]]:
    """The pull request title, body and commit messages, scanned like files; a commit list that cannot be read is a failure."""
    if event_name != "pull_request":
        return []
    pull = event.get("pull_request") or {}
    texts = {"pull request title": str(pull.get("title") or ""), "pull request body": str(pull.get("body") or "")}
    if fetch is None:
        try:
            from agent_trailer_check import fetch_commits as fetch
        except ImportError:
            from tools.agent_trailer_check import fetch_commits as fetch
    texts.update({f"commit {sha[:7]}": message for sha, message in fetch(repo, pull["number"], token)})
    return scan_files(texts)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    try:
        findings = scan_files(tracked_files(args.root.resolve()))
        if os.environ.get("GITHUB_EVENT_PATH"):
            with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as handle:
                event = json.load(handle)
            repo, token = os.environ.get("GITHUB_REPOSITORY", ""), os.environ.get("GITHUB_TOKEN", "")
            findings += pr_findings(os.environ.get("GITHUB_EVENT_NAME", ""), event, repo, token)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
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
