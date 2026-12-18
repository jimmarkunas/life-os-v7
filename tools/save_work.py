#!/usr/bin/env python3
"""An agent that stops for any reason first saves its work: commit what is in the tree to its own ticket branch and push it, even when tests are red (LIFE-1361).

    python3 tools/save_work.py [--root DIR] [--agent NAME] [--reason TEXT]

Only a branch named `life/LIFE-n/...` is touched; main and any other branch are left alone. Files are added by name (tracked changes plus untracked files
git does not ignore), never `git add -A`. The commit is a normal commit with an `Agent:` line (the repository hooks still run), the push is a plain push
(never a force-push). Prints one line: `save_work: <result>`; exit 0 when nothing was left to save or it was saved and pushed, 1 when the commit or the push
failed (the work is then still in the folder, and the line says why)."""

import argparse
import os
import re
import subprocess
import sys

BRANCH = re.compile(r"^life/LIFE-\d+/")
NAME = re.compile(r"^(?:ORCA|APP|VSC|WEB)-(?:CC|CX)(?:[1-9]|[1-9][0-9])$")


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)


def agent_name(root, given=None):
    for name in (given, os.environ.get("LIFEOS_AGENT")):
        if name and NAME.match(name.strip().upper()):
            return name.strip().upper()
    state = os.environ.get("LIFEOS_AGENT_START_STATE") or os.path.expanduser("~/.lifeos/agent-start")
    reg = os.path.join(state, "worktrees", os.path.basename(str(root)))
    if os.path.isfile(reg) and not os.path.islink(reg):
        for line in open(reg, encoding="utf-8").read().splitlines():
            if line.startswith("agent=") and NAME.match(line[6:].strip().upper()):
                return line[6:].strip().upper()
    return None


def save(root, agent=None, reason="stopped"):
    """-> (ok, line): commit and push whatever is in `root`'s tree on its ticket branch."""
    branch = git(root, "branch", "--show-current").stdout.strip()
    if not BRANCH.match(branch):
        return True, f"nothing saved: {branch or 'no branch'} is not a ticket branch"
    status = git(root, "status", "--porcelain", "-z", "--untracked-files=all").stdout
    paths = [entry[3:] for entry in status.split("\0") if len(entry) > 3]
    name = agent_name(root, agent)
    if paths:
        if not name:
            return False, "not saved: no agent name for this window (set LIFEOS_AGENT or register the worktree)"
        git(root, "add", "--", *paths)
        message = f"WIP: saved because the agent stopped ({reason.strip().splitlines()[0][:120] if reason.strip() else 'stopped'})\n\nAgent: {name}"
        done = git(root, "commit", "-q", "-m", message)
        if done.returncode:
            return False, "not saved: the commit was refused: " + (done.stdout + done.stderr).strip()[-300:]
    ahead = git(root, "rev-list", "--count", f"origin/{branch}..HEAD")
    remote_has_branch = git(root, "rev-parse", "-q", "--verify", f"origin/{branch}").returncode == 0
    if remote_has_branch and ahead.stdout.strip() == "0":
        return (
            True,
            "nothing to save: the branch is committed and pushed"
            if not paths
            else "saved: committed and already pushed",
        )
    pushed = git(root, "push", "-q", "-u", "origin", branch)
    if pushed.returncode:
        return False, "committed but not pushed: " + pushed.stderr.strip()[-300:]
    return True, f"saved: {'committed and ' if paths else ''}pushed {branch}"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=".")
    ap.add_argument("--agent")
    ap.add_argument("--reason", default="stopped")
    args = ap.parse_args(argv)
    ok, line = save(os.path.abspath(args.root), args.agent, args.reason)
    print("save_work: " + line)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
