"""Quarter preparation for both boards, for any quarter:

  python -m lifeos.accountability.quarter draft   [--quarter 2027-q1] [--out DIR] [--titles]
  python -m lifeos.accountability.quarter check   [--quarter 2027-q1] [--live]
  python -m lifeos.accountability.quarter load    --file DIR/2027-q1-JFM.json --digest D --approval "Jim, <date>, ..."
  python -m lifeos.accountability.quarter figures --quarter 2026-q4 --board MEJ

`draft` reads each board's goal Epics and lists the Tasks and Stories that would be frozen; work finished before the
quarter is left out. `check` says what is still missing and with --live leaves one Agent Inbox item. `load` writes an
approved draft into the membership file and reads it back; the approval words come from the person who approved and are
never made up here. `figures` publishes a finished quarter's figures once. Without --quarter it means the next one.
Jira is only read. Output is keys and counts; ticket titles appear only with --titles or in the --out files, which
stay outside this public repository."""

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import timedelta
from pathlib import Path

from lifeos.accountability import closure, promotion_inputs, read
from lifeos.platform import clock
from lifeos.platform.inbox import inbox_send
from lifeos.platform.jira.jira_adapter import Jira, JiraError
from lifeos.platform.notion.notion_adapter import Client

FIELDS = read.CHILD_FIELDS + ",summary"
MEMBER_KINDS = ("Task", "Story")


class QuarterError(Exception):
    """A refused request, in plain words."""


def quarter_id(year, n):
    return f"{year}-q{n}"


def parse(text):
    found = re.fullmatch(r"(\d{4})-q([1-4])", str(text or ""))
    if not found:
        raise QuarterError("a quarter is written like 2027-q1")
    return int(found[1]), int(found[2])


def upcoming(today):
    year, n, _, _ = read.quarter(today)
    return (year, n + 1) if n < 4 else (year + 1, 1)


def due_for_check(today):
    """-> the quarter to prepare on `today`, or None: the last seven days before a quarter starts and its first day."""
    year, n, first, last = read.quarter(today)
    if today == first:
        return year, n
    return upcoming(today) if last - today < timedelta(days=7) else None


def digest(year, n, board, tasks, left_out):
    """What an approval covers: the quarter, the board, each key with its goal and each key left out with why."""
    pairs = sorted((key, row["goal"]) for key, row in tasks.items())
    covered = [quarter_id(year, n), board, pairs, sorted(left_out.items())]
    return hashlib.sha256(json.dumps(covered).encode()).hexdigest()[:12]


def draft(jira, year, n, board, today):
    """-> {"quarter", "board", "epics": {key: lane}, "tasks": {key: {goal, title}}, "left_out": {key: why},
    "carry_over": {key: {goal, title}}, "digest"}. Carry-over is open work still under the quarter before: it is offered
    for the planning meeting and is not part of the list until someone moves it under a goal Epic."""
    first, last = read.quarter_bounds(year, n)
    epics = {e["key"]: e["lane"] for e in read.epics(jira, year, n) if e["key"].startswith(board + "-")}
    tasks, left_out = {}, {}
    children = read.search(jira, f"parent in ({','.join(epics)}) ORDER BY key ASC", FIELDS) if epics else []
    for issue in children:
        key, fields = issue["key"], issue.get("fields") or {}
        kind = fields.get("issuetype") or {}
        if kind.get("subtask"):
            continue
        status = fields.get("status") or {}
        done = (status.get("statusCategory") or {}).get("key") == "done"
        if kind.get("name") not in MEMBER_KINDS:
            left_out[key] = "not a Task or Story"
        elif done and closure.classify(fields) == "cancelled":
            left_out[key] = "cancelled"
        elif done and (today < first or not first <= read._first_verified_done(jira, key, status.get("id")) <= last):
            left_out[key] = "done outside the quarter"
        else:
            tasks[key] = {"goal": (fields.get("parent") or {}).get("key"), "title": fields.get("summary") or ""}
    return {
        "carry_over": _carry_over(jira, year, n, board),
        "quarter": quarter_id(year, n),
        "board": board,
        "epics": epics,
        "tasks": tasks,
        "left_out": left_out,
        "digest": digest(year, n, board, tasks, left_out),
    }


