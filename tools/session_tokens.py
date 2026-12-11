"""Count one Claude Code session's tokens from its own transcript (LIFE-1170, the counting method of LIFE-1166).

    python3 tools/session_tokens.py --own            this session (found from the process tree, else the newest transcript of this folder)
    python3 tools/session_tokens.py PATH_OR_ID       a transcript file, or a session id
    python3 tools/session_tokens.py --own --line     only the receipt line:  Tokens: <total> (cache read <n>)
    python3 tools/session_tokens.py --own --hook     the per-turn guard: silent below the limit, one handoff notice above it

Only the four `message.usage` counters are summed (input, output, cache write, cache read) over every transcript line that has them, plus the session's
sub-agent transcripts; no text is read out, kept or printed. This is exactly LIFE-1166's method (checked: it reproduces that report's Claude total within 0.01%).
A Codex rollout is counted from its last `total_token_usage` line.
Python 3.9 or newer, standard library only.
"""

import argparse
import glob
import json
import os
import subprocess
import sys
import tempfile
import time

LIMIT = 150_000_000  # tokens: past this a dispatched session posts a handoff and stops (LIFE-1170)
FIELDS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")


def config_dir(environ=None):
    environ = os.environ if environ is None else environ
    return environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")


def count(lines):
    """-> {input, output, cache_write, cache_read, total, messages} from transcript lines (JSON text): every line that carries a
    `message.usage` is summed as written, the way LIFE-1166 counted (a message on several lines counts on each; bad lines are skipped)."""
    sums, messages, codex = [0, 0, 0, 0], 0, None
    for line in lines:
        if '"total_token_usage"' in line:  # a Codex rollout: a running total, so the last one wins
            codex = _codex_total(line) or codex
        if '"usage"' not in line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        message = row.get("message") if isinstance(row, dict) else None
        usage = message.get("usage") if isinstance(message, dict) else None
        if not isinstance(usage, dict):
            continue
        messages += 1
        for i, key in enumerate(FIELDS):
            value = usage.get(key)
            sums[i] += value if isinstance(value, int) and value > 0 else 0
    if codex:
        cached = codex.get("cached_input_tokens", 0)
        sums = [
            codex.get("input_tokens", 0) - cached,
            codex.get("output_tokens", 0),
            codex.get("cache_write_input_tokens", 0),
            cached,
        ]
    return {
        "input": sums[0],
        "output": sums[1],
        "cache_write": sums[2],
        "cache_read": sums[3],
        "total": sum(sums),
        "messages": messages,
    }


def _codex_total(line):
    """-> the running total of one Codex `token_count` line, or None."""
    try:
        return json.loads(line)["payload"]["info"]["total_token_usage"] or None
    except (ValueError, KeyError, TypeError):
        return None


def count_file(path):
    """-> the totals of one transcript plus the transcripts of its sub-agents (`<session>/subagents/*.jsonl`), which are part of the session."""
    total = None
    for name in [path] + sorted(glob.glob(os.path.join(path[: -len(".jsonl")], "subagents", "*.jsonl"))):
        with open(name, "r", encoding="utf-8", errors="replace") as handle:
            one = count(handle)
        total = one if total is None else {k: total[k] + one[k] for k in one}
    return total


def line(totals):
    return "Tokens: {:,} (cache read {:,})".format(totals["total"], totals["cache_read"])


def transcript_for(session_id, config):
    found = glob.glob(os.path.join(config, "projects", "*", session_id + ".jsonl"))
    return found[0] if found else None


