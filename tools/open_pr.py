"""Open a pull request with CI's own PR rules checked first, preflight, push and auto-merge. The one path is lifeos-ship (tools/ship.py, LIFE-1354):
it also merges main in and fixes what is mechanical with a new commit; this older single-shot form refuses instead.

    python tools/open_pr.py --title "[LIFE-n] outcome" --summary FILE [--rework MIN] [--dry-run]

It refuses before any push when: the tree is dirty, CI's lint or format check would fail, the branch is behind origin/main (run lifeos-ship, which merges main in;
never rebase, force-push or `gh pr update-branch`), a commit has no `Agent:` trailer (a merge of main into the branch needs none) or is any other merge commit, or preflight fails. The description it writes
(your summary, then `Local tests:`, `Time:` and `Agent:` lines) is checked with the same functions as the CI job in tools/agent_trailer_check.py."""

import argparse
import re
import subprocess
import sys
import time

import agent_trailer_check as ci
import session_tokens

AGENT = re.compile(r"^Agent: ((?:ORCA|APP|VSC|WEB)-(?:CC|CX)(?:[1-9]|[1-9][0-9]))\s*$", re.MULTILINE)


def sh(*cmd, check=True):
    done = subprocess.run(cmd, capture_output=True, text=True)
    if check and done.returncode:
        sys.exit(f"open_pr: FAIL: {' '.join(cmd[:3])}: {(done.stdout + done.stderr).strip()[-600:]}")
    return done


def tokens_line():
    """The `Tokens:` line of this session (LIFE-1170), or `Tokens: n/a <why>` when its transcript cannot be found (a Codex window)."""
    try:
        path = session_tokens.own_transcript(session_tokens.config_dir())
        if path:
            return session_tokens.line(session_tokens.count_file(path))
    except Exception:  # noqa: BLE001 - a missing count never stops a pull request
        pass
    return "Tokens: n/a no Claude transcript found for this window"


def refuse(why):
    sys.exit(f"open_pr: REFUSED before any push: {why}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--title", required=True)
    ap.add_argument("--summary", required=True, help="file: what changed and why, plain text, no receipt lines")
    ap.add_argument("--rework", type=int, default=0, help="minutes of rework")
    ap.add_argument("--dry-run", action="store_true", help="check and print the description; push nothing")
    args = ap.parse_args(argv)
    sh("git", "fetch", "-q", "origin", "main")
    branch = sh("git", "branch", "--show-current").stdout.strip()
    if branch in ("", "main") or not re.match(r"^\[LIFE-\d+\] ", args.title):
        refuse("be on a work branch and title the PR `[LIFE-n] outcome`")
    if sh("git", "status", "--porcelain").stdout.strip():
        refuse("uncommitted changes; commit by file name first")
    if sh("git", "merge-base", "--is-ancestor", "origin/main", "HEAD", check=False).returncode:
        refuse(
            "branch is behind origin/main: ship with lifeos-ship (python3 tools/ship.py), which merges main in; never rebase or force-push"
        )
    main_merges = set()
    for sha in sh("git", "rev-list", "--merges", "origin/main..HEAD").stdout.split():
        parents = sh("git", "log", "-1", "--format=%P", sha).stdout.split()
        if len(parents) < 2 or any(
            sh("git", "merge-base", "--is-ancestor", p, "origin/main", check=False).returncode for p in parents[1:]
        ):
            refuse(
                "the branch has a merge commit that does not bring in main: ship with lifeos-ship (python3 tools/ship.py)"
            )
        main_merges.add(
            sha
        )  # main merged into the branch: no trailer needed, as in CI (agent_trailer_check.merged_from_main)
    commits = [
        (sha, sh("git", "log", "-1", "--format=%B", sha).stdout)
        for sha in sh("git", "rev-list", "--reverse", "origin/main..HEAD").stdout.split()
        if sha not in main_merges
    ]
    if not commits:
        refuse("no commits ahead of origin/main")
    bad = ci.missing("Agent: APP-CC1", commits)[1]
    if bad or not all(AGENT.search(c[1]) for c in commits):
        refuse(
            f"commit(s) {', '.join(bad) or '?'} lack the `Agent: <place>-<program><N>` last line (for example ORCA-CC1) (amend the message)"
        )
    started = time.time()
    lint = sh(
        "bash", "tools/test.sh", "--lint", check=False
    )  # CI's format and lint job; it formats in place, so a changed tree means commit and rerun
    if lint.returncode or sh("git", "status", "--porcelain").stdout.strip():
        refuse(
            "`bash tools/test.sh --lint` failed or reformatted files: commit them (git add -u; git commit --amend --no-edit) and rerun:\n"
            + (lint.stdout + lint.stderr)[-600:]
        )
    run = sh("sh", "tools/preflight.sh", check=False)
    ran = re.search(r"(\d+) tests ran, exit 0, (\d+) s", run.stdout + run.stderr)
    if run.returncode or not ran:
        refuse("`sh tools/preflight.sh` did not PASS:\n" + (run.stdout + run.stderr)[-800:])
    first = int(sh("git", "log", "--reverse", "--format=%ct", "origin/main..HEAD").stdout.split()[0])
    total = max(1, round((time.time() - first) / 60))
    local = max(1, round((time.time() - started) / 60))
    agent = AGENT.search(commits[-1][1]).group(1)
    body = (
        open(args.summary, encoding="utf-8").read().strip()
        + f"\n\nLocal tests: {ran.group(1)} tests, {ran.group(2)} s, exit 0 (sh tools/preflight.sh PASS)\n"
        + f"Time: total {total} min, local tests {local} min, CI waits 3 min, rework {args.rework} min\n"
        + f"{tokens_line()}\n\nAgent: {agent}\n"
    )
    if not (ci.missing(body, commits)[0] and ci.receipt_lines(body) and ci.tokens_line(body)):
        refuse("the description failed CI's own check (internal error)")
    print(body)
    if args.dry_run:
        return print("open_pr: dry run OK, nothing pushed")
    sh("git", "push", "-q", "-u", "origin", branch)
    url = (
        sh("gh", "pr", "create", "--title", args.title, "--body", body, "--base", "main")
        .stdout.strip()
        .splitlines()[-1]
    )
    sh("sh", "tools/automerge.sh", url.rsplit("/", 1)[-1])
    print(
        f"open_pr: opened {url}; auto-merge armed. Stop on it until it merges; do not push to it again without a new preflight."
    )


if __name__ == "__main__":
    main()