def _carry_over(jira, year, n, board):
    before = [e["key"] for e in read.epics(jira, *read.previous(year, n)) if e["key"].startswith(board + "-")]
    if not before:
        return {}
    jql = f"parent in ({','.join(before)}) AND statusCategory != Done ORDER BY key ASC"
    out = {}
    for issue in read.search(jira, jql, FIELDS):
        fields = issue.get("fields") or {}
        if (fields.get("issuetype") or {}).get("name") in MEMBER_KINDS:
            parent = (fields.get("parent") or {}).get("key")
            out[issue["key"]] = {"goal": parent, "title": fields.get("summary") or ""}
    return out


def _goal_problems(found):
    epics, tasks = found["epics"], found["tasks"]
    if not epics:
        return [f"goals: no Epic on this board is labelled goals-{found['quarter']}"]
    out = []
    lanes = {}
    for key, lane in epics.items():
        lanes.setdefault(lane, []).append(key)
    twice = [f"{lane} ({', '.join(keys)})" for lane, keys in sorted(lanes.items()) if len(keys) > 1]
    if twice:
        out.append(f"goals: two Epics for one lane: {'; '.join(twice)}. Take the label off the set that does not count")
    empty = sorted(set(epics) - {row["goal"] for row in tasks.values()})
    if empty:
        out.append(f"tasks: no open Task or Story under {', '.join(empty)}")
    return out


def _finished_early(jira, key, fields, first):
    """True for a listed task finished before its quarter: it can never count and stops the promotion."""
    status = fields.get("status") or {}
    if (status.get("statusCategory") or {}).get("key") != "done" or closure.classify(fields) == "cancelled":
        return False
    return read._first_verified_done(jira, key, status.get("id")) < first


def _list_problems(jira, year, n, board, epics, manifest):
    first, _ = read.quarter_bounds(year, n)
    try:
        row = read._frozen_row(first, manifest, board)
    except JiraError:
        return [f"approved list: none for {quarter_id(year, n)}"]
    out = []
    stray = sorted(k for k, v in row["tasks"].items() if v["goal"] not in epics)
    if stray:
        out.append(f"approved list: {len(stray)} keys point at a goal that is not this quarter's Epic ({stray[0]})")
    members = promotion_inputs._members(jira, sorted(row["tasks"]))
    gone = sorted(set(row["tasks"]) - set(members))
    if gone:
        out.append(f"approved list: not a Task or Story in Jira now: {', '.join(gone[:10])}")
    early = sorted(k for k, fields in members.items() if _finished_early(jira, k, fields, first))
    if early:
        out.append(f"approved list: finished before the quarter: {', '.join(early[:10])}")
    return out


def _baseline_problems(jira, year, n, board, today, manifest):
    """-> (missing now, due later). Figures cannot exist before their quarter ends, so until then they are not a gap."""
    before = read.previous(year, n)
    name = quarter_id(*before)
    first, last = read.quarter_bounds(*before)
    try:
        read._frozen_row(first, manifest, board)
    except JiraError:
        return [f"previous quarter: no approved list for {name}"], []
    try:
        history = promotion_inputs._history(jira, board, year, n, today, manifest)
    except JiraError as error:
        return [f"previous quarter: {name} figures cannot be counted ({error})"], []
    if history is None:
        if today > last:
            return [f"previous quarter: {name} figures are not published (publish them now)"], []
        return [], [f"publish the {name} figures on {last + timedelta(days=1):%b %d %Y}"]
    if history["before"] != history["after"]:
        return [f"previous quarter: the published {name} figures no longer match a fresh count"], []
    return [], []


def check(jira, year, n, today, manifest=None):
    """-> {"quarter", "ready", "boards": {board: {"goals", "tasks", "missing": [words], "later": [words]}}}. An
    unreadable board is not ready; nothing is guessed."""
    boards = {}
    for _, board in read.PEOPLE:
        try:
            found = draft(jira, year, n, board, today)
            missing = _goal_problems(found)
            missing += _list_problems(jira, year, n, board, set(found["epics"]), manifest)
            gaps, later = _baseline_problems(jira, year, n, board, today, manifest)
            boards[board] = {"goals": len(found["epics"]), "tasks": len(found["tasks"])}
            boards[board].update(missing=missing + gaps, later=later)
        except JiraError as error:
            boards[board] = {"goals": 0, "tasks": 0, "missing": [f"Jira could not be read ({error})"], "later": []}
    ready = not any(row["missing"] for row in boards.values())
    return {"quarter": quarter_id(year, n), "ready": ready, "boards": boards}