def _parent(pid):
    try:
        out = subprocess.run(
            ["/bin/ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True, timeout=5
        ).stdout
        return int(out.strip() or 0)
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0


def own_transcript(config, cwd=None, pid=None, parent=_parent, newest=True):
    """-> the transcript path of the session this process runs in: the closest ancestor with a Claude session file, else (only when
    `newest`) the newest transcript in this folder's project directory, which may be another session's. None when neither exists."""
    pid = os.getppid() if pid is None else pid
    for _ in range(12):
        if pid <= 1:
            break
        try:
            with open(os.path.join(config, "sessions", "%d.json" % pid), encoding="utf-8") as handle:
                sid = json.load(handle).get("sessionId")
        except (OSError, ValueError):
            sid = None
        if isinstance(sid, str) and sid:
            path = transcript_for(sid, config)
            if path or not newest:  # the hook stops at its own session, even before its transcript is written
                return path
        pid = parent(pid)
    if not newest:
        return None
    folder = os.path.join(config, "projects", (cwd or os.getcwd()).replace("/", "-").replace(".", "-"))
    files = glob.glob(os.path.join(folder, "*.jsonl"))
    return max(files, key=os.path.getmtime) if files else None


def _recent(path, environ=None, seconds=30):
    """True when the guard counted this transcript less than `seconds` ago (a tool call fires the hook often, and counting a large
    transcript each time would waste time). Otherwise it marks the time and returns False."""
    stamp = os.path.join(tempfile.gettempdir(), "lifeos-token-guard-" + os.path.basename(path))
    now = time.time()
    try:
        if now - os.path.getmtime(stamp) < seconds:
            return True
        with open(stamp, "w"):
            pass
    except OSError:
        try:
            with open(stamp, "w"):
                pass
        except OSError:
            pass
    return False


def hook_notice(totals, limit=LIMIT):
    """-> the text to show the agent once the session has used `limit` tokens, else ''."""
    if totals["total"] < limit:
        return ""
    return (
        "TOKEN LIMIT: this session has used {:,} tokens (limit {:,}; cache read {:,}). Stop now: post a handoff "
        "(what is done, what is left) on the ticket in Jira and as a signed Buzz progress or blocker post, then end the session with `sh tools/end_session.sh`. "
        "The next step gets a fresh window.".format(totals["total"], limit, totals["cache_read"])
    )


def main(argv=None, environ=None, stdin=None, out=None):
    out = out or sys.stdout
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("target", nargs="?", help="a transcript file or a session id")
    parser.add_argument("--own", action="store_true", help="this session")
    parser.add_argument("--line", action="store_true", help="print only the receipt line")
    parser.add_argument(
        "--hook", action="store_true", help="the per-turn guard: print the handoff notice only past the limit"
    )
    parser.add_argument("--limit", type=int, default=LIMIT)
    args = parser.parse_args(argv)
    config = config_dir(environ)
    path = None
    if args.hook:  # Claude Code gives a hook its event as JSON on stdin; a guard never fails a turn
        try:
            event = json.loads((stdin or sys.stdin).read() or "{}")
        except (ValueError, OSError):
            event = {}
        event = event if isinstance(event, dict) else {}
        # Only this session's own transcript, never the newest one in the folder: on a new session's first prompt its transcript is not
        # on disk yet, and that fallback counted another live session (Dec 3 2026: two fresh LIFE-1184 windows stopped at once).
        path = event.get("transcript_path")
        if not (isinstance(path, str) and os.path.isfile(path)):
            sid = event.get("session_id")
            path = transcript_for(sid, config) if isinstance(sid, str) and sid and "/" not in sid else None
            path = path or own_transcript(config, newest=False)
        name = (
            event.get("hook_event_name")
            if event.get("hook_event_name") in ("UserPromptSubmit", "PostToolUse")
            else "PostToolUse"
        )
        if path and not _recent(path, environ):
            notice = hook_notice(count_file(path), args.limit)
            if notice:
                out.write(
                    json.dumps({"hookSpecificOutput": {"hookEventName": name, "additionalContext": notice}}) + "\n"
                )
        return 0
    if args.own:
        path = own_transcript(config)
    elif args.target:
        path = args.target if os.path.isfile(args.target) else transcript_for(args.target, config)
    if not path:
        out.write("no_transcript\n")
        return 1
    totals = count_file(path)
    if args.line:
        out.write(line(totals) + "\n")
    else:
        out.write(json.dumps(totals, sort_keys=True) + "\n" + line(totals) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
