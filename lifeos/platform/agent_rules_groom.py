"""Switch-gated S-09 duplicate-rule groomer run as a V7 tick step."""

from __future__ import annotations

import argparse
import base64
from datetime import datetime, timezone
import importlib
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.parse
import urllib.request

from lifeos.platform import rule_groom, switches
from lifeos.platform.clock import CT

ROOT = Path(__file__).resolve().parents[2]
SWITCH = "AGENT_RULES_GROOM"
REPO = "jimmarkunas/life-os-v7"
API = "https://api.github.com"
AGENT = "VSC-CC1"
GENERATOR_HOUR = 0
GENERATOR_MODULE = "lifeos.platform.rule_materializer"


class GroomError(RuntimeError):
    """A fixed groom failure safe for the tick receipt."""


def _request(token: str, method: str, path: str, payload: dict | None = None):
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        API + path,
        body,
        {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "User-Agent": "life-os-v7-agent-rules-groom",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as reply:
            return json.loads(reply.read() or b"{}")
    except urllib.error.HTTPError as error:
        if error.code == 422:
            raise GroomError("github_conflict") from None
        if error.code in (401, 403):
            raise GroomError("github_write_denied") from None
        raise GroomError("github_request_failed") from None
    except Exception:  # noqa: BLE001 - never include URL, response or credential in tick output
        raise GroomError("github_unavailable") from None


def _file(token: str, path: str, ref: str):
    encoded = urllib.parse.quote(path, safe="/")
    got = _request(token, "GET", f"/repos/{REPO}/contents/{encoded}?{urllib.parse.urlencode({'ref': ref})}")
    if not isinstance(got, dict) or got.get("type") != "file" or got.get("encoding") != "base64":
        raise GroomError("target_unavailable")
    try:
        return base64.b64decode(got["content"]).decode("utf-8"), got["sha"]
    except (KeyError, ValueError, UnicodeDecodeError):
        raise GroomError("target_unavailable") from None


def _open_pr(token: str, branch: str):
    query = urllib.parse.urlencode({"state": "open", "head": f"jimmarkunas:{branch}", "per_page": 100})
    got = _request(token, "GET", f"/repos/{REPO}/pulls?{query}")
    if not isinstance(got, list):
        raise GroomError("github_response_invalid")
    for pull in got:
        if isinstance(pull, dict) and pull.get("head", {}).get("ref") == branch:
            return int(pull["number"])
    return None


def _finding_pr(token: str, finding: dict) -> tuple[str, int | None]:
    branch = f"lifeos-groom/s09-{finding['id']}"
    existing = _open_pr(token, branch)
    if existing:
        return "existing", existing

    main_ref = _request(token, "GET", f"/repos/{REPO}/git/ref/heads/main")
    base_sha = (main_ref.get("object") or {}).get("sha")
    if not isinstance(base_sha, str) or not base_sha:
        raise GroomError("main_unavailable")
    main_text, _ = _file(token, finding["path"], base_sha)
    if not any(item["id"] == finding["id"] for item in rule_groom.findings_for_text(finding["path"], main_text)):
        return "resolved", None
    try:
        _request(token, "POST", f"/repos/{REPO}/git/refs", {"ref": f"refs/heads/{branch}", "sha": base_sha})
    except GroomError as error:
        if str(error) != "github_conflict":
            raise

    original, blob_sha = _file(token, finding["path"], branch)
    current = next(
        (item for item in rule_groom.findings_for_text(finding["path"], original) if item["id"] == finding["id"]), None
    )
    if current is not None:
        cleaned = rule_groom.without_duplicate(original, current)
        body = {
            "message": f"Remove duplicate rule line from {finding['path']}\n\nAgent: {AGENT}",
            "content": base64.b64encode(cleaned.encode("utf-8")).decode("ascii"),
            "sha": blob_sha,
            "branch": branch,
        }
        _request(token, "PUT", f"/repos/{REPO}/contents/{urllib.parse.quote(finding['path'], safe='/')}", body)
    body = (
        "## S-09 duplicate rule cleanup\n\n"
        f"Finding: `S09-GROOM:{finding['id']}`\n\n"
        f"This PR removes repeated copies of one exact nonblank line from `{finding['path']}`. "
        "The first copy is retained. The V7 after-tick writer records the finding in System Plan (E2E).\n\n"
        "Local tests: none, CI runs them (automated groom PR)\n"
        "Time: total 0 min, local tests 0 min, CI waits 0 min, rework 0 min\n"
        "Tokens: n/a automated V7 tick (no agent transcript)\n"
        f"Code done: {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}\n\n"
        f"Agent: {AGENT}"
    )
    pull = _request(
        token,
        "POST",
        f"/repos/{REPO}/pulls",
        {
            "title": "[LIFE-1334] S-09 duplicate rule cleanup",
            "head": branch,
            "base": "main",
            "body": body,
        },
    )
    return "opened", int(pull["number"])


def _generate(now: datetime | None = None) -> int:
    """The daily canon generator (S-05), called once in Central midnight's hour as before; the groom below does not depend on it."""
    now = now or datetime.now(CT)
    if now.astimezone(CT).hour != GENERATOR_HOUR:
        return 0
    try:
        main = getattr(importlib.import_module(GENERATOR_MODULE), "main", None)
    except ImportError:
        main = None
    if not callable(main):
        print("agent-rules-groom: generator_not_merged", flush=True)
        return 0
    result = main([])  # its own arguments, never those of the program that calls this one
    print(f"agent-rules-groom: generator {'ok' if result == 0 else 'failed'}", flush=True)
    return result if type(result) is int else 1


def run(environ=None, root: Path = ROOT) -> int:
    environ = os.environ if environ is None else environ
    if _generate() != 0:
        return 1
    if not switches.state(SWITCH, environ):
        print("agent-rules-groom: off", flush=True)
        return 0
    repository = (environ.get("GITHUB_REPOSITORY") or "").strip().lower()
    token = (environ.get("GITHUB_TOKEN") or "").strip()
    if repository != REPO or not token:
        print("agent-rules-groom: refused configuration", flush=True)
        return 2
    try:
        findings = rule_groom.find(root)
        receipts = [_finding_pr(token, finding) for finding in findings]
    except (OSError, GroomError, ValueError) as error:
        reason = str(error) if isinstance(error, GroomError) else "scan_failed"
        print(f"agent-rules-groom: failed reason={reason}", flush=True)
        return 1
    opened = sum(status == "opened" for status, _ in receipts)
    existing = sum(status == "existing" for status, _ in receipts)
    prs = ",".join(str(number) for _, number in receipts if number is not None) or "none"
    print(f"agent-rules-groom: findings={len(findings)} opened={opened} existing={existing} prs={prs}", flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agent-rules-groom")
    parser.add_argument("--limit", type=int, default=1)
    parser.add_argument("--live", action="store_true")
    parser.parse_args(argv)
    return run()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
