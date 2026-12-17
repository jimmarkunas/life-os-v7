"""Count G-01a passes from gateway journal windows for fixed fresh sessions.

    python3 tools/g01a_check.py --sessions FILE

FILE is a JSON array of exactly three rows per assistant. Each row has
assistant, client, session_id, start, and end; times are aware ISO timestamps.
"""

import argparse
import json
import re
import sys
from collections import defaultdict
from datetime import datetime

try:
    from rep_harness import fetch_journal, parse_journal
except ImportError:  # imported as tools.g01a_check by the test runner
    from tools.rep_harness import fetch_journal, parse_journal

REQUIRED = {"memory_recall", "jim_context"}
NOTION = re.compile(r"notion[-_](?:fetch|search)$", re.I)


def _moment(value):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError):
        raise ValueError("invalid session time") from None
    if parsed.tzinfo is None:
        raise ValueError("session time must include a timezone")
    return parsed


def _validate(sessions):
    if not isinstance(sessions, list) or not sessions:
        raise ValueError("sessions must be a nonempty list")
    grouped = defaultdict(list)
    seen = set()
    for row in sessions:
        if not isinstance(row, dict) or any(
            not isinstance(row.get(k), str) or not row[k].strip()
            for k in ("assistant", "client", "session_id", "start", "end")
        ):
            raise ValueError("each session needs assistant, client, session_id, start, and end")
        if row["session_id"] in seen:
            raise ValueError("session ids must be unique")
        seen.add(row["session_id"])
        begin, end = _moment(row["start"]), _moment(row["end"])
        if end <= begin:
            raise ValueError("session end must follow its start")
        grouped[row["assistant"]].append((row, begin, end))
    if any(len(batch) != 3 for batch in grouped.values()):
        raise ValueError("each assistant must have exactly three sessions")
    for batch in grouped.values():
        ordered = sorted(batch, key=lambda item: item[1])
        if any(left[2] > right[1] for left, right in zip(ordered, ordered[1:])):
            raise ValueError("session windows must not overlap")
    return grouped


def _passes(rows):
    successful = [str(row["tool"]).split(":")[-1].lower() for row in rows if row.get("outcome") == "ok"]
    if not REQUIRED <= set(successful):
        return False
    return sum(bool(NOTION.search(tool)) for tool in successful) >= 2


def check(sessions, fetch=fetch_journal):
    """Read each declared window and return stable per-assistant pass counts."""
    counts, details = {}, {}
    for assistant, batch in sorted(_validate(sessions).items()):
        passed = []
        for row, begin, end in batch:
            journal = fetch(begin, end)
            rows = parse_journal(journal, row["client"])
            passed.append(_passes([r for r in rows if begin <= r["t"] <= end]))
        counts[assistant] = sum(passed)
        details[assistant] = passed
    return {"counts": counts, "sessions": details}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sessions", required=True)
    args = parser.parse_args(argv)
    try:
        with open(args.sessions, encoding="utf-8") as handle:
            sessions = json.load(handle)
        first = check(sessions)
        second = check(sessions)
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"G-01a check failed: {error}", file=sys.stderr)
        return 2
    for assistant, count in first["counts"].items():
        stable = count == second["counts"].get(assistant)
        print(f"{assistant}: {count}/3 passes; repeat={'same' if stable else 'different'}")
        if not stable:
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
