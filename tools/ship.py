"""lifeos-ship: the one way an agent ships its branch: merge main in, fix what is mechanical, check, push, open or update the PR, arm auto-merge.

    lifeos-ship [--title "[LIFE-n] outcome"] [--summary FILE] [--rework MIN] [--dry-run]   (a started Orca Codex window)
    python3 tools/ship.py [the same options]                                                 (any other window, from its own worktree)

In order, and it stops only where it says so, with the exact error:
 1. refuses main and a dirty tree (commit your work by file name first);
 2. fetches main and merges it in with a normal merge whose message ends `Agent: <name>` (also the branch's own origin copy when it moved); a
    conflict stops it with the files named. Never a rebase, an amend or a force-push;
 3. a commit with no `Agent:` line gets a NEW commit that names it (`Agent-for: <sha>`, which CI's trailer check accepts); history is never rewritten;
 4. CI's format check: what ruff format fixes goes in a new commit; a lint error no fixer can fix stops it;
 5. preflight: CI's fast checks only (trailer, secret scan, hostname guard, generated files, lint) on the merged code, in seconds,
    with no local tests: CI runs them. A mechanical failure is fixed and retried once; a secret, a hostname or a broken build stops it;
 6. a plain push (rejected means the origin branch moved: run it again, it merges that in);
 7. opens the PR, or rewrites the open one's description (summary, `Local tests:`, `Time:`, `Tokens:`, `Code done:` and `Agent:` lines);
 8. arms auto-merge (tools/automerge.sh);
 9. waits for the merge (git watches main every 20 s; gh is asked every 2 min, for failed checks or a closed PR; at most 30 min, so run it in
    the background), then KEEPS this worktree, its branch and its registry entry until the ticket is Done (LIFE-1361): the next dispatch for the
    ticket finds the checkout ready, and `closeout` removes it with the safe commands only (`git worktree remove` without --force, `git branch -d`,
    never -D) when it moves the ticket to Done. A rerun after the merge, with no new commit, only says so.
When it stops for any reason it first commits what is in the tree to the ticket branch and pushes it, even when tests are red (tools/save_work.py).
`Code done:` is when the first run for the open PR started (a rerun keeps it); the closeout turns it and the merge time into code-done-to-merged minutes.
A started Codex window runs it through ~/.lifeos/bin/lifeos-ship, which checks the window (lifeos-git check), runs main's copy of this file outside
the sandbox and passes --box: the window's own code (format, lint, tests) then runs only inside lifeos-box."""

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))

import agent_trailer_check as ci  # noqa: E402
import ci_fast_checks  # noqa: E402
import open_pr  # noqa: E402
import save_work  # noqa: E402

