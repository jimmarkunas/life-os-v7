"""LIFE-761: one call closes a delivered ticket: Central-time stamp, the one receipt comment, the move to Done, and a read-back of both. Dry run unless live.

A batched PR passes every key; each ticket gets the same receipt listing every ticket and its proof, and the code-done and merged
times with the minutes between (`--code-done`/`--merged`, else read from the PR: lifeos-ship's `Code done:` line and GitHub's merge time). A ticket already
Done, or already carrying this PR's receipt, is not written again. Needs JIRA_BASE_URL, JIRA_EMAIL and JIRA_API_TOKEN.
Output: one line per ticket, key and outcome only."""

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime

from lifeos.jira import scope_gate
from lifeos.jira.release import text_of
from lifeos.platform.ct_stamp import stamp
from lifeos.platform.jira.jira_adapter import Jira

DONE = "15"
REPO_PULL = "https://github.com/jimmarkunas/life-os-v7/pull/"
REPO_RUN = "https://github.com/jimmarkunas/life-os-v7/actions/runs/"
KEY = re.compile(r"^[A-Z][A-Z0-9]+-\d+$")


CODE_DONE = re.compile(r"^Code done: (\S+)\s*$", re.M)


def _git(*args, cwd=None):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=120, check=False)


def save_checkout(out):
    """LIFE-1361: before it closes anything, an agent's unsaved work in this checkout is committed to its ticket branch and pushed (tools/save_work.py)."""
    top = _git("rev-parse", "--show-toplevel").stdout.strip()
    script = os.path.join(top, "tools", "save_work.py") if top else ""
    if script and os.path.isfile(script):
        done = subprocess.run(
            [sys.executable, script, "--root", top, "--reason", "closeout"], capture_output=True, text=True, check=False
        )
        print((done.stdout or done.stderr).strip(), file=out)


def release_checkouts(key, out):
    """LIFE-1361: the ticket is Done, so the checkouts registered for it go, with the safe commands only (no --force, `branch -d`, never -D);
    a checkout with changes or an unmerged branch is kept and named."""
    state = os.environ.get("LIFEOS_AGENT_START_STATE") or os.path.expanduser("~/.lifeos/agent-start")
    folder = os.path.join(state, "worktrees")
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else ():
        row = os.path.join(folder, name)
        if os.path.islink(row) or not os.path.isfile(row):
            continue
        rec = dict(line.rstrip("\n").split("=", 1) for line in open(row, encoding="utf-8") if "=" in line)
        path, branch = rec.get("path", ""), rec.get("branch", "")
        if rec.get("ticket") != key or not os.path.isdir(path) or not branch.startswith(f"life/{key}/"):
            continue
        common = _git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=path).stdout.strip()
        main = os.path.dirname(common) if common.endswith("/.git") else ""
        if not main or os.path.realpath(main) == os.path.realpath(path):
            continue
        gone = _git("worktree", "remove", path, cwd=main)
        if gone.returncode:
            print(f"closeout: {key} checkout {path} kept: {gone.stderr.strip()[-200:]}", file=out)
            continue
        os.remove(row)
        kept = _git("branch", "-d", branch, cwd=main)
        print(
            f"closeout: {key} removed checkout {path}"
            + (f"; branch {branch} kept: {kept.stderr.strip()[-200:]}" if kept.returncode else f" and branch {branch}"),
            file=out,
        )


