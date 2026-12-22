"""Fail a pull request whose commits or description lack an `Agent:` trailer (policy section 3, docs/policy/agent-coordination.md).

    python tools/agent_trailer_check.py        reads the pull request event from GITHUB_EVENT_PATH; GITHUB_TOKEN is optional

Every commit message and the pull request description must carry one line `Agent: <place>-<program><N>` (place ORCA, APP or VSC; program CC or CX;
N 1 to 99; for example `Agent: ORCA-CC1`) `Agent: CHAT-CL1` (Jim's Claude chat) or `Agent: Jim`. A merge commit whose other parents are already on main (main merged into the branch)
needs no trailer: an agent cannot amend it without a force-push. Nor does a commit named on a later commit's `Agent-for: <sha>` line when that
commit carries the trailer (the fix lifeos-ship adds, LIFE-1354). tools/ci_fast_checks.py runs the same functions locally before a push. Only counts and short commit ids are printed. A pull request event is the only one checked; the merge queue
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
AGENT_FOR = re.compile(r"^Agent-for:[ \t]*([0-9a-f]{7,40}(?:[ \t,]+[0-9a-f]{7,40})*)[ \t]*$", re.MULTILINE)
TRAILER = re.compile(r"^Agent: ((?:ORCA|APP|VSC|WEB)-(?:CC|CX)(?:[1-9]|[1-9][0-9])|CHAT-CL1|Jim)[ \t]*$", re.MULTILINE)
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


def vouched(commits):
    """-> the shas named on an `Agent-for:` line of a commit that carries the trailer itself: the new commit lifeos-ship adds for earlier commits
    without one (LIFE-1354), so a missing line is fixed without rewriting history or force-pushing. An id needs at least 7 hex characters."""
    named = [
        n
        for c in commits
        if TRAILER.search(c[1] or "")
        for line in AGENT_FOR.findall(c[1] or "")
        for n in re.split(r"[ \t,]+", line)
    ]
    return {c[0] for c in commits if any(n and c[0].startswith(n) for n in named)}


def missing(body, commits, exempt=()):
    """-> (description_ok, [short ids of commits without the trailer]) for a description and [(sha, message[, parents])];
    a commit in `exempt` (a merge of main, see merged_from_main) or named by a later `Agent-for:` line (see vouched) needs no trailer."""
    covered = set(exempt) | vouched(commits)
    return bool(TRAILER.search(body or "")), [
        c[0][:7] for c in commits if c[0] not in covered and not TRAILER.search(c[1] or "")
    ]


def merged_from_main(commits, on_main):
    """-> the shas of the merge commits whose parents after the first are all on main (`on_main(sha)` is True), from
    [(sha, message, parents)]; a commit without a parent list is never exempt."""
    return {c[0] for c in commits if len(c) > 2 and len(c[2]) > 1 and all(on_main(parent) for parent in c[2][1:])}


def commits_error(bad):
    """The one CI line for commits without the trailer (tools/ci_fast_checks.py prints the same line before a push)."""
    return (
        f"::error::{len(bad)} commit(s) have no `Agent:` trailer ({', '.join(bad[:10])}); "
        "add it as the last line of the message\n"
    )


def receipt_lines(body):
    """True when the description has a `Local tests:` line (not empty) and a well-formed `Time:` line."""
    return bool(LOCAL_TESTS.search(body or "")) and bool(TIME.search(body or ""))


def tokens_line(body):
    """True when the description has a `Tokens:` line: `Tokens: 12,345,678 (cache read 12,000,000)` from tools/session_tokens.py, or
    `Tokens: n/a <why>` when the agent has no transcript to count (a Codex window)."""
    return bool(TOKENS.search(body or ""))


def fetch_commits(repo, number, token, opener=urllib.request.urlopen, with_parents=False):
    """-> [(sha, message)] of a pull request, or [(sha, message, [parent shas])] with `with_parents`."""
    commits, page = [], 1
    while True:
        url = f"https://api.github.com/repos/{repo}/pulls/{number}/commits?per_page=100&page={page}"
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "lifeos-agent-trailer-check"}
        if token:
            headers["Authorization"] = "Bearer " + token
        with opener(urllib.request.Request(url, headers=headers), timeout=30) as response:
            rows = json.loads(response.read())
        commits += [
            (row["sha"], row["commit"]["message"], [p["sha"] for p in row.get("parents") or []])
            if with_parents
            else (row["sha"], row["commit"]["message"])
            for row in rows
        ]
        if len(rows) < 100:
            return commits
        page += 1


def on_main_api(repo, base, token, opener=urllib.request.urlopen):
    """-> on_main(sha): True when GitHub says the commit is already in the base branch (compare status behind or identical);
    any error means False, so the trailer stays required."""

    def on_main(sha):
        url = f"https://api.github.com/repos/{repo}/compare/{base}...{sha}"
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "lifeos-agent-trailer-check"}
        if token:
            headers["Authorization"] = "Bearer " + token
        try:
            with opener(urllib.request.Request(url, headers=headers), timeout=30) as response:
                return json.loads(response.read()).get("status") in ("behind", "identical")
        except Exception:  # noqa: BLE001
            return False

    return on_main


def run(event_name, event, repo, token, fetch=None, out=sys.stdout, hashes=None, on_main=None):
    """-> exit code: 0 passes (or skips), 1 fails."""
    if event_name != "pull_request":
        out.write("agent trailer: skipped (not a pull request event)\n")
        return 0
    pull = event["pull_request"]
    if str(pull.get("created_at") or "") < FROM:  # ISO times in one format sort as text; a missing time is checked
        out.write("agent trailer: skipped (pull request opened before the rule began)\n")
        return 0
    if fetch is None:

        def fetch(r, n, t):
            return fetch_commits(r, n, t, with_parents=True)

    try:
        commits = fetch(repo, pull["number"], token)
    except Exception:  # noqa: BLE001
        out.write("::warning::agent trailer: the commit list could not be read, so the commits were not checked\n")
        commits = None
    if on_main is None:
        on_main = on_main_api(repo, (pull.get("base") or {}).get("ref") or "main", token)
    body_ok, bad = missing(pull.get("body"), commits or [], merged_from_main(commits or [], on_main))
    receipt = str(pull.get("created_at") or "") < RECEIPT_FROM or receipt_lines(pull.get("body"))
    tokens = str(pull.get("created_at") or "") < TOKENS_FROM or tokens_line(pull.get("body"))
    texts = [("description", pull.get("body")), ("title", pull.get("title"))]
    hits = private_code_hits(
        texts + [(f"commit {c[0][:7]}", c[1]) for c in commits or []], private_hashes() if hashes is None else hashes
    )
    if body_ok and not bad and receipt and tokens and not hits:
        out.write("agent trailer: ok (%s commits and the description)\n" % ("?" if commits is None else len(commits)))
        return 0
    if not body_ok:
        out.write(
            f"::error::the pull request description has no `Agent:` trailer line ({NAMES}); add `Agent: ORCA-CC1` (or yours)\n"
        )
    if bad:
        out.write(commits_error(bad))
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
