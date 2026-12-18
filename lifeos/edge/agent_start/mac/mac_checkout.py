"""Dispatch sets up the ticket's code checkout itself before it hands a live window a task.
If it cannot, the task goes to a live window that already has one, never to a window that will stall at "no registered checkout".

A checkout is one linked worktree of the repository plus one registry file in ~/.lifeos/agent-start/worktrees/ (path, branch, agent, ticket, key),
the file lifeos-git reads before it stages, commits or pushes. Ready, in this order:
  1. registered: the window already has a registry entry for this ticket whose folder is a worktree on that branch;
  2. switched: the window's own latest checkout (the folder a Codex sandbox is rooted in) is clean and every commit on it is on origin, so it is
     switched in place to the ticket's branch (the old branch is kept, nothing is deleted);
  3. created: a new worktree <repo>/.claude/worktrees/<agent>-<ticket> on life/<ticket>/<agent> from origin/main.
The repository hooks are installed in each, and the registry file is written last. A branch already checked out in another folder is never
taken from it: the next free name (<branch>-2, -3, ...) is used instead.
"""

import os
import re
import subprocess

import mac_base
import mac_list
import mac_report

GIT = "/usr/bin/git"
FREE = ("idle", "finished")
TICKET = re.compile(r"^LIFE-[0-9]{1,6}$")


REPO = os.path.join(mac_base.HOME, "Developer", "LIFEOS", "life-os-v7")  # start-agent passes its own repository


def repo():
    return REPO


def registry_dir():
    return os.path.join(mac_base.STATE, "worktrees")


