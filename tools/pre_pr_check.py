"""CI's pull request checks, run on this machine before the pull request opens (LIFE-1300).

    python3 tools/pre_pr_check.py --body FILE      FILE is the PR text (`-` reads it from stdin)

It reuses CI's own code, so each rule lives in one place: tools/agent_trailer_check.py (the `Agent:` trailer, `Local tests:`, `Time:`
and `Tokens:` lines, private codes), lifeos/platform/net_size.py (more lines added than removed needs the new-capability label),
tools/tailnet_host_guard.py, and tools/test.sh --lint plus tools/preflight.sh (the format check, the workflow gate, the contract and
protected-line tests, and the tests that name the changed files). It prints one plain line and exits 1 at the first failure, 0 on
`pre-PR check: ok`. CI stays the backstop.

New-capability is Jim's yes, which only a label records on the PR. A window that holds his yes puts the line
`New-capability: <Jira comment id of the yes>` in the PR text; the check lets that through, and the label is still added on GitHub."""

import argparse
import os
import re
import subprocess
import sys

TOOLS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS)
sys.path[:0] = [TOOLS, ROOT]

import agent_trailer_check as ci  # noqa: E402
from lifeos.platform import net_size  # noqa: E402

NEW_CAPABILITY = re.compile(r"^New-capability: \S+", re.MULTILINE)


def first_failure(body, commits, net, hashes=None):
    """-> the first reason the pull request would fail CI, as one plain line, or "" when none of these checks does."""
    body_ok, bad = ci.missing(body, commits)
    if not body_ok:
        return "the PR text has no `Agent: <place>-<program><N>` line"
    if bad:
        return f"commit(s) {', '.join(bad[:5])} have no `Agent:` trailer as the last line of the message"
    if not ci.receipt_lines(body):
        return "the PR text needs a `Local tests:` line and `Time: total N min, local tests N min, CI waits N min, rework N min`"
    if not ci.tokens_line(body):
        return "the PR text needs a `Tokens:` line (python3 tools/session_tokens.py --own --line)"
    texts = [("the PR text", body)] + [(f"commit {sha[:7]}", message) for sha, message in commits]
    hits = ci.private_code_hits(texts, ci.private_hashes() if hashes is None else hashes)
    if hits:
        return f"a private code (kept only in Notion) is in {', '.join(hits[:5])}; remove it (docs/PRIVACY.md)"
    if net > 0 and not NEW_CAPABILITY.search(body):
        return (
            f"this adds {net} more lines than it removes, and CI needs the new-capability label (Jim's yes): remove {net} lines, "
            "or add the line `New-capability: <Jira comment id of Jim's yes>` to the PR text"
        )
    return ""


def git(*args):
    return subprocess.run(["git", "-C", ROOT, *args], capture_output=True, text=True).stdout.strip()


def step(*cmd):
    """Run one of CI's own scripts; -> the line that says why it failed (else its last line) when it fails, else ""."""
    done = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    lines = (done.stdout + done.stderr).strip().splitlines()
    named = [line for line in lines if re.search(r"FAIL|failing|refused|error", line, re.IGNORECASE)]
    return "" if done.returncode == 0 else ((named or lines or [f"{cmd[-1]} failed"])[-1])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--body", required=True)
    ap.add_argument("--no-tests", action="store_true", help="skip the lint and preflight steps (the rules above only)")
    args = ap.parse_args(argv)
    body = sys.stdin.read() if args.body == "-" else open(args.body, encoding="utf-8").read()
    git("fetch", "-q", "origin", "main")
    commits = [
        (sha, git("log", "-1", "--format=%B", sha)) for sha in git("rev-list", "--reverse", "origin/main..HEAD").split()
    ]
    rows = net_size.parse_numstat(net_size.diff("origin/main", cwd=ROOT))
    why = first_failure(body, commits, sum(added - removed for added, removed, _ in rows))
    if not why:
        why = step(sys.executable, os.path.join(TOOLS, "tailnet_host_guard.py"))
    if not why and not args.no_tests:
        why = step("bash", os.path.join(TOOLS, "test.sh"), "--lint")
        if not why and git("status", "--porcelain"):
            why = "tools/test.sh --lint reformatted files: commit them and run again"
        why = why or step("sh", os.path.join(TOOLS, "preflight.sh"))
    if why:
        print(f"pre-PR check: FAILED: {why}")
        return 1
    print("pre-PR check: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
