"""Count G-01a passes per run from the gateway call log.

    python3 tools/g01a_check.py --since ISO --until ISO --runs NAME [--runs NAME ...]

A run is one unique session id in the gateway log of Hermes or OpenClaw (the id their harness sends on its startup call). It passes
when its first call is a successful buzz_capabilities, a successful memory_recall comes after it, and the final answer of the run ends with
the exact Sources line for the revisions that buzz_capabilities returned. NAME is a truth-runner record file (~/.lifeos/truth-runs/NAME.jsonl);
a record belongs to the run whose first call falls inside its begin and end. A record with no run, or a run with calls but no startup, is
reported "not gated" and is never a pass. The count is read only from the log and the records, so two runs of this script on the same
window give the same count."""

import argparse
import json
import os
import re
import sys
from collections import defaultdict
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # run as a script: the repo root first
try:
    from rep_harness import fetch_journal
    from lifeos.buzz.startup_rule import sources_line
except ImportError:  # imported as tools.g01a_check by the test runner
    from tools.rep_harness import fetch_journal
    from lifeos.buzz.startup_rule import sources_line

SUBS = {"cred:hermes-main": "hermes", "cred:openclaw": "openclaw"}
STAMP = re.compile(r"(\d{4}-\d\d-\d\dT[\d:]+[+-]\d\d:?\d\d)\s")


def rows_of(journal):
    """-> [{t, sub, session, tool, outcome, revisions}] for the harness assistants' own gateway lines."""
    rows = []
    for line in journal.splitlines():
        head, start = STAMP.match(line), line.find("{")
        if not head or start < 0:
            continue
        try:
            doc = json.loads(line[start:])
        except ValueError:
            continue
        if doc.get("sub") in SUBS and "outcome" in doc and "tool" in doc:
            rows.append(
                {
                    "t": datetime.fromisoformat(head.group(1)),
                    "sub": doc["sub"],
                    "session": doc.get("session"),
                    "tool": str(doc["tool"]).split(":")[-1],
                    "outcome": doc["outcome"],
                    "revisions": doc.get("startup_revisions"),
                }
            )
    return rows


def runs_of(rows):
    """-> {(sub, session): [rows in order]} for rows that carry a run id."""
    runs = defaultdict(list)
    for row in sorted(rows, key=lambda r: r["t"]):
        if row["session"]:
            runs[(row["sub"], row["session"])].append(row)
    return runs


def startup_ok(calls):
    """-> (passed, revisions): capabilities first and ok, memory_recall ok after it."""
    first = calls[0]
    if first["tool"] != "buzz_capabilities" or first["outcome"] != "ok" or not first["revisions"]:
        return False, None
    recalled = any(c["tool"] == "memory_recall" and c["outcome"] == "ok" for c in calls[1:])
    return recalled, first["revisions"]


def check(rows, records):
    """-> {assistant: [verdict rows]} with a verdict per answer record, matched to its run by time."""
    runs, report = runs_of(rows), defaultdict(list)
    used = set()
    for rec in sorted(records, key=lambda r: r["begin"]):
        who = rec["target"]
        match = [
            k
            for k, v in runs.items()
            if SUBS[k[0]] == who and k not in used and rec["begin"] <= v[0]["t"] <= rec["end"]
        ]
        if len(match) != 1:
            report[who].append(
                {
                    "session": rec.get("session"),
                    "result": "not gated",
                    "why": "no run id in the log" if not match else "several runs",
                }
            )
            continue
        key = match[0]
        used.add(key)
        passed, revisions = startup_ok(runs[key])
        if not passed:
            report[who].append(
                {"session": key[1], "result": "FAIL", "why": "buzz_capabilities first, then memory_recall, not seen"}
            )
            continue
        want = sources_line(revisions["agent_bootstrap"], revisions["memory_md"])
        ok = any(line.strip() == want for line in (rec.get("answer") or "").splitlines())
        report[who].append(
            {
                "session": key[1],
                "result": "PASS" if ok else "FAIL",
                "why": "" if ok else "Sources line missing or wrong",
            }
        )
    return report


def load_records(names, root=None):
    root = root or os.path.join(os.path.expanduser("~"), ".lifeos", "truth-runs")
    out = []
    for name in names:
        with open(os.path.join(root, name + ".jsonl"), encoding="utf-8") as handle:
            for line in handle:
                rec = json.loads(line)
                if rec.get("begin") and rec.get("end") and rec.get("target") in SUBS.values():
                    rec["begin"], rec["end"] = datetime.fromisoformat(rec["begin"]), datetime.fromisoformat(rec["end"])
                    out.append(rec)
    return out


def main(argv=None, fetch=fetch_journal):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--since", required=True)
    parser.add_argument("--until", required=True)
    parser.add_argument("--runs", action="append", required=True)
    args = parser.parse_args(argv)
    try:
        records = load_records(args.runs)
        journal = fetch(datetime.fromisoformat(args.since), datetime.fromisoformat(args.until))
        first, second = check(rows_of(journal), records), check(rows_of(journal), records)
    except (OSError, ValueError, RuntimeError) as error:
        print(f"G-01a check failed: {error}", file=sys.stderr)
        return 2
    for who in sorted(first):
        for row in first[who]:
            print(f"{who} {row['session']} {row['result']} {row['why']}".rstrip())
        passes = sum(r["result"] == "PASS" for r in first[who])
        print(
            f"{who}: {passes}/{len(first[who])} passes; repeat={'same' if first[who] == second[who] else 'different'}"
        )
    return 0 if first == second else 1


if __name__ == "__main__":
    raise SystemExit(main())