def inbox_item(result):
    """One item per quarter and set of gaps: the same gaps never add a second row."""
    lines = [f"{board}: {words}" for board, row in result["boards"].items() for words in row["missing"]]
    text = "\n".join(lines)
    return {
        "from": "quarter-check",
        "subject": f"Quarter {result['quarter'].upper()} is not ready: goals or task lists are missing",
        "urgency": "Today",
        "workspace": "Personal",
        "key": f"quarter-ready-{result['quarter']}-{hashlib.sha256(text.encode()).hexdigest()[:8]}",
        "details": text if len(text) <= 1500 else text[:1480] + "\n(more: run check)",
    }


def send(item, environ):
    """One Agent Inbox row -> {"ok": bool, ...}; without a token nothing is written."""
    token = (environ.get("NOTION_API_TOKEN") or "").strip()
    if not token:
        return {"ok": False, "reason": "config_missing"}
    client = Client({"NOTION_API_TOKEN": token, "NOTION_JOB_LEDGER_DATA_SOURCE_ID": "unused"})
    return inbox_send.deliver(item, client)


def _read_manifest(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _write_manifest(path, manifest):
    Path(path).write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def load(jira, found, expected, approval, today, path=read.MEJ_MEMBERSHIP):
    """Write one approved draft as that quarter's frozen list and read it back. `expected` is the digest the approver
    saw: a changed file is refused, and so is a list Jira no longer gives (a task finished, added or moved since).
    Each key left out is recorded with why, so the promotion check does not count it as unexplained. An approved list
    is never overwritten."""
    year, n = parse(found.get("quarter"))
    board, tasks = found.get("board"), found.get("tasks")
    if board not in dict(read.PEOPLE).values() or not isinstance(tasks, dict) or not tasks:
        raise QuarterError("the draft holds no tasks for a known board")
    left_out = found.get("left_out") or {}
    if digest(year, n, board, tasks, left_out) != expected:
        raise QuarterError("the draft is not the one that was approved (digest differs)")
    if not str(approval or "").strip():
        raise QuarterError("the approval words are required")
    name, first = quarter_id(year, n), read.quarter_bounds(year, n)[0]
    manifest = _read_manifest(path)
    entry = manifest["quarters"].setdefault(name, {"boards": {}})
    if "boards" not in entry:  # the original one-board MEJ row
        entry = manifest["quarters"][name] = {"boards": {"MEJ": entry}}
    if board in entry["boards"]:
        raise QuarterError(f"{board} already has a list for {name}")
    if draft(jira, year, n, board, today)["digest"] != expected:
        raise QuarterError("Jira changed since this draft: draft again and have the new list approved")
    approval = approval.strip()
    entry["boards"][board] = {
        "approved": True,
        "baseline_id": f"{name.upper()}-{board}-{len(tasks)}-{expected}",
        "approval_ref": approval,
        "tasks": {
            key: {
                "parent": row["goal"],
                "goal": row["goal"],
                "reason": f"{name} list {expected}: under {row['goal']} when drafted",
                "approval": approval,
                "effective": first.isoformat(),
            }
            for key, row in sorted(tasks.items())
        },
        "explanations": {
            key: {"by": "quarter load", "what": f"left out of the {name} list: {why}", "source": approval}
            for key, why in sorted(left_out.items())
        },
    }
    _checked_write(path, manifest, board, first)
    return {"quarter": name, "board": board, "tasks": len(tasks), "digest": expected}


def _checked_write(path, manifest, board, first):
    """Refuse a row the reader would reject before writing, then read the written file back."""
    read._frozen_row(first, manifest, board)
    _write_manifest(path, manifest)
    if read._frozen_row(first, _read_manifest(path), board) != read._frozen_row(first, manifest, board):
        raise QuarterError("the written file does not read back")


def figures(jira, year, n, board, today, path=read.MEJ_MEMBERSHIP):
    """Publish a finished quarter's done/all figures beside its approved list, once."""
    first, last = read.quarter_bounds(year, n)
    if today <= last:
        raise QuarterError(f"{quarter_id(year, n)} ends {last.isoformat()}; figures are published after that")
    manifest = _read_manifest(path)
    row = read._frozen_row(first, manifest, board)
    if "snapshot" in row:
        raise QuarterError("published figures are never edited")
    goals = {a["goal"] for a in row["tasks"].values()} - set(row.get("gaps") or {})
    counted = read._mej_v2_tally(jira, goals, first, last, manifest, board, today, recount=True)
    row["snapshot"] = {"version": "1", "figures": {goal: counted[goal] for goal in sorted(goals)}}
    _checked_write(path, manifest, board, first)
    return {"quarter": quarter_id(year, n), "board": board, "figures": row["snapshot"]["figures"]}


def _print_draft(found, titles):
    print(f"{found['board']} {found['quarter']}: {len(found['tasks'])} tasks, digest {found['digest']}")
    for goal, lane in found["epics"].items():
        keys = [k for k, v in found["tasks"].items() if v["goal"] == goal]
        print(f"  {goal} {lane}: {len(keys)}")
        for key in keys:
            print(f"    {key}" + (f" {found['tasks'][key]['title']}" if titles else ""))
    for key, why in found["left_out"].items():
        print(f"  left out {key}: {why}")
    print(f"  carry-over candidates still under last quarter's Epics: {len(found['carry_over'])}")
    for key, row in found["carry_over"].items():
        print(f"    {key} under {row['goal']}" + (f" {row['title']}" if titles else ""))


def main(argv=None, environ=None, jira=None, today=None, deliver=send):
    parser = argparse.ArgumentParser(prog="quarter", description="Prepare a quarter's goals and frozen task lists.")
    parser.add_argument("action", choices=("draft", "check", "load", "figures"))
    parser.add_argument("--quarter")
    parser.add_argument("--board", choices=[board for _, board in read.PEOPLE])
    parser.add_argument("--out", help="draft: folder for one JSON file per board, outside the repository")
    parser.add_argument("--titles", action="store_true")
    parser.add_argument("--live", action="store_true", help="check: leave the Agent Inbox item")
    parser.add_argument("--file")
    parser.add_argument("--digest")
    parser.add_argument("--approval")
    parser.add_argument("--manifest", default=read.MEJ_MEMBERSHIP)
    args = parser.parse_args(argv)
    environ = os.environ if environ is None else environ
    today = today or clock.today_ct()
    try:
        jira = jira or Jira.from_env(environ)
        year, n = parse(args.quarter) if args.quarter else upcoming(today)
        if args.action == "load":
            found = json.loads(Path(args.file or "").read_text(encoding="utf-8"))
            print(json.dumps(load(jira, found, args.digest, args.approval, today, args.manifest)))
        elif args.action == "figures":
            if not (args.quarter and args.board):
                raise QuarterError("figures needs --quarter and --board")
            print(json.dumps(figures(jira, year, n, args.board, today, args.manifest)))
        elif args.action == "draft":
            if args.out and Path(args.out).resolve().is_relative_to(Path(__file__).resolve().parents[2]):
                raise QuarterError("--out must be outside this public repository: the files hold ticket titles")
            for board in [args.board] if args.board else [board for _, board in read.PEOPLE]:
                found = draft(jira, year, n, board, today)
                _print_draft(found, args.titles)
                if args.out:
                    folder = Path(args.out)
                    folder.mkdir(parents=True, exist_ok=True)
                    (folder / f"{found['quarter']}-{board}.json").write_text(json.dumps(found, indent=1))
        else:
            result = check(jira, year, n, today, _read_manifest(args.manifest))
            print(json.dumps(result, indent=1))
            if result["ready"]:
                return 0
            if args.live:
                sent = deliver(inbox_item(result), environ)
                print(json.dumps({"inbox": sent}))
            return 2
    except (QuarterError, JiraError, OSError, ValueError) as error:
        print(f"quarter {args.action} refused: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
