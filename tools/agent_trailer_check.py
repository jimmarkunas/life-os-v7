"""Fail a pull request whose commits or description lack an `Agent:` trailer (policy section 3, docs/policy/agent-coordination.md).

    python tools/agent_trailer_check.py        reads the pull request event from GITHUB_EVENT_PATH; GITHUB_TOKEN is optional

Every commit message and the pull request description must carry one line `Agent: <place>-<program><N>` (place ORCA, APP or VSC; program CC or CX;
N 1 to 99; for example `Agent: ORCA-CC1`) or `Agent: Jim`. Only counts and short commit ids are printed. A pull request event is the only one checked; the merge queue
and pushes to main pass. If GitHub's commit list cannot be read the check warns and passes, so an outage cannot hold up
every merge."""

import hashlib
import json
import os
import re
import sys
import urllib.request

# Pull requests opened before this moment (Nov 27 2026, 6:00 PM CT) are never checked, so work already in flight is not held up.
FROM = "2026-11-28T00:00:00Z"
# From this moment (Nov 27 2026, 8:00 PM CT) a pull request description also needs the two receipt lines (policy local-tests.md).
RECEIPT_FROM = "2026-11-28T02:00:00Z"
LOCAL_TESTS = re.compile(r"^Local tests: \S.*$", re.MULTILINE)
TIME = re.compile(
    r"^Time: total \d+(\.\d+)? min, local tests \d+(\.\d+)? min, CI waits \d+(\.\d+)? min, rework \d+(\.\d+)? min",
    re.MULTILINE,
)
TRAILER = re.compile(r"^Agent: ((?:ORCA|APP|VSC|WEB)-(?:CC|CX)(?:[1-9]|[1-9][0-9])|Jim)[ \t]*$", re.MULTILINE)
# From this moment (Nov 30 2026, 7:00 PM CT) the description also needs the agent's own `Tokens:` line (LIFE-1170).
TOKENS_FROM = "2026-12-01T01:00:00Z"
TOKENS = re.compile(
    r"^Tokens: (?:\d[\d,]* \(cache read \d[\d,]*\)(?: \(agent-reported, unverified\))?|n/a \S.*)$", re.MULTILINE
)
NAMES = "ORCA-CC1, APP-CC2, VSC-CX1 and so on, or Jim"
# Codes Jim keeps only in Notion: the repository holds just their SHA-256 (docs/PRIVACY.md), and a description, title or
# commit message carrying one fails too. The text is public once posted, so the failure names only where it is.
HASHES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tests", "contracts", "private_text_hashes.txt")
CODE_TOKEN = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9][A-Za-z0-9-]{6,}[A-Za-z0-9](?![A-Za-z0-9])")


def private_hashes(path=HASHES):
    try:
        with open(path, encoding="utf-8") as handle:
            return {line.strip() for line in handle if re.fullmatch(r"[0-9a-f]{64}", line.strip())}
    except OSError:
        return set()


def private_code_hits(texts, hashes):
    """-> the names of the texts that carry a private code; never the code."""
    return [
        name
        for name, text in texts
        if any(
            any(c.isdigit() for c in m.group(0)) and hashlib.sha256(m.group(0).upper().encode()).hexdigest() in hashes
            for m in CODE_TOKEN.finditer(text or "")
        )
    ]


def missing(body, commits):
    """-> (description_ok, [short ids of commits without the trailer]) for a description and [(sha, message)]."""
    return bool(TRAILER.search(body or "")), [sha[:7] for sha, message in commits if not TRAILER.search(message or "")]


def receipt_lines(body):
    """True when the description has a `Local tests:` line (not empty) and a well-formed `Time:` line."""
    return bool(LOCAL_TESTS.search(body or "")) and bool(TIME.search(body or ""))


def tokens_line(body):
    """True when the description has a `Tokens:` line: `Tokens: 12,345,678 (cache read 12,000,000)` from tools/session_tokens.py, or
    `Tokens: n/a <why>` when the agent has no transcript to count (a Codex window)."""
    return bool(TOKENS.search(body or ""))


def fetch_commits(repo, number, token, opener=urllib.request.urlopen):
    commits, page = [], 1
    while True:
        url = f"https://api.github.com/repos/{repo}/pulls/{number}/commits?per_page=100&page={page}"
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "lifeos-agent-trailer-check"}
        if token:
            headers["Authorization"] = "Bearer " + token
        with opener(urllib.request.Request(url, headers=headers), timeout=30) as response:
            rows = json.loads(response.read())
        commits += [(row["sha"], row["commit"]["message"]) for row in rows]
        if len(rows) < 100:
            return commits
        page += 1


def run(event_name, event, repo, token, fetch=fetch_commits, out=sys.stdout, hashes=None):
    """-> exit code: 0 passes (or skips), 1 fails."""
    if event_name != "pull_request":
        out.write("agent trailer: skipped (not a pull request event)\n")
        return 0
    pull = event["pull_request"]
    if str(pull.get("created_at") or "") < FROM:  # ISO times in one format sort as text; a missing time is checked
        out.write("agent trailer: skipped (pull request opened before the rule began)\n")
        return 0
    try:
        commits = fetch(repo, pull["number"], token)
    except Exception:  # noqa: BLE001
        out.write("::warning::agent trailer: the commit list could not be read, so the commits were not checked\n")
        commits = None
    body_ok, bad = missing(pull.get("body"), commits or [])
    receipt = str(pull.get("created_at") or "") < RECEIPT_FROM or receipt_lines(pull.get("body"))
    tokens = str(pull.get("created_at") or "") < TOKENS_FROM or tokens_line(pull.get("body"))
    texts = [("description", pull.get("body")), ("title", pull.get("title"))]
    hits = private_code_hits(
        texts + [(f"commit {sha[:7]}", m) for sha, m in commits or []], private_hashes() if hashes is None else hashes
    )
    if body_ok and not bad and receipt and tokens and not hits:
        out.write("agent trailer: ok (%s commits and the description)\n" % ("?" if commits is None else len(commits)))
        return 0
    if not body_ok:
        out.write(
            f"::error::the pull request description has no `Agent:` trailer line ({NAMES}); add `Agent: ORCA-CC1` (or yours)\n"
        )
    if bad:
        out.write(
            f"::error::{len(bad)} commit(s) have no `Agent:` trailer ({', '.join(bad[:10])}); add it as the last line of the message\n"
        )
    if not receipt:
        out.write(
            "::error::the description needs `Local tests: <sh scripts/test-local line, or none>` and "
            "`Time: total N min, local tests N min, CI waits N min, rework N min` (docs/policy/local-tests.md)\n"
        )
    if hits:
        out.write(
            f"::error::a private code (kept only in Notion) is in: {', '.join(hits[:10])}; remove it (docs/PRIVACY.md)\n"
        )
    if not tokens:
        out.write(
            "::error::the description needs `Tokens: <total> (cache read <n>)`: run `python3 tools/session_tokens.py --own --line` "
            "and paste its line (a window with no transcript writes `Tokens: n/a <why>`) (docs/platform/agent-start.md)\n"
        )
    return 1


if __name__ == "__main__":
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as handle:
        payload = json.load(handle)
    sys.exit(
        run(
            os.environ.get("GITHUB_EVENT_NAME", ""),
            payload,
            os.environ.get("GITHUB_REPOSITORY", ""),
            os.environ.get("GITHUB_TOKEN", ""),
        )
    )
