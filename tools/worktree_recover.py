"""Bring back the worktree of a claimed branch whose folder is gone, from the branch itself, losing nothing that was committed.

  python3 tools/worktree_recover.py <branch> [--path <folder>] [--repo <repo>]

One fixed word on the first line, then `branch`, `path` and `tip`:
  recovered       the folder was missing (or never made); a worktree for the branch now stands there at the branch's own tip
  present         a worktree for the branch already stands on an existing folder; nothing was touched
  no_branch       the branch is neither local nor on origin; nothing was made
  path_in_use     the folder exists and is not this branch's worktree; nothing was touched
  branch_checked_out  the branch is checked out in another existing worktree (named); nothing was touched
  bad_request     the branch name or path is unusable

It never resets, forces, deletes or discards: a local branch keeps its tip, a branch that exists only on origin becomes a local branch at the origin
tip, and only the registrations of folders that no longer exist (`git worktree prune`) are dropped. What cannot come back is uncommitted work that
lived in the vanished folder: git never held it, so the answer says the tip it restored and nothing more."""

import argparse
import re
import subprocess
import sys
from pathlib import Path

BRANCH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,120}$")


def git(repo, *args):
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    return done.returncode, done.stdout.strip()


def worktrees(repo):
    """-> [{path, branch}] for every registered worktree (branch is the short name, None for a detached one)."""
    _, out = git(repo, "worktree", "list", "--porcelain")
    rows, row = [], {}
    for line in out.splitlines() + [""]:
        if not line:
            if row:
                rows.append(row)
            row = {}
        elif line.startswith("worktree "):
            row["path"] = line[9:]
        elif line.startswith("branch refs/heads/"):
            row["branch"] = line[18:]
    return rows


def recover(repo, branch, path=None):
    repo = Path(repo).resolve()
    if (
        not BRANCH.match(branch or "")
        or ".." in branch
        or branch.endswith("/")
        or (path is not None and not str(path).strip())
    ):
        return {"state": "bad_request", "branch": branch or "-", "path": "-", "tip": "-"}
    git(repo, "fetch", "-q", "origin", branch)
    local = git(repo, "rev-parse", "--verify", "-q", f"refs/heads/{branch}")
    remote = git(repo, "rev-parse", "--verify", "-q", f"refs/remotes/origin/{branch}")
    if local[0] != 0 and remote[0] != 0:
        return {"state": "no_branch", "branch": branch, "path": "-", "tip": "-"}
    holders = [w for w in worktrees(repo) if w.get("branch") == branch]
    live = [
        w for w in holders if (Path(w["path"]) / ".git").exists()
    ]  # a folder without its .git link is not a worktree any more
    if live:
        return {
            "state": "present"
            if path is None or Path(path).resolve() == Path(live[0]["path"]).resolve()
            else "branch_checked_out",
            "branch": branch,
            "path": live[0]["path"],
            "tip": git(live[0]["path"], "rev-parse", "--short", "HEAD")[1],
        }
    target = Path(path).resolve() if path else (repo / ".claude" / "worktrees" / branch.replace("/", "-")).resolve()
    if target.exists() and any(target.iterdir()):
        return {"state": "path_in_use", "branch": branch, "path": str(target), "tip": "-"}
    git(repo, "worktree", "prune")  # drops only the registrations whose folder no longer exists
    if local[0] == 0:
        added = git(repo, "worktree", "add", str(target), branch)
    else:
        added = git(repo, "worktree", "add", "-b", branch, str(target), f"origin/{branch}")
    if added[0] != 0:
        return {"state": "path_in_use", "branch": branch, "path": str(target), "tip": "-"}
    return {
        "state": "recovered",
        "branch": branch,
        "path": str(target),
        "tip": git(target, "rev-parse", "--short", "HEAD")[1],
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("branch")
    ap.add_argument("--path")
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parents[1]))
    args = ap.parse_args(argv)
    out = recover(args.repo, args.branch, args.path)
    print(out["state"])
    for key in ("branch", "path", "tip"):
        print(f"{key}: {out[key]}")
    return 0 if out["state"] in ("recovered", "present") else 1


if __name__ == "__main__":
    sys.exit(main())