TICKET = re.compile(r"\b(LIFE-\d+)\b")
TITLE = re.compile(r"^\[LIFE-\d+\] \S")
CODE_DONE = re.compile(r"^Code done: (\S+)\s*$", re.M)
NAME = re.compile(r"^(?:ORCA|APP|VSC|WEB)-(?:CC|CX)(?:[1-9]|[1-9][0-9])$")
STATE = Path(os.environ.get("LIFEOS_AGENT_START_STATE") or Path.home() / ".lifeos/agent-start")
WAIT_MINUTES, POLL_SECONDS, ASK_EVERY = (
    30,
    20,
    6,
)  # git fetch every 20 s; gh only every 6th poll (2 min) and to confirm a merge
FAILED = {"FAILURE", "ERROR", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE"}


class Stop(Exception):
    """A real stop: the message is the exact error to post."""


class Ship:
    def __init__(self, root, box=None, out=None, tools=TOOLS):
        self.root, self.box, self.tools = str(root), box, Path(tools)
        self.out = out or (lambda line: print(line, flush=True))
        self.fixed = []
        self.approval_lines = []

    def run(self, *cmd, check=True, cwd=None):
        done = subprocess.run(list(cmd), cwd=cwd or self.root, capture_output=True, text=True)
        if check and done.returncode:
            raise Stop(f"{' '.join(cmd[:3])}: {(done.stdout + done.stderr).strip()[-900:]}")
        return done

    def git(self, *args, check=True):
        return self.run("git", *args, check=check)

    def is_ancestor(self, a, b):
        return self.git("merge-base", "--is-ancestor", a, b, check=False).returncode == 0

    def dirty(self):
        return self.git("status", "--porcelain").stdout.strip()

    # who is shipping
    def agent(self):
        """-> the `Agent:` name: this worktree's registry file, then LIFEOS_AGENT, then tools/agent_name.sh."""
        reg = STATE / "worktrees" / Path(self.root).name
        names = []
        if reg.is_file() and not reg.is_symlink():
            names += [line[6:].strip().upper() for line in reg.read_text().splitlines() if line.startswith("agent=")]
        names.append((os.environ.get("LIFEOS_AGENT") or "").strip().upper())
        for name in names:
            if NAME.match(name):
                return name
        if not self.box:
            got = self.run("sh", "tools/agent_name.sh", check=False).stdout.split()
            if got and NAME.match(got[0]):
                return got[0]
        raise Stop("no agent name for this window: set LIFEOS_AGENT (for example VSC-CC1) or register the worktree")

    def commit(self, message, *paths, empty=False):
        if paths:
            self.git("add", "--", *paths)
        self.git("commit", "-q", *(["--allow-empty"] if empty else []), "-m", message)
        self.fixed.append(message.splitlines()[0])
        self.out(f"lifeos-ship: new commit: {message.splitlines()[0]}")

    # 2. merge main in
    def merge(self, ref, agent):
        if self.is_ancestor(ref, "HEAD"):
            return False
        branch = self.git("branch", "--show-current").stdout.strip()
        message = f"Merge {ref} into {branch}\n\nAgent: {agent}"
        done = self.git("merge", "--no-edit", "-m", message, ref, check=False)
        if done.returncode:
            files = self.git("diff", "--name-only", "--diff-filter=U", check=False).stdout.split()
            self.git("merge", "--abort", check=False)
            raise Stop(
                f"merging {ref} conflicts in {', '.join(files) or '(see git)'}: resolve them, commit, and run lifeos-ship again"
            )
        self.out(f"lifeos-ship: merged {ref} ({self.git('rev-parse', '--short', 'HEAD').stdout.strip()})")
        return True

    def sync(self, agent, branch):
        self.git("fetch", "-q", "origin", "main")
        theirs = self.git("fetch", "-q", "origin", branch, check=False).returncode == 0
        if theirs:
            self.merge(f"origin/{branch}", agent)
        self.merge("origin/main", agent)

    # 3. the Agent line
    def own_commits(self):
        """-> [(sha, message, parents)] ahead of origin/main, merges of main left out (they need no line)."""
        found = []
        for sha in self.git("rev-list", "--reverse", "origin/main..HEAD").stdout.split():
            message = self.git("log", "-1", "--format=%B", sha).stdout
            found.append((sha, message, self.git("log", "-1", "--format=%P", sha).stdout.split()))
        mains = ci.merged_from_main(found, lambda parent: self.is_ancestor(parent, "origin/main"))
        return [c for c in found if c[0] not in mains]

    def fix_trailer(self, agent):
        bad = ci.missing("", self.own_commits())[1]
        if not bad:
            return False
        self.commit(f"Agent line for {', '.join(bad)}\n\nAgent-for: {' '.join(bad)}\nAgent: {agent}", empty=True)
        return True

    # window code: inside lifeos-box for a Codex window, as is otherwise
    def window(self, mode):
        if self.box:
            return self.run("/bin/sh", self.box, mode, check=False)
        cmd = {"lint": ["bash", "tools/test.sh", "--lint"], "preflight": ["sh", "tools/preflight.sh"]}[mode]
        return self.run(*cmd, check=False)

    # 4. format and lint
    def fix_lint(self, agent):
        done = self.window("lint")
        changed = self.git("diff", "--name-only").stdout.split()
        if changed:
            self.commit(f"Format: ruff format on {len(changed)} file(s)\n\nAgent: {agent}", *changed)
            done = self.window("lint")
        if done.returncode:
            raise Stop("lint failed and no fixer can fix it:\n" + (done.stdout + done.stderr).strip()[-1200:])
        return bool(changed)

    # 5. preflight
    def preflight(self):
        """-> (ok, seconds, output). CI's fast checks only, no local tests (CI runs them). A Codex window: main's fast checks here
        (fix_lint already ran its lint in the box)."""
        started = time.time()
        if not self.box:
            done = self.window("preflight")
            text = done.stdout + done.stderr
            return done.returncode == 0 and "preflight: PASS" in text, int(time.time() - started), text
        bad = ci_fast_checks.failures(Path(self.root), "origin/main")
        if bad:
            return False, int(time.time() - started), "\n".join(bad)
        text = ""
        marker = Path(self.git("rev-parse", "--absolute-git-dir").stdout.strip()) / "lifeos-preflight-ok"
        marker.write_text(self.git("rev-parse", "HEAD").stdout)
        return True, int(time.time() - started), text

    def check(self, agent):
        """Fix, check, and fix and check once more when what failed was mechanical."""
        for attempt in (1, 2):
            self.fix_trailer(agent)
            self.fix_lint(agent)
            ok, seconds, text = self.preflight()
            if ok:
                self.approval_lines = [line.strip() for line in text.splitlines() if line.startswith("[approvals] ")]
                return seconds
            mechanical = "have no `Agent:` trailer" in text or "ruff format" in text or "regen: committed" in text
            if attempt == 2 or not mechanical:
                raise Stop("preflight failed on the merged code:\n" + text.strip()[-1500:])
            self.out("lifeos-ship: a mechanical check failed; fixed with a new commit, checking once more")
        raise Stop("unreachable")

    # 7. the description
    def description(self, summary, seconds, code_done, rework, agent):
        first = int(self.git("log", "--reverse", "--format=%ct", "origin/main..HEAD").stdout.split()[0])
        total = max(1, round((time.time() - first) / 60))
        return (
            summary.strip()
            + ("\n\n" + "\n".join(self.approval_lines) if self.approval_lines else "")
            + f"\n\nLocal tests: none, CI runs them (lifeos-ship fast checks and lint PASS in {seconds} s)\n"
            + f"Time: total {total} min, local tests 0 min, CI waits 3 min, rework {rework} min\n"
            + f"{open_pr.tokens_line()}\n"
            + f"Code done: {code_done}\n"
            + (f"Fixed by lifeos-ship: {'; '.join(self.fixed)}\n" if self.fixed else "")
            + f"\nAgent: {agent}\n"
        )

    def open_prs(self, branch):
        """-> [{number, url, body}] of this branch's open PR (at most one)."""
        listed = self.run(
            "gh", "pr", "list", "--head", branch, "--base", "main", "--state", "open", "--json", "number,url,body"
        ).stdout
        return json.loads(listed or "[]")

    def default_title_and_summary(self, ticket):
        own = [c for c in self.own_commits() if len(c[2]) < 2 and not c[1].startswith("Agent line for ")]
        subjects = [c[1].splitlines()[0] for c in own if c[1].strip()]
        first = re.sub(r"^\[LIFE-\d+\]\s*", "", subjects[0] if subjects else "changes")
        return f"[{ticket}] {first}", "\n".join(f"- {s}" for s in subjects) or "- (no commit subjects)"

    # 9. wait for the merge, then clean up
    def merged_on_main(self, number):
        """git only: main carries the PR's squash (`... (#N)`) or merge commit."""
        self.git("fetch", "-q", "origin", "main", check=False)
        subjects = self.git("log", "-300", "--format=%s", "origin/main", check=False).stdout
        return re.search(rf"\(#{number}\)$|^Merge pull request #{number} ", subjects, re.M) is not None

    def pr_state(self, number):
        done = self.run("gh", "pr", "view", str(number), "--json", "state,headRefOid,statusCheckRollup", check=False)
        try:
            return json.loads(done.stdout or "{}")
        except ValueError:
            return {}

    def wait(self, number, minutes=WAIT_MINUTES, poll=POLL_SECONDS, ask_every=ASK_EVERY):
        """-> once the PR merged. Stops on failed checks or a closed PR (nothing removed), or after `minutes` with auto-merge still armed."""
        deadline = time.time() + minutes * 60
        tick = 0
        while True:
            if self.merged_on_main(number) or tick % ask_every == ask_every - 1:
                pr = self.pr_state(number)
                if pr.get("state") == "MERGED":
                    return pr
                if pr.get("state") == "CLOSED":
                    raise Stop(f"#{number} was closed without merging; this worktree and branch are kept")
                checks = pr.get("statusCheckRollup") or []
                failed = sorted(
                    {
                        c.get("name") or c.get("context") or "?"
                        for c in checks
                        if (c.get("conclusion") or c.get("state") or "").upper() in FAILED
                    }
                )
                if failed:
                    raise Stop(
                        f"CI failed on #{number}: {', '.join(failed)}. Fix it, commit, and run lifeos-ship again"
                    )
            if time.time() >= deadline:
                raise Stop(
                    f"#{number} not merged after {minutes} min; auto-merge stays armed. Once it merges, run lifeos-ship again: "
                    "it only removes this worktree and branch"
                )
            time.sleep(poll)
            tick += 1

    def keep_checkout(self, branch, number):
        """The PR merged: this worktree and branch stay until the ticket is Done (closeout removes them); the next dispatch finds them ready."""
        self.out(
            f"lifeos-ship: #{number} merged; kept {self.root} and {branch} until the ticket is Done (closeout removes them)"
        )
        return False

    def clean_up(self, branch, number):
        """Remove this worktree, then its branch, with the safe commands only: no --force, -d not -D. git itself refuses a worktree with
        changes or untracked files, and a branch not merged into the copy ship pushed; either is then kept and named. -> True when both went."""
        top = self.git("rev-parse", "--show-toplevel").stdout.strip()
        own = self.git("rev-parse", "--absolute-git-dir").stdout.strip()
        common = self.git("rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
        if Path(own).resolve() == Path(common).resolve():
            self.out(f"lifeos-ship: #{number} merged; this is the main checkout, so it and {branch} stay")
            return False
        main = self.git("worktree", "list", "--porcelain").stdout.split("\n", 1)[0].split(" ", 1)[1]
        gone = self.run("git", "worktree", "remove", top, cwd=main, check=False)
        if gone.returncode:
            self.out(f"lifeos-ship: #{number} merged; worktree {top} kept: {gone.stderr.strip()[-300:]}")
            return False
        deleted = self.run("git", "branch", "-d", branch, cwd=main, check=False)
        if deleted.returncode:
            self.out(
                f"lifeos-ship: #{number} merged; removed {top}; branch {branch} kept: {deleted.stderr.strip()[-300:]}"
            )
            return False
        self.out(f"lifeos-ship: #{number} merged; removed worktree {top} and branch {branch}")
        return True

    def merged_already(self, branch):
        """-> the number of this branch's merged PR whose head is this commit (a rerun after the merge), else None."""
        listed = self.run(
            "gh", "pr", "list", "--head", branch, "--state", "merged", "--json", "number,headRefOid", check=False
        ).stdout
        head = self.git("rev-parse", "HEAD").stdout.strip()
        for pr in json.loads(listed or "[]"):
            if pr.get("headRefOid") == head:
                return str(pr["number"])
        return None

    def ship(self, title=None, summary=None, rework=0, dry_run=False):
        started = time.time()
        code_done = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        branch = self.git("branch", "--show-current").stdout.strip()
        if branch in ("", "main", "master"):
            raise Stop("be on your work branch, not main")
        if self.dirty():
            raise Stop("uncommitted changes: they are saved as a WIP commit on your branch; run lifeos-ship again")
        merged = None if dry_run else self.merged_already(branch)
        if merged:
            self.keep_checkout(branch, merged)
            return merged
        agent = self.agent()
        self.sync(agent, branch)
        if not self.git("rev-list", "origin/main..HEAD").stdout.split():
            raise Stop("no commits ahead of origin/main: nothing to ship")
        ticket = (TICKET.search(title or "") or TICKET.search(branch) or [None, None])[1]
        if not ticket:
            raise Stop("no ticket: name the branch life/LIFE-n/... or pass --title '[LIFE-n] outcome'")
        auto_title, auto_summary = self.default_title_and_summary(ticket)
        title = title or auto_title
        if not TITLE.match(title):
            raise Stop("title the PR `[LIFE-n] outcome`")
        seconds = self.check(agent)
        if self.dirty():
            raise Stop("the checks left uncommitted changes: " + self.dirty()[:300])
        found = [] if dry_run else self.open_prs(branch)
        kept = CODE_DONE.search(found[0].get("body") or "") if found else None
        code_done = (
            kept.group(1) if kept else code_done
        )  # a rerun keeps the first run's time, so the metric is not reset
        body = self.description(summary or auto_summary, seconds, code_done, rework, agent)
        described, bad = ci.missing(body, self.own_commits())
        if not (described and not bad and ci.receipt_lines(body) and ci.tokens_line(body)):
            raise Stop("the description or a commit still fails CI's own check (internal error)")
        self.out(body)
        if dry_run:
            self.out("lifeos-ship: dry run OK, nothing pushed")
            return None
        push = self.git("push", "-q", "-u", "origin", branch, check=False)
        if push.returncode:
            raise Stop(
                "push rejected (the origin branch has commits you do not): run lifeos-ship again; it merges them in\n"
                + push.stderr.strip()[-600:]
            )
        self.out(f"lifeos-ship: pushed {int(time.time() - started)} s after the command started")
        if found:
            number, url = str(found[0]["number"]), found[0]["url"]
            self.run("gh", "pr", "edit", number, "--title", title, "--body", body)
            self.out(f"lifeos-ship: updated {url}")
        else:
            url = self.run("gh", "pr", "create", "--title", title, "--body", body, "--base", "main").stdout.strip()
            url = url.splitlines()[-1]
            number = url.rsplit("/", 1)[-1]
            self.out(f"lifeos-ship: opened {url}")
        self.run("sh", str(self.tools / "automerge.sh"), number)
        self.out(
            f"lifeos-ship: auto-merge armed on #{number} in {int(time.time() - started)} s; code done {code_done}. "
            f"Waiting for the merge (up to {WAIT_MINUTES} min), then removing this worktree and branch."
        )
        self.wait(number)
        self.keep_checkout(branch, number)
        return number


def main(argv=None):
    ap = argparse.ArgumentParser(prog="lifeos-ship", description=__doc__.splitlines()[0], allow_abbrev=False)
    ap.add_argument("--title", help="`[LIFE-n] outcome` (default: the ticket and the first commit's subject)")
    ap.add_argument("--summary", help="file: what changed and why (default: the commit subjects)")
    ap.add_argument("--rework", type=int, default=0, help="minutes of rework")
    ap.add_argument("--dry-run", action="store_true", help="merge, fix and check; push nothing")
    ap.add_argument("--root", default=".", help=argparse.SUPPRESS)
    ap.add_argument("--box", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    summary = Path(args.summary).read_text(encoding="utf-8") if args.summary else None
    try:
        Ship(root, box=args.box).ship(args.title, summary, args.rework, args.dry_run)
    except Stop as stop:
        print(f"lifeos-ship: STOP: {stop}", file=sys.stderr)
        saved = save_work.save(root, None, str(stop))
        print(f"lifeos-ship: {saved[1]}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