def git(*args, cwd=None):
    """-> (exit code, stdout stripped); never raises."""
    try:
        done = subprocess.run([GIT, *args], cwd=cwd, capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""
    return done.returncode, done.stdout.strip()


def entries():
    """-> every registry entry, newest first: {file, path, branch, agent, ticket, key, mtime}."""
    out, folder = [], registry_dir()
    for name in os.listdir(folder) if os.path.isdir(folder) else ():
        path = os.path.join(folder, name)
        if os.path.islink(path) or not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8") as f:
                rec = dict(line.rstrip("\n").split("=", 1) for line in f if "=" in line)
        except OSError:
            continue
        rec.update(file=name, mtime=os.path.getmtime(path))
        out.append(rec)
    return sorted(out, key=lambda r: r["mtime"], reverse=True)


def is_worktree(path):
    return bool(path) and os.path.isdir(path) and os.path.isfile(os.path.join(path, ".git"))


def on_branch(path, branch):
    return is_worktree(path) and git("-C", path, "branch", "--show-current")[1] == branch


def healthy(rec, ticket):
    return rec.get("ticket") == ticket and on_branch(rec.get("path"), rec.get("branch"))


def held_branches():
    """-> {branch: folder} for every branch checked out in some worktree of the repository."""
    code, out = git("-C", repo(), "worktree", "list", "--porcelain")
    held, folder = {}, None
    for line in out.splitlines() if code == 0 else ():
        if line.startswith("worktree "):
            folder = line[9:]
        elif line.startswith("branch refs/heads/") and folder:
            held[line[18:]] = folder
    return held


def free_branch(base, here=None):
    """-> base, or base-2, base-3 ... : the first name no other folder has checked out (`here` may keep its own)."""
    held = held_branches()
    for n in range(1, 20):
        name = base if n == 1 else f"{base}-{n}"
        if held.get(name) in (None, here):
            return name
    return None


def safe_to_switch(path):
    """True when nothing in the folder can be lost by switching it: no local change and every commit is on origin."""
    if not is_worktree(path) or git("-C", path, "status", "--porcelain")[1]:
        return False
    if git("-C", path, "merge-base", "--is-ancestor", "HEAD", "origin/main")[0] == 0:
        return True
    return bool(git("-C", path, "branch", "-r", "--contains", "HEAD")[1])


def hooks(path):
    try:
        done = subprocess.run(["sh", "tools/install_hooks.sh"], cwd=path, capture_output=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


def register(path, branch, agent, ticket, key):
    folder = registry_dir()
    os.makedirs(folder, mode=0o700, exist_ok=True)
    target = os.path.join(folder, os.path.basename(path.rstrip("/")))
    with open(target + ".new", "w", encoding="utf-8") as f:
        f.write(f"path={path}\nbranch={branch}\nagent={agent}\nticket={ticket}\nkey={key}\n")
    os.chmod(target + ".new", 0o600)
    os.replace(target + ".new", target)


def checkout_on(branch, path):
    """Put the existing worktree `path` on `branch` (made from origin/main when it does not exist yet)."""
    if git("-C", path, "rev-parse", "-q", "--verify", f"refs/heads/{branch}")[0] == 0:
        return git("-C", path, "switch", "-q", branch)[0] == 0
    return git("-C", path, "switch", "-q", "-c", branch, "origin/main")[0] == 0


def create(path, branch):
    if git("-C", repo(), "rev-parse", "-q", "--verify", f"refs/heads/{branch}")[0] == 0:
        return git("-C", repo(), "worktree", "add", "-q", path, branch)[0] == 0
    return git("-C", repo(), "worktree", "add", "-q", "-b", branch, path, "origin/main")[0] == 0


def busy_elsewhere(agent, ticket):
    """True when every live row of the window is working on another ticket: its checkout is never touched mid-turn."""
    rows = mac_list.live(agent)
    return bool(rows) and all(r.get("ticket") not in (ticket, "-") and mac_report.state_of(r) not in FREE for r in rows)


def prepare(agent, ticket, key, check_busy=True):
    """-> (answer, code): `ready <path> <branch> registered|switched|created`, 0; `skip no_repository`, 0; `busy`, 17; or `refused <reason>`, 18."""
    if not mac_base.valid_name(agent) or not TICKET.match(ticket or ""):
        return "refused bad_request", 2
    if (
        git("-C", repo(), "rev-parse", "--git-dir")[0] != 0
    ):  # no repository on this host: nothing to prepare, the task goes as before
        return "skip no_repository", 0
    if check_busy and busy_elsewhere(agent, ticket):
        return "busy", 17
    mine = [r for r in entries() if r.get("agent") == agent]
    for rec in mine:  # 1. registered
        if healthy(rec, ticket):
            hooks(rec["path"])
            return f"ready {rec['path']} {rec['branch']} registered", 0
    git("-C", repo(), "fetch", "-q", "origin", "main")
    base = f"life/{ticket}/{agent}"
    own = next((r for r in mine if is_worktree(r.get("path"))), None)
    if own and safe_to_switch(own["path"]):  # 2. switched: the window's own folder
        branch = free_branch(base, here=own["path"])
        if branch and checkout_on(branch, own["path"]) and hooks(own["path"]):
            register(own["path"], branch, agent, ticket, key)
            return f"ready {own['path']} {branch} switched", 0
    path = os.path.join(os.path.realpath(repo()), ".claude", "worktrees", f"{agent}-{ticket.lower()}")
    if is_worktree(path):  # 3. created (or a folder of that name left from before)
        branch = git("-C", path, "branch", "--show-current")[1]
        if not branch.startswith(f"life/{ticket}/"):
            branch = free_branch(base, here=path)
            if not (branch and safe_to_switch(path) and checkout_on(branch, path)):
                return "refused checkout_folder_on_another_branch", 18
    elif os.path.exists(path):
        return "refused checkout_path_is_not_a_worktree", 18
    else:
        branch = free_branch(base)
        if not branch or not create(path, branch):
            return "refused checkout_add_failed", 18
    if not hooks(path):
        return "refused checkout_hooks_not_installed", 18
    register(path, branch, agent, ticket, key)
    return f"ready {path} {branch} created", 0


def holder(ticket, exclude):
    """-> `<agent> <id>` of a live window other than `exclude` that already has a ready checkout for the ticket and can take a task now
    (idle, finished, or already on this ticket), or "" when there is none. Idle windows come first."""
    ready = {r["agent"] for r in entries() if healthy(r, ticket)}
    rows = [r for r in mac_list.sessions()[0] if r.get("agent") in ready and r.get("agent") != exclude]
    rows = [r for r in rows if mac_report.state_of(r) in FREE or r.get("ticket") == ticket]
    rows.sort(key=lambda r: mac_report.state_of(r) not in FREE)
    return f"{rows[0]['agent']} {rows[0]['id']}" if rows else ""


def merged_into_main(path):
    """True when the branch's work is on origin/main: its tip is an ancestor of it, or (a squash merge) every file the branch changed reads the same on both."""
    if git("-C", path, "merge-base", "--is-ancestor", "HEAD", "origin/main")[0] == 0:
        return True
    base = git("-C", path, "merge-base", "origin/main", "HEAD")[1]
    files = git("-C", path, "diff", "--name-only", base, "HEAD")[1].split("\n") if base else []
    files = [f for f in files if f]
    return bool(base) and (not files or git("-C", path, "diff", "--quiet", "origin/main", "HEAD", "--", *files)[0] == 0)


def outstanding():
    """LIFE-1361: -> `ticket_work <agent> <ticket> <uncommitted|unmerged>` lines, one per registered checkout whose ticket branch holds work that is not on
    main: a change in the folder, or commits that origin/main does not have. The gateway's window fallback refuses to move such a ticket to another window."""
    lines = []
    for rec in entries():
        path, branch = rec.get("path"), rec.get("branch") or ""
        if not (
            rec.get("ticket")
            and TICKET.match(rec["ticket"])
            and branch.startswith(f"life/{rec['ticket']}/")
            and on_branch(path, branch)
        ):
            continue
        if git("-C", path, "status", "--porcelain")[1]:
            why = "uncommitted"
        elif not merged_into_main(path):
            why = "unmerged"
        else:
            continue
        if re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,39}", rec.get("agent") or ""):
            lines.append(f"ticket_work {rec['agent']} {rec['ticket']} {why}")
    return lines