def moment(text):
    """-> an aware datetime from an ISO-8601 time such as GitHub's `2026-12-15T21:05:00Z`, or None."""
    try:
        found = datetime.fromisoformat((text or "").strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return found if found.tzinfo else None


def pr_times(pr, run=subprocess.run):
    """-> (code done, merged) ISO texts for a PR: the `Code done:` line lifeos-ship writes in its description, and GitHub's merge time.
    Either is "" when it cannot be read; a closeout never stops for it."""
    try:
        done = run(["gh", "pr", "view", str(pr), "--json", "mergedAt,body"], capture_output=True, text=True, timeout=30)
        data = json.loads(done.stdout or "{}")
    except (OSError, ValueError, subprocess.SubprocessError):
        return "", ""
    found = CODE_DONE.search(data.get("body") or "")
    return (found.group(1) if found else ""), (data.get("mergedAt") or "")


def timing(code_done, merged):
    """-> `Code done <CT stamp>, merged <CT stamp>: N min code-done to merged.`, or which time is unknown."""
    start, end = moment(code_done), moment(merged)
    if not (start and end):
        unknown = " and ".join(name for name, value in (("code-done", start), ("merged", end)) if not value)
        return f"Code done to merged: unknown (no {unknown} time)."
    minutes = max(0, round((end - start).total_seconds() / 60))
    return f"Code done {stamp(start)}, merged {stamp(end)}: {minutes} min code-done to merged."


def gh_json(args, run=subprocess.run):
    """-> the parsed JSON of one read-only `gh` call, or None when gh is denied, missing, times out or returns no JSON."""
    try:
        done = run(["gh", *args], capture_output=True, text=True, timeout=30)
        return json.loads(done.stdout) if done.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def delivery_facts(pr, run_id, run=subprocess.run):
    """-> {"merged_sha", "pr_head", "ci", "ci_head"} read from GitHub; a value is "" when it cannot be read (denied access reads as empty)."""
    view = gh_json(["pr", "view", str(pr), "--json", "state,mergeCommit,headRefOid"], run) or {}
    ci = gh_json(["run", "view", str(run_id), "--json", "conclusion,headSha"], run) or {}
    return {
        "merged_sha": ((view.get("mergeCommit") or {}).get("oid") or "") if view.get("state") == "MERGED" else "",
        "pr_head": view.get("headRefOid") or "",
        "ci": ci.get("conclusion") or "",
        "ci_head": ci.get("headSha") or "",
    }


def missing_evidence(key, sha, proofs, facts):
    """-> what a delivery claim for `key` lacks: a merged PR whose merge commit is `sha`, a green CI run on that same head (the merge
    commit or the PR's last head, so a run on an older head is stale), and a first proof given for the ticket. [] means verified."""
    lacks = []
    if not facts["merged_sha"]:
        lacks.append("the PR is not merged, or GitHub could not be read")
    elif facts["merged_sha"] != sha:
        lacks.append(f"the PR merged at {facts['merged_sha'][:8]}, not {sha[:8]}")
    if facts["ci"] != "success":
        lacks.append(f"CI is {facts['ci'] or 'unreadable'}, not success")
    elif facts["ci_head"] not in (sha, facts["pr_head"]) or not facts["ci_head"]:
        lacks.append("the green CI run is on a different head (stale)")
    if not (proofs.get(key) or "").strip():
        lacks.append("no first proof (--proof KEY=text)")
    return lacks


def receipt(keys, pr, sha, run, proofs, now=None, times=None, live=None):
    """-> the receipt text: an idempotency marker line (PR and short sha), the code-done-to-merged line when `times` is given, one line
    per ticket with its proof, then the `Live proof` section (release, time, event) when `live` is given."""
    lines = [f"[receipt] {stamp(now)}: merged {REPO_PULL}{pr} at {sha[:8]}; same-head CI green {REPO_RUN}{run}."]
    if times is not None:
        lines.append(timing(*times))
    for key in keys:
        lines.append(f"{key}: {proofs.get(key) or 'local proof as in the PR'}")
    if live:
        lines += ["Live proof", f"Release: {live[0]}", f"Time: {live[1]}", f"Event: {live[2]}"]
    return "\n".join(lines)


def marker(pr, sha):
    return f"merged {REPO_PULL}{pr} at {sha[:8]}"


def adf(text):
    return {
        "type": "doc",
        "version": 1,
        "content": [{"type": "paragraph", "content": [{"type": "text", "text": line}]} for line in text.splitlines()],
    }


def read(jira, key):
    """-> (status name, [plain text of the newest comments]) from Jira, newest first."""
    issue = jira.get(f"/rest/api/3/issue/{key}", {"fields": "status"})
    status = ((issue.get("fields") or {}).get("status") or {}).get("name") or ""
    found = jira.get(f"/rest/api/3/issue/{key}/comment", {"orderBy": "-created", "maxResults": 20})
    return status, [text_of(c.get("body")) for c in (found.get("comments") or [])]


def close(jira, key, text, mark, live=False):
    """-> {"key", "outcome", "problems"}; outcomes: dry_run, closed (comment and Done read back), already_done, partial."""
    status, comments = read(jira, key)
    done = status.lower() == "done"
    has = any(mark in c for c in comments)
    if done and has:
        return {"key": key, "outcome": "already_done", "problems": []}
    if not live:
        return {
            "key": key,
            "outcome": "dry_run",
            "problems": [] + ([] if has else ["would comment"]) + ([] if done else ["would move to Done"]),
        }
    if not has:
        jira.post(f"/rest/api/3/issue/{key}/comment", {"body": adf(text)})
    if not done:
        jira.post(f"/rest/api/3/issue/{key}/transitions", {"transition": {"id": DONE}})
    status, comments = read(jira, key)
    problems = ([] if status.lower() == "done" else [f"status reads {status or 'empty'}"]) + (
        [] if any(mark in c for c in comments) else ["receipt comment not read back"]
    )
    return {"key": key, "outcome": "partial" if problems else "closed", "problems": problems}


def main(argv=None, jira=None, now=None, out=sys.stdout, facts=delivery_facts):
    ap = argparse.ArgumentParser(prog="python -m lifeos.jira.closeout", description=__doc__.splitlines()[0])
    ap.add_argument("keys", nargs="+")
    ap.add_argument("--pr", required=True, type=int)
    ap.add_argument("--sha", required=True)
    ap.add_argument("--run", required=True, type=int)
    ap.add_argument("--proof", action="append", default=[], help="KEY=text, once per ticket")
    ap.add_argument("--code-done", default="", help="ISO time the code was done (default: the PR's `Code done:` line)")
    ap.add_argument("--merged", default="", help="ISO merge time (default: GitHub's)")
    ap.add_argument("--release", default="", help="the running release id the live proof ran on")
    ap.add_argument("--proved-at", default="", help="when the live proof ran (a date and time)")
    ap.add_argument("--event", default="", help="the live event or read-back id")
    ap.add_argument("--live", action="store_true")
    args = ap.parse_args(argv)
    bad = [k for k in args.keys if not KEY.match(k)] + ([] if re.fullmatch(r"[0-9a-f]{40}", args.sha) else ["sha"])
    if bad:
        print("closeout: bad argument: " + ", ".join(bad), file=out)
        return 2
    proofs = dict(p.split("=", 1) for p in args.proof if "=" in p)
    real = (
        jira is None
    )  # a real run (not a test with its own Jira): it saves unsaved work first and clears Done checkouts after
    if real:
        save_checkout(out)
    jira = jira or Jira.from_env()
    times = (args.code_done, args.merged)
    if not all(times):
        read = pr_times(args.pr)
        times = (args.code_done or read[0], args.merged or read[1])
    live = (args.release, args.proved_at, args.event) if any((args.release, args.proved_at, args.event)) else None
    text, mark = receipt(args.keys, args.pr, args.sha, args.run, proofs, now, times, live), marker(args.pr, args.sha)
    worst = 0
    delivered = []  # GitHub is read once, and only when a ticket gets past the gates
    for key in args.keys:
        fields = (jira.get(f"/rest/api/3/issue/{key}", {"fields": "labels,description,issuetype"}) or {}).get(
            "fields"
        ) or {}
        refused = scope_gate.closure_reason(fields, proofs.get(key), key)
        if not refused and ((fields.get("issuetype") or {}).get("name") or "").lower() == "epic":
            refused = scope_gate.epic_closure_reason(
                jira, key, fields
            )  # scope gate 4 for an Epic: every child delivered on live proof
        if refused:  # scope gate 4: a requirement ticket closes on live proof, never on the default or a synthetic one
            print(f"closeout: {key} refused: {refused}", file=out)
            worst = 1
            continue
        delivered = delivered or [facts(args.pr, args.run)]
        lacks = missing_evidence(key, args.sha, proofs, delivered[0])
        if lacks:  # a delivery claim without matching proof stays unverified: nothing is written, the gap is named
            print(f"closeout: {key} unverified: " + "; ".join(lacks), file=out)
            worst = 1
            continue
        result = close(jira, key, text, mark, args.live)
        print(
            f"closeout: {key} {result['outcome']}"
            + (": " + "; ".join(result["problems"]) if result["problems"] else ""),
            file=out,
        )
        worst = worst or int(result["outcome"] == "partial")
        if real and args.live and result["outcome"] == "closed":
            release_checkouts(key, out)
    return worst


if __name__ == "__main__":
    sys.exit(main())
